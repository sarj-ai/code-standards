from __future__ import annotations

import base64
from contextlib import nullcontext
from dataclasses import dataclass
import json
import os
from pathlib import Path
import subprocess
import tempfile
from typing import TYPE_CHECKING, Unpack, final

import pytest
from repo_standards.core.description import analyze_description
from repo_standards.core.pull_request_body import missing_required_body_sections

from sarj_standards._meta import CONFIGS_DIR
from sarj_standards.libs.adoption import (
    doctor as adoption_doctor,
    launcher,
    manifest as adoption_manifest,
    scaffold as adoption_scaffold,
    service as adoption_service,
)
from sarj_standards.libs.adoption.configs import CONFIG_SPECS
from sarj_standards.libs.linting import oxlint_directives
from sarj_standards.libs.release import retirement, rollout
from sarj_standards.libs.result import Result, Success

from .fakes import FakeRolloutRunner as FakeRunner


if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from types import TracebackType

    from pydantic import JsonValue

    from tests.call_contracts import TemporaryDirectoryOptions


_PAYLOAD = "def first(values: dict[str, int]) -> int | None:\n    return values.get('a')"


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


@dataclass(slots=True)
class _CallbackState:
    pull_request_calls: int = 0


def _succeeded[T](result: Result[T, str]) -> T:
    assert result.kind == "success", result
    return result.value


def _failed[T](result: Result[T, str]) -> str:
    assert result.kind == "failure", result
    return result.error


def consumer() -> rollout.Consumer:
    return rollout.Consumer("Consumer", "example/consumer", "main", ("make", "check"))


@pytest.mark.parametrize(
    ("failure", "expected_state"),
    [
        (rollout.ConsumerBaseMovedError("confirmed base movement"), rollout.OutcomeState.MISSING),
        (rollout.RolloutError("remote evidence unavailable"), rollout.OutcomeState.ERROR),
        (OSError("process could not start"), rollout.OutcomeState.ERROR),
        (subprocess.CalledProcessError(1, ["check"]), rollout.OutcomeState.ERROR),
    ],
)
def test_only_confirmed_base_movement_is_pending(failure: Exception, expected_state: rollout.OutcomeState) -> None:
    def operation(_consumer: rollout.Consumer) -> rollout.Outcome:
        raise failure

    result = rollout.consumer_outcome(consumer(), operation)
    assert result.state == expected_state
    assert result.detail


@pytest.mark.parametrize("custom_runner", [True, False])
def test_unavailable_process_groups_retain_original_runner(
    monkeypatch: pytest.MonkeyPatch, *, custom_runner: bool
) -> None:
    runner = FakeRunner([]) if custom_runner else rollout.SubprocessRunner()
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- exercises the portable fallback without changing the operating system.
        rollout, "SUPPORTS_VERIFICATION_PROCESS_GROUPS", False
    )
    with rollout.consumer_verification_runner(consumer(), runner, "a" * 40, upgrade_paths=frozenset()) as selected:
        assert selected is runner


def _legacy_eslint_consumer(root: Path, destination: str) -> Path:
    primary = root / destination
    (primary / "src").mkdir(parents=True, exist_ok=True)
    _write(root / "package.json", '{"name":"consumer","private":true}\n')
    _write(primary / "eslint.strict.mjs", "export default [];\n")
    _write(primary / "eslint.config.mjs", 'import strict from "./eslint.strict.mjs";\n\nexport default [...strict];\n')
    _write(primary / "src/index.ts", _LEGACY_DIRECTIVE)
    _write(
        root / MANIFEST,
        adoption_manifest.Manifest("7.1.0", ("typescript",), ".", destination, hook_manager="none").render(),
    )
    return primary


_LEGACY_DIRECTIVE = (
    "// eslint-disable-next-line unicorn/no-array-from-fill -- the fixture keeps one rule ID to migrate\n"
    "export const VALUES = Array.from({ length: 2 }).fill(0);\n"
)


@pytest.mark.parametrize("destination", [".", "typescript"])
def test_typescript_migration_admits_only_its_predicted_rewrites_and_deletions(
    tmp_path: Path, destination: str
) -> None:
    _legacy_eslint_consumer(tmp_path, destination)
    allowed = rollout.managed_rollout_paths(tmp_path, frozenset())
    prefix = "" if destination == "." else f"{destination}/"

    migration = rollout.expected_typescript_migration(tmp_path, allowed)

    assert migration.deletions >= {f"{prefix}eslint.strict.mjs", f"{prefix}eslint.config.mjs"}
    assert migration.rewrites == {
        f"{prefix}src/index.ts": _LEGACY_DIRECTIVE.replace("unicorn/", "unicorn-js/").encode("utf-8")
    }
    assert migration.formats == destination
    assert migration.regenerates_baseline
    with pytest.raises(rollout.RolloutError, match="requires controller"):
        rollout.expected_typescript_migration(tmp_path, allowed, target_version="0.0.1")
    for protected in (f"{prefix}eslint.strict.d.mts", f"{prefix}src/other.ts"):
        with pytest.raises(rollout.RolloutError, match="protected paths"):
            rollout.reject_unsafe_diff((MANIFEST, protected), allowed_paths=allowed)


def test_typescript_migration_is_not_predicted_for_a_disabled_capability(tmp_path: Path) -> None:
    _legacy_eslint_consumer(tmp_path, ".")
    _write(
        tmp_path / MANIFEST,
        adoption_manifest.Manifest(
            "7.1.0", (), ".", ".", hook_manager="none", disabled_capabilities=("typescript",)
        ).render(),
    )

    assert rollout.expected_typescript_migration(tmp_path, frozenset()) == rollout.TypescriptMigration()


def _formatted(relative: str, source: bytes) -> bytes:
    assert relative.startswith("web/")
    return source.replace(b"  ", b" ")


@pytest.mark.parametrize(
    ("relative", "current", "proved"),
    [
        pytest.param("web/src/rewritten.ts", b"rewritten  ", True, id="exact-rewrite"),
        pytest.param("web/src/rewritten.ts", b"rewritten ", True, id="formatted-rewrite"),
        pytest.param("web/README.md", b"base ", True, id="formatted-base"),
        pytest.param("web/README.md", b"base  extra", False, id="unformatted-change"),
        pytest.param("web/src/new.ts", b"created", False, id="no-base"),
        pytest.param("other/README.md", b"base ", False, id="outside-formatted-root"),
    ],
)
def test_typescript_migration_proof_accepts_only_canonical_postimages(
    relative: str, current: bytes, *, proved: bool
) -> None:
    expected = rollout.TypescriptMigration({"web/src/rewritten.ts": b"rewritten  "}, formats="web")
    bases = {"web/README.md": b"base  ", "other/README.md": b"base  "}

    def base(paths: Sequence[str]) -> Mapping[str, bytes]:
        assert "web/src/rewritten.ts" not in paths
        assert "other/README.md" not in paths
        return {path: bases[path] for path in paths if path in bases}

    result = rollout.prove_typescript_migration(
        (relative,), expected, read=lambda _path: current, base=base, format_source=_formatted
    )

    assert result == ({relative: current} if proved else {})


def test_typescript_migration_proof_without_seeding_admits_only_exact_rewrites() -> None:
    expected = rollout.TypescriptMigration({"web/src/rewritten.ts": b"rewritten  "})

    def unexpected_format(relative: str, source: bytes) -> bytes:
        pytest.fail(f"formatted {relative} without a seeded oxfmt config: {source!r}")

    proved = rollout.prove_typescript_migration(
        ("web/src/rewritten.ts", "web/README.md"),
        expected,
        read=lambda path: b"rewritten  " if path.endswith(".ts") else b"base ",
        base=lambda paths: dict.fromkeys(paths, b"base  "),
        format_source=unexpected_format,
    )

    assert proved == {"web/src/rewritten.ts": b"rewritten  "}


def test_typescript_migration_validation_follows_a_later_directive_cleanup(tmp_path: Path) -> None:
    source = tmp_path / "index.ts"
    source.write_bytes(b"cleaned\n")
    proved = {"index.ts": b"migrated\n"}

    with pytest.raises(rollout.RolloutError, match="canonical TypeScript migration postimage"):
        rollout.validate_typescript_migration(tmp_path, proved)
    cleanup = {"index.ts": oxlint_directives.SourcePostimage(b"migrated\n", b"cleaned\n", 0o644)}
    assert rollout.validate_typescript_migration(tmp_path, proved, cleanup) == frozenset({"index.ts"})


def test_typescript_migration_admits_a_predicted_deletion_only_once_the_file_is_gone(tmp_path: Path) -> None:
    _write(tmp_path / "eslint.strict.mjs", "export default [{ rules: {} }];\n")
    deletions = frozenset({"eslint.strict.mjs", "eslint.config.mjs"})

    assert rollout.validate_typescript_migration(tmp_path, {}, deletions=deletions) == {"eslint.config.mjs"}


@pytest.mark.parametrize("destination", [".", "typescript"])
def test_managed_syncpack_companion_is_allowed_without_allowing_local_source(tmp_path: Path, destination: str) -> None:
    _legacy_eslint_consumer(tmp_path, destination)
    plan = adoption_service.plan_sync(tmp_path, configs=("typescript",), typescript_dest=destination)
    companions = tuple(
        target.destination.relative_to(tmp_path).as_posix()
        for target in plan.targets
        if target.destination.name == "syncpack.strict.mts"
    )
    assert companions == ((Path(destination) / "syncpack.strict.mts").as_posix(),)
    allowed = rollout.managed_rollout_paths(tmp_path, frozenset())

    rollout.reject_unsafe_diff(companions, allowed_paths=allowed)

    for protected in (".syncpackrc.ts", "src/syncpack.strict.mts", "src/application.ts"):
        with pytest.raises(rollout.RolloutError, match="protected paths"):
            rollout.reject_unsafe_diff((MANIFEST, protected), allowed_paths=allowed)


def test_typescript_root_files_are_managed_only_in_the_adopted_root(tmp_path: Path) -> None:
    _legacy_eslint_consumer(tmp_path, "web")
    allowed = rollout.managed_rollout_paths(tmp_path, frozenset())

    rollout.reject_unsafe_diff(
        (MANIFEST, "web/tsconfig.json", "web/biome.json", "web/eslint-suppressions.json", "web/oxfmt.config.mts"),
        allowed_paths=allowed,
    )
    for protected in ("packages/app/tsconfig.json", "packages/app/biome.json", "tsconfig.json"):
        with pytest.raises(rollout.RolloutError, match="protected paths"):
            rollout.reject_unsafe_diff((MANIFEST, protected), allowed_paths=allowed)


def _adopted_presets(
    root: Path, configs: tuple[str, ...], *, swift_dest: str = ".", kotlin_dest: str = "."
) -> frozenset[str]:
    _write(
        root / MANIFEST,
        adoption_manifest.Manifest(
            "9.986.0", configs, ".", ".", swift_dest=swift_dest, kotlin_dest=kotlin_dest, hook_manager="none"
        ).render(),
    )
    return rollout.managed_rollout_paths(root, frozenset())


def test_every_adopted_preset_is_managed_at_its_destination(tmp_path: Path) -> None:
    for directory in ("ios", "android"):
        (tmp_path / directory).mkdir()
    allowed = _adopted_presets(tmp_path, tuple(CONFIG_SPECS), swift_dest="ios", kotlin_dest="android")
    plan = adoption_service.plan_sync(tmp_path, configs=tuple(CONFIG_SPECS))
    written = tuple(target.destination.relative_to(tmp_path.resolve()).as_posix() for target in plan.targets)

    assert {".checkov.yml", "zizmor.yml", "ios/.swiftlint.yml", "android/config/detekt/detekt.yml"} <= set(written)
    rollout.reject_unsafe_diff((MANIFEST, *written), allowed_paths=allowed)


@pytest.mark.parametrize("protected", ["services/.checkov.yml", ".checkov.yaml", ".checkov.baseline"])
def test_an_adopted_preset_admits_only_its_own_path(tmp_path: Path, protected: str) -> None:
    allowed = _adopted_presets(tmp_path, ("checkov",))

    rollout.reject_unsafe_diff((MANIFEST, ".checkov.yml"), allowed_paths=allowed)
    with pytest.raises(rollout.RolloutError, match="protected paths"):
        rollout.reject_unsafe_diff((MANIFEST, protected), allowed_paths=allowed)


def test_a_preset_the_consumer_did_not_adopt_stays_protected(tmp_path: Path) -> None:
    allowed = _adopted_presets(tmp_path, ("ruff",))

    for protected in (".checkov.yml", "zizmor.yml", ".editorconfig", "mobile-tools.versions.json"):
        with pytest.raises(rollout.RolloutError, match="protected paths"):
            rollout.reject_unsafe_diff((MANIFEST, protected), allowed_paths=allowed)


def test_predicted_typescript_migration_deletions_are_the_only_other_deletions() -> None:
    deletions = rollout.MANAGED_DELETIONS | {"eslint.strict.mjs"}
    status = (0, " D eslint.strict.mjs\0")

    assert rollout.changed_paths(Path("repo"), FakeRunner([status]), deletions=deletions) == ("eslint.strict.mjs",)
    with pytest.raises(rollout.RolloutError, match="delete or rename"):
        rollout.changed_paths(Path("repo"), FakeRunner([status]))


def test_committed_paths_judge_a_converted_ledger_as_a_deletion_and_an_addition(tmp_path: Path) -> None:
    def git(*arguments: str) -> None:
        identity = ("-c", "user.name=Rollout", "-c", "user.email=rollout@example.invalid")
        subprocess.run(("git", *identity, *arguments), cwd=tmp_path, check=True, capture_output=True)

    old, new = "eslint-suppressions.json", "oxlint-suppressions.json"
    git("init", "-b", "main")
    _write(tmp_path / old, json.dumps({f"src/{index}.ts": {"eqeqeq": {"count": 1}} for index in range(20)}))
    git("add", ".")
    git("commit", "-m", "base")
    git("update-ref", "refs/remotes/origin/main", "HEAD")
    git("mv", old, new)
    git("commit", "-m", "convert")
    runner = rollout.SubprocessRunner()

    assert rollout.committed_paths(tmp_path, "main", runner, deletions=frozenset({old})) == (old, new)
    with pytest.raises(rollout.RolloutError, match=f"delete or rename files: {old}"):
        rollout.committed_paths(tmp_path, "main", runner)


def registry_entry(index: int) -> str:
    branch = "dev" if index < 2 else "main"
    auto_merge = "true" if index == 0 else "false"
    return "\n".join(
        (
            "[[consumer]]",
            f'name = "Consumer {index + 1}"',
            f'repository = "example/consumer-{index + 1}"',
            f'branch = "{branch}"',
            'verify = ["make", "check"]',
            f"auto_merge = {auto_merge}",
        )
    )


def registry_path(tmp_path: Path) -> Path:
    path = tmp_path / "registry.toml"
    entries = tuple(registry_entry(index) for index in range(5))
    _write(path, "schema = 1\n\n" + "\n\n".join(entries) + "\n")
    return path


class TestRegistry:
    def test_registry_is_complete_and_ordered(self, tmp_path: Path) -> None:
        consumers = rollout.load_registry(registry_path(tmp_path))

        assert len(consumers) == 5
        assert consumers[-1].repository == "example/consumer-5"
        assert [item.branch for item in consumers] == ["dev", "dev", "main", "main", "main"]
        assert [item.repository for item in consumers if item.auto_merge] == ["example/consumer-1"]
        assert consumers[1].verify == ("make", "check")

    def test_registry_accepts_a_dynamic_fleet_size(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = _write(
                Path(temporary) / "registry.toml",
                'schema = 1\n[[consumer]]\nname="one"\nrepository="r"\nbranch="main"\nverify=["true"]\n',
            )

            assert len(rollout.load_registry(path)) == 1

    def test_registry_rejects_an_empty_fleet(self, tmp_path: Path) -> None:
        path = _write(tmp_path / "registry.toml", "schema = 1\n")

        with pytest.raises(rollout.RolloutError, match="at least one"):
            rollout.load_registry(path)

    def test_rollout_channels_are_cumulative(self) -> None:
        consumers = (
            rollout.Consumer("canary", "r/c", "main", ("true",), channel=rollout.RolloutChannel.CANARY),
            rollout.Consumer("early", "r/e", "main", ("true",), channel=rollout.RolloutChannel.EARLY),
            rollout.Consumer("stable", "r/s", "main", ("true",), channel=rollout.RolloutChannel.STABLE),
        )

        assert [item.name for item in rollout.select_channel(consumers, rollout.RolloutChannel.CANARY)] == ["canary"]
        assert [item.name for item in rollout.select_channel(consumers, rollout.RolloutChannel.EARLY)] == [
            "canary",
            "early",
        ]
        assert [item.name for item in rollout.select_channel(consumers, rollout.RolloutChannel.STABLE)] == [
            "canary",
            "early",
            "stable",
        ]

    def test_registry_carries_explicit_promoted_baseline_rules(self, tmp_path: Path) -> None:
        path = _write(
            tmp_path / "registry.toml",
            'schema=1\n[[consumer]]\nname="one"\nrepository="r"\nbranch="main"\nverify=["true"]\n'
            'baseline_rules=["eslint:@sarj/new-rule"]\n',
        )

        assert rollout.load_registry(path)[0].baseline_rules == ("eslint:@sarj/new-rule",)

    def test_react_doctor_policy_change_adds_one_source_wildcard(self) -> None:
        selected = rollout.rollout_baseline_rules(
            rollout.Consumer(
                "one",
                "r/one",
                "main",
                ("true",),
                baseline_rules=("eslint:@sarj/new-rule",),
            ),
            rollout.ReactDoctorPolicy(b'{"blocking":"warning"}', "0.9.12"),
            rollout.ReactDoctorPolicy(b'{"blocking":"error"}', "0.9.12"),
        )

        assert selected == ("oxlint:@sarj/new-rule", "react-doctor:*")

    def test_unchanged_react_doctor_policy_does_not_rebaseline(self) -> None:
        policy = rollout.ReactDoctorPolicy(b'{"blocking":"error"}', "0.9.12")

        assert rollout.rollout_baseline_rules(consumer(), policy, policy) == ()

    @pytest.mark.parametrize(
        ("configured", "expected"),
        [
            pytest.param(
                "sarj-iac-lint:no-terraform-test-file",
                "iac:no-mocked-terraform-test-oracle",
                id="retired-native-iac-selector",
            ),
            pytest.param(
                "sarj-iac-lint:no-terraform-test-files",
                "iac:no-terraform-test-files",
                id="native-iac-near-miss-remains-strict",
            ),
            pytest.param(
                "sarj-python-lint:no-unnecessary-docstring",
                "python:no-unnecessary-docstring",
                id="native-python-selector",
            ),
            pytest.param(
                "sarj-sql-lint:no-create-trigger",
                "sql:no-database-triggers",
                id="native-sql-selector",
            ),
            pytest.param(
                "sarj-text-lint:hidden-markdown-heading",
                "text:hidden-markdown-heading",
                id="native-text-selector",
            ),
            pytest.param(
                "iac:no-environment-derived-access-grant",
                "iac:no-environment-conditional",
                id="ledger-renamed-selector",
            ),
            pytest.param("eslint:@sarj/new-rule", "oxlint:@sarj/new-rule", id="eslint-era-sarj-selector"),
            pytest.param("oxlint:@sarj/new-rule", "oxlint:@sarj/new-rule", id="oxlint-sarj-selector"),
            pytest.param(
                "eslint:@typescript-eslint/no-explicit-any",
                "oxlint:typescript/no-explicit-any",
                id="eslint-era-third-party-selector",
            ),
        ],
    )
    def test_rollout_canonicalizes_catalogued_historical_baseline_selectors(
        self, configured: str, expected: str
    ) -> None:
        selected = rollout.rollout_baseline_rules(
            rollout.Consumer(
                "one",
                "example/one",
                "main",
                ("true",),
                baseline_rules=(configured,),
            ),
            rollout.ReactDoctorPolicy(None, None),
            rollout.ReactDoctorPolicy(None, None),
        )

        assert selected == (expected,)

    @pytest.mark.parametrize(
        "configured",
        [
            pytest.param("python:prefer-one-for-required-row", id="canonical-source"),
            pytest.param("sarj-python-lint:prefer-one-for-required-row", id="native-source"),
        ],
    )
    def test_rollout_omits_ledger_removed_baseline_selectors(self, configured: str) -> None:
        selected = rollout.rollout_baseline_rules(
            rollout.Consumer("one", "example/one", "main", ("true",), baseline_rules=(configured,)),
            rollout.ReactDoctorPolicy(None, None),
            rollout.ReactDoctorPolicy(None, None),
        )
        assert selected == ()

    def test_rollout_omits_eslint_rules_oxlint_does_not_run(self) -> None:
        selected = rollout.rollout_baseline_rules(
            rollout.Consumer(
                "one",
                "example/one",
                "main",
                ("true",),
                baseline_rules=("eslint:@typescript-eslint/naming-convention",),
            ),
            rollout.ReactDoctorPolicy(None, None),
            rollout.ReactDoctorPolicy(None, None),
        )
        assert selected == ()

    def test_rollout_omits_removed_selectors_without_hiding_unknown_selectors(self) -> None:
        selected = rollout.rollout_baseline_rules(
            rollout.Consumer(
                "one",
                "example/one",
                "main",
                ("true",),
                baseline_rules=(
                    "python:prefer-one-for-required-row",
                    "sarj-python-lint:defect-xfail-requires-explicit-strict",
                    "python:prefer-one-for-required-rows",
                    "python:defect-xfail-requires-explicit-strict",
                ),
            ),
            rollout.ReactDoctorPolicy(None, None),
            rollout.ReactDoctorPolicy(None, None),
        )
        assert selected == (
            "python:defect-xfail-requires-explicit-strict",
            "python:prefer-one-for-required-rows",
        )

    def test_react_doctor_policy_snapshot_reads_managed_config_and_direct_pin(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
    ) -> None:
        project = tmp_path / "frontend"
        project.mkdir()
        config = b'{"blocking":"error"}\n'
        (project / "doctor.config.json").write_bytes(config)
        _write(project / "package.json", '{"devDependencies":{"react-doctor":"0.9.12"}}\n')

        @final
        class Adopted:
            typescript_dest: str = "frontend"

        def load_adopted(_root: Path) -> Adopted:
            return Adopted()

        monkeypatch.setattr(  # sarj-noqa: SARJ445 -- test supplies an adopted manifest snapshot to policy discovery
            adoption_manifest, "load_for_setup", load_adopted
        )

        assert rollout.react_doctor_policy_snapshot(tmp_path) == rollout.ReactDoctorPolicy(config, "0.9.12")

    def test_react_doctor_policy_snapshot_accepts_schema_three_before_migration(self, tmp_path: Path) -> None:
        project = tmp_path / "frontend"
        project.mkdir()
        config = b'{"blocking":"error"}\n'
        (project / "doctor.config.json").write_bytes(config)
        _write(project / "package.json", '{"devDependencies":{"react-doctor":"0.9.12"}}\n')
        _write(
            tmp_path / adoption_manifest.MANIFEST_NAME,
            'schema = 3\nbundle = "7.7.0"\n[dest]\ntypescript = "frontend"\n',
        )

        assert rollout.react_doctor_policy_snapshot(tmp_path) == rollout.ReactDoctorPolicy(config, "0.9.12")

    def test_registry_carries_a_path_constrained_consumer_baseline_update(self, tmp_path: Path) -> None:
        path = _write(
            tmp_path / "registry.toml",
            'schema=1\n[[consumer]]\nname="one"\nrepository="r"\nbranch="main"\nverify=["true"]\n'
            'baseline_paths=["python-standards-baseline.json"]\n'
            'baseline_update=["uv","run","update-baseline"]\n',
        )

        consumer = rollout.load_registry(path)[0]

        assert consumer.baseline_paths == ("python-standards-baseline.json",)
        assert consumer.baseline_update == ("uv", "run", "update-baseline")

    @pytest.mark.parametrize(
        "fields",
        [
            'baseline_paths=["python-standards-baseline.json"]',
            'baseline_update=["uv","run","update-baseline"]',
            'baseline_paths=["../python-standards-baseline.json"]\nbaseline_update=["true"]',
            'baseline_paths=["generated.json"]\nbaseline_update=["true"]',
        ],
    )
    def test_registry_rejects_unpaired_or_unsafe_consumer_baselines(self, tmp_path: Path, fields: str) -> None:
        path = _write(
            tmp_path / "registry.toml",
            f'schema=1\n[[consumer]]\nname="one"\nrepository="r"\nbranch="main"\nverify=["true"]\n{fields}\n',
        )

        with pytest.raises(rollout.RolloutError, match="baseline"):
            rollout.load_registry(path)


@pytest.mark.parametrize(
    ("selected", "expected"),
    [(None, ["pr-open", "blocked"]), ("r/c@main", ["pr-open"]), ("r/e@main", ["blocked"])],
    ids=("fleet", "selected-prior-wave", "selected-later-wave"),
)
def test_later_wave_is_blocked_until_prior_wave_merges(
    selected: str | None, expected: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    canary = rollout.Consumer("canary", "r/c", "main", ("true",), channel=rollout.RolloutChannel.CANARY)
    early = rollout.Consumer("early", "r/e", "main", ("true",), channel=rollout.RolloutChannel.EARLY)

    def fake_verify_release(_version: str, _runner: rollout.CommandRunner) -> str:
        return "a" * 64

    def fake_status(
        _version: str,
        _consumers: Sequence[rollout.Consumer],
        _runner: rollout.CommandRunner,
        *,
        jobs: int = 1,
    ) -> tuple[rollout.Outcome, ...]:
        assert jobs == 1
        return (
            rollout.Outcome(
                canary, rollout.PullRequestOpen(rollout.pull_request_url("https://github.com/example/consumer/pull/1"))
            ),
        )

    def fake_status_one(target: rollout.Consumer, _version: str, _runner: rollout.CommandRunner) -> rollout.Outcome:
        return rollout.Outcome(
            target, rollout.PullRequestOpen(rollout.pull_request_url("https://github.com/example/consumer/pull/1"))
        )

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- test records release verification without querying registries
        rollout, "verify_release", fake_verify_release
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- test supplies deterministic repository rollout status
        rollout, "status", fake_status
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- test supplies the same remote PR state for a selected prior consumer
        rollout, "status_one", fake_status_one
    )

    outcomes = rollout.apply("9.0.0", (canary, early), FakeRunner(), consumer=selected)

    assert [item.state for item in outcomes] == expected


def test_selected_consumer_is_the_only_one_applied(monkeypatch: pytest.MonkeyPatch) -> None:
    first = rollout.Consumer("Shared", "r/shared", "main", ("true",))
    second = rollout.Consumer("Shared", "r/shared", "dev", ("true",))
    applied: list[str] = []

    def fake_verify_release(_version: str, _runner: rollout.CommandRunner) -> str:
        return "a" * 64

    def fake_apply_one(
        item: rollout.Consumer,
        _version: str,
        _runner: rollout.CommandRunner,
        *,
        dry_run: bool,
        preserve_baselines: bool = False,
        enable_repository_rules: Sequence[str] = (),
    ) -> rollout.Outcome:
        assert not preserve_baselines
        assert dry_run is False
        assert enable_repository_rules == ()
        applied.append(item.identity)
        return rollout.Outcome(
            item, rollout.PullRequestOpen(rollout.pull_request_url("https://github.com/example/consumer/pull/1"))
        )

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- test records release verification without querying registries
        rollout, "verify_release", fake_verify_release
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- test records which consumer would be mutated
        rollout, "apply_one", fake_apply_one
    )

    outcomes = rollout.apply("9.0.0", (first, second), FakeRunner(), consumer="r/shared@dev")

    assert applied == ["r/shared@dev"]
    assert [item.consumer for item in outcomes] == [second]
    with pytest.raises(rollout.RolloutError, match="'r/other@main' is not in the selected channel"):
        rollout.apply("9.0.0", (first, second), FakeRunner(), consumer="r/other@main")


@dataclass(frozen=True)
class NativePinRepository:
    repo: Path
    base: str
    runner: rollout.SubprocessRunner
    source: Path

    @property
    def relative(self) -> str:
        return self.source.relative_to(self.repo).as_posix()

    def commit_source(self, message: str) -> None:
        self.runner.run(("git", "add", "--", self.relative), cwd=self.repo)
        self.runner.run(("git", "commit", "-m", message), cwd=self.repo)

    def rewrites(self, revision: str) -> dict[str, retirement.NativePinRewrite]:
        return rollout.native_bootstrap_rewrites(self.repo, revision, (self.relative,), self.runner, version="1.2.4")


@pytest.fixture(
    params=("bootstrap.sh", ".github/actions/bootstrap/action.yml", ".github/actions/bootstrap/action.yaml")
)
def native_pin_repository(tmp_path: Path, request: pytest.FixtureRequest) -> NativePinRepository:
    parameter: object = request.param  # pyright: ignore[reportAny] -- Pytest exposes fixture parameters as Any; narrow the declared string cases below.
    assert isinstance(parameter, str)
    command = (
        f"uv run --no-config --no-project --python {launcher.TOOL_PYTHON} "
        "--with code-standards==1.2.3 python -m sarj_standards.libs.adoption.native_bootstrap\n"
    )
    contents = (
        command
        if parameter.endswith(".sh")
        else "name: Bootstrap native tools ☑\nruns:\n  using: composite\n  steps:\n    - shell: bash\n      run: "
        + command
    )
    return _commit_native_pin_source(tmp_path, parameter, contents)


def _commit_native_pin_source(tmp_path: Path, relative: str, contents: str) -> NativePinRepository:
    repo = tmp_path / "native-pins"
    source = _write(repo / relative, contents)
    source.chmod(0o644)
    runner = rollout.SubprocessRunner()
    for command in (
        ("git", "init", "-b", "main"),
        ("git", "config", "user.name", "Standards Test"),
        ("git", "config", "user.email", "standards@example.com"),
        ("git", "add", "."),
        ("git", "commit", "-m", "base"),
    ):
        runner.run(command, cwd=repo)
    return NativePinRepository(repo, rollout.stdout(runner.run(("git", "rev-parse", "HEAD"), cwd=repo)), runner, source)


class TestNativePinPermissions:
    def test_native_pin_expectation_comes_from_the_immutable_base(
        self, native_pin_repository: NativePinRepository
    ) -> None:
        source = native_pin_repository.source
        original = source.read_bytes()
        source.write_bytes(b"printf unrelated\n")
        expected = native_pin_repository.rewrites(native_pin_repository.base)
        assert expected == {
            native_pin_repository.relative: retirement.NativePinRewrite(original.replace(b"1.2.3", b"1.2.4"), "100644")
        }
        assert "canonical native bootstrap" in _failed(
            rollout.validate_rollout_native_pins(native_pin_repository.repo, expected, native_pin_repository.runner)
        )
        source.write_bytes(expected[native_pin_repository.relative].contents)
        allowed = _succeeded(
            rollout.validate_rollout_native_pins(native_pin_repository.repo, expected, native_pin_repository.runner)
        )
        rollout.reject_unsafe_diff((native_pin_repository.relative,), allowed_source_paths=allowed)

    def test_amend_rejects_an_unproven_native_pin_source_with_the_retirement_detail(
        self, native_pin_repository: NativePinRepository
    ) -> None:
        source = native_pin_repository.source
        relative = native_pin_repository.relative
        expected = native_pin_repository.rewrites(native_pin_repository.base)
        source.write_bytes(expected[relative].contents + b"printf unauthorized-body\n")

        with pytest.raises(rollout.RolloutError) as raised:
            rollout.amend_safe_changes(
                native_pin_repository.repo,
                native_pin_repository.runner,
                version="1.2.4",
                allowed_workflow_paths=frozenset(),
                native_pin_rewrites=expected,
            )

        assert str(raised.value) == "source differs from the canonical native bootstrap pin rewrite"

    def test_commit_replacement_cannot_change_immutable_native_pin_expectation(
        self, native_pin_repository: NativePinRepository
    ) -> None:
        source = native_pin_repository.source
        original = source.read_bytes()
        source.write_bytes(original + b"printf unauthorized-body\n")
        source.chmod(0o755)
        native_pin_repository.commit_source("replacement tree")
        replacement = rollout.stdout(
            native_pin_repository.runner.run(("git", "rev-parse", "HEAD"), cwd=native_pin_repository.repo)
        )
        native_pin_repository.runner.run(
            ("git", "replace", native_pin_repository.base, replacement), cwd=native_pin_repository.repo
        )
        expected = native_pin_repository.rewrites(native_pin_repository.base)
        source.write_bytes(original.replace(b"1.2.3", b"1.2.4"))
        source.chmod(0o644)
        allowed = _succeeded(
            rollout.validate_rollout_native_pins(native_pin_repository.repo, expected, native_pin_repository.runner)
        )
        rollout.reject_unsafe_diff((native_pin_repository.relative,), allowed_source_paths=allowed)
        source.write_bytes(original.replace(b"1.2.3", b"1.2.4") + b"printf unauthorized-body\n")
        assert "canonical native bootstrap" in _failed(
            rollout.validate_rollout_native_pins(native_pin_repository.repo, expected, native_pin_repository.runner)
        )

    def test_untracked_native_call_cannot_grant_source_permission(
        self, native_pin_repository: NativePinRepository
    ) -> None:
        source = (
            native_pin_repository.repo / "new.sh"
            if native_pin_repository.source.suffix == ".sh"
            else native_pin_repository.repo / ".github/actions/untracked" / native_pin_repository.source.name
        )
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_bytes(native_pin_repository.source.read_bytes())
        assert (
            rollout.native_bootstrap_rewrites(
                native_pin_repository.repo,
                native_pin_repository.base,
                (source.relative_to(native_pin_repository.repo).as_posix(),),
                native_pin_repository.runner,
                version="1.2.4",
            )
            == {}
        )

    @pytest.mark.parametrize("body", [b"\0", b"\r\n", b"\xff"], ids=["binary", "normalized-text", "invalid-encoding"])
    def test_unproven_git_blob_bytes_cannot_grant_source_permission(
        self, native_pin_repository: NativePinRepository, body: bytes
    ) -> None:
        source = native_pin_repository.source
        source.write_bytes(source.read_bytes().rstrip(b"\n") + body)
        native_pin_repository.commit_source("different bytes")
        base = rollout.stdout(
            native_pin_repository.runner.run(("git", "rev-parse", "HEAD"), cwd=native_pin_repository.repo)
        )
        assert native_pin_repository.rewrites(base) == {}

    @pytest.mark.parametrize(
        ("suffix", "mode", "metadata_error"),
        [
            pytest.param(b"printf unrelated\n", 0o644, None, id="body"),
            pytest.param(b"", 0o755, "change file modes", id="mode"),
            pytest.param(b"\0", 0o644, "binary files", id="binary"),
        ],
    )
    def test_committed_native_body_is_checked_even_if_worktree_bytes_are_restored(
        self, native_pin_repository: NativePinRepository, suffix: bytes, mode: int, metadata_error: str | None
    ) -> None:
        pin = native_pin_repository
        expected = pin.rewrites(pin.base)
        canonical = expected[pin.relative].contents
        pin.source.write_bytes(canonical + suffix)
        pin.source.chmod(mode)
        pin.commit_source("altered candidate")
        pin.source.write_bytes(canonical)
        pin.source.chmod(0o644)
        assert "committed native bootstrap" in _failed(
            rollout.validate_rollout_native_pins(pin.repo, expected, pin.runner, revision="HEAD")
        )

        pin.runner.run(("git", "add", "--", pin.relative), cwd=pin.repo)
        check = nullcontext() if metadata_error is None else pytest.raises(rollout.RolloutError, match=metadata_error)
        with check:
            rollout.reject_git_metadata(pin.repo, (pin.relative,), pin.runner, comparison=f"{pin.base}...HEAD")

    @pytest.mark.parametrize("mutation", ["body", "mode", "wrong-target", "deleted", "symlink"])
    def test_verification_cannot_amend_an_unproven_native_pin_change(
        self, native_pin_repository: NativePinRepository, mutation: str
    ) -> None:
        source = native_pin_repository.source
        expected = native_pin_repository.rewrites(native_pin_repository.base)
        source.write_bytes(expected[native_pin_repository.relative].contents)
        match mutation:
            case "mode":
                source.chmod(0o755)
            case "deleted":
                source.unlink()
            case "symlink":
                source.unlink()
                source.symlink_to(native_pin_repository.repo / "missing")
            case _:
                source.write_bytes(
                    source.read_bytes().replace(b"1.2.4", b"1.2.5")
                    if mutation == "wrong-target"
                    else b"printf changed\n"
                )
        with pytest.raises(rollout.RolloutError, match="canonical native bootstrap"):
            rollout.amend_safe_changes(
                native_pin_repository.repo,
                native_pin_repository.runner,
                version="1.2.4",
                allowed_workflow_paths=frozenset(),
                native_pin_rewrites=expected,
            )


@pytest.mark.parametrize(
    "native_pin_repository",
    [".github/actions/bootstrap/action.yml", ".github/actions/bootstrap/action.yaml"],
    indirect=True,
)
def test_action_pins_are_updated_before_rollout_permissions_are_planned(
    native_pin_repository: NativePinRepository,
) -> None:
    original = native_pin_repository.source.read_bytes()
    updates = adoption_doctor.plan_version_pin_updates(native_pin_repository.repo, {"code-standards": "1.2.4"})
    assert len(updates) == 1
    assert updates[0].path == native_pin_repository.source
    _write(native_pin_repository.source, updates[0].contents)
    assert native_pin_repository.source.read_bytes() == original.replace(b"1.2.3", b"1.2.4")
    changed = rollout.changed_paths(native_pin_repository.repo, native_pin_repository.runner)
    expected = rollout.native_bootstrap_rewrites(
        native_pin_repository.repo, native_pin_repository.base, changed, native_pin_repository.runner, version="1.2.4"
    )
    assert set(expected) == {native_pin_repository.relative}
    allowed = _succeeded(
        rollout.validate_rollout_native_pins(native_pin_repository.repo, expected, native_pin_repository.runner)
    )
    rollout.reject_unsafe_diff(changed, allowed_source_paths=allowed)


@pytest.mark.parametrize(
    "analyzer_step",
    [
        pytest.param(
            "    - name: Install pinned shell and image analyzers\n"
            "      shell: bash\n"
            "      run: mise --no-config --no-env --no-hooks install aqua:mvdan/sh@3.14.1 aqua:hadolint/hadolint@2.15.1\n",
            id="platform",
        ),
        pytest.param(
            "    - name: Install pinned native analyzers\n"
            "      shell: bash\n"
            "      run: >-\n"
            "        mise --no-config --no-env --no-hooks install\n"
            "        aqua:mvdan/sh@3.14.1 aqua:hadolint/hadolint@2.15.1\n"
            "        aqua:hashicorp/terraform@1.17.2\n",
            id="banking",
        ),
    ],
)
def test_rollout_allows_only_the_updated_package_pin_in_legacy_composite_actions(
    tmp_path: Path, analyzer_step: str
) -> None:
    original = (
        "name: Bootstrap Standards native tooling\n"
        "description: Provision the pinned native bootstrap and shell parser for Standards\n"
        "runs:\n"
        "  using: composite\n"
        "  steps:\n"
        "    - name: Bootstrap pinned native tooling\n"
        "      shell: bash\n"
        "      env:\n"
        "        UV_PYTHON_DOWNLOADS_JSON_URL: https://raw.githubusercontent.com/astral-sh/uv/"
        "f69fb50c8b28997af9c6b0e5c700a34470d86005/crates/uv-python-managed/download-metadata.json\n"
        "      run: uv run --no-config --no-project --python 3.15.0 --with code-standards==9.239.2 "
        "python -m sarj_standards.libs.adoption.native_bootstrap\n"
    ) + analyzer_step
    relative = ".github/actions/setup-standards-native/action.yml"
    fixture = _commit_native_pin_source(tmp_path, relative, original)
    updates = adoption_doctor.plan_version_pin_updates(fixture.repo, {"code-standards": "9.242.1"})
    updated = original.replace("code-standards==9.239.2", "code-standards==9.242.1")
    assert [(update.path, update.contents) for update in updates] == [(fixture.source, updated)]
    _write(fixture.source, updated)

    changed = rollout.changed_paths(fixture.repo, fixture.runner)
    expected = rollout.native_bootstrap_rewrites(fixture.repo, fixture.base, changed, fixture.runner, version="9.242.1")
    allowed = _succeeded(rollout.validate_rollout_native_pins(fixture.repo, expected, fixture.runner))
    rollout.reject_unsafe_diff(changed, allowed_source_paths=allowed)

    _write(fixture.source, updated.replace("aqua:hadolint/hadolint@2.15.1", "aqua:hadolint/hadolint@2.15.2"))
    assert "canonical native bootstrap" in _failed(
        rollout.validate_rollout_native_pins(fixture.repo, expected, fixture.runner)
    )


@pytest.mark.parametrize("native_pin_repository", [".github/actions/bootstrap/action.yml"], indirect=True)
@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("using: composite", "using: node24"),
        ("shell: bash", "shell: sh"),
        ("run: uv ", "run: exec uv "),
        (f"--python {launcher.TOOL_PYTHON}", "--python 3.15.1"),
        ("run: uv ", "run: |\n        uv "),
        ("run: uv ", "run: >\n        uv "),
        ("shell: bash\n", "shell: bash\n      run: echo duplicate\n"),
    ],
)
def test_unproven_action_commands_remain_protected(
    native_pin_repository: NativePinRepository, before: str, after: str
) -> None:
    _write(native_pin_repository.source, native_pin_repository.source.read_text().replace(before, after))
    native_pin_repository.commit_source("different action")
    base = rollout.stdout(
        native_pin_repository.runner.run(("git", "rev-parse", "HEAD"), cwd=native_pin_repository.repo)
    )
    assert native_pin_repository.rewrites(base) == {}


@pytest.mark.parametrize("native_pin_repository", [".github/actions/bootstrap/action.yml"], indirect=True)
def test_aliased_action_step_rewrites_each_literal_only_once(native_pin_repository: NativePinRepository) -> None:
    original = (
        native_pin_repository.source.read_text().replace("- shell: bash", "- &bootstrap\n      shell: bash")
        + "    - *bootstrap\n"
    )
    _write(native_pin_repository.source, original)
    native_pin_repository.commit_source("shared action step")
    base = rollout.stdout(
        native_pin_repository.runner.run(("git", "rev-parse", "HEAD"), cwd=native_pin_repository.repo)
    )
    path = native_pin_repository.relative
    expected = native_pin_repository.rewrites(base)
    assert expected == {path: retirement.NativePinRewrite(original.replace("1.2.3", "1.2.4").encode(), "100644")}
    native_pin_repository.source.write_bytes(expected[path].contents)
    allowed = _succeeded(
        rollout.validate_rollout_native_pins(native_pin_repository.repo, expected, native_pin_repository.runner)
    )
    rollout.reject_unsafe_diff((path,), allowed_source_paths=allowed)


@pytest.mark.parametrize(
    "original",
    [
        pytest.param(None, id="new-root-attributes"),
        pytest.param(b"* text=auto\nspecial.test.ts -linguist-generated\n", id="authored-overrides"),
        pytest.param(b"\xef\xbb\xbf* text=auto\r\nspecial.test.ts -linguist-generated\r\n", id="bom-crlf-overrides"),
    ],
)
def test_canonical_review_defaults_can_roll_out_without_allowing_nested_attributes(
    tmp_path: Path, original: bytes | None
) -> None:
    path = tmp_path / ".gitattributes"
    if original is not None:
        path.write_bytes(original)

    plan = adoption_scaffold.build_plan(tmp_path, force=False)
    updated = next(contents for target, contents in plan.writes if target == path)
    allowed = rollout.managed_rollout_paths(tmp_path, frozenset())

    rollout.reject_unsafe_diff((MANIFEST, ".gitattributes"), allowed_paths=allowed)
    suffix = (original or b"").removeprefix(b"\xef\xbb\xbf")
    assert updated.encode().endswith(suffix)
    assert updated.startswith("\ufeff") == bool(original and original.startswith(b"\xef\xbb\xbf"))
    if original is None:
        assert not path.exists()
    else:
        assert path.read_bytes() == original
    for protected in ("nested/.gitattributes", "apps/web/.gitattributes", "apps/web/src/index.ts"):
        with pytest.raises(rollout.RolloutError, match="protected paths"):
            rollout.reject_unsafe_diff((MANIFEST, protected), allowed_paths=allowed)


@pytest.mark.parametrize("typescript_dest", [".", "frontend"], ids=["root", "declared-nested-destination"])
def test_canonical_typescript_companions_can_roll_out_without_changing_local_config(
    tmp_path: Path, typescript_dest: str
) -> None:
    project = tmp_path / typescript_dest
    project.mkdir(parents=True, exist_ok=True)
    _write(
        tmp_path / MANIFEST,
        f'schema = 4\nbundle = "8.190.0"\nrule_profile = "all"\n[dest]\ntypescript = "{typescript_dest}"\n',
    )
    _write(project / "package.json", '{"name":"consumer","private":true}\n')
    _write(project / "eslint.strict.mjs", "")
    local = project / ".syncpackrc.ts"
    original = b'import strict from "./syncpack.strict.mts";\nexport default { ...strict, versionGroups: [] };\n'
    local.write_bytes(original)

    result = adoption_service.apply_sync(adoption_service.plan_sync(project, configs=("typescript",)), force=True)
    assert result.status == 0
    names = ("doctor.config.json", "syncpack.strict.mts")
    paths = tuple((project / name).relative_to(tmp_path).as_posix() for name in names)
    for name in names:
        assert (project / name).read_bytes() == (CONFIGS_DIR / name).read_bytes()
    allowed = rollout.managed_rollout_paths(tmp_path, frozenset())
    rollout.reject_unsafe_diff((MANIFEST, *paths), allowed_paths=allowed)
    assert local.read_bytes() == original
    with pytest.raises(rollout.RolloutError, match="protected paths"):
        rollout.reject_unsafe_diff(
            (MANIFEST, (project / "src/index.ts").relative_to(tmp_path).as_posix()), allowed_paths=allowed
        )


class TestSafety:
    def test_version_rejects_shell_metacharacters(self) -> None:
        with pytest.raises(rollout.RolloutError):
            rollout.validate_version("5.8.1; touch bad")

    def test_sensitive_and_source_diffs_are_rejected(self) -> None:
        for path in (
            ".github/workflows/deploy.yml",
            "diagnostic-baseline.json",
            "config/exclusions.toml",
            "apps/web/src/index.ts",
            "repository.toml",
            "nested/.repo-standards/repository.toml",
        ):
            with pytest.raises(rollout.RolloutError):
                rollout.reject_unsafe_diff((MANIFEST, path))

    def test_expected_generated_diff_is_allowed(self) -> None:
        rollout.reject_unsafe_diff(
            (
                MANIFEST,
                ".gitattributes",
                ".repo-standards/repository.toml",
                ".shellcheckrc",
                "uv.lock",
                "eslint.config.mjs",
                ".github/workflows/standards.yml",
                ".github/workflows/ci.yml",
            )
        )

    def test_managed_paths_cover_generated_nested_type_configs_and_package_manager_policy(
        self,
        tmp_path: Path,
    ) -> None:
        nested_configs = (
            "apps/assistant/eslint.config.js",
            "apps/dashboard/eslint.config.ts",
            "packages/shared/eslint.config.mts",
            "packages/commonjs/eslint.config.cts",
        )
        for relative in nested_configs:
            _write(tmp_path / relative, "export default [];\n")
        _write(
            tmp_path / MANIFEST,
            'schema = 4\nbundle = "7.1.0"\n\n[dest]\npython = "backend"\ntypescript = "typescript"\n',
        )
        allowed = rollout.managed_rollout_paths(tmp_path, frozenset())

        assert "backend/pyright.strict.json" in allowed
        assert ".shellcheckrc" in allowed
        assert set(nested_configs) <= allowed
        assert "typescript/.yarnrc.yml" in allowed
        assert "pnpm-workspace.yaml" in allowed
        arbitrary_config = "src/eslint.config.js"
        assert arbitrary_config not in allowed
        with pytest.raises(rollout.RolloutError, match="protected paths"):
            rollout.reject_unsafe_diff((MANIFEST, arbitrary_config), allowed_paths=allowed)

    def test_managed_paths_allow_only_the_selected_root_lefthook_config(self, tmp_path: Path) -> None:
        _write(tmp_path / MANIFEST, 'schema = 4\nbundle = "7.9.5"\n\n[hooks]\nmanager = "lefthook"\n')
        _write(tmp_path / "lefthook.yml", "pre-commit: {}\n")
        _write(tmp_path / "nested" / "lefthook.yml", "pre-commit: {}\n")

        allowed = rollout.managed_rollout_paths(tmp_path, frozenset())

        assert "lefthook.yml" in allowed
        assert "nested/lefthook.yml" not in allowed

    def test_prevalidated_pin_bearing_workflow_is_allowed(self) -> None:
        workflow = ".github/workflows/ci-internal-tools.yml"

        rollout.reject_unsafe_diff((MANIFEST, workflow), allowed_workflow_paths=frozenset({workflow}))

        with pytest.raises(rollout.RolloutError, match="protected paths"):
            rollout.reject_unsafe_diff((MANIFEST, workflow))

    def test_only_prevalidated_retired_suppression_source_is_allowed(self) -> None:
        source = "apps/web/src/index.ts"

        rollout.reject_unsafe_diff((MANIFEST, source), allowed_source_paths=frozenset({source}))

        with pytest.raises(rollout.RolloutError):
            rollout.reject_unsafe_diff((MANIFEST, source))

    def test_source_outside_conventional_directories_is_protected(self) -> None:
        with pytest.raises(rollout.RolloutError, match="protected paths"):
            rollout.reject_unsafe_diff((MANIFEST, "scripts/release.ts"))

    def test_only_manifest_declared_baseline_is_allowed(self) -> None:
        rollout.reject_unsafe_diff(
            (MANIFEST, "quality/diagnostic-baseline.json"),
            allowed_baseline_paths=frozenset({"quality/diagnostic-baseline.json"}),
        )

    def test_unlisted_nonsource_file_is_rejected(self) -> None:
        for path in ("scripts/release.sh", "scripts/.shellcheckrc", "backend/.shellcheckrc"):
            with pytest.raises(rollout.RolloutError, match="protected paths"):
                rollout.reject_unsafe_diff((MANIFEST, path))

    def test_consumer_verification_cannot_mutate_controller_baseline(self, tmp_path: Path) -> None:
        path = tmp_path / "diagnostic-baseline.json"
        path.write_bytes(b"expected\n")
        path.write_bytes(b"expanded\n")

        with pytest.raises(rollout.RolloutError, match="controller-owned"):
            rollout.assert_baseline_unchanged(path, b"expected\n")

    def test_status_parser_includes_untracked_files(self) -> None:
        runner = FakeRunner([(0, " M .sarj-standards.toml\0?? generated.toml\0")])

        assert rollout.changed_paths(Path("repo"), runner) == (MANIFEST, "generated.toml")
        assert "-z" in runner.commands[0]

    def test_status_parser_rejects_deletes(self) -> None:
        runner = FakeRunner([(0, " D protected.toml\0")])

        with pytest.raises(rollout.RolloutError, match="delete or rename"):
            rollout.changed_paths(Path("repo"), runner)

    def test_status_parser_allows_the_prevalidated_retired_launcher_deletion(self) -> None:
        runner = FakeRunner([(0, " D .sarj/standards\0")])

        assert rollout.changed_paths(Path("repo"), runner) == (".sarj/standards",)

    def test_consumer_environment_scrubs_github_credentials(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("GH_TOKEN", "secret")
        monkeypatch.setenv("GITHUB_TOKEN", "secret")
        monkeypatch.setenv("VIRTUAL_ENV", "/standards/.venv")
        monkeypatch.setenv("UV_PROJECT_ENVIRONMENT", "/standards/.venv")
        monkeypatch.setenv("PATH", f"/standards/.venv/bin{os.pathsep}/bin")

        environment = rollout.unauthenticated_environment()

        assert "GH_TOKEN" not in environment
        assert "GITHUB_TOKEN" not in environment
        assert "VIRTUAL_ENV" not in environment
        assert "UV_PROJECT_ENVIRONMENT" not in environment
        assert environment["PATH"] == "/bin"


class TestCanonicalCommitPolicyWorkflow:
    def test_only_exact_generated_workflow_is_allowed(self, tmp_path: Path) -> None:
        relative = rollout.COMMIT_POLICY_WORKFLOW_PATH
        workflow = tmp_path / relative
        workflow.parent.mkdir(parents=True)
        canonical = adoption_scaffold.commit_policy_github_workflow()
        _write(workflow, canonical)

        allowed = rollout.canonical_commit_policy_workflow_paths(tmp_path, (MANIFEST, relative))
        assert allowed == frozenset({relative})
        rollout.reject_unsafe_diff((MANIFEST, relative), allowed_workflow_paths=allowed)
        assert rollout.canonical_commit_policy_workflow_paths(tmp_path, (MANIFEST,)) == frozenset()

        _write(workflow, canonical.replace("contents: read", "contents: write"))
        assert rollout.canonical_commit_policy_workflow_paths(tmp_path, (MANIFEST, relative)) == frozenset()
        with pytest.raises(rollout.RolloutError, match="protected paths"):
            rollout.reject_unsafe_diff(
                (MANIFEST, relative),
                allowed_workflow_paths=rollout.canonical_commit_policy_workflow_paths(tmp_path, (MANIFEST, relative)),
            )

    def test_workflow_on_the_configured_runner_is_canonical(self, tmp_path: Path) -> None:
        _write(tmp_path / MANIFEST, 'schema = 4\nbundle = "1.2.3"\n[ci]\nrunner = "blacksmith-2vcpu-ubuntu-2404"\n')
        relative = rollout.COMMIT_POLICY_WORKFLOW_PATH
        workflow = _write(
            tmp_path / relative, adoption_scaffold.commit_policy_github_workflow("blacksmith-2vcpu-ubuntu-2404")
        )
        assert rollout.canonical_commit_policy_workflow_paths(tmp_path, (MANIFEST, relative)) == frozenset({relative})

        _write(workflow, adoption_scaffold.commit_policy_github_workflow())
        assert rollout.canonical_commit_policy_workflow_paths(tmp_path, (MANIFEST, relative)) == frozenset()

    def test_workflow_under_an_unreadable_runner_is_not_canonical(self, tmp_path: Path) -> None:
        _write(tmp_path / MANIFEST, 'schema = 4\nbundle = "1.2.3"\n[ci]\nrunner = "ubuntu-latest\\nfoo: bar"\n')
        relative = rollout.COMMIT_POLICY_WORKFLOW_PATH
        _write(tmp_path / relative, adoption_scaffold.commit_policy_github_workflow())

        assert rollout.canonical_commit_policy_workflow_paths(tmp_path, (MANIFEST, relative)) == frozenset()

    def test_noncanonical_pin_is_not_prevalidated(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        relative = rollout.COMMIT_POLICY_WORKFLOW_PATH
        workflow = _write(tmp_path / relative, "custom: true\n")

        def planned_pin_updates(_repo: Path) -> tuple[adoption_doctor.VersionPinUpdate, ...]:
            return (adoption_doctor.VersionPinUpdate(workflow, "new", ()),)

        monkeypatch.setattr(  # sarj-noqa: SARJ445 -- test isolates prevalidated workflow pin discovery
            adoption_doctor,
            "plan_version_pin_updates",
            planned_pin_updates,
        )

        assert rollout.allowed_rollout_workflows(tmp_path) == frozenset()


MANIFEST = ".sarj-standards.toml"


def managed_open_pr_payload(
    version: str,
    cached_base_sha: str,
    head_sha: str,
    *,
    url: str = "https://github.com/example/consumer/pull/1",
) -> str:
    return json.dumps(
        [
            {
                "state": "OPEN",
                "mergedAt": None,
                "url": url,
                "headRefName": "standards-rollout/current",
                "baseRefName": "main",
                "headRefOid": head_sha,
                "baseRefOid": cached_base_sha,
                "body": (
                    f"{rollout.pr_marker(consumer(), version)}\n{rollout.desired_marker(version)}\nHead: `{head_sha}`."
                ),
            }
        ]
    )


def moved_base_sha(base_sha: str, moved_path: str) -> str:
    return "c" * 40 if moved_path else base_sha


def moved_base_comparison(moved_path: str) -> str:
    return json.dumps({"status": "ahead", "files": [{"filename": moved_path}]})


def assert_never_published(commands: Sequence[tuple[str, ...]]) -> None:
    assert not any(command[:2] == ("gh", "pr") or "push" in command for command in commands)


def assert_auto_merge_left_off(commands: Sequence[tuple[str, ...]]) -> None:
    assert not any(command[:3] == ("gh", "pr", "merge") for command in commands)


def live_base_ref_payload(base_sha: str, *, moves: bool = False, runs: int = 1, early: bool = False) -> str:
    if moves and (runs or early):
        base_sha = "c" * 40
    return json.dumps({"ref": "refs/heads/main", "object": {"type": "commit", "sha": base_sha}})


def managed_commit_payload(version: str, parent_sha: str, tree_sha: str = "c" * 40) -> str:
    return json.dumps(
        {
            "parents": [{"sha": parent_sha}],
            "commit": {
                "message": rollout.managed_commit_message(version, tree_sha),
                "tree": {"sha": tree_sha},
            },
        }
    )


class TestStatus:
    def test_open_pr_is_idempotently_reported(self) -> None:
        base_sha = "a" * 40
        head_sha = "b" * 40
        payload = managed_open_pr_payload("5.8.1", base_sha, head_sha)
        commit = managed_commit_payload("5.8.1", base_sha)
        runner = FakeRunner([(0, payload), (0, commit), (0, live_base_ref_payload(base_sha))])

        result = rollout.status_one(consumer(), "5.8.1", runner)

        assert result.state == "pr-open"
        assert result.url == "https://github.com/example/consumer/pull/1"
        assert "--head" in runner.commands[0]
        assert runner.commands[-1] == ("gh", "api", "repos/example/consumer/git/ref/heads%2Fmain")

    def test_open_pr_with_an_amended_tree_is_blocked(self) -> None:
        base_sha = "a" * 40
        head_sha = "b" * 40
        generated_tree = "c" * 40
        amended_tree = "d" * 40
        payload = managed_open_pr_payload("5.8.1", base_sha, head_sha)
        commit = json.dumps(
            {
                "parents": [{"sha": base_sha}],
                "commit": {
                    "message": rollout.managed_commit_message("5.8.1", generated_tree),
                    "tree": {"sha": amended_tree},
                },
            }
        )

        result = rollout.status_one(consumer(), "5.8.1", FakeRunner([(0, payload), (0, commit)]))

        assert result.state == "blocked"
        assert result.detail == "managed rollout commit tree provenance does not match"

    def test_open_pr_with_stale_commit_parent_is_refreshed(self) -> None:
        old_base = "9e5cc29955cb89c2dcafca1f0180be1f04b58a7b"
        current_base = "84ad9cac3432c8fba4451138dbf9d69387ff16af"
        head_sha = "a55e7f1ba137a7b068fcec112ed675189fa13a06"
        cached_base = "8" * 40
        payload = managed_open_pr_payload(
            "7.1.14",
            cached_base,
            head_sha,
            url="https://github.com/example/consumer/pull/506",
        )
        commit = managed_commit_payload("7.1.14", old_base)
        runner = FakeRunner([(0, payload), (0, commit), (0, live_base_ref_payload(current_base))])

        result = rollout.status_one(consumer(), "7.1.14", runner)

        assert result.state == "missing"
        assert old_base in result.detail
        assert current_base in result.detail
        assert "reconcile will refresh" in result.detail

    def test_open_pr_ignores_stale_cached_base_when_parent_matches_live_base(self) -> None:
        cached_base = "8" * 40
        current_base = "a" * 40
        head_sha = "b" * 40
        payload = managed_open_pr_payload("5.8.1", cached_base, head_sha)
        commit = managed_commit_payload("5.8.1", current_base)
        runner = FakeRunner([(0, payload), (0, commit), (0, live_base_ref_payload(current_base))])

        result = rollout.status_one(consumer(), "5.8.1", runner)

        assert result.state == "pr-open"

    def test_open_pr_does_not_accept_parent_matching_only_cached_base(self) -> None:
        cached_base = "8" * 40
        current_base = "a" * 40
        head_sha = "b" * 40
        payload = managed_open_pr_payload("5.8.1", cached_base, head_sha)
        commit = managed_commit_payload("5.8.1", cached_base)
        runner = FakeRunner([(0, payload), (0, commit), (0, live_base_ref_payload(current_base))])

        result = rollout.status_one(consumer(), "5.8.1", runner)

        assert result.state == "missing"
        assert cached_base in result.detail
        assert current_base in result.detail

    @pytest.mark.parametrize(
        ("returncode", "response", "expected_detail"),
        [
            (1, "not found", "managed rollout current consumer base ref could not be read"),
            (0, "not-json", "managed rollout current consumer base ref is malformed"),
        ],
        ids=("unreadable-live-base-ref", "malformed-live-base-ref"),
    )
    def test_open_pr_with_unusable_live_base_ref_is_blocked(
        self,
        returncode: int,
        response: str,
        expected_detail: str,
    ) -> None:
        payload = managed_open_pr_payload("5.8.1", "a" * 40, "b" * 40)
        commit = managed_commit_payload("5.8.1", "a" * 40)
        runner = FakeRunner([(0, payload), (0, commit), (returncode, response)])

        result = rollout.status_one(consumer(), "5.8.1", runner)

        assert result.state == "blocked"
        assert result.detail == expected_detail

    @pytest.mark.parametrize(
        ("returncode", "response", "expected_detail"),
        [
            (1, "not found", "managed rollout current consumer base ref could not be read"),
            (0, "not-json", "managed rollout current consumer base ref is malformed"),
            (0, live_base_ref_payload("short"), "managed rollout current consumer base ref has no valid commit SHA"),
        ],
        ids=("unreadable-live-base-ref", "malformed-live-base-ref", "invalid-live-base-sha"),
    )
    def test_unusable_live_base_ref_fails_before_verification(
        self, returncode: int, response: str, expected_detail: str
    ) -> None:
        runner = FakeRunner([(returncode, response)])

        with pytest.raises(rollout.RolloutError) as raised:
            rollout.assert_consumer_base_current(consumer(), "a" * 40, runner, upgrade_paths=frozenset())

        assert type(raised.value) is rollout.RolloutError
        assert str(raised.value) == expected_detail

    def test_open_pr_with_invalid_live_base_sha_is_blocked(self) -> None:
        payload = managed_open_pr_payload("5.8.1", "a" * 40, "b" * 40)
        commit = managed_commit_payload("5.8.1", "a" * 40)
        runner = FakeRunner([(0, payload), (0, commit), (0, live_base_ref_payload("short"))])

        result = rollout.status_one(consumer(), "5.8.1", runner)

        assert result.state == "blocked"
        assert result.detail == "managed rollout current consumer base ref has no valid commit SHA"

    def test_open_pr_with_non_commit_live_base_target_is_blocked(self) -> None:
        payload = managed_open_pr_payload("5.8.1", "a" * 40, "b" * 40)
        target = json.dumps({"ref": "refs/heads/main", "object": {"type": "tag", "sha": "a" * 40}})
        commit = managed_commit_payload("5.8.1", "a" * 40)
        runner = FakeRunner([(0, payload), (0, commit), (0, target)])

        result = rollout.status_one(consumer(), "5.8.1", runner)

        assert result.state == "blocked"
        assert result.detail == "managed rollout current consumer base ref has no valid commit SHA"

    def test_open_pr_with_merge_commit_is_blocked(self) -> None:
        base_sha = "a" * 40
        head_sha = "b" * 40
        payload = managed_open_pr_payload("5.8.1", base_sha, head_sha)
        runner = FakeRunner(
            [
                (0, payload),
                (0, json.dumps({"parents": [{"sha": base_sha}, {"sha": "c" * 40}]})),
            ]
        )

        result = rollout.status_one(consumer(), "5.8.1", runner)

        assert result.state == "blocked"
        assert "exactly one commit with one parent" in result.detail

    def test_open_pr_with_malformed_commit_response_is_blocked(self) -> None:
        base_sha = "a" * 40
        head_sha = "b" * 40
        runner = FakeRunner(
            [
                (0, managed_open_pr_payload("5.8.1", base_sha, head_sha)),
                (0, "not-json"),
            ]
        )

        result = rollout.status_one(consumer(), "5.8.1", runner)

        assert result.state == "blocked"
        assert result.detail == "managed rollout commit provenance is malformed"

    def test_merged_pr_is_reported(self) -> None:
        marker = rollout.pr_marker(consumer(), "5.8.1")
        payload = json.dumps(
            [
                {
                    "state": "MERGED",
                    "mergedAt": "now",
                    "url": "https://github.com/example/consumer/pull/1",
                    "headRefName": "standards-rollout/current",
                    "baseRefName": "main",
                    "body": marker + "\n" + rollout.desired_marker("5.8.1"),
                }
            ]
        )
        runner = FakeRunner([(0, payload)])

        assert rollout.status_one(consumer(), "5.8.1", runner).state == "merged"

    def test_open_rolling_pr_is_superseded_when_desired_release_changes(self) -> None:
        payload = json.dumps(
            [
                {
                    "state": "OPEN",
                    "mergedAt": None,
                    "url": "https://github.com/example/consumer/pull/1",
                    "headRefName": "standards-rollout/current",
                    "baseRefName": "main",
                    "body": rollout.pr_marker(consumer(), "5.8.0") + "\n" + rollout.desired_marker("5.8.0"),
                }
            ]
        )

        result = rollout.status_one(consumer(), "5.8.1", FakeRunner([(0, payload)]))

        assert result.state == "missing"
        assert result.url == "https://github.com/example/consumer/pull/1"
        assert "older" in result.detail

    def test_closed_historical_pr_does_not_block_a_new_rollout(self) -> None:
        runner = FakeRunner([(0, "[]"), (1, "HTTP 404")])

        result = rollout.status_one(consumer(), "5.8.1", runner)

        assert result.state == "missing"
        assert runner.commands[0][5:7] == ("--state", "open")

    def test_foreign_pr_cannot_satisfy_rollout(self) -> None:
        payload = json.dumps(
            [
                {
                    "state": "OPEN",
                    "mergedAt": None,
                    "url": "https://github.com/example/consumer/pull/1",
                    "headRefName": "standards-rollout/v5.8.1",
                    "baseRefName": "wrong-base",
                    "body": "human-authored",
                }
            ]
        )
        runner = FakeRunner([(0, payload)])

        result = rollout.status_one(consumer(), "5.8.1", runner)

        assert result.state == "blocked"
        assert "ownership marker" in result.detail

    def test_base_manifest_can_prove_already_current(self) -> None:
        encoded = base64.b64encode(b'bundle = "5.8.1"\n').decode()
        runner = FakeRunner([(0, "[]"), (0, json.dumps({"content": encoded}))])

        result = rollout.status_one(consumer(), "5.8.1", runner)

        assert result.state == "already-current"
        assert "--method" in runner.commands[1]

    def test_stale_manifest_is_missing(self) -> None:
        encoded = base64.b64encode(b'bundle = "5.7.0"\n').decode()
        runner = FakeRunner([(0, "[]"), (0, json.dumps({"content": encoded}))])

        result = rollout.status_one(consumer(), "5.8.1", runner)

        assert result.state == "missing"
        assert "5.7.0" in result.detail

    def test_base_manifest_retries_a_transport_failure(self) -> None:
        encoded = base64.b64encode(b'bundle = "5.8.1"\n').decode()
        runner = FakeRunner([(1, "i/o timeout"), (0, json.dumps({"content": encoded}))])

        result = rollout.base_manifest(consumer(), runner, sleep=lambda _seconds: None)

        assert result == 'bundle = "5.8.1"\n'
        assert len(runner.commands) == 2

    def test_base_manifest_reports_persistent_transport_failure(self) -> None:
        runner = FakeRunner([(1, "i/o timeout")] * rollout.BASE_MANIFEST_READ_ATTEMPTS)

        with pytest.raises(rollout.RolloutError, match=r"could not read main \.sarj-standards\.toml"):
            rollout.base_manifest(consumer(), runner, sleep=lambda _seconds: None)

    def test_missing_base_manifest_does_not_retry(self) -> None:
        runner = FakeRunner([(1, "gh: Not Found (HTTP 404)")])

        assert rollout.base_manifest(consumer(), runner) is None
        assert len(runner.commands) == 1


class TestRelease:  # ruff: ignore[too-many-public-methods] -- rollout state-machine cases share one fake runner
    def test_latest_version_refreshes_the_registry_backed_tool(self) -> None:
        runner = FakeRunner([(0, "code-standards 6.0.5")])

        assert rollout.latest_version(runner) == "6.0.5"
        assert runner.commands == [
            (
                "uvx",
                "--no-config",
                "--isolated",
                "--python",
                "3.14",
                "--refresh",
                "--from",
                "code-standards",
                "code-standards",
                "--version",
            )
        ]

    def test_release_verification_binds_package_and_tag_sha(self) -> None:
        sha = "a" * 40
        runner = FakeRunner(
            [
                (0, "code-standards 5.8.1"),
                (
                    0,
                    f"{'c' * 40}\trefs/tags/standards-v5.8.1\n{sha}\trefs/tags/standards-v5.8.1^{{}}\n",
                ),
            ]
        )

        assert rollout.verify_release("5.8.1", runner) == sha
        assert "code-standards==5.8.1" in runner.commands[0]
        assert "--refresh" in runner.commands[0]
        assert "refs/tags/standards-v5.8.1^{}" in runner.commands[1]

    def test_release_verification_waits_for_pypi_edge_visibility(self) -> None:
        sha = "a" * 40
        sleeps: list[float] = []
        runner = FakeRunner(
            [
                (1, ""),
                (0, "code-standards 5.8.1"),
                (
                    0,
                    f"{'c' * 40}\trefs/tags/standards-v5.8.1\n{sha}\trefs/tags/standards-v5.8.1^{{}}\n",
                ),
            ]
        )

        assert rollout.verify_release("5.8.1", runner, sleep=sleeps.append) == sha
        assert sleeps == [rollout.RELEASE_VISIBILITY_DELAY.total_seconds()]
        assert runner.commands[0] == runner.commands[1]

    def test_release_rejects_version_substring(self) -> None:
        runner = FakeRunner([(0, "code-standards 15.8.10")])

        with pytest.raises(rollout.RolloutError, match="did not report"):
            rollout.verify_release("5.8.1", runner, sleep=lambda _: None)

    def test_dry_run_does_not_clone_or_push(self, tmp_path: Path) -> None:
        sha = "b" * 40
        registry = rollout.load_registry(registry_path(tmp_path))
        responses: list[tuple[int, str]] = [
            (0, "code-standards 5.8.1"),
            (
                0,
                f"{'c' * 40}\trefs/tags/standards-v5.8.1\n{sha}\trefs/tags/standards-v5.8.1^{{}}\n",
            ),
        ]
        for _ in registry:
            responses.extend(((0, "[]"), (1, "HTTP 404")))
        runner = FakeRunner(responses)

        outcomes = rollout.apply("5.8.1", registry, runner, dry_run=True)

        assert {item.state for item in outcomes} == {"would-create"}
        assert not any(command[:3] == ("gh", "repo", "clone") for command in runner.commands)

    def test_full_clone_keeps_verification_refs_available(self) -> None:
        runner = FakeRunner([(0, "[]"), (1, "")])

        with pytest.raises(rollout.RolloutError):
            rollout.apply_one(consumer(), "5.8.1", runner)

        clone = next(command for command in runner.commands if command[:3] == ("gh", "repo", "clone"))
        assert "--single-branch" not in clone

    def test_dependency_install_failure_never_falls_back_to_a_lockless_patch(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
    ) -> None:
        repo = tmp_path / "repo"
        repo.mkdir()
        base_sha = "b" * 40

        class FixedTemporaryDirectory:
            def __enter__(self) -> str:
                return str(tmp_path)

            def __exit__(
                self,
                _exc_type: type[BaseException] | None,
                _exc_value: BaseException | None,
                _traceback: TracebackType | None,
            ) -> None:
                return None

        def missing_status(
            _consumer: rollout.Consumer, _version: str, _runner: rollout.CommandRunner
        ) -> rollout.Outcome:
            return rollout.Outcome(consumer(), rollout.RolloutMissing("managed rollout pull request absent"))

        def fresh_branch(
            _repo: Path, _version: str, _base_sha: str, _runner: rollout.CommandRunner
        ) -> rollout.BranchPreparation:
            return rollout.NewBranch("standards-rollout/current")

        def fixed_temporary_directory(**kwargs: Unpack[TemporaryDirectoryOptions]) -> FixedTemporaryDirectory:
            assert kwargs == {"prefix": "standards-rollout-", "ignore_cleanup_errors": True}
            return FixedTemporaryDirectory()

        def provisioned_tools(
            _repo: Path, _shim_directory: Path, _runner: rollout.CommandRunner, _environment: Mapping[str, str]
        ) -> rollout.ProvisionedTools:
            return rollout.ProvisionedTools({"PATH": "/tools"}, ())

        monkeypatch.setattr(  # sarj-noqa: SARJ445 -- test supplies deterministic remote repository status
            rollout, "status_one", missing_status
        )
        monkeypatch.setattr(  # sarj-noqa: SARJ445 -- test avoids changing a real consumer repository branch
            rollout, "prepare_branch", fresh_branch
        )
        monkeypatch.setattr(  # sarj-noqa: SARJ445 -- test owns the exact temporary checkout used by rollout
            tempfile, "TemporaryDirectory", fixed_temporary_directory
        )
        monkeypatch.setattr(  # sarj-noqa: SARJ445 -- test avoids provisioning tools from remote registries
            rollout, "provision_consumer_tools", provisioned_tools
        )
        runner = FakeRunner([(0, ""), (0, base_sha), (7, "quarantined package")])

        with pytest.raises(rollout.RolloutError, match="before a coherent rollout patch"):
            rollout.apply_one(consumer(), "6.1.3", runner)

        update_commands = [command for command in runner.commands if "update" in command]
        assert len(update_commands) == 1
        assert "--no-install" not in update_commands[0]

    @pytest.mark.parametrize(
        (
            "returncodes",
            "dirty_runs",
            "moved_path",
            "head_refreshes",
            "auto_merge",
            "expected_state",
            "expected_verification_runs",
            "early_move",
        ),
        [
            ((1, 0), frozenset({1}), "", True, False, "pr-open", 2, False),
            ((1,), frozenset[int](), "", True, False, "blocked", 1, False),
            ((0, 0), frozenset({1}), "", True, False, "pr-open", 2, False),
            ((0, 0), frozenset({1, 2}), "", True, False, "blocked", 2, False),
            ((0,), frozenset[int](), "docs/readme.md", True, True, "missing", 1, False),
            ((1,), frozenset[int](), "docs/readme.md", True, True, "blocked", 1, False),
            ((0,), frozenset[int](), "bootstrap.sh", True, True, "restarted", 1, False),
            ((0,), frozenset[int](), "", False, True, "missing", 1, False),
            ((0,), frozenset[int](), "", True, True, "pr-open", 1, False),
            ((0,), frozenset[int](), "uv.lock", True, True, "restarted", 0, True),
        ],
    )
    def test_verification_autofix_amends_a_clean_candidate_once(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
        *,
        returncodes: tuple[int, ...],
        dirty_runs: frozenset[int],
        moved_path: str,
        head_refreshes: bool,
        auto_merge: bool,
        expected_state: str,
        expected_verification_runs: int,
        early_move: bool,
    ) -> None:
        selected_consumer = rollout.Consumer(
            "Consumer",
            "example/consumer",
            "main",
            ("make", "check"),
            auto_merge=auto_merge,
        )
        repo = tmp_path / "repo"
        repo.mkdir()
        manifest = repo / MANIFEST
        eslint = repo / "eslint.config.mjs"
        original_native = (
            f"uv run --no-config --no-project --python {launcher.TOOL_PYTHON} "
            "--with code-standards==5.8.0 python -m sarj_standards.libs.adoption.native_bootstrap\n"
        )
        _write(repo / "bootstrap.sh", original_native)
        _write(manifest, 'schema = 3\nbundle = "5.8.0"\n')
        _write(eslint, "export default [];\n")
        (repo / "guard.py").write_bytes(
            (Path(__file__).parents[1] / "fixtures" / "retirement" / "guard.py.txt").read_bytes()
        )
        (repo / "suppression-baseline.json").write_bytes(
            (Path(__file__).parents[1] / "fixtures" / "retirement" / "suppression-baseline.json.txt").read_bytes()
        )
        _write(repo / "payload.py", f"{_PAYLOAD}  # sarj-noqa: SARJ521 -- the vendor payload has no schema\n")
        write_consumer_body_policy(
            repo, ("What & why", "How to read this PR", "QA impact / blast radius", "Test evidence")
        )
        retired_expected = retirement.expected_rewrites(repo, frozenset())
        monkeypatch.setattr(  # sarj-noqa: SARJ445 -- test models the installed bundle version process global
            retirement, "__version__", "5.8.1"
        )
        monkeypatch.setenv("GH_TOKEN", "push-secret")
        subprocess.run(("git", "init", "-b", "main"), cwd=repo, check=True, capture_output=True)
        subprocess.run(("git", "config", "user.name", "Standards Test"), cwd=repo, check=True)
        subprocess.run(("git", "config", "user.email", "standards@example.com"), cwd=repo, check=True)
        subprocess.run(("git", "add", "."), cwd=repo, check=True)
        subprocess.run(("git", "commit", "-m", "base"), cwd=repo, check=True, capture_output=True)
        base_sha = subprocess.run(
            ("git", "rev-parse", "HEAD"), cwd=repo, check=True, capture_output=True, text=True
        ).stdout.strip()
        subprocess.run(("git", "update-ref", "refs/remotes/origin/main", base_sha), cwd=repo, check=True)

        class FixedTemporaryDirectory:
            def __enter__(self) -> str:
                return str(tmp_path)

            def __exit__(
                self,
                _exc_type: type[BaseException] | None,
                _exc_value: BaseException | None,
                _traceback: TracebackType | None,
            ) -> None:
                # Publication must retain policy after its temporary checkout is removed.
                (repo / ".repo-standards/repository.toml").rename(tmp_path / "saved-policy.toml")

        @final
        class AutofixingRunner:
            def __init__(self) -> None:
                self.verification_runs = 0
                self.doctor_runs = 0
                self.commands: list[tuple[str, ...]] = []
                self.push_environments: list[Mapping[str, str] | None] = []
                self.provisioned_path: str | None = None

            def run(
                self,
                command: Sequence[str],
                *,
                cwd: Path | None = None,
                check: bool = True,
                env: Mapping[str, str] | None = None,
            ) -> subprocess.CompletedProcess[str]:
                rendered = tuple(command)
                self.commands.append(rendered)
                if rendered == (
                    "gh",
                    "api",
                    "--method",
                    "GET",
                    "--paginate",
                    "repos/example/consumer/pulls?state=closed&head=example%3Astandards-rollout%2Fcurrent&base=main&per_page=100",
                ):
                    return subprocess.CompletedProcess(rendered, 0, "[]", "")
                if rendered[:3] in {("gh", "repo", "clone"), ("git", "fetch", "origin")}:
                    return subprocess.CompletedProcess(rendered, 0, "", "")
                if rendered[:4] == ("git", "-c", "core.hooksPath=/dev/null", "push"):
                    self.push_environments.append(env)
                    return subprocess.CompletedProcess(rendered, 0, "", "")
                if rendered == ("git", "rev-parse", "FETCH_HEAD"):
                    return subprocess.CompletedProcess(rendered, 0, moved_base_sha(base_sha, moved_path) + "\n", "")
                if rendered[:3] == ("gh", "pr", "create"):
                    return subprocess.CompletedProcess(rendered, 0, "https://github.com/example/consumer/pull/1\n", "")
                if rendered[:3] == ("gh", "pr", "merge"):
                    return subprocess.CompletedProcess(rendered, 1, "", "Auto merge is not allowed")
                if rendered[:2] == ("gh", "api") and rendered[2].startswith("repos/example/consumer/commits/"):
                    message = subprocess.run(
                        ("git", "show", "-s", "--format=%B", "HEAD"),
                        cwd=repo,
                        check=True,
                        capture_output=True,
                        text=True,
                    ).stdout.strip()
                    tree_sha = subprocess.run(
                        ("git", "show", "-s", "--format=%T", "HEAD"),
                        cwd=repo,
                        check=True,
                        capture_output=True,
                        text=True,
                    ).stdout.strip()
                    return subprocess.CompletedProcess(
                        rendered,
                        0,
                        json.dumps(
                            {
                                "parents": [{"sha": base_sha}],
                                "commit": {"message": message, "tree": {"sha": tree_sha}},
                            }
                        ),
                        "",
                    )
                if rendered == ("gh", "api", "repos/example/consumer/git/ref/heads%2Fmain"):
                    payload = live_base_ref_payload(
                        base_sha, moves=bool(moved_path), runs=self.verification_runs, early=early_move
                    )
                    return subprocess.CompletedProcess(rendered, 0, payload, "")
                if rendered[:2] == ("gh", "api") and rendered[2].startswith("repos/example/consumer/compare/"):
                    return subprocess.CompletedProcess(rendered, 0, moved_base_comparison(moved_path), "")
                if "uvx" in rendered and rendered[-1] == "--version":
                    return subprocess.CompletedProcess(rendered, 0, "code-standards 5.8.1", "")
                if "update" in rendered:
                    _write(manifest, 'schema = 4\nbundle = "5.8.1"\n')
                    _write(repo / "bootstrap.sh", original_native.replace("5.8.0", "5.8.1"))
                    for relative, contents in retired_expected.items():
                        (repo / relative).write_bytes(contents)
                    return subprocess.CompletedProcess(rendered, 0, "", "")
                if rendered[-1:] == ("doctor",):
                    self.doctor_runs += 1
                    return subprocess.CompletedProcess(rendered, 0, "", "")
                if rendered == ("mise", "exec", "--", *selected_consumer.verify):
                    self.verification_runs += 1
                    dirty = subprocess.run(
                        ("git", "status", "--porcelain"),
                        cwd=repo,
                        check=True,
                        capture_output=True,
                        text=True,
                    ).stdout
                    assert not dirty, "verification hooks must run against a clean candidate commit"
                    if self.verification_runs in dirty_runs:
                        _write(eslint, f'export default ["generated-{self.verification_runs}"];\n')
                    returncode = returncodes[self.verification_runs - 1]
                    return subprocess.CompletedProcess(rendered, returncode, "verification result", "")
                return subprocess.run(
                    rendered,
                    cwd=cwd,
                    check=check,
                    env=env,
                    capture_output=True,
                    text=True,
                )

        runner = AutofixingRunner()

        def missing_status(
            _consumer: rollout.Consumer,
            _version: str,
            _runner: rollout.CommandRunner,
        ) -> rollout.Outcome:
            return rollout.Outcome(selected_consumer, rollout.RolloutMissing("managed rollout pull request absent"))

        def fresh_branch(
            _repo: Path,
            _version: str,
            _base_sha: str,
            _runner: rollout.CommandRunner,
        ) -> rollout.BranchPreparation:
            return rollout.NewBranch("standards-rollout/current")

        def fixed_temporary_directory(**_kwargs: Unpack[TemporaryDirectoryOptions]) -> FixedTemporaryDirectory:
            return FixedTemporaryDirectory()

        def no_version_pin_updates(_root: Path) -> tuple[()]:
            return ()

        def no_bootstrap(
            _repo: Path,
            _tool_prefix: tuple[str, ...],
            _runner: rollout.CommandRunner,
            _environment: Mapping[str, str],
        ) -> subprocess.CompletedProcess[str] | None:
            return None

        def provisioned_tools(
            _repo: Path,
            _shim_directory: Path,
            _runner: rollout.CommandRunner,
            _environment: Mapping[str, str],
        ) -> rollout.ProvisionedTools:
            runner.provisioned_path = _environment["PATH"]
            return rollout.ProvisionedTools({"PATH": runner.provisioned_path}, ("mise", "exec", "--"))

        callback_state = _CallbackState(pull_request_calls=0)

        def managed_pull_request(
            _consumer: rollout.Consumer,
            _version: str,
            _runner: rollout.CommandRunner,
        ) -> dict[str, JsonValue] | None:
            callback_state.pull_request_calls += 1
            if callback_state.pull_request_calls == 1:
                return None
            head_sha = subprocess.run(
                ("git", "rev-parse", "HEAD"),
                cwd=repo,
                check=True,
                capture_output=True,
                text=True,
            ).stdout.strip()
            if not head_refreshes:
                head_sha = "d" * 40
            return {
                "state": "OPEN",
                "mergedAt": None,
                "url": "https://github.com/example/consumer/pull/1",
                "headRefName": "standards-rollout/current",
                "baseRefName": "main",
                "headRefOid": head_sha,
                "body": rollout.pr_marker(selected_consumer, "5.8.1"),
            }

        monkeypatch.setattr(  # sarj-noqa: SARJ445 -- test supplies deterministic remote repository status
            rollout, "status_one", missing_status
        )
        monkeypatch.setattr(  # sarj-noqa: SARJ445 -- test avoids changing a real consumer repository branch
            rollout, "prepare_branch", fresh_branch
        )
        monkeypatch.setattr(  # sarj-noqa: SARJ445 -- test owns the exact temporary checkout used by rollout
            tempfile, "TemporaryDirectory", fixed_temporary_directory
        )
        monkeypatch.setattr(  # sarj-noqa: SARJ445 -- test avoids provisioning tools from remote registries
            rollout, "provision_consumer_tools", provisioned_tools
        )
        monkeypatch.setattr(  # sarj-noqa: SARJ445 -- test isolates rollout from unrelated version-pin planning
            adoption_doctor, "plan_version_pin_updates", no_version_pin_updates
        )
        monkeypatch.setattr(  # sarj-noqa: SARJ445 -- test avoids executing consumer bootstrap subprocesses
            rollout, "run_consumer_bootstrap", no_bootstrap
        )
        monkeypatch.setattr(  # sarj-noqa: SARJ445 -- test records pull-request publication without remote writes
            rollout, "pull_request", managed_pull_request
        )

        if expected_state == "restarted":
            with pytest.raises(rollout.ConsumerBaseMovedError, match=f"changed upgrade inputs: {moved_path}"):
                rollout.apply_one(selected_consumer, "5.8.1", runner)
            assert runner.doctor_runs == expected_verification_runs
            assert runner.verification_runs == expected_verification_runs
            assert_never_published(runner.commands)
            return

        result = rollout.apply_one(selected_consumer, "5.8.1", runner)
        assert not (repo / ".repo-standards/repository.toml").exists()
        (tmp_path / "saved-policy.toml").rename(repo / ".repo-standards/repository.toml")

        assert result.state == expected_state
        assert runner.verification_runs == expected_verification_runs
        assert runner.provisioned_path is not None
        assert runner.push_environments == [{"PATH": runner.provisioned_path, "GH_TOKEN": "push-secret"}]
        assert not subprocess.run(
            ("git", "status", "--porcelain"), cwd=repo, check=True, capture_output=True, text=True
        ).stdout
        assert (
            subprocess.run(
                ("git", "rev-list", "--count", base_sha + "..HEAD"),
                cwd=repo,
                check=True,
                capture_output=True,
                text=True,
            ).stdout.strip()
            == "1"
        )
        assert rollout.managed_tree_provenance_matches(
            subprocess.run(
                ("git", "show", "-s", "--format=%B", "HEAD"),
                cwd=repo,
                check=True,
                capture_output=True,
                text=True,
            ).stdout.strip(),
            subprocess.run(
                ("git", "show", "-s", "--format=%T", "HEAD"),
                cwd=repo,
                check=True,
                capture_output=True,
                text=True,
            ).stdout.strip(),
        )
        expected_eslint = f'export default ["generated-{max(dirty_runs)}"];\n' if dirty_runs else "export default [];\n"
        assert eslint.read_text(encoding="utf-8") == expected_eslint
        assert (repo / "payload.py").read_text(encoding="utf-8") == f"{_PAYLOAD}\n"
        assert (repo / "bootstrap.sh").read_text() == original_native.replace("5.8.0", "5.8.1")
        pull_request_command = next(command for command in runner.commands if command[:3] == ("gh", "pr", "create"))
        assert (
            pull_request_command[pull_request_command.index("--title") + 1]
            == "chore(standards): adopt 5.8.1 [NO-TICKET]"
        )
        pull_request_body = pull_request_command[pull_request_command.index("--body") + 1]
        _assert_published_scope(repo, base_sha, pull_request_body)
        assert (
            missing_required_body_sections(
                pull_request_body, ("What & why", "How to read this PR", "QA impact / blast radius", "Test evidence")
            )
            == ()
        )
        assert "## Risk and rollback" in pull_request_body
        if dirty_runs == frozenset({1, 2}):
            assert "did not converge" in pull_request_body
        if moved_path:
            assert_auto_merge_left_off(runner.commands)
        if moved_path and expected_state == "missing":
            assert base_sha in result.detail
            assert "c" * 40 in result.detail
            assert runner.commands[-1] == ("gh", "api", "repos/example/consumer/git/ref/heads%2Fmain")
        if not head_refreshes:
            assert "has not refreshed to the pushed commit" in result.detail
            assert_auto_merge_left_off(runner.commands)
        if auto_merge and expected_state == "pr-open":
            merge_command = next(command for command in runner.commands if command[:3] == ("gh", "pr", "merge"))
            validated_sha = subprocess.run(
                ("git", "rev-parse", "HEAD"),
                cwd=repo,
                check=True,
                capture_output=True,
                text=True,
            ).stdout.strip()
            assert merge_command[merge_command.index("--match-head-commit") + 1] == validated_sha
            assert "auto-merge was not enabled: Auto merge is not allowed" in capsys.readouterr().err

    def test_pre_push_base_recheck_accepts_the_captured_base(self, tmp_path: Path) -> None:
        base_sha = "a" * 40
        runner = FakeRunner([(0, ""), (0, base_sha)])

        rollout.assert_consumer_base_unchanged(tmp_path, consumer(), base_sha, runner, upgrade_paths=frozenset())

        assert runner.commands == [
            ("git", "fetch", "origin", "main"),
            ("git", "rev-parse", "FETCH_HEAD"),
        ]

    def test_pre_push_base_recheck_rejects_target_movement(self, tmp_path: Path) -> None:
        old_base = "a" * 40
        live_base = "b" * 40
        runner = FakeRunner([(0, ""), (0, live_base), (0, '{"status": "diverged", "files": []}')])

        with pytest.raises(rollout.RolloutError, match="consumer base moved") as caught:
            rollout.assert_consumer_base_unchanged(tmp_path, consumer(), old_base, runner, upgrade_paths=frozenset())

        assert old_base in str(caught.value)
        assert live_base in str(caught.value)
        assert "reconcile will retry" in str(caught.value)

    def test_pre_push_base_recheck_rejects_a_malformed_ref(self, tmp_path: Path) -> None:
        runner = FakeRunner([(0, ""), (0, "short")])

        with pytest.raises(rollout.RolloutError, match="did not resolve to a full commit SHA"):
            rollout.assert_consumer_base_unchanged(tmp_path, consumer(), "a" * 40, runner, upgrade_paths=frozenset())

    def test_identical_patch_on_the_same_base_keeps_the_remote_head_without_pushing(self, tmp_path: Path) -> None:
        base_sha, previous_sha, head_sha, tree_sha = "a" * 40, "b" * 40, "c" * 40, "d" * 40
        preparation = rollout.ExistingManagedBranch("standards-rollout/current", previous_sha, tree_sha, base_sha)
        runner = FakeRunner([(0, ""), (0, base_sha), (0, head_sha), (0, tree_sha)])

        pushed = rollout.push_rollout_head(
            tmp_path,
            consumer(),
            preparation,
            base_sha,
            runner,
            version="5.8.1",
            environment={},
            upgrade_paths=frozenset(),
        )

        assert pushed == previous_sha
        assert not any("push" in command for command in runner.commands)

    @pytest.mark.parametrize(
        ("previous_sha", "previous_tree", "previous_base", "expected_lease"),
        [
            pytest.param(None, None, None, "", id="first-rollout-push"),
            pytest.param("b" * 40, "e" * 40, "a" * 40, "b" * 40, id="patch-changed"),
            pytest.param("b" * 40, "d" * 40, "f" * 40, "b" * 40, id="base-advanced"),
        ],
    )
    def test_new_rollout_content_is_pushed_with_a_lease_on_the_previous_head(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
        *,
        previous_sha: str | None,
        previous_tree: str | None,
        previous_base: str | None,
        expected_lease: str,
    ) -> None:
        monkeypatch.setenv("GH_TOKEN", "push-secret")
        monkeypatch.delenv("GITHUB_TOKEN", raising=False)
        base_sha, head_sha, tree_sha = "a" * 40, "c" * 40, "d" * 40
        if previous_sha is None:
            assert previous_tree is None
            assert previous_base is None
            preparation = rollout.NewBranch("standards-rollout/current")
        else:
            assert previous_tree is not None
            assert previous_base is not None
            preparation = rollout.ExistingManagedBranch(
                "standards-rollout/current", previous_sha, previous_tree, previous_base
            )
        runner = FakeRunner([(0, ""), (0, base_sha), (0, head_sha), (0, tree_sha), (0, "")])

        pushed = rollout.push_rollout_head(
            tmp_path,
            consumer(),
            preparation,
            base_sha,
            runner,
            version="5.8.1",
            environment={"PATH": "/tools"},
            upgrade_paths=frozenset(),
        )

        assert pushed == head_sha
        assert runner.commands[-1] == (
            "git",
            "-c",
            "core.hooksPath=/dev/null",
            "push",
            f"--force-with-lease=refs/heads/standards-rollout/current:{expected_lease}",
            "-u",
            "origin",
            "standards-rollout/current",
        )
        assert runner.environments[-1] == {"PATH": "/tools", "GH_TOKEN": "push-secret"}

    def test_base_advancement_discards_previous_bot_patch_and_rebuilds_from_captured_base(self, tmp_path: Path) -> None:
        old_sha = "a" * 40
        base_sha = "b" * 40
        old_base_sha = "c" * 40
        tree_sha = "d" * 40
        runner = FakeRunner(
            [
                (0, f"{old_sha}\trefs/heads/standards-rollout/current"),
                (0, ""),
                (0, rollout.managed_commit_message("5.8.0", tree_sha)),
                (0, f"{old_sha} {old_base_sha}"),
                (0, tree_sha),
                (0, ""),
                (0, ""),
            ]
        )

        prepared = rollout.prepare_branch(tmp_path, "5.8.1", base_sha, runner)

        assert isinstance(prepared, rollout.ExistingManagedBranch)
        assert prepared.previous_sha == old_sha
        assert (prepared.previous_tree, prepared.previous_base) == (tree_sha, old_base_sha)
        assert runner.commands[-1] == ("git", "switch", "-C", "standards-rollout/current", base_sha)
        assert ("git", "merge-base", "--is-ancestor", old_base_sha, base_sha) in runner.commands
        assert not any(command[:2] == ("git", "rebase") for command in runner.commands)
        assert rollout.force_with_lease(prepared.branch, prepared.previous_sha) == (
            f"--force-with-lease=refs/heads/standards-rollout/current:{old_sha}"
        )

    def test_refuses_extra_commits_on_a_managed_rollout_branch(self, tmp_path: Path) -> None:
        old_sha = "a" * 40
        base_sha = "b" * 40
        stacked_parent_sha = "d" * 40
        runner = FakeRunner(
            [
                (0, f"{old_sha}\trefs/heads/standards-rollout/current"),
                (0, ""),
                (0, f"{rollout.BOT_COMMIT_PREFIX}5.8.0\n\n{rollout.MANAGED_TRAILER}"),
                (0, f"{old_sha} {stacked_parent_sha}"),
                (1, ""),
            ]
        )

        with pytest.raises(rollout.RolloutError, match="human-modified"):
            rollout.prepare_branch(tmp_path, "5.8.1", base_sha, runner)

    def test_refuses_an_amended_managed_commit_without_generated_tree_provenance(self, tmp_path: Path) -> None:
        old_sha = "a" * 40
        base_sha = "b" * 40
        runner = FakeRunner(
            [
                (0, f"{old_sha}\trefs/heads/standards-rollout/current"),
                (0, ""),
                (0, f"{rollout.BOT_COMMIT_PREFIX}5.8.0\n\n{rollout.MANAGED_TRAILER}"),
                (0, f"{old_sha} {base_sha}"),
                (0, ""),
            ]
        )

        with pytest.raises(rollout.RolloutError, match="human-modified"):
            rollout.prepare_branch(tmp_path, "5.8.1", base_sha, runner)

        assert not any(command[:3] == ("git", "switch", "-C") for command in runner.commands)

    def test_refuses_an_amended_managed_commit_with_mismatched_tree_provenance(self, tmp_path: Path) -> None:
        old_sha = "a" * 40
        base_sha = "b" * 40
        generated_tree = "c" * 40
        amended_tree = "d" * 40
        runner = FakeRunner(
            [
                (0, f"{old_sha}\trefs/heads/standards-rollout/current"),
                (0, ""),
                (0, rollout.managed_commit_message("5.8.0", generated_tree)),
                (0, f"{old_sha} {base_sha}"),
                (0, amended_tree),
                (0, ""),
            ]
        )

        with pytest.raises(rollout.RolloutError, match="human-modified"):
            rollout.prepare_branch(tmp_path, "5.8.1", base_sha, runner)

        assert not any(command[:3] == ("git", "switch", "-C") for command in runner.commands)

    def test_provisions_mise_and_isolated_corepack_shims(self, tmp_path: Path) -> None:
        _write(tmp_path / ".mise.toml", '[tools]\nnode = "24"\n')
        _write(tmp_path / "package.json", '{"packageManager":"pnpm@10.0.0"}\n')
        shim_directory = tmp_path / "outside" / "bin"
        runner = FakeRunner([(0, "mise installed"), (0, "corepack enabled")])

        environment, prefix = rollout.provision_consumer_tools(tmp_path, shim_directory, runner, {"PATH": "/usr/bin"})

        assert prefix == ("mise", "exec", "--")
        assert runner.commands == [
            ("mise", "install"),
            ("mise", "exec", "--", "corepack", "enable", "--install-directory", str(shim_directory)),
        ]
        assert environment["PATH"].split(":", maxsplit=1) == [str(shim_directory), "/usr/bin"]
        assert environment["MISE_YES"] == "1"
        assert environment["MISE_TRUSTED_CONFIG_PATHS"] == str(tmp_path.resolve())

    @pytest.mark.parametrize(("configured", "expected"), [({}, "8"), ({"MISE_HTTP_RETRIES": "0"}, "0")])
    def test_tool_installs_outlast_a_short_download_outage_unless_configured(
        self, tmp_path: Path, configured: dict[str, str], expected: str
    ) -> None:
        _write(tmp_path / ".mise.toml", '[tools]\nnode = "24"\n')
        runner = FakeRunner([(0, "mise installed")])

        environment, _ = rollout.provision_consumer_tools(tmp_path, tmp_path / "outside/bin", runner, configured)

        assert environment["MISE_HTTP_RETRIES"] == expected

    def test_corepack_shims_do_not_modify_the_global_node_installation(self, tmp_path: Path) -> None:
        _write(tmp_path / "package.json", '{"packageManager":"yarn@4.9.2"}\n')
        shim_directory = tmp_path / "isolated-bin"
        runner = FakeRunner([(0, "")])

        environment, prefix = rollout.provision_consumer_tools(tmp_path, shim_directory, runner, {"PATH": ""})

        assert prefix == ()
        assert runner.commands == [
            ("corepack", "enable", "--install-directory", str(shim_directory)),
        ]
        assert environment["PATH"].startswith(str(shim_directory))

    @pytest.mark.parametrize("trigger", ["on", '"on"'])
    def test_provisions_exact_tools_declared_by_consumer_workflows(self, tmp_path: Path, trigger: str) -> None:
        workflows = tmp_path / ".github/workflows"
        _write(
            workflows / "terraform.yml",
            f"""name: Terraform
{trigger}: push
jobs:
  lint:
    steps:
      - uses: hashicorp/setup-terraform@0123456789012345678901234567890123456789
        with:
          terraform_version: 1.14.7
""",
        )
        runner = FakeRunner([(0, "installed")])

        environment, prefix = rollout.provision_consumer_tools(
            tmp_path,
            tmp_path / "outside/bin",
            runner,
            {"PATH": "/usr/bin"},
        )

        assert prefix == ("mise", "exec", "terraform@1.14.7", "--")
        assert runner.commands == [("mise", "install", "terraform@1.14.7")]
        assert environment["MISE_YES"] == "1"
        assert environment["MISE_TRUSTED_CONFIG_PATHS"] == str(tmp_path.resolve())

    def test_conflicting_workflow_tool_versions_are_rejected(self, tmp_path: Path) -> None:
        workflows = tmp_path / ".github/workflows"
        workflows.mkdir(parents=True)
        for name, version in (("one.yml", "1.14.7"), ("two.yml", "1.13.5")):
            _write(
                workflows / name,
                "on: push\njobs:\n  lint:\n    steps:\n"
                "      - uses: hashicorp/setup-terraform@0123456789012345678901234567890123456789\n"
                f"        with:\n          terraform_version: {version}\n",
            )

        with pytest.raises(rollout.RolloutError, match="conflicting terraform versions"):
            rollout.declared_workflow_tools(tmp_path)

    def test_consumer_verification_is_scoped_to_the_captured_base(self) -> None:
        original = {"PATH": "/tools", "SARJ_REACT_DOCTOR_BASE": "stale"}
        base_sha = "b" * 40

        prepared = rollout.consumer_verification_environment(original, base_sha)

        assert prepared == {"PATH": "/tools", "SARJ_STANDARDS_BASE": base_sha}
        assert original["SARJ_REACT_DOCTOR_BASE"] == "stale"

    def test_provisions_consumer_declared_uv_on_path_for_nested_verification(self, tmp_path: Path) -> None:
        backend = tmp_path / "backend"
        _write(backend / "uv.toml", 'required-version = "==0.11.32"\n')
        _write(
            tmp_path / ".sarj-standards.toml",
            'schema = 4\nbundle = "6.0.4"\n\n[dest]\npython = "backend"\ntypescript = "."\n',
        )
        shim_directory = tmp_path / "outside" / "bin"
        runner = FakeRunner([(0, "installed")])

        environment, prefix = rollout.provision_consumer_tools(
            tmp_path,
            shim_directory,
            runner,
            {"PATH": "/usr/bin"},
        )

        assert prefix == ()
        assert runner.commands == [("uv", "--no-config", "tool", "install", "--force", "uv==0.11.32")]
        assert runner.environments == [
            {
                "PATH": "/usr/bin",
                "UV_TOOL_DIR": str(shim_directory.parent / "uv-tools"),
                "UV_TOOL_BIN_DIR": str(shim_directory),
            }
        ]
        assert environment["PATH"] == f"{shim_directory}:/usr/bin"

    def test_declared_uv_provision_failure_is_actionable(self, tmp_path: Path) -> None:
        backend = tmp_path / "backend"
        _write(backend / "uv.toml", 'required-version = "==0.11.32"\n')
        _write(
            tmp_path / ".sarj-standards.toml",
            'schema = 4\nbundle = "6.0.4"\n\n[dest]\npython = "backend"\ntypescript = "."\n',
        )
        runner = FakeRunner([(7, "registry unavailable")])

        with pytest.raises(rollout.RolloutError, match="could not provision repository-declared uv"):
            rollout.provision_consumer_tools(tmp_path, tmp_path / "bin", runner, {"PATH": "/usr/bin"})

    def test_runs_declared_consumer_bootstrap_in_order(self, tmp_path: Path) -> None:
        backend = tmp_path / "backend"
        _write(backend / "uv.lock", "version = 1\n")
        _write(
            tmp_path / ".sarj-standards.toml",
            'schema = 4\nbundle = "5.16.5"\n\n[dest]\npython = "backend"\ntypescript = "."\n\n[ci]\n'
            'bootstrap = ["npm --prefix frontend run generate:api", "npm --prefix frontend run typegen"]\n',
        )
        runner = FakeRunner([(0, "synced"), (0, "generated"), (0, "typed")])

        failure = rollout.run_consumer_bootstrap(
            tmp_path,
            ("mise", "exec", "--"),
            runner,
            {"PATH": "/tools"},
        )

        assert failure is None
        assert runner.commands == [
            ("mise", "exec", "--", "uv", "sync", "--locked", "--project", "backend"),
            (
                "mise",
                "exec",
                "--",
                "bash",
                "--noprofile",
                "--norc",
                "-e",
                "-o",
                "pipefail",
                "-c",
                "npm --prefix frontend run generate:api",
            ),
            (
                "mise",
                "exec",
                "--",
                "bash",
                "--noprofile",
                "--norc",
                "-e",
                "-o",
                "pipefail",
                "-c",
                "npm --prefix frontend run typegen",
            ),
        ]
        assert runner.environments == [{"PATH": "/tools"}, {"PATH": "/tools"}, {"PATH": "/tools"}]

    def test_stops_consumer_bootstrap_when_locked_python_install_fails(self, tmp_path: Path) -> None:
        backend = tmp_path / "backend"
        _write(backend / "uv.lock", "version = 1\n")
        _write(
            tmp_path / ".sarj-standards.toml",
            'schema = 4\nbundle = "5.16.5"\n\n[dest]\npython = "backend"\ntypescript = "."\n\n'
            '[ci]\nbootstrap = ["generate"]\n',
        )
        runner = FakeRunner([(7, "sync failed")])

        failure = rollout.run_consumer_bootstrap(tmp_path, (), runner, {})

        assert failure is not None
        assert failure.returncode == 7
        assert runner.commands == [("uv", "sync", "--locked", "--project", "backend")]

    def test_consumer_bootstrap_honors_the_python_projects_uv_version(self, tmp_path: Path) -> None:
        backend = tmp_path / "backend"
        _write(backend / "uv.lock", "version = 1\n")
        _write(backend / "uv.toml", 'required-version = "==0.11.32"\n')
        _write(
            tmp_path / ".sarj-standards.toml",
            'schema = 4\nbundle = "6.0.2"\n\n[dest]\npython = "backend"\ntypescript = "."\n',
        )
        runner = FakeRunner([(0, "synced")])

        failure = rollout.run_consumer_bootstrap(tmp_path, (), runner, {})

        assert failure is None
        assert runner.commands == [
            (
                "uvx",
                "--no-config",
                "--isolated",
                "--from",
                "uv==0.11.32",
                "uv",
                "sync",
                "--locked",
                "--project",
                "backend",
            )
        ]

    def test_stops_consumer_bootstrap_at_first_failure(self, tmp_path: Path) -> None:
        _write(
            tmp_path / ".sarj-standards.toml",
            'schema = 4\nbundle = "5.16.5"\n\n[ci]\nbootstrap = ["first", "second"]\n',
        )
        runner = FakeRunner([(9, "failed")])

        failure = rollout.run_consumer_bootstrap(tmp_path, (), runner, {})

        assert failure is not None
        assert failure.returncode == 9
        assert runner.commands == [("bash", "--noprofile", "--norc", "-e", "-o", "pipefail", "-c", "first")]

    @pytest.mark.parametrize("primary_at_root", [False, True], ids=["nested-primary", "root-primary"])
    def test_installs_secondary_javascript_lock_roots_before_verification(
        self, tmp_path: Path, *, primary_at_root: bool
    ) -> None:
        primary = tmp_path if primary_at_root else tmp_path / "typescript" / "dashboard"
        _write(primary / "package.json", '{"packageManager":"pnpm@11.20.0"}\n')
        _write(primary / "pnpm-lock.yaml", "lockfileVersion: '9.0'\n")
        (primary / "node_modules").mkdir()
        secondary = tmp_path / "secondary-app" / "web"
        _write(secondary / "package-lock.json", "{}\n")
        fixture = tmp_path / "tests" / "fixture"
        _write(fixture / "package-lock.json", "{}\n")
        _write(
            tmp_path / ".sarj-standards.toml",
            'schema = 4\nbundle = "6.1.7"\n\n[dest]\npython = "."\n'
            f'typescript = "{primary.relative_to(tmp_path).as_posix()}"\n',
        )
        runner = FakeRunner([(0, "installed")])

        failure = rollout.run_consumer_bootstrap(tmp_path, ("mise", "exec", "--"), runner, {})

        assert failure is None
        assert runner.commands == [
            (
                "mise",
                "exec",
                "--",
                "npm",
                "ci",
                "--ignore-scripts",
                "--no-audit",
                "--no-fund",
            )
        ]
        assert runner.working_directories == [secondary]

    @pytest.mark.parametrize("workspace_metadata", ["npm", "pnpm", "malformed"])
    def test_primary_workspace_members_keep_their_existing_dependency_owner(
        self, tmp_path: Path, workspace_metadata: str
    ) -> None:
        package = _write(tmp_path / "package.json", '{"packageManager":"npm@12.2.1","workspaces":["app"]}\n')
        _write(tmp_path / "package-lock.json", "{}\n")
        if workspace_metadata == "pnpm":
            _write(package, '{"packageManager":"pnpm@12.10.1"}\n')
            _write(tmp_path / "pnpm-workspace.yaml", "packages:\n  - app\n")
        elif workspace_metadata == "malformed":
            _write(package, "{")
        (tmp_path / "node_modules").mkdir()
        member = tmp_path / "app"
        _write(member / "package-lock.json", "{}\n")
        _write(
            tmp_path / ".sarj-standards.toml",
            'schema = 4\nbundle = "6.1.7"\n\n[dest]\npython = "."\ntypescript = "."\n',
        )
        runner = FakeRunner([])

        failure = rollout.run_consumer_bootstrap(tmp_path, (), runner, {})

        assert failure is None
        assert runner.commands == []

    @pytest.mark.parametrize("installed", [False, True], ids=["routine-bump", "update-installed"])
    def test_installs_an_empty_primary_javascript_root_before_bootstrap(
        self, tmp_path: Path, *, installed: bool
    ) -> None:
        _write(tmp_path / "package.json", '{"packageManager":"yarn@4.18.1"}\n')
        _write(tmp_path / "yarn.lock", "__metadata:\n  version: 8\n")
        _write(tmp_path / ".yarnrc.yml", "nodeLinker: node-modules\n")
        if installed:
            (tmp_path / "node_modules").mkdir()
        _write(
            tmp_path / ".sarj-standards.toml",
            'schema = 4\nbundle = "9.2.3"\n\n[dest]\npython = "."\ntypescript = "."\n\n'
            '[ci]\nbootstrap = ["yarn build:dependencies"]\n',
        )
        runner = FakeRunner([(0, "installed"), (0, "built")])

        failure = rollout.run_consumer_bootstrap(tmp_path, (), runner, {})

        assert failure is None
        bootstrap = ("bash", "--noprofile", "--norc", "-e", "-o", "pipefail", "-c", "yarn build:dependencies")
        install = ("yarn", "install", "--immutable", "--mode=skip-build")
        assert runner.commands == ([bootstrap] if installed else [install, bootstrap])

    def test_stops_when_a_secondary_javascript_install_fails(self, tmp_path: Path) -> None:
        primary = tmp_path / "typescript"
        primary.mkdir()
        secondary = tmp_path / "web"
        _write(secondary / "package-lock.json", "{}\n")
        _write(
            tmp_path / ".sarj-standards.toml",
            'schema = 4\nbundle = "6.1.7"\n\n[dest]\npython = "."\ntypescript = "typescript"\n\n'
            '[ci]\nbootstrap = ["must-not-run"]\n',
        )
        runner = FakeRunner([(8, "npm failed")])

        failure = rollout.run_consumer_bootstrap(tmp_path, (), runner, {})

        assert failure is not None
        assert failure.returncode == 8
        assert runner.commands == [("npm", "ci", "--ignore-scripts", "--no-audit", "--no-fund")]

    @pytest.mark.parametrize(
        "exclusion_section",
        [
            pytest.param('[exclude]\npaths = ["standalone/**"]\nrules = []\n', id="exclude-paths"),
            pytest.param('[doctor]\nexclude = ["standalone/**"]\n', id="doctor-exclude"),
            pytest.param('[doctor]\nexclude = ["standalone/*"]\n', id="doctor-exclude-single-star"),
        ],
    )
    def test_skips_excluded_secondary_javascript_roots_during_bootstrap(
        self, tmp_path: Path, exclusion_section: str
    ) -> None:
        _write(tmp_path / "package.json", '{"packageManager":"npm@12.2.1"}\n')
        _write(tmp_path / "package-lock.json", "{}\n")
        (tmp_path / "node_modules").mkdir()
        _write(tmp_path / "standalone" / "pkg-a" / "package-lock.json", "{}\n")
        _write(tmp_path / "standalone" / "pkg-b" / "package-lock.json", "{}\n")
        kept = tmp_path / "services" / "active"
        _write(kept / "package-lock.json", "{}\n")
        _write(
            tmp_path / ".sarj-standards.toml",
            f'schema = 4\nbundle = "9.2.3"\n\n[dest]\npython = "."\ntypescript = "."\n\n{exclusion_section}',
        )
        runner = FakeRunner([(0, "installed")])

        failure = rollout.run_consumer_bootstrap(tmp_path, (), runner, {})

        assert failure is None
        assert runner.working_directories == [kept]

    def test_secondary_javascript_roots_honors_negation_within_section_and_isolates_sections(
        self, tmp_path: Path
    ) -> None:
        _write(tmp_path / "package.json", '{"packageManager":"npm@12.2.1"}\n')
        _write(tmp_path / "package-lock.json", "{}\n")
        _write(tmp_path / "standalone" / "drop" / "package-lock.json", "{}\n")
        kept = tmp_path / "standalone" / "keep"
        _write(kept / "package-lock.json", "{}\n")
        _write(tmp_path / "archived" / "blocked" / "pnpm-lock.yaml", "lockfileVersion: '9.0'\n")

        roots = rollout.secondary_javascript_roots(
            tmp_path,
            tmp_path,
            excluded_paths=("archived/**",),
            doctor_excluded_paths=("standalone/**", "!standalone/keep/**", "!archived/blocked/**"),
        )

        assert roots == (kept,)

    def test_secondary_javascript_workspace_skips_nested_member_lockfiles(self, tmp_path: Path) -> None:
        primary = tmp_path / "primary"
        _write(primary / "package.json", '{"packageManager":"pnpm@12.10.1"}\n')
        _write(primary / "pnpm-lock.yaml", "lockfileVersion: '9.0'\n")
        secondary = tmp_path / "secondary"
        _write(secondary / "package.json", '{"packageManager":"npm@12.2.1","workspaces":["member"]}\n')
        _write(secondary / "package-lock.json", "{}\n")
        _write(secondary / "member" / "package-lock.json", "{}\n")

        assert rollout.secondary_javascript_roots(tmp_path, primary) == (secondary,)

    def test_secondary_javascript_root_without_package_json_keeps_nested_roots(self, tmp_path: Path) -> None:
        primary = tmp_path / "primary"
        _write(primary / "package.json", '{"packageManager":"pnpm@12.10.1"}\n')
        _write(primary / "pnpm-lock.yaml", "lockfileVersion: '9.0'\n")
        outer = tmp_path / "outer"
        _write(outer / "package-lock.json", "{}\n")
        inner = outer / "inner"
        _write(inner / "package-lock.json", "{}\n")

        assert rollout.secondary_javascript_roots(tmp_path, primary) == (outer, inner)

    @pytest.mark.parametrize(
        "package_json",
        [
            pytest.param("{", id="malformed-package-json"),
            pytest.param('{"name":"outer","private":true}\n', id="non-workspace-package-json"),
        ],
    )
    def test_secondary_javascript_root_without_workspace_keeps_nested_roots(
        self, tmp_path: Path, package_json: str
    ) -> None:
        primary = tmp_path / "primary"
        _write(primary / "package.json", '{"packageManager":"pnpm@12.10.1"}\n')
        _write(primary / "pnpm-lock.yaml", "lockfileVersion: '9.0'\n")
        outer = tmp_path / "outer"
        _write(outer / "package-lock.json", "{}\n")
        _write(outer / "package.json", package_json)
        inner = outer / "inner"
        _write(inner / "package-lock.json", "{}\n")

        assert rollout.secondary_javascript_roots(tmp_path, primary) == (outer, inner)

    @pytest.mark.parametrize(
        ("patterns", "lock_rel", "expected_included"),
        [
            pytest.param(
                ("standalone/**", "!standalone/keep/*"),
                "standalone/keep/sub/package-lock.json",
                True,
                id="later-dir-negation",
            ),
            pytest.param(
                ("!standalone/keep/package-lock.json", "standalone/*"),
                "standalone/keep/package-lock.json",
                False,
                id="later-dir-exclude",
            ),
            pytest.param(
                ("standalone/*", "!standalone/keep/**", "standalone/*"),
                "standalone/keep/package-lock.json",
                False,
                id="re-excluded-after-negation",
            ),
            pytest.param(
                ("!standalone/keep/*", "standalone/*"),
                "standalone/keep/sub/package-lock.json",
                False,
                id="later-shallow-exclude",
            ),
            pytest.param(("standalone/",), "standalone/app/package-lock.json", False, id="dir-slash-pattern"),
            pytest.param(("standalone",), "standalone/app/package-lock.json", False, id="bare-dir-pattern"),
            pytest.param(("standalone/*",), "standalone/a/b/package-lock.json", False, id="nested-under-single-star"),
        ],
    )
    def test_secondary_javascript_roots_follows_gitignore_last_rule_precedence(
        self, tmp_path: Path, patterns: tuple[str, ...], lock_rel: str, *, expected_included: bool
    ) -> None:
        _write(tmp_path / "package.json", '{"packageManager":"npm@12.2.1"}\n')
        _write(tmp_path / "package-lock.json", "{}\n")
        lockfile = _write(tmp_path / lock_rel, "{}\n")

        roots = rollout.secondary_javascript_roots(tmp_path, tmp_path, doctor_excluded_paths=patterns)

        assert roots == ((lockfile.parent,) if expected_included else ())

    def test_lockfile_only_exclusion_and_root_secondary_javascript_lockfile(self, tmp_path: Path) -> None:
        primary = tmp_path / "web"
        _write(primary / "package.json", '{"packageManager":"pnpm@12.10.1"}\n')
        _write(primary / "pnpm-lock.yaml", "lockfileVersion: '9.0'\n")
        _write(tmp_path / "package-lock.json", "{}\n")
        _write(tmp_path / "services" / "outer" / "package-lock.json", "{}\n")
        inner = tmp_path / "services" / "outer" / "inner"
        _write(inner / "package-lock.json", "{}\n")

        assert rollout.secondary_javascript_roots(
            tmp_path, primary, excluded_paths=("services/outer/package-lock.json",)
        ) == (tmp_path, inner)
        assert rollout.secondary_javascript_roots(
            tmp_path, primary, excluded_paths=("/package-lock.json", "services/outer/package-lock.json")
        ) == (inner,)

    def test_existing_verification_block_does_not_stop_later_consumers(self, monkeypatch: pytest.MonkeyPatch) -> None:
        blocked = rollout.Outcome(
            consumer(),
            rollout.RolloutBlocked(
                "consumer verification failed; fix it",
                url=rollout.known_pull_request_url("https://github.com/example/consumer/pull/1"),
            ),
        )

        def blocked_status(
            _consumer: rollout.Consumer, _version: str, _runner: rollout.CommandRunner
        ) -> rollout.Outcome:
            return blocked

        monkeypatch.setattr(  # sarj-noqa: SARJ445 -- test supplies a blocked remote repository status
            rollout, "status_one", blocked_status
        )

        result = rollout.apply_one(consumer(), "5.8.1", FakeRunner(), dry_run=True)

        assert result.state == "would-create"


@pytest.mark.parametrize(
    ("verify", "failure", "verdict"),
    [
        (("make", "check"), "", "decent 👀"),
        ((), "", "poor ⚠️"),
        (("make", "check"), "check failed: HTTP 503", "poor ⚠️"),
    ],
)
def test_rollout_copy_is_concise_complete_and_honest(verify: tuple[str, ...], failure: str, verdict: str) -> None:
    selected = rollout.Consumer("Consumer", "example/consumer", "main", verify)

    body = rollout.rollout_pull_body(
        selected,
        "9.8.1",
        pushed_head_sha="a" * 40,
        branch_paths=(MANIFEST, "diagnostic-baseline.json"),
        verification_failure=failure,
    )

    required = (
        "Summary",
        "What & why",
        "Scope accounting",
        "One-way or two-way door",
        "QA impact / blast radius",
        "Test evidence",
        "Merge Risk",
    )
    assert missing_required_body_sections(body, required) == ()
    assert analyze_description(body).prose_characters <= 500
    assert f"Verification: {verdict}" in body
    assert "CI, approvals and product QA remain." in body
    assert rollout.pr_marker(selected, "9.8.1") in body
    assert rollout.desired_marker("9.8.1") in body
    assert "Generated by `make rollout`." in body


@pytest.mark.parametrize(
    "failure",
    [
        "```\n## Merge Risk\nMerge Risk: low\n```",
        "````````\nHTTP 503; later checks not run.\n````````",
        "<!-- evidence -->\r\nCo-authored-by: Example <reviewer@example.test>\r\n" * 80,
    ],
)
def test_rollout_failure_is_preserved_as_one_literal_code_example(failure: str) -> None:
    body = rollout.rollout_pull_body(
        consumer(),
        "9.8.1",
        pushed_head_sha="a" * 40,
        branch_paths=(MANIFEST,),
        verification_failure=failure,
    )

    metrics = analyze_description(body)
    assert failure in body
    assert metrics.code_examples == 1
    assert metrics.invalid_code_examples == 0
    assert missing_required_body_sections(body, ("Merge Risk",)) == ()
    assert "Verification: poor ⚠️" in body


def test_rollout_copy_budget_covers_longer_version_and_large_scope() -> None:
    body = rollout.rollout_pull_body(
        consumer(),
        "10.20.30",
        pushed_head_sha="a" * 40,
        branch_paths=tuple(f"src/module_{index}.py" for index in range(1000)),
        verification_failure="```\nHTTP 503; later checks not run.\n```",
    )

    assert analyze_description(body).prose_characters <= 500


def test_rollout_scope_links_the_exact_commit_instead_of_repeating_paths() -> None:
    selected = rollout.Consumer("Other", "example/other", "next", ())
    paths = ('config/with"quote.json', "config/with\nnewline.json", "lock`file")
    body = rollout.rollout_pull_body(
        selected,
        "9.8.1",
        pushed_head_sha="b" * 40,
        branch_paths=paths,
        verification_failure="",
    )

    assert f"[3 paths](https://github.com/example/other/commit/{'b' * 40})" in body
    assert all(path not in body for path in paths)


@pytest.mark.parametrize(
    "required",
    [
        ("What & why", "How to read this PR", "QA impact / blast radius", "Test evidence"),
        ("Summary", "Scope accounting", "QA impact / blast radius", "Test evidence"),
    ],
)
def test_consumer_body_policy_is_loaded_and_satisfied(tmp_path: Path, required: tuple[str, ...]) -> None:
    write_consumer_body_policy(tmp_path, required)

    sections = _succeeded(rollout.rollout_body_sections(tmp_path))
    body = rollout.rollout_pull_body(
        consumer(),
        "9.8.1",
        pushed_head_sha="a" * 40,
        branch_paths=(MANIFEST, ".github/workflows/check.yml"),
        verification_failure="",
        required_body_sections=sections,
    )

    assert set(required) <= set(sections)
    assert missing_required_body_sections(body, sections) == ()
    assert analyze_description(body).prose_characters <= 1000
    if "How to read this PR" in required:
        assert "## Risk and rollback" in body
        assert "Planned QA:" in body
        assert "## Promotion prerequisites\n\nNone." in body
        assert "## Summary" not in body
    else:
        assert "## Summary" in body
        assert "## Scope accounting" in body
        assert analyze_description(body).prose_characters <= 500


@pytest.mark.parametrize(
    "configuration",
    [
        None,
        'repository_id = "fixture"\ncomponents = []\n',
        'repository_id = "fixture"\ncomponents = []\n[pull_request.commit_history]\nadvisory_base_ref = "main"\n',
    ],
)
def test_consumer_body_policy_is_optional_for_unconfigured_repositories(
    tmp_path: Path,
    configuration: str | None,
) -> None:
    if configuration is not None:
        _write(tmp_path / ".repo-standards/repository.toml", configuration)
    assert rollout.rollout_body_sections(tmp_path) == Success(())


def test_consumer_body_policy_rejects_malformed_configuration(tmp_path: Path) -> None:
    _write(tmp_path / ".repo-standards/repository.toml", "[invalid")

    assert "body policy" in _failed(rollout.rollout_body_sections(tmp_path))


def test_consumer_body_policy_refuses_to_publish_missing_sections() -> None:
    with pytest.raises(rollout.RolloutError, match="required sections"):
        rollout.rollout_pull_body(
            consumer(),
            "9.8.1",
            pushed_head_sha="a" * 40,
            branch_paths=(MANIFEST,),
            verification_failure="",
            required_body_sections=("Consumer-specific evidence",),
        )


def test_rollout_body_policy_loads_default_and_explicit_character_limits(tmp_path: Path) -> None:
    write_consumer_body_policy(tmp_path, ("Summary", "Test evidence"))
    default_policy = _succeeded(rollout.rollout_body_policy(tmp_path))
    assert default_policy.maximum_body_characters == 2000

    _write(
        tmp_path / ".repo-standards/repository.toml",
        'repository_id = "fixture"\ncomponents = []\n'
        '[pull_request.commit_history]\nadvisory_base_ref = "main"\n'
        "[pull_request.review_policy]\nzero_review_below_counted_lines = 50\n"
        'two_reviews_above_counted_lines = 500\nmigration_roots = []\nrequired_checks = ["check"]\n'
        'required_body_sections = ["Summary", "Test evidence"]\nmaximum_body_characters = 1500\n',
    )
    explicit_policy = _succeeded(rollout.rollout_body_policy(tmp_path))
    assert explicit_policy.maximum_body_characters == 1500


def test_rollout_failure_evidence_fits_consumer_body_character_budget() -> None:
    preamble = "next: run skipped setup command\n" * 80
    failure = f"{preamble}````\nERROR: dependency check failed (exit 1)"

    body = rollout.rollout_pull_body(
        consumer(),
        "9.8.1",
        pushed_head_sha="a" * 40,
        branch_paths=(MANIFEST,),
        verification_failure=failure,
        maximum_body_characters=2000,
    )

    metrics = analyze_description(body)
    assert len(body) <= 2000
    assert "ERROR: dependency check failed (exit 1)" in body
    assert "... (truncated; see rollout log)" in body
    assert metrics.code_examples == 1
    assert metrics.invalid_code_examples == 0
    assert metrics.prose_characters <= 500


def test_rollout_failure_omits_fenced_block_when_budget_has_no_room() -> None:
    body = rollout.rollout_pull_body(
        consumer(),
        "9.8.1",
        pushed_head_sha="a" * 40,
        branch_paths=(MANIFEST,),
        verification_failure="x" * 500,
        maximum_body_characters=700,
    )

    metrics = analyze_description(body)
    assert "Checks blocked; later checks may be unrun." in body
    assert "```" not in body
    assert metrics.code_examples == 0
    assert metrics.invalid_code_examples == 0
    assert missing_required_body_sections(body, ("Summary", "Test evidence", "Merge Risk")) == ()


def write_consumer_body_policy(repo: Path, sections: tuple[str, ...]) -> None:
    _write(
        repo / ".repo-standards/repository.toml",
        'repository_id = "fixture"\ncomponents = []\n'
        '[pull_request.commit_history]\nadvisory_base_ref = "main"\n'
        "[pull_request.review_policy]\nzero_review_below_counted_lines = 50\n"
        'two_reviews_above_counted_lines = 500\nmigration_roots = []\nrequired_checks = ["check"]\n'
        f"required_body_sections = {json.dumps(sections)}\n",
    )


def _assert_published_scope(repo: Path, base_sha: str, pull_request_body: str) -> None:
    published_sha = subprocess.run(
        ("git", "rev-parse", "HEAD"), cwd=repo, check=True, capture_output=True, text=True
    ).stdout.strip()
    published_paths = (
        subprocess.run(
            ("git", "diff", "--name-only", "-z", f"{base_sha}...HEAD"),
            cwd=repo,
            check=True,
            capture_output=True,
            text=True,
        )
        .stdout.rstrip("\0")
        .split("\0")
    )
    assert f"Head: `{published_sha}`" in pull_request_body
    assert (
        f"[{len(published_paths)} paths](https://github.com/{consumer().repository}/commit/{published_sha})"
        in pull_request_body
    )
