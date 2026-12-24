# sarj-doctor-ignore-retired-rules -- upgrade fixtures intentionally contain
# retired identifiers so migration behavior remains covered.

from __future__ import annotations

from contextlib import redirect_stdout
from dataclasses import dataclass, replace
import io
import json
from pathlib import Path
import subprocess
from typing import TYPE_CHECKING

import pytest
from repo_standards.core.canonical import scope_digest
from repo_standards.policy_sarj import SarjPolicy
from repo_standards.repository import RepositoryAnalysisRequest, analyze_repository, parse_manifest_bytes
import yaml

from sarj_standards._meta import CONFIGS_DIR
import sarj_standards.cli.main as cli
from sarj_standards.libs.adoption import (
    doctor,
    launcher,
    lifecycle,
    manifest,
    repository_baseline,
    scaffold,
    transaction,
    upgrade,
)
from sarj_standards.libs.diagnostics import baseline
from sarj_standards.libs.json_boundary import parse_json


if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence

    from pydantic import JsonValue


BOOTSTRAP_COMMAND = "uvx --no-config --isolated --python 3.14 --from sarj-standards-bootstrap code-standards"


class _LaterWriteError(OSError):
    pass


def _main(arguments: list[str]) -> int:
    command = list(arguments)
    if command and command[0] == "init":
        command[0] = "setup"
    elif command and command[0] == "upgrade":
        command[0] = "update"
    if "--dest" in command:
        index = command.index("--dest")
        root = command[index + 1]
        command = [*command[:index], *command[index + 2 :]]
        command[0:0] = ["--root", root]
    elif command and Path(command[-1]).is_dir():
        root = command.pop()
        command[0:0] = ["--root", root]
    return cli.main(command)


def _outdated_python_repo(root: Path) -> Path:
    (root / "pyproject.toml").write_text(
        '[project]\nname = "app"\nversion = "0.1.0"\nrequires-python = ">=3.14"\n\n'
        '[tool.ruff]\nextend = ".ruff-strict.toml"\n',
        encoding="utf-8",
    )
    (root / "pyrightconfig.json").write_text('{"extends": ".pyright-strict.json"}\n', encoding="utf-8")
    adopted = manifest.Manifest(
        version="0.0.1",
        configs=("ruff", "pyright", "markdownlint", "taplo", "yamllint"),
        python_dest=".",
        typescript_dest=".",
    )
    text = f"{adopted.render()}\n[consumer]\nkeep = true\n"
    (root / manifest.MANIFEST_NAME).write_text(text, encoding="utf-8")
    for name in (".ruff-strict.toml", ".pyright-strict.json", ".markdownlint.yaml", ".taplo.toml", ".yamllint.yaml"):
        (root / name).write_text("stale\n", encoding="utf-8")
    return root


def _add_legacy_in_project_tool(root: Path) -> None:
    pyproject = root / "pyproject.toml"
    current = pyproject.read_text(encoding="utf-8")
    pyproject.write_text(f'{current}\n[dependency-groups]\ndev = ["sarj-standards==0.1.0"]\n', encoding="utf-8")


def test_upgrade_preview_is_read_only_and_names_every_change(tmp_path: Path) -> None:
    _outdated_python_repo(tmp_path)
    before = {path: path.read_bytes() for path in tmp_path.iterdir() if path.is_file()}
    plan = upgrade.build_plan(tmp_path)

    assert "sync ruff config" in upgrade.render(plan.changes)
    assert "adopt standards" in upgrade.render(plan.changes)
    assert {path: path.read_bytes() for path in tmp_path.iterdir() if path.is_file()} == before


@pytest.mark.parametrize("kind", ["diagnostic", "repository", "suppression"])
def test_preserved_update_refuses_planned_baseline_or_suppression_writes(tmp_path: Path, kind: str) -> None:
    _outdated_python_repo(tmp_path)
    plan = upgrade.build_plan(tmp_path)
    path = tmp_path / (".repo-standards/baseline.json" if kind == "repository" else "accepted.json")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"retained baseline or waiver\n")
    path.chmod(0o640)
    plan.preconditions[path] = path.read_bytes()
    match kind:
        case "repository":
            plan.scaffold_plan.edits.append((path, "changed\n"))
        case "diagnostic":
            plan.baseline_writes.append((path, "changed\n"))
        case _:
            plan.suppression_writes.append((path, "changed\n"))
    before = {item: (item.read_bytes(), item.stat().st_mode) for item in tmp_path.rglob("*") if item.is_file()}

    assert path in upgrade.baseline_and_suppression_changes(plan)
    assert upgrade.apply(plan, install=False, preserve_baselines=True) == 2
    assert {item: (item.read_bytes(), item.stat().st_mode) for item in tmp_path.rglob("*") if item.is_file()} == before


def test_preserved_update_refuses_an_unreadable_planned_baseline_source(tmp_path: Path) -> None:
    _outdated_python_repo(tmp_path)
    plan = upgrade.build_plan(tmp_path)
    target = tmp_path / ".repo-standards/baseline.json"
    plan.config_writes.append((tmp_path / "missing-source.json", target))
    before = {item: item.read_bytes() for item in tmp_path.rglob("*") if item.is_file()}

    assert upgrade.apply(plan, install=False, preserve_baselines=True) == 2
    assert {item: item.read_bytes() for item in tmp_path.rglob("*") if item.is_file()} == before


def test_preserved_update_keeps_retired_waivers_and_configuration_byte_identical(tmp_path: Path) -> None:
    _outdated_python_repo(tmp_path)
    source = tmp_path / "service.py"
    source.write_text("import logging  # sarj-noqa: SARJ052 -- SDK log bridge\n")
    source.chmod(0o750)
    before = {item: (item.read_bytes(), item.stat().st_mode) for item in tmp_path.rglob("*") if item.is_file()}

    assert _main(["--root", str(tmp_path), "update", "--offline", "--preserve-baselines"]) == 2
    assert {item: (item.read_bytes(), item.stat().st_mode) for item in tmp_path.rglob("*") if item.is_file()} == before


_ENTRY: dict[str, int | str] = {
    "count": 2,
    "fingerprint": "a" * 64,
    "path": "service.py",
    "ruleId": "no-print",
    "source": "ruff",
}


def _diagnostic_baseline(bundle: str, entries: Sequence[Mapping[str, int | str]]) -> str:
    provenance = {"bundleVersion": bundle, "consumerBaseSha": "0" * 40, "catalogDigest": "1" * 64}
    return json.dumps({"schemaVersion": 2, "provenance": provenance, "diagnostics": entries}) + "\n"


def _adopt_diagnostic_baseline(root: Path, entries: Sequence[Mapping[str, int | str]]) -> Path:
    adopted = manifest.load(root)
    assert adopted is not None
    (root / manifest.MANIFEST_NAME).write_text(
        replace(adopted, diagnostic_baseline="diagnostic-baseline.json").render()
    )
    path = root / "diagnostic-baseline.json"
    path.write_text(_diagnostic_baseline("0.0.1", entries))
    path.chmod(0o640)
    return path


def test_preserved_update_accepts_a_provenance_only_diagnostic_baseline_refresh(tmp_path: Path) -> None:
    _outdated_python_repo(tmp_path)
    path = _adopt_diagnostic_baseline(tmp_path, [_ENTRY])
    before = path.read_bytes()

    assert _main(["--root", str(tmp_path), "update", "--offline", "--preserve-baselines"]) == 0
    assert path.read_bytes() != before
    assert baseline.provenance_only_change(before, path.read_bytes())
    assert f'"bundleVersion": "{manifest.adopted_version()}"' in path.read_text()


def _adopt_repository_baseline(root: Path) -> Path:
    configured = b'repository_id = "fixture"\ncomponents = []\n'
    path = root / repository_baseline.PATH
    path.parent.mkdir(exist_ok=True)
    (path.parent / "repository.toml").write_bytes(configured)
    path.write_text(
        json.dumps(
            {
                "schema_version": 2,
                "repository_id": "fixture",
                "policy": "sarj",
                "policy_version": 35,
                "scope_digest": scope_digest(parse_manifest_bytes(configured)),
                "include_warnings": True,
                "fingerprints": [],
            }
        )
        + "\n"
    )
    path.chmod(0o640)
    return path


def test_preserved_update_accepts_reviewed_repository_policy_metadata(tmp_path: Path) -> None:
    _outdated_python_repo(tmp_path)
    path = _adopt_repository_baseline(tmp_path)
    before = path.read_bytes()

    assert _main(["--root", str(tmp_path), "update", "--offline", "--preserve-baselines"]) == 0
    assert path.read_bytes() == repository_baseline.migrate(
        before,
        (path.parent / "repository.toml").read_bytes(),
        target_policy_version=SarjPolicy.policy_version,
    )
    assert path.stat().st_mode & 0o777 == 0o640
    assert _main(["--root", str(tmp_path), "update", "--offline", "--preserve-baselines"]) == 0


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("fingerprints", ["a" * 64]),
        ("include_warnings", False),
        ("repository_id", "another-repository"),
        ("policy", "another-policy"),
        ("scope_digest", "f" * 64),
        ("schema_version", 3),
        ("policy_version", 54),
        ("policy_version", 34),
        ("budget", 1),
    ],
)
def test_preserved_update_refuses_unreviewed_repository_baseline_changes(
    tmp_path: Path, field: str, value: JsonValue
) -> None:
    _outdated_python_repo(tmp_path)
    path = _adopt_repository_baseline(tmp_path)
    plan = upgrade.build_plan(tmp_path)
    expected = dict(plan.scaffold_plan.writes)[path]
    changed = parse_json(expected)
    assert isinstance(changed, dict)
    changed[field] = value
    plan.scaffold_plan.writes = [
        (target, json.dumps(changed) + "\n" if target == path else contents)
        for target, contents in plan.scaffold_plan.writes
    ]
    before = {item: (item.read_bytes(), item.stat().st_mode) for item in tmp_path.rglob("*") if item.is_file()}

    assert path in upgrade.baseline_and_suppression_changes(plan)
    assert upgrade.apply(plan, install=False, preserve_baselines=True) == 2
    assert {item: (item.read_bytes(), item.stat().st_mode) for item in tmp_path.rglob("*") if item.is_file()} == before


@pytest.mark.parametrize(
    "entries",
    [
        pytest.param([_ENTRY, {**_ENTRY, "fingerprint": "b" * 64}], id="added-entry"),
        pytest.param([], id="removed-entry"),
        pytest.param([{**_ENTRY, "count": 3}], id="changed-count"),
    ],
)
def test_preserved_update_refuses_diagnostic_baseline_entry_changes(
    tmp_path: Path, entries: Sequence[Mapping[str, int | str]]
) -> None:
    _outdated_python_repo(tmp_path)
    path = _adopt_diagnostic_baseline(tmp_path, [_ENTRY])
    plan = upgrade.build_plan(tmp_path)
    plan.preconditions[path] = path.read_bytes()
    plan.baseline_writes.append((path, _diagnostic_baseline(manifest.adopted_version(), entries)))
    before = {item: (item.read_bytes(), item.stat().st_mode) for item in tmp_path.rglob("*") if item.is_file()}

    assert path in upgrade.baseline_and_suppression_changes(plan)
    assert upgrade.apply(plan, install=False, preserve_baselines=True) == 2
    assert {item: (item.read_bytes(), item.stat().st_mode) for item in tmp_path.rglob("*") if item.is_file()} == before


def test_preserved_update_accepts_a_current_plan_without_debt_migrations(tmp_path: Path) -> None:
    _outdated_python_repo(tmp_path)
    assert upgrade.apply(upgrade.build_plan(tmp_path), install=False) == 0
    plan = upgrade.build_plan(tmp_path)

    assert upgrade.baseline_and_suppression_changes(plan) == ()
    assert upgrade.apply(plan, install=False, preserve_baselines=True) == 0


def test_upgrade_preserves_old_bundle_security_opt_out_without_unplanned_installs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "main.tf").write_text('resource "terraform_data" "example" {}\n', encoding="utf-8")
    workflow = tmp_path / ".github/workflows/ci.yml"
    workflow.parent.mkdir(parents=True)
    workflow.write_text("name: CI\non: push\njobs: {}\n", encoding="utf-8")
    disabled = [name for name in manifest.ALL_CAPABILITIES if name not in {"yamllint", "zizmor", "checkov"}]
    path = tmp_path / manifest.MANIFEST_NAME
    path.write_text(
        'schema = 4\nbundle = "8.12.1"\n[capabilities]\n'
        f'disable = {json.dumps(disabled)}\n[hooks]\nmanager = "none"\n[consumer]\nkeep = true\n',
        encoding="utf-8",
    )
    before = manifest.load(tmp_path)
    assert before is not None
    prepared: list[lifecycle.Command] = []

    def capture(commands: Iterable[lifecycle.Command]) -> int:
        prepared.extend(commands)
        return 0

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- inspect upgrade installer dispatch to prove legacy opt-outs do not install tools.
        lifecycle, "execute", capture
    )

    plan = upgrade.build_plan(tmp_path)
    assert not plan.ecosystems.actions
    assert not plan.ecosystems.infrastructure
    assert upgrade.apply(plan) == 0
    assert prepared == []

    after = manifest.load(tmp_path)
    assert after is not None
    assert after.version == manifest.adopted_version()
    assert after.enabled_capabilities == before.enabled_capabilities
    assert not (tmp_path / "zizmor.yml").exists()
    assert not (tmp_path / ".checkov.yml").exists()
    assert "[consumer]\nkeep = true" in path.read_text()


@pytest.mark.parametrize(
    ("tool", "target", "source"),
    [("zizmor", "zizmor.yml", "zizmor.strict.yml"), ("checkov", ".checkov.yml", "checkov.strict.yml")],
)
def test_upgrade_repairs_adopted_security_config_and_prepares_only_that_tool(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tool: str, target: str, source: str
) -> None:
    (tmp_path / "main.tf").write_text('resource "terraform_data" "example" {}\n', encoding="utf-8")
    workflow = tmp_path / ".github/workflows/ci.yml"
    workflow.parent.mkdir(parents=True)
    workflow.write_text("name: CI\non: push\njobs: {}\n", encoding="utf-8")
    adopted = manifest.Manifest(
        version=manifest.adopted_version(), configs=(tool,), python_dest=".", typescript_dest=".", hook_manager="none"
    )
    (tmp_path / manifest.MANIFEST_NAME).write_text(adopted.render(), encoding="utf-8")
    (tmp_path / target).write_text("stale: true\n", encoding="utf-8")
    prepared: list[lifecycle.Command] = []

    def capture(commands: Iterable[lifecycle.Command]) -> int:
        prepared.extend(commands)
        return 0

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- inspect installer lookup; injection would skip upgrade routing.
        lifecycle, "execute", capture
    )
    plan = upgrade.build_plan(tmp_path)

    assert upgrade.apply(plan) == 0
    assert (tmp_path / target).read_bytes() == (CONFIGS_DIR / source).read_bytes()
    assert [command.label for command in prepared] == [f"prepare pinned {tool}"]
    assert "--offline" not in prepared[0].argv
    assert any(
        finding.id == "doctor.config.current" and finding.where == target for finding in doctor.diagnose(tmp_path)
    )


@pytest.mark.parametrize("include_retired", [False, True])
def test_upgrade_migrates_baseline_provenance_without_increasing_approved_debt(
    tmp_path: Path, include_retired: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SARJ_STANDARDS_BASE", "3" * 40)
    _outdated_python_repo(tmp_path)
    adopted = manifest.load(tmp_path)
    assert adopted is not None
    adopted = replace(adopted, diagnostic_baseline="diagnostic-baseline.json")
    (tmp_path / manifest.MANIFEST_NAME).write_text(adopted.render(), encoding="utf-8")
    baseline_path = tmp_path / "diagnostic-baseline.json"
    retained = {
        "fingerprint": "2" * 64,
        "source": "sarj-text-lint",
        "ruleId": "mutable-container-image",
        "path": ".github/workflows/check.yml",
        "count": 3,
    }
    entries = [retained]
    if include_retired:
        entries.insert(
            0,
            {
                "fingerprint": "1" * 64,
                "source": "sarj-text-lint",
                "ruleId": "unpinned-github-action",
                "path": ".github/workflows/check.yml",
                "count": 4,
            },
        )
    baseline_path.write_text(
        json.dumps(
            {
                "schemaVersion": 2,
                "provenance": {
                    "bundleVersion": "0.0.1",
                    "consumerBaseSha": "0" * 40,
                    "catalogDigest": "1" * 64,
                },
                "diagnostics": entries,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    plan = upgrade.build_plan(tmp_path)

    assert [(path, json.loads(contents)["diagnostics"]) for path, contents in plan.baseline_writes] == [
        (baseline_path, [retained])
    ]
    assert not upgrade.unsafe_retired_findings(plan)
    assert upgrade.apply(plan, install=False) == 0
    migrated: dict[str, object] = json.loads(  # pyright: ignore[reportAny] -- test JSON fixture is asserted below.
        baseline_path.read_text(encoding="utf-8")
    )
    assert migrated["diagnostics"] == [retained]
    assert migrated["provenance"] == {
        "bundleVersion": manifest.adopted_version(),
        "consumerBaseSha": "0" * 40,
        "catalogDigest": baseline.bundled_catalog_digest(),
    }
    assert baseline.load(
        baseline_path,
        require_v2=True,
        expected_bundle_version=manifest.adopted_version(),
        expected_catalog_digest=baseline.bundled_catalog_digest(),
    ) == {"2" * 64: 3}
    monkeypatch.setenv("SARJ_STANDARDS_BASE", "3" * 40)
    assert not upgrade.build_plan(tmp_path).baseline_writes


def test_upgrade_rejects_a_concurrently_edited_diagnostic_baseline(tmp_path: Path) -> None:
    _outdated_python_repo(tmp_path)
    adopted = manifest.load(tmp_path)
    assert adopted is not None
    adopted = replace(adopted, diagnostic_baseline="diagnostic-baseline.json")
    (tmp_path / manifest.MANIFEST_NAME).write_text(adopted.render(), encoding="utf-8")
    baseline_path = tmp_path / "diagnostic-baseline.json"
    baseline_path.write_text(
        baseline.render(
            (),
            bundle_version="0.0.1",
            consumer_base_sha="0" * 40,
            catalog_digest="1" * 64,
        ),
        encoding="utf-8",
    )
    # Add a retired entry so the baseline becomes part of the transaction.
    payload: dict[str, object] = json.loads(  # pyright: ignore[reportAny] -- test JSON fixture is controlled here.
        baseline_path.read_text(encoding="utf-8")
    )
    payload["diagnostics"] = [
        {
            "fingerprint": "1" * 64,
            "source": "sarj-text-lint",
            "ruleId": "unpinned-github-action",
            "path": ".github/workflows/check.yml",
            "count": 1,
        }
    ]
    baseline_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    plan = upgrade.build_plan(tmp_path)
    late_edit = baseline_path.read_text(encoding="utf-8") + "\n"
    baseline_path.write_text(late_edit, encoding="utf-8")

    assert upgrade.apply(plan, install=False) == 2
    assert baseline_path.read_text(encoding="utf-8") == late_edit


def test_upgrade_blocks_untranslated_nested_eslint_projects(tmp_path: Path) -> None:
    (tmp_path / "package.json").write_text('{"name":"workspace","private":true}\n', encoding="utf-8")
    (tmp_path / "package-lock.json").write_text('{"lockfileVersion":3}\n', encoding="utf-8")
    (tmp_path / "eslint.config.mjs").write_text(
        'import strict from "./eslint.strict.mjs";\nexport default strict;\n', encoding="utf-8"
    )
    (tmp_path / "eslint.strict.mjs").write_text("export default [];\n", encoding="utf-8")
    nested = tmp_path / "packages" / "legacy"
    nested.mkdir(parents=True)
    (nested / "package.json").write_text('{"name":"legacy"}\n', encoding="utf-8")
    consumer_config = nested / "eslint.config.mjs"
    consumer_config.write_text("export default [];\n", encoding="utf-8")
    adopted = manifest.Manifest("0.0.1", ("typescript",), ".", ".", hook_manager="none")
    (tmp_path / manifest.MANIFEST_NAME).write_text(adopted.render(), encoding="utf-8")

    with pytest.raises(ValueError, match="port its overrides"):
        upgrade.build_plan(tmp_path)

    assert (tmp_path / "eslint.config.mjs").is_file()
    assert (tmp_path / "eslint.strict.mjs").is_file()
    assert not (tmp_path / "oxlint.config.mts").exists()
    assert consumer_config.read_text(encoding="utf-8") == "export default [];\n"


@pytest.mark.parametrize("committed", [False, True], ids=["untracked", "accepted-finding-on-deleted-config"])
def test_upgrade_drops_the_repo_standards_artifact_entry_of_the_deleted_eslint_preset(
    tmp_path: Path, *, committed: bool
) -> None:
    (tmp_path / "package.json").write_text('{"name":"workspace","private":true}\n', encoding="utf-8")
    (tmp_path / "package-lock.json").write_text('{"lockfileVersion":3}\n', encoding="utf-8")
    (tmp_path / "eslint.config.mjs").write_text(
        'import strict from "./eslint.strict.mjs";\nexport default strict;\n', encoding="utf-8"
    )
    (tmp_path / "eslint.strict.mjs").write_text("export default [];\n", encoding="utf-8")
    (tmp_path / "tool.mjs").write_text("export {};\n", encoding="utf-8")
    (tmp_path / "tool.ts").write_text("export {};\n", encoding="utf-8")
    repository_manifest = tmp_path / ".repo-standards" / "repository.toml"
    repository_manifest.parent.mkdir()
    tool_artifact = '[[javascript.artifacts]]\npath = "tool.mjs"\nkind = "generated"\nsource = "tool.ts"\nreason = "Reviewed tool"\n'
    header = (
        'enabled_rules = ["repository/artifacts/untyped-javascript"]\nrepository_id = "workspace"\ncomponents = []\n\n'
    )
    repository_manifest.write_text(
        f"{header}{tool_artifact}\n"
        '[[javascript.artifacts]]\npath = "eslint.strict.mjs"\nkind = "generated"\n'
        'source = ".sarj-standards.toml"\nreason = "Canonical ESLint runtime policy."\n',
        encoding="utf-8",
    )
    baseline = tmp_path / repository_baseline.PATH
    scope = scope_digest(parse_manifest_bytes(repository_manifest.read_bytes()))
    baseline.write_text(
        json.dumps(
            {
                "fingerprints": ["f" * 64],
                "policy": "sarj",
                "policy_version": SarjPolicy.policy_version,
                "repository_id": "workspace",
                "schema_version": 2,
                "scope_digest": scope,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    adopted = manifest.Manifest("0.0.1", ("typescript",), ".", ".", hook_manager="none")
    (tmp_path / manifest.MANIFEST_NAME).write_text(adopted.render(), encoding="utf-8")
    accepted = baseline.read_text(encoding="utf-8")
    if committed:
        _commit(tmp_path)
        report = analyze_repository(RepositoryAnalysisRequest(root=tmp_path))
        (retired,) = (item.fingerprint for item in report.diagnostics if item.path == "eslint.config.mjs")
        baseline.write_text(accepted.replace('"' + "f" * 64 + '"', f'"{retired}",\n    "' + "f" * 64 + '"'))

    plan = upgrade.build_plan(tmp_path)

    assert tmp_path / "eslint.strict.mjs" in plan.scaffold_plan.deletes
    writes = plan.scaffold_plan.writes
    retained = f"{header}{tool_artifact}"
    assert [contents for path, contents in writes if path == repository_manifest] == [retained]
    rescoped = scope_digest(parse_manifest_bytes(retained.encode()))
    assert [contents for path, contents in writes if path == baseline] == [accepted.replace(scope, rescoped)]
    dropped = "dropped 1 accepted repository finding(s) on files the Oxlint migration deletes"
    assert (dropped in plan.scaffold_plan.notes) is committed


@pytest.mark.parametrize("current", [False, True])
def test_upgrade_synchronizes_identical_generated_config_mirrors(tmp_path: Path, *, current: bool) -> None:
    primary = tmp_path / "apps" / "dashboard"
    mirror = tmp_path / "apps" / "banking"
    fixture = tmp_path / "tests" / "fixtures" / "legacy"
    for project in (primary, mirror, fixture):
        project.mkdir(parents=True)
        (project / "oxlint.strict.mts").write_bytes(
            (CONFIGS_DIR / "oxlint.strict.mts").read_bytes() if current else b"export default {};\n"
        )
    (tmp_path / "package.json").write_text('{"name":"workspace","private":true}\n', encoding="utf-8")
    (primary / "package.json").write_text('{"name":"dashboard"}\n', encoding="utf-8")
    (tmp_path / "package-lock.json").write_text('{"lockfileVersion":3}\n', encoding="utf-8")
    adopted = manifest.Manifest("0.0.1", ("typescript",), ".", "apps/dashboard", hook_manager="none")
    (tmp_path / manifest.MANIFEST_NAME).write_text(adopted.render(), encoding="utf-8")

    plan = upgrade.build_plan(tmp_path)
    targets = {target for _source, target in plan.config_writes}

    assert (primary / "oxlint.strict.mts" in targets) is not current
    assert (mirror / "oxlint.strict.mts" in targets) is not current
    assert fixture / "oxlint.strict.mts" not in targets
    assert primary / "oxfmt.strict.mts" in targets
    assert mirror / "doctor.config.json" not in targets


def test_upgrade_does_not_touch_a_divergent_config_with_the_same_name(tmp_path: Path) -> None:
    primary = tmp_path / "apps" / "dashboard"
    custom = tmp_path / "apps" / "banking"
    for project in (primary, custom):
        project.mkdir(parents=True)
    (primary / "eslint.strict.mjs").write_text("export default [];\n", encoding="utf-8")
    custom_config = custom / "eslint.strict.mjs"
    custom_config.write_text("export default [{ custom: true }];\n", encoding="utf-8")
    (tmp_path / "package.json").write_text('{"name":"workspace","private":true}\n', encoding="utf-8")
    (primary / "package.json").write_text('{"name":"dashboard"}\n', encoding="utf-8")
    (tmp_path / "package-lock.json").write_text('{"lockfileVersion":3}\n', encoding="utf-8")
    adopted = manifest.Manifest("0.0.1", ("typescript",), ".", "apps/dashboard", hook_manager="none")
    (tmp_path / manifest.MANIFEST_NAME).write_text(adopted.render(), encoding="utf-8")

    targets = {target for _source, target in upgrade.build_plan(tmp_path).config_writes}

    assert custom_config not in targets
    assert custom / "eslint.strict.d.mts" not in targets
    assert custom_config.read_text(encoding="utf-8") == "export default [{ custom: true }];\n"


def test_upgrade_plan_normalizes_a_repository_alias(tmp_path: Path) -> None:
    repository = tmp_path / "repository"
    repository.mkdir()
    _outdated_python_repo(repository)
    alias = tmp_path / "alias"
    alias.symlink_to(repository, target_is_directory=True)

    plan = upgrade.build_plan(alias)

    assert plan.root == repository.resolve()


@pytest.mark.parametrize("suffix", ["+corp", "_rc1"])
def test_pin_rewrite_does_not_accept_a_version_suffix_as_the_installed_release(suffix: str) -> None:
    current = manifest.installed_versions()["code-standards"]
    text = f"sarj-standards=={current}{suffix}\n"

    rewritten = doctor.rewrite_version_pins(text, {"sarj-standards": current})

    assert rewritten.contents == f"code-standards=={current}\n"
    assert rewritten.packages == ("code-standards",)


def test_pin_rewrite_isolates_custom_uvx_launcher_from_consumer_config() -> None:
    current = manifest.installed_versions()["code-standards"]
    text = f"run: uvx --isolated --python 3.14 --from sarj-standards=={current} sarj-standards check\n"

    rewritten = doctor.rewrite_version_pins(text, {"sarj-standards": current})

    assert rewritten.contents == f"run: {BOOTSTRAP_COMMAND} check\n"
    assert rewritten.packages == ("code-standards",)


def test_pin_rewrite_migrates_a_multiline_shell_launcher() -> None:
    text = (
        "          uvx --no-config --isolated --python 3.14 --from sarj-standards==5.14.1 \\\n"
        '            sarj-standards check --staged --trust-repository-code --format github -- "${changed_files[@]}"\n'
    )

    rewritten = doctor.rewrite_version_pins(text, {"sarj-standards": "5.16.1"})

    assert rewritten.contents == (
        f"          {BOOTSTRAP_COMMAND}"
        ' check --staged --trust-repository-code --format github -- "${changed_files[@]}"\n'
    )
    assert rewritten.packages == ("code-standards",)


def test_pin_rewrite_migrates_repository_owned_launcher_expectation() -> None:
    text = 'required = (\n    "python .sarj/standards check",\n)\n'

    rewritten = doctor.rewrite_version_pins(text, {"sarj-standards": "6.0.1"})

    assert rewritten.contents == (f'required = (\n    "{BOOTSTRAP_COMMAND} check",\n)\n')
    assert rewritten.packages == ("code-standards",)


def test_upgrade_migrates_legacy_generated_ci_hooks_and_scripts_to_one_launcher(tmp_path: Path) -> None:
    _outdated_python_repo(tmp_path)
    workflows = tmp_path / ".github" / "workflows"
    workflows.mkdir(parents=True)
    legacy = "uvx --no-config --isolated --python 3.14 --from sarj-standards==0.0.1 sarj-standards"
    (workflows / "standards.yml").write_text(
        "# Managed by sarj-standards 0.0.1; regenerate with "
        "`sarj-standards show ci --output .github/workflows/standards.yml`.\n"
        f"jobs:\n  standards:\n    steps:\n      - run: {legacy} check --trust-repository-code\n",
        encoding="utf-8",
    )
    (tmp_path / "lefthook.yml").write_text(
        "pre-commit:\n  commands:\n    sarj-standards-staged:\n"
        f"      run: {legacy} check --staged --trust-repository-code -- {{staged_files}}\n",
        encoding="utf-8",
    )
    package = tmp_path / "package.json"
    package.write_text(
        '{"scripts":{"standards":"' + legacy + ' --root . check --trust-repository-code"}}\n',
        encoding="utf-8",
    )
    manifest_path = tmp_path / manifest.MANIFEST_NAME
    manifest_path.write_text(
        manifest_path.read_text(encoding="utf-8").replace(
            'manager = "pre-commit"',
            'manager = "lefthook"',
        ),
        encoding="utf-8",
    )

    plan = upgrade.build_plan(tmp_path)
    assert upgrade.apply(plan, install=False) == 0

    launcher_command = BOOTSTRAP_COMMAND
    workflow = (workflows / "standards.yml").read_text(encoding="utf-8")
    hook = (tmp_path / "lefthook.yml").read_text(encoding="utf-8")
    script = package.read_text(encoding="utf-8")
    assert launcher_command in workflow
    assert launcher_command in hook
    assert launcher_command in script
    assert "sarj-standards==" not in workflow + hook + script
    assert hook.count("sarj-standards-staged:") == 1
    assert scaffold.standards_check_workflows(tmp_path) == (workflows / "standards.yml",)


def test_generated_ci_uses_the_nested_python_projects_uv_version_file(tmp_path: Path) -> None:
    python = tmp_path / "backend"
    python.mkdir()
    _outdated_python_repo(python)
    (python / "uv.toml").write_text('required-version = "==0.11.32"\n', encoding="utf-8")
    adopted = manifest.Manifest(
        version="0.0.1",
        configs=("ruff", "pyright"),
        python_dest="backend",
        typescript_dest=".",
        hook_manager="none",
    )
    (tmp_path / manifest.MANIFEST_NAME).write_text(adopted.render(), encoding="utf-8")

    workflow = scaffold.github_ci_workflow(tmp_path)

    assert 'version-file: "backend/uv.toml"' in workflow
    assert "version: '0.12.3'" not in workflow


def test_upgrade_refreshes_the_python_lockfile_with_the_consumers_uv_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _outdated_python_repo(tmp_path)
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(
        pyproject.read_text(encoding="utf-8").replace(
            'version = "0.1.0"',
            'version = "0.1.0"\ndependencies = ["sarj-python-lint==0.1.0"]',
        ),
        encoding="utf-8",
    )
    lockfile = tmp_path / "uv.lock"
    lockfile.write_text("stale lock\n", encoding="utf-8")
    (tmp_path / "uv.toml").write_text('required-version = "==0.11.32"\n', encoding="utf-8")
    commands: list[lifecycle.Command] = []

    def execute(planned: Iterable[lifecycle.Command]) -> int:
        commands.extend(planned)
        lockfile.write_text("fresh lock\n", encoding="utf-8")
        return 0

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- upgrade orchestration and failure interception is the behavior under test.
        lifecycle, "execute", execute
    )

    plan = upgrade.build_plan(tmp_path)
    assert lockfile in plan.lockfiles
    assert upgrade.apply(plan) == 0

    [lock_command] = [command for command in commands if command.label == "Python lockfile"]
    assert lock_command.cwd == tmp_path
    assert tuple(lock_command.argv) == (
        "uvx",
        "--no-config",
        "--isolated",
        "--from",
        "uv==0.11.32",
        "uv",
        "lock",
    )
    assert lockfile.read_text(encoding="utf-8") == "fresh lock\n"


@pytest.mark.parametrize("filename", ["Makefile", "GNUmakefile"])
def test_upgrade_scans_make_and_lefthook_pin_sites(tmp_path: Path, filename: str) -> None:
    _outdated_python_repo(tmp_path)
    legacy = "uvx --no-config --isolated --python 3.14 --from sarj-standards==0.0.1 sarj-standards"
    makefile = tmp_path / filename
    makefile.write_text(f"standards-check:\n\t{legacy} check --trust-repository-code\n", encoding="utf-8")
    lefthook = tmp_path / "lefthook.yml"
    lefthook.write_text(
        "pre-commit:\n"
        "  jobs:\n"
        "    - name: sarj-standards\n"
        f"      run: {legacy} check --staged --trust-repository-code -- {{staged_files}}\n",
        encoding="utf-8",
    )

    updates = doctor.plan_version_pin_updates(tmp_path, {"sarj-standards": "5.16.1"})

    by_name = {update.path.name: update.contents for update in updates}
    launcher_command = BOOTSTRAP_COMMAND
    assert launcher_command in by_name[filename]
    assert launcher_command in by_name["lefthook.yml"]
    assert all("sarj-standards==" not in contents for contents in by_name.values())


def test_upgrade_gives_a_custom_standards_workflow_full_history_for_change_scoping(tmp_path: Path) -> None:
    workflow = tmp_path / ".github" / "workflows" / "standards.yml"
    workflow.parent.mkdir(parents=True)
    workflow.write_text(
        "steps:\n"
        "  - uses: actions/checkout@0123456789abcdef\n"
        "    with:\n"
        "      persist-credentials: false\n"
        f"  - run: {BOOTSTRAP_COMMAND} check --format github\n",
        encoding="utf-8",
    )

    updates = doctor.plan_version_pin_updates(tmp_path, {"sarj-standards": "6.1.3"})

    [updated] = [update.contents for update in updates if update.path == workflow]
    assert "      persist-credentials: false\n      fetch-depth: 0\n" in updated


@pytest.mark.parametrize("bootstrap_version", ["2.0.0", "2.0.3"])
def test_upgrade_rewrites_a_pinned_bootstrap_launcher_in_a_managed_workflow(
    tmp_path: Path, bootstrap_version: str
) -> None:
    workflow = tmp_path / ".github" / "workflows" / "standards.yml"
    workflow.parent.mkdir(parents=True)
    workflow.write_text(
        "steps:\n"
        "  - run: uvx --no-config --isolated --python 3.14 "
        f"--from sarj-standards-bootstrap=={bootstrap_version} code-standards check --format github\n",
        encoding="utf-8",
    )

    updates = doctor.plan_version_pin_updates(tmp_path, {"code-standards": "7.9.8"})

    [updated] = [update.contents for update in updates if update.path == workflow]
    assert BOOTSTRAP_COMMAND in updated
    assert "sarj-standards-bootstrap==" not in updated
    assert doctor.rewrite_version_pins(updated, {}).contents == updated


def test_canonical_bootstrap_launcher_is_one_idempotent_version_authority() -> None:
    command = launcher.repository_command("check")

    assert command == f"{BOOTSTRAP_COMMAND} check"
    assert "==" not in command
    assert doctor.rewrite_version_pins(command, {}).contents == command


@pytest.mark.parametrize(
    ("relative", "heading"),
    [
        ("typescript/.yarnrc.yml", "npmPreapprovedPackages"),
        ("pnpm-workspace.yaml", "minimumReleaseAgeExclude"),
    ],
)
def test_upgrade_advances_an_existing_package_age_preapproval_for_the_tested_plugin(
    tmp_path: Path,
    relative: str,
    heading: str,
) -> None:
    policy = tmp_path / relative
    policy.parent.mkdir(parents=True, exist_ok=True)
    policy.write_text(
        f'{heading}:\n  - "@sarj/eslint-plugin@15.9.0" # internal\n',
        encoding="utf-8",
    )

    updates = doctor.plan_version_pin_updates(tmp_path, {"@sarj/eslint-plugin": "15.10.0"})

    assert [update.path for update in updates] == [policy]
    approvals = manifest.typescript_age_gate_preapprovals()
    approvals["@sarj/eslint-plugin"] = "15.10.0"
    assert updates[0].packages == tuple(sorted(approvals))
    assert updates[0].contents == f"{heading}:\n" + "".join(
        f'  - "{name}@{version}"\n' for name, version in sorted(approvals.items())
    )


def test_upgrade_converges_npm_age_gate_package_exclusions_without_weakening_the_gate(tmp_path: Path) -> None:
    policy = tmp_path / ".npmrc"
    policy.write_text(
        "min-release-age=20160\nmin-release-age-exclude=unrelated,@sarj/eslint-plugin,@typescript-eslint/parser\n",
        encoding="utf-8",
    )

    [update] = doctor.plan_version_pin_updates(tmp_path, {"@sarj/eslint-plugin": "15.17.1"})

    assert "min-release-age=20160\n" in update.contents
    [exclude] = [line for line in update.contents.splitlines() if line.startswith("min-release-age-exclude=")]
    values = exclude.partition("=")[2].split(",")
    assert values[0] == "unrelated"
    assert set(values[1:]) == {"@typescript-eslint/parser", *manifest.typescript_age_gate_preapprovals()}
    assert doctor.rewrite_version_pins(update.contents, {"@sarj/eslint-plugin": "15.17.1"}).contents == update.contents


def test_upgrade_preserves_unrelated_yaml_preapprovals_and_is_idempotent(tmp_path: Path) -> None:
    policy = tmp_path / "pnpm-workspace.yaml"
    policy.write_text(
        "minimumReleaseAge: 20160\nminimumReleaseAgeStrict: true\nminimumReleaseAgeExclude:\n"
        '  - "unrelated@1.2.3" # retained\n  - "@sarj/eslint-plugin@15.10.0"\n',
        encoding="utf-8",
    )

    [update] = doctor.plan_version_pin_updates(tmp_path, {"@sarj/eslint-plugin": "15.17.1"})

    assert "minimumReleaseAge: 20160\nminimumReleaseAgeStrict: true\n" in update.contents
    assert '  - "unrelated@1.2.3" # retained\n' in update.contents
    assert "15.10.0" not in update.contents
    assert doctor.rewrite_version_pins(update.contents, {"@sarj/eslint-plugin": "15.17.1"}).contents == update.contents


def test_upgrade_keeps_a_root_comment_after_yaml_preapprovals(tmp_path: Path) -> None:
    policy = tmp_path / "pnpm-workspace.yaml"
    policy.write_text(
        "minimumReleaseAgeExclude:\n"
        '  - "@typescript-eslint/utils@8.67.0"\n'
        "\n"
        "# The next policy is independent of the age gate.\n"
        "peerDependencyRules:\n"
        "  allowedVersions: {}\n",
        encoding="utf-8",
    )

    [update] = doctor.plan_version_pin_updates(tmp_path, {"@sarj/eslint-plugin": "15.17.1"})

    comment = update.contents.index("# The next policy")
    assert update.contents.rfind('  - "', 0, comment) > 0
    assert update.contents[comment - 2 : comment] == "\n\n"


@pytest.mark.parametrize(
    ("filename", "heading"),
    [("pnpm-workspace.yaml", "minimumReleaseAgeExclude"), (".yarnrc.yml", "npmPreapprovedPackages")],
)
@pytest.mark.parametrize("field", ["dependencies", "devDependencies", "optionalDependencies", "peerDependencies"])
def test_upgrade_retains_authored_exact_alias_approvals(
    tmp_path: Path, filename: str, heading: str, field: str
) -> None:
    package = tmp_path / "package.json"
    original_package = json.dumps({field: {"retained-plugin": "npm:@sarj/eslint-plugin@18.3.1"}})
    package.write_text(original_package, encoding="utf-8")
    policy = tmp_path / filename
    retained = "  - '@sarj/eslint-plugin@18.3.1' # declaration owner\n"
    original = (
        f"minimumReleaseAge: 20160\n{heading}:\n{retained}"
        '  - "@sarj/eslint-plugin@17.1.0"\n  - "unrelated@1.2.3" # unchanged\n'
    )
    policy.write_text(original, encoding="utf-8")
    installed = {"@sarj/eslint-plugin": "19.2.0"}

    rewritten = doctor.rewrite_file_version_pins(tmp_path, policy, original, installed)

    assert retained in rewritten.contents
    assert "17.1.0" not in rewritten.contents
    assert '  - "@sarj/eslint-plugin@19.2.0"\n' in rewritten.contents
    assert '  - "unrelated@1.2.3" # unchanged\n' in rewritten.contents
    assert rewritten.contents.startswith("minimumReleaseAge: 20160\n")
    assert (
        doctor.rewrite_file_version_pins(tmp_path, policy, rewritten.contents, installed).contents == rewritten.contents
    )
    assert policy.read_text(encoding="utf-8") == original
    assert package.read_text(encoding="utf-8") == original_package


@pytest.mark.parametrize(
    "package_source",
    [
        "{",
        "[]",
        '{"devDependencies": []}',
        '{"devDependencies": {"retained-plugin": 123}}',
        '{"devDependencies": {"retained-plugin": "npm:@sarj/eslint-plugin@^18.3.1"}}',
        '{"devDependencies": {"retained-plugin": "npm:@sarj/eslint-plugin@latest"}}',
        '{"devDependencies": {"retained-plugin": "npm:@sarj/eslint-plugin"}}',
    ],
)
def test_upgrade_abstains_when_alias_approval_requirements_are_ambiguous(tmp_path: Path, package_source: str) -> None:
    package = tmp_path / "package.json"
    package.write_text(package_source, encoding="utf-8")
    policy = tmp_path / "pnpm-workspace.yaml"
    original = 'minimumReleaseAgeExclude:\n  - "@sarj/eslint-plugin@18.3.1" # retained\n'
    policy.write_text(original, encoding="utf-8")

    rewritten = doctor.rewrite_file_version_pins(tmp_path, policy, original, {"@sarj/eslint-plugin": "19.2.0"})

    assert rewritten.contents == original
    assert rewritten.packages == ()
    assert package.read_text(encoding="utf-8") == package_source
    assert policy.read_text(encoding="utf-8") == original


def test_upgrade_does_not_read_a_linked_alias_manifest(tmp_path: Path) -> None:
    target = tmp_path / "private-package.json"
    target.write_text('{"dependencies": {"retained": "npm:@sarj/eslint-plugin@18.3.1"}}', encoding="utf-8")
    package = tmp_path / "package.json"
    package.symlink_to(target)
    policy = tmp_path / "pnpm-workspace.yaml"
    original = 'minimumReleaseAgeExclude:\n  - "@sarj/eslint-plugin@18.3.1"\n'

    rewritten = doctor.rewrite_file_version_pins(tmp_path, policy, original, {"@sarj/eslint-plugin": "19.2.0"})

    assert rewritten.contents == original
    assert rewritten.packages == ()
    assert package.is_symlink()
    assert target.read_text(encoding="utf-8") == '{"dependencies": {"retained": "npm:@sarj/eslint-plugin@18.3.1"}}'


@pytest.mark.parametrize("alias", ["retained", "@sarj/eslint-plugin"])
def test_upgrade_does_not_create_an_alias_approval(tmp_path: Path, alias: str) -> None:
    (tmp_path / "package.json").write_text(
        json.dumps({"devDependencies": {alias: "npm:@sarj/eslint-plugin@18.3.1"}}), encoding="utf-8"
    )
    policy = tmp_path / "pnpm-workspace.yaml"
    original = 'minimumReleaseAgeExclude:\n  - "unrelated@1.2.3"\n'

    rewritten = doctor.rewrite_file_version_pins(tmp_path, policy, original, {"@sarj/eslint-plugin": "19.2.0"})

    assert "18.3.1" not in rewritten.contents
    assert '  - "unrelated@1.2.3"\n' in rewritten.contents


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_upgrade_preserves_formatter_quotes_and_comments_for_current_approvals(newline: str) -> None:
    current = manifest.typescript_age_gate_preapprovals()
    original = (
        "minimumReleaseAgeExclude:"
        + newline
        + "".join(f"  - '{name}@{version}' # reviewed approval{newline}" for name, version in sorted(current.items()))
    )

    rewritten = doctor.rewrite_version_pins(original, current)

    assert rewritten.contents == original
    assert rewritten.packages == ()


def test_upgrade_plan_keeps_alias_policy_and_primary_dependency_consistent(tmp_path: Path) -> None:
    package = tmp_path / "package.json"
    package.write_text(
        json.dumps(
            {"devDependencies": {"@sarj/eslint-plugin": "18.3.1", "retained": "npm:@sarj/eslint-plugin@18.3.1"}}
        ),
        encoding="utf-8",
    )
    policy = tmp_path / "pnpm-workspace.yaml"
    policy.write_text('minimumReleaseAgeExclude:\n  - "@sarj/eslint-plugin@18.3.1" # retained\n', encoding="utf-8")
    current = manifest.typescript_peers()["@sarj/eslint-plugin"]

    updates = {update.path: update.contents for update in doctor.plan_version_pin_updates(tmp_path)}

    assert f'"@sarj/eslint-plugin": "{current}"' in updates[package]
    assert '"retained": "npm:@sarj/eslint-plugin@18.3.1"' in updates[package]
    assert '  - "@sarj/eslint-plugin@18.3.1" # retained\n' in updates[policy]
    assert f'  - "@sarj/eslint-plugin@{current}"\n' in updates[policy]


def test_upgrade_ignores_unselected_ambiguous_mobile_roots(tmp_path: Path) -> None:
    _outdated_python_repo(tmp_path)
    for relative in ("mobile/first", "mobile/second"):
        project = tmp_path / relative
        project.mkdir(parents=True)
        (project / "Package.swift").write_text("// swift-tools-version: 6.2\n", encoding="utf-8")

    plan = upgrade.build_plan(tmp_path)

    assert not plan.scaffold_plan.errors
    assert not plan.ecosystems.swift
    assert plan.ecosystems.swift_root is None


def test_upgrade_does_not_require_mobile_runners_for_disabled_capabilities(tmp_path: Path) -> None:
    _outdated_python_repo(tmp_path)
    swift = tmp_path / "mobile/ios"
    swift.mkdir(parents=True)
    (swift / "Package.swift").write_text(
        "// swift-tools-version: 6.2\nlet package = Package(platforms: [.iOS(.v16)])\n",
        encoding="utf-8",
    )
    kotlin = tmp_path / "mobile/android"
    kotlin.mkdir(parents=True)
    (kotlin / "build.gradle.kts").write_text(
        'plugins { id("com.android.application") }\n',
        encoding="utf-8",
    )
    adopted = manifest.load(tmp_path)
    assert adopted is not None
    adopted = replace(adopted, swift_dest="mobile/ios", kotlin_dest="mobile/android")
    (tmp_path / manifest.MANIFEST_NAME).write_text(adopted.render(), encoding="utf-8")
    workflow = tmp_path / ".github/workflows/custom.yml"
    workflow.parent.mkdir(parents=True)
    workflow.write_text(
        "name: custom\non: [push]\njobs:\n  standards:\n    runs-on: ubuntu-latest\n"
        f"    steps:\n      - run: {BOOTSTRAP_COMMAND} check --trust-repository-code\n",
        encoding="utf-8",
    )

    plan = upgrade.build_plan(tmp_path)

    assert not plan.scaffold_plan.errors
    assert not plan.ecosystems.swift
    assert not plan.ecosystems.kotlin
    assert "runs-on: macos-15" not in scaffold.github_ci_workflow(
        tmp_path,
        ecosystems=plan.ecosystems,
    )


def test_upgrade_does_not_rewrite_the_plugin_outside_an_age_preapproval_section(tmp_path: Path) -> None:
    policy = tmp_path / ".yarnrc.yml"
    original = 'otherPackages:\n  - "@sarj/eslint-plugin@15.9.0"\n'
    policy.write_text(original, encoding="utf-8")

    updates = doctor.plan_version_pin_updates(tmp_path, {"@sarj/eslint-plugin": "15.10.0"})

    assert updates == ()
    assert policy.read_text(encoding="utf-8") == original


def test_upgrade_advances_exact_plugin_pins_in_nested_workspace_manifests(tmp_path: Path) -> None:
    package = tmp_path / "typescript" / "packages" / "client" / "package.json"
    package.parent.mkdir(parents=True)
    package.write_text(
        "{\n"
        '  "name": "client",\n'
        '  "dependencies": {"@sarj/eslint-plugin": "15.9.0"},\n'
        '  "devDependencies": {\n'
        '    "@sarj/eslint-plugin": "15.9.0",\n'
        '    "other": "1.0.0"\n'
        "  }\n"
        "}\n",
        encoding="utf-8",
    )

    updates = doctor.plan_version_pin_updates(tmp_path, {"@sarj/eslint-plugin": "15.10.1"})

    assert [(update.path, update.packages) for update in updates] == [(package, ("@sarj/eslint-plugin",))]
    assert updates[0].contents.count('"@sarj/eslint-plugin": "15.10.1"') == 2
    assert '"other": "1.0.0"' in updates[0].contents


def test_upgrade_preserves_workspace_plugin_ranges(tmp_path: Path) -> None:
    package = tmp_path / "typescript" / "packages" / "legacy" / "package.json"
    package.parent.mkdir(parents=True)
    original = '{"devDependencies":{"@sarj/eslint-plugin":"^15.9.0"}}\n'
    package.write_text(original, encoding="utf-8")

    updates = doctor.plan_version_pin_updates(tmp_path, {"@sarj/eslint-plugin": "15.10.1"})

    assert updates == ()
    assert package.read_text(encoding="utf-8") == original


def test_upgrade_composes_package_pins_with_peer_scaffolding(tmp_path: Path) -> None:
    adopted = manifest.Manifest("0.0.1", ("typescript",), ".", ".", hook_manager="none")
    (tmp_path / manifest.MANIFEST_NAME).write_text(adopted.render(), encoding="utf-8")
    package = tmp_path / "package.json"
    current = manifest.typescript_peers()["@sarj/eslint-plugin"]
    old = f"{current.split('.')[0]}.0.0"
    package.write_text(
        json.dumps(
            {
                "name": "consumer",
                "dependencies": {"@sarj/eslint-plugin": old, "application": "1.2.3"},
                "devDependencies": {"@sarj/eslint-plugin": old, "test-tool": "4.5.6"},
                "scripts": {"custom": "keep this"},
            }
        ),
        encoding="utf-8",
    )

    plan = upgrade.build_plan(tmp_path)
    assert package in {path for path, _contents in plan.scaffold_plan.writes}
    assert upgrade.apply(plan, install=False) == 0

    updated = package.read_text(encoding="utf-8")
    data = manifest.as_table(parse_json(updated))
    assert manifest.table_field(data, "dependencies") == {"@sarj/eslint-plugin": current, "application": "1.2.3"}
    dev_dependencies = manifest.table_field(data, "devDependencies")
    assert "@sarj/eslint-plugin" not in dev_dependencies
    assert dev_dependencies["test-tool"] == "4.5.6"
    assert manifest.table_field(data, "scripts") == {
        "custom": "keep this",
        "lint": "code-standards check --trust-repository-code",
        "format": "oxfmt",
        "format:check": "oxfmt --check",
    }
    assert package not in {update.path for update in doctor.plan_version_pin_updates(tmp_path)}
    assert upgrade.apply(upgrade.build_plan(tmp_path), install=False) == 0
    assert package.read_text(encoding="utf-8") == updated


def test_upgrade_refreshes_a_secondary_javascript_lock_after_rewriting_its_pin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _outdated_python_repo(tmp_path)
    secondary = tmp_path / "secondary-app"
    secondary.mkdir()
    (secondary / "package.json").write_text(
        '{"devDependencies":{"@sarj/eslint-plugin":"0.0.1"}}\n',
        encoding="utf-8",
    )
    lockfile = secondary / "package-lock.json"
    lockfile.write_text('{"lockfileVersion":3}\n', encoding="utf-8")
    commands: list[lifecycle.Command] = []

    def execute(planned: Iterable[lifecycle.Command]) -> int:
        commands.extend(planned)
        lockfile.write_text('{"lockfileVersion":3,"fresh":true}\n', encoding="utf-8")
        return 0

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- upgrade orchestration and failure interception is the behavior under test.
        lifecycle, "execute", execute
    )

    plan = upgrade.build_plan(tmp_path)
    assert plan.javascript_install_roots == (secondary,)
    assert plan.javascript_lockfiles == (lockfile,)
    assert upgrade.apply(plan) == 0

    [lock_command] = [command for command in commands if command.label == "JavaScript lockfile"]
    assert lock_command.cwd == secondary
    assert tuple(lock_command.argv) == ("npm", "install", "--ignore-scripts", "--no-audit", "--no-fund")
    assert lockfile.read_text(encoding="utf-8") == '{"lockfileVersion":3,"fresh":true}\n'


def test_upgrade_migrates_make_variable_launcher_to_the_repository_launcher(tmp_path: Path) -> None:
    _outdated_python_repo(tmp_path)
    makefile = tmp_path / "Makefile"
    original = (
        "STANDARDS_VERSION := 5.14.1\n"
        "STANDARDS_RUN := uvx --isolated --python 3.14 --from 'sarj-standards==$(STANDARDS_VERSION)'\n"
        ".PHONY: sync-standards check-standards-sync print-standards-version\n\n"
        "sync-standards:\n"
        "\t$(STANDARDS_RUN) sarj-standards --root . update\n\n"
        "check-standards-sync:\n"
        "\t$(STANDARDS_RUN) sarj-standards --root . update --check --offline --no-install\n\n"
        "print-standards-version:\n"
        "\t@printf '%s\\n' '$(STANDARDS_VERSION)'\n"
    )
    makefile.write_text(original, encoding="utf-8")

    updates = doctor.plan_version_pin_updates(tmp_path, {"sarj-standards": "5.16.4"})

    [updated] = [update.contents for update in updates if update.path == makefile]
    launcher_command = BOOTSTRAP_COMMAND
    assert f"STANDARDS_VERSION := $(shell {launcher_command} --version)" in updated
    assert "STANDARDS_RUN" not in updated
    assert f"\t{launcher_command} update" in updated
    assert f"\t{launcher_command} update --check --offline --no-install" in updated
    assert f"\t@{launcher_command} --version" in updated
    assert "sarj-standards==" not in updated
    assert updated.count("\n") == original.count("\n")


def test_upgrade_preserves_dynamic_make_version_consumers(tmp_path: Path) -> None:
    _outdated_python_repo(tmp_path)
    makefile = tmp_path / "Makefile"
    original = (
        "STANDARDS_VERSION := 5.14.1\n"
        "STANDARDS_RUN := uvx --isolated --python 3.14 --from 'sarj-standards==$(STANDARDS_VERSION)'\n"
        "sync-standards:\n"
        "\t$(STANDARDS_RUN) sarj-standards --root . update\n"
        "custom:\n"
        "\t@echo $(STANDARDS_VERSION)\n"
    )
    makefile.write_text(original, encoding="utf-8")

    updates = doctor.plan_version_pin_updates(tmp_path, {"sarj-standards": "5.16.4"})

    [updated] = [update.contents for update in updates if update.path == makefile]
    launcher_command = BOOTSTRAP_COMMAND
    assert f"STANDARDS_VERSION := $(shell {launcher_command} --version)" in updated
    assert f"\t{launcher_command} update" in updated
    assert "\t@echo $(STANDARDS_VERSION)" in updated
    assert "STANDARDS_RUN" not in updated


def test_upgrade_migrates_python_argv_launcher_in_scripts(tmp_path: Path) -> None:
    _outdated_python_repo(tmp_path)
    script = tmp_path / "scripts" / "check-files.py"
    script.parent.mkdir()
    script.write_text(
        "COMMAND = (\n"
        '    "uvx",\n'
        '    "--isolated",\n'
        '    "--python",\n'
        '    "3.14",\n'
        '    "--from",\n'
        '    "sarj-standards==5.14.1",\n'
        '    "sarj-standards",\n'
        '    "--root",\n'
        '    ".",\n'
        '    "check",\n'
        ")\n",
        encoding="utf-8",
    )

    updates = doctor.plan_version_pin_updates(tmp_path, {"sarj-standards": "5.16.4"})

    [updated] = [update.contents for update in updates if update.path == script]
    assert '    "uvx",\n' in updated
    assert '    "--from",\n' in updated
    assert '    "sarj-standards-bootstrap",\n' in updated
    assert '    "code-standards",\n' in updated
    assert '    "check",\n' in updated
    assert "sarj-standards==" not in updated


def test_upgrade_migrates_quoted_package_script_and_removes_duplicate_update_target(tmp_path: Path) -> None:
    _outdated_python_repo(tmp_path)
    package = tmp_path / "package.json"
    package.write_text(
        '{"scripts":{'
        '"lint:sarj":"uvx --isolated --python 3.14 --from \'sarj-standards==5.14.1\' '
        'sarj-standards --root . check --trust-repository-code",'
        '"standards:sync":"uvx --isolated --python 3.14 --from \'sarj-standards==5.14.1\' '
        'sarj-standards --root . update --to 5.8.4 --offline --no-install"'
        "}}\n",
        encoding="utf-8",
    )

    updates = doctor.plan_version_pin_updates(tmp_path, {"sarj-standards": "5.16.4"})

    [updated] = [update.contents for update in updates if update.path == package]
    launcher_command = BOOTSTRAP_COMMAND
    assert f"{launcher_command} check --trust-repository-code" in updated
    assert f"{launcher_command} update --offline --no-install" in updated
    assert "sarj-standards==" not in updated
    assert "--to 5.8.4" not in updated


def test_upgrade_keeps_knip_unchanged_when_bootstrap_also_uses_uvx(tmp_path: Path) -> None:
    _outdated_python_repo(tmp_path)
    package = tmp_path / "package.json"
    package.write_text(
        '{"scripts":{"lint:sarj":"uvx --isolated --python 3.14 --from '
        "'sarj-standards==5.14.1' sarj-standards check" + '"}}\n',
        encoding="utf-8",
    )
    knip = tmp_path / "knip.json"
    original = '{\n  "ignoreBinaries": ["uvx"]\n}\n'
    knip.write_text(original, encoding="utf-8")

    updates = doctor.plan_version_pin_updates(tmp_path, {"sarj-standards": "5.16.5"})

    assert all(update.path != knip for update in updates)
    assert knip.read_text(encoding="utf-8") == original


def test_upgrade_does_not_touch_knip_without_a_repository_launcher_migration(tmp_path: Path) -> None:
    _outdated_python_repo(tmp_path)
    knip = tmp_path / "knip.json"
    original = '{\n  "ignoreBinaries": ["uvx"]\n}\n'
    knip.write_text(original, encoding="utf-8")

    updates = doctor.plan_version_pin_updates(tmp_path, {"sarj-standards": "5.16.5"})

    assert all(update.path != knip for update in updates)
    assert knip.read_text(encoding="utf-8") == original


def test_upgrade_does_not_duplicate_existing_knip_uv_ignore(tmp_path: Path) -> None:
    _outdated_python_repo(tmp_path)
    package = tmp_path / "package.json"
    package.write_text(
        '{"scripts":{"lint:sarj":"uvx --isolated --python 3.14 --from '
        "'sarj-standards==5.14.1' sarj-standards check" + '"}}\n',
        encoding="utf-8",
    )
    knip = tmp_path / "knip.json"
    original = '{\n  "ignoreBinaries": ["uv", "uvx", "node"]\n}\n'
    knip.write_text(original, encoding="utf-8")

    updates = doctor.plan_version_pin_updates(tmp_path, {"sarj-standards": "5.16.5"})

    assert all(update.path != knip for update in updates)
    assert knip.read_text(encoding="utf-8") == original


def test_upgrade_rejects_a_manifest_newer_than_the_executing_bundle_without_writes(tmp_path: Path) -> None:
    _outdated_python_repo(tmp_path)
    path = tmp_path / manifest.MANIFEST_NAME
    path.write_text(path.read_text().replace('bundle = "0.0.1"', 'bundle = "9999.0"'))
    before = {candidate: candidate.read_bytes() for candidate in tmp_path.iterdir() if candidate.is_file()}

    with pytest.raises(ValueError, match=r"newer standards 9999\.0"):
        upgrade.build_plan(tmp_path)
    assert {candidate: candidate.read_bytes() for candidate in tmp_path.iterdir() if candidate.is_file()} == before


def test_upgrade_apply_rejects_a_forged_newer_plan_without_writes(tmp_path: Path) -> None:
    _outdated_python_repo(tmp_path)
    plan = upgrade.build_plan(tmp_path)
    newer = replace(plan, adopted=replace(plan.adopted, version="9999.0"))
    before = {candidate: candidate.read_bytes() for candidate in tmp_path.iterdir() if candidate.is_file()}

    assert upgrade.apply(newer, install=False) == 2
    assert {candidate: candidate.read_bytes() for candidate in tmp_path.iterdir() if candidate.is_file()} == before


def test_upgrade_installs_only_ecosystems_adopted_by_the_manifest(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "app"\nversion = "0.1.0"\n')
    (tmp_path / "package.json").write_text('{"name":"web","private":true}\n')
    adopted = manifest.Manifest(
        version="0.0.1",
        configs=("markdownlint",),
        python_dest=".",
        typescript_dest=".",
    )
    (tmp_path / manifest.MANIFEST_NAME).write_text(adopted.render())
    (tmp_path / ".markdownlint.yaml").write_text("stale\n")

    plan = upgrade.build_plan(tmp_path)

    assert not plan.ecosystems.python
    assert not plan.ecosystems.typescript
    assert plan.ecosystems.python_root is None
    assert plan.ecosystems.typescript_install_root is None
    precommit = next(contents for path, contents in plan.scaffold_plan.writes if path.name == ".pre-commit-config.yaml")
    assert BOOTSTRAP_COMMAND in precommit
    assert "uv run --frozen sarj-standards" not in precommit


@dataclass(frozen=True)
class _IndependentJavaScriptProjects:
    deploy: Path
    docs: Path


def _independent_javascript_projects(root: Path) -> _IndependentJavaScriptProjects:
    projects = _IndependentJavaScriptProjects(root / ".github/deploy", root / "apps/docs")
    for project in (projects.deploy, projects.docs):
        project.mkdir(parents=True)
        (project / "package.json").write_text('{"name":"fixture","private":true}\n')
    return projects


def test_update_preserves_disabled_typescript_with_independent_projects(tmp_path: Path) -> None:
    _outdated_python_repo(tmp_path)
    projects = _independent_javascript_projects(tmp_path)
    originals = {
        project / "package.json": parse_json((project / "package.json").read_text())
        for project in (projects.deploy, projects.docs)
    }
    adopted = manifest.Manifest(
        version="0.0.1", configs=("ruff",), python_dest=".", typescript_dest="apps/docs", hook_manager="none"
    )
    (tmp_path / manifest.MANIFEST_NAME).write_text(adopted.render())

    assert _main(["update", "--offline", "--no-install", str(tmp_path)]) == 0
    assert _main(["update", "--check", "--offline", "--no-install", str(tmp_path)]) == 0

    current = manifest.load(tmp_path)
    assert current is not None
    assert current.configs == ("ruff",)
    assert current.typescript_dest == "apps/docs"
    plan = upgrade.build_plan(tmp_path)
    assert not plan.ecosystems.typescript
    assert not plan.scaffold_plan.ecosystems.typescript
    assert plan.javascript_install_roots == ()
    assert {path: parse_json(path.read_text()) for path in originals} == originals
    assert all(set(project.iterdir()) == {project / "package.json"} for project in (projects.deploy, projects.docs))


def test_update_uses_enabled_explicit_typescript_destination_with_independent_projects(tmp_path: Path) -> None:
    projects = _independent_javascript_projects(tmp_path)
    adopted = manifest.Manifest(
        version="0.0.1", configs=("typescript",), python_dest=".", typescript_dest="apps/docs", hook_manager="none"
    )
    (tmp_path / manifest.MANIFEST_NAME).write_text(adopted.render())

    plan = upgrade.build_plan(tmp_path)

    assert plan.ecosystems.typescript_root == projects.docs
    assert plan.scaffold_plan.ecosystems.typescript_root == projects.docs
    assert not plan.scaffold_plan.errors
    assert any(target == projects.docs / "oxlint.strict.mts" for _source, target in plan.config_writes)
    assert all(not target.is_relative_to(projects.deploy) for _source, target in plan.config_writes)


def test_disabled_typescript_upgrade_still_refreshes_existing_owned_package_pins(tmp_path: Path) -> None:
    _outdated_python_repo(tmp_path)
    projects = _independent_javascript_projects(tmp_path)
    original_deploy = parse_json((projects.deploy / "package.json").read_text())
    package = projects.docs / "package.json"
    package.write_text('{"name":"docs","devDependencies":{"@sarj/eslint-plugin":"15.17.0"}}\n')
    adopted = manifest.Manifest(
        version="0.0.1", configs=("ruff",), python_dest=".", typescript_dest="apps/docs", hook_manager="none"
    )
    (tmp_path / manifest.MANIFEST_NAME).write_text(adopted.render())

    plan = upgrade.build_plan(tmp_path)

    assert not plan.ecosystems.typescript
    assert upgrade.apply(plan, install=False) == 0
    updated = manifest.as_table(parse_json(package.read_text()))
    dependencies = manifest.table_field(updated, "devDependencies")
    assert dependencies["@sarj/eslint-plugin"] == manifest.typescript_peers()["@sarj/eslint-plugin"]
    assert parse_json((projects.deploy / "package.json").read_text()) == original_deploy
    assert not (projects.docs / "eslint.strict.mjs").exists()
    assert not (projects.deploy / "eslint.strict.mjs").exists()


def test_fresh_setup_still_rejects_ambiguous_typescript_projects(tmp_path: Path) -> None:
    _independent_javascript_projects(tmp_path)

    plan = scaffold.build_plan(tmp_path, force=False, hook_manager="none")

    assert any("multiple independent TypeScript roots" in error for error in plan.errors)
    assert not (tmp_path / manifest.MANIFEST_NAME).exists()


def test_upgrade_repairs_configs_without_requiring_a_consumer_bundle(tmp_path: Path) -> None:
    _outdated_python_repo(tmp_path)

    status = upgrade.apply(upgrade.build_plan(tmp_path), install=False)

    assert status == 0
    manifest_text = (tmp_path / manifest.MANIFEST_NAME).read_text(encoding="utf-8")
    assert f'bundle = "{manifest.adopted_version()}"' in manifest_text
    assert "[consumer]\nkeep = true" in manifest_text
    assert {finding.id for finding in doctor.diagnose(tmp_path) if finding.level is doctor.Level.DRIFT} == set()


def test_legacy_upgrade_detects_and_persists_lefthook_manager(tmp_path: Path) -> None:
    _outdated_python_repo(tmp_path)
    manifest_path = tmp_path / manifest.MANIFEST_NAME
    text = manifest_path.read_text(encoding="utf-8")
    text = text.replace('\n[hooks]\nmanager = "pre-commit"\n', "\n")
    manifest_path.write_text(text, encoding="utf-8")
    (tmp_path / "lefthook.yml").write_text(
        "pre-commit:\n  commands:\n    standards:\n      run: sarj-standards check --staged\n", encoding="utf-8"
    )

    plan = upgrade.build_plan(tmp_path)

    assert plan.adopted.hook_manager == "lefthook"
    assert '[hooks]\nmanager = "lefthook"' in plan.manifest_text


def test_upgrade_repairs_preexisting_replacement_ruff_policy(tmp_path: Path) -> None:
    _outdated_python_repo(tmp_path)
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(
        '[project]\nname = "app"\nversion = "0.1.0"\nrequires-python = ">=3.14"\n\n'
        '[tool.ruff]\nextend = ".ruff-strict.toml"\n\n'
        '[tool.ruff.lint]\nselect = ["ALL"]\nignore = ["D"]\n',
        encoding="utf-8",
    )

    plan = upgrade.build_plan(tmp_path)

    assert "repair adoption wiring" in upgrade.render(plan.changes)
    assert upgrade.apply(plan, install=False) == 0
    updated = pyproject.read_text(encoding="utf-8")
    assert 'extend-select = ["ALL"]' in updated
    assert 'extend-ignore = ["D"]' in updated


def test_upgrade_rejects_a_stale_plan_without_clobbering_late_user_edits(tmp_path: Path) -> None:
    _outdated_python_repo(tmp_path)
    plan = upgrade.build_plan(tmp_path)
    path = tmp_path / manifest.MANIFEST_NAME
    late = f"{path.read_text(encoding='utf-8')}\n[late_user_edit]\nkeep = true\n"
    path.write_text(late, encoding="utf-8")

    assert upgrade.apply(plan, install=False) == 2
    assert path.read_text(encoding="utf-8") == late


def test_upgrade_no_install_skips_dependency_install(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _outdated_python_repo(tmp_path)
    install_values: list[bool] = []

    def apply_without_side_effects(
        _plan: upgrade.UpgradePlan, *, install: bool = True, preserve_baselines: bool = False
    ) -> int:
        assert not preserve_baselines
        install_values.append(install)
        return 0

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- upgrade orchestration and failure interception is the behavior under test.
        upgrade, "apply", apply_without_side_effects
    )

    assert _main(["upgrade", "--offline", "--no-install", "--dest", str(tmp_path)]) == 0
    assert install_values == [False]


def test_upgrade_no_install_keeps_valid_config_with_pending_dependency_drift(tmp_path: Path) -> None:
    _outdated_python_repo(tmp_path)
    _add_legacy_in_project_tool(tmp_path)

    status = _main(["update", "--offline", "--no-install", str(tmp_path)])

    assert status == 0
    assert f'bundle = "{manifest.adopted_version()}"' in (tmp_path / manifest.MANIFEST_NAME).read_text(encoding="utf-8")
    pending = upgrade.pending_install_findings(tmp_path)
    assert {finding.id for finding in pending} == {"doctor.python.legacy-in-project-tool"}


def test_update_migrates_a_legacy_manifest_before_applying(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "fixture"\nversion = "0.0.0"\nrequires-python = ">=3.14"\n',
        encoding="utf-8",
    )
    (tmp_path / manifest.MANIFEST_NAME).write_text(
        'version = "0.42.0"\nconfigs = ["ruff"]\n\n[dest]\npython = "."\ntypescript = "."\n',
        encoding="utf-8",
    )
    source = tmp_path / "service.ts"
    source.write_text(
        "// eslint-disable-next-line @sarj/prefer-string-literal-union\nexport const value = 1;\n",
        encoding="utf-8",
    )

    status = _main(["update", "--offline", "--no-install", str(tmp_path)])

    output = capsys.readouterr().out
    assert status == 0
    assert "migrated: legacy adoption manifest" in output
    assert manifest.load(tmp_path) is not None
    assert source.read_text(encoding="utf-8") == "export const value = 1;\n"


@pytest.mark.parametrize(
    ("relative", "initial_policy", "versioned"),
    [
        (
            ".npmrc",
            "min-release-age=20160\nmin-release-age-exclude=@sarj/eslint-plugin\n",
            False,
        ),
        (
            "pnpm-workspace.yaml",
            'minimumReleaseAge: 20160\nminimumReleaseAgeExclude:\n  - "@sarj/eslint-plugin@15.9.0"\n',
            True,
        ),
        (
            ".yarnrc.yml",
            'npmMinimalAgeGate: 20160\nnpmPreapprovedPackages:\n  - "@sarj/eslint-plugin@15.9.0"\n',
            True,
        ),
    ],
)
def test_update_migrates_legacy_wiring_before_the_single_dependency_install(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    relative: str,
    initial_policy: str,
    versioned: bool,
) -> None:
    (tmp_path / "package.json").write_text(
        '{"name":"fixture","private":true,"devDependencies":{"@sarj/eslint-plugin":"15.9.0"}}\n',
        encoding="utf-8",
    )
    (tmp_path / "package-lock.json").write_text('{"lockfileVersion":3}\n', encoding="utf-8")
    policy = tmp_path / relative
    policy.write_text(initial_policy, encoding="utf-8")
    (tmp_path / manifest.MANIFEST_NAME).write_text(
        'version = "0.42.0"\nconfigs = ["eslint"]\n\n[dest]\npython = "."\ntypescript = "."\n',
        encoding="utf-8",
    )
    observed_policies: list[str] = []

    def execute_after_rewrites(_commands: Iterable[lifecycle.Command]) -> int:
        observed_policies.append(policy.read_text(encoding="utf-8"))
        return 0

    monkeypatch.setenv("SARJ_STANDARDS_BOOTSTRAPPED", "1")
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- upgrade orchestration and failure interception is the behavior under test.
        lifecycle, "execute", execute_after_rewrites
    )

    status = _main(["update", str(tmp_path)])

    assert status == 0
    assert len(observed_policies) == 1
    [rewritten] = observed_policies
    approvals = manifest.typescript_age_gate_preapprovals()
    if versioned:
        assert all(f'"{name}@{version}"' in rewritten for name, version in approvals.items())
    else:
        exclusions = next(line for line in rewritten.splitlines() if line.startswith("min-release-age-exclude="))
        assert set(exclusions.partition("=")[2].split(",")) == set(approvals)


def test_update_installs_once_after_a_no_drift_legacy_migration(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    package = tmp_path / "package.json"
    package.write_text(
        '{"name":"fixture","private":true,"devDependencies":{"@sarj/eslint-plugin":"15.9.0"}}\n',
        encoding="utf-8",
    )
    (tmp_path / "package-lock.json").write_text('{"lockfileVersion":3}\n', encoding="utf-8")
    (tmp_path / manifest.MANIFEST_NAME).write_text(
        'version = "0.42.0"\nconfigs = ["eslint"]\n\n[dest]\npython = "."\ntypescript = "."\n',
        encoding="utf-8",
    )
    observed_packages: list[str] = []

    def execute_after_migration(_commands: Iterable[lifecycle.Command]) -> int:
        observed_packages.append(package.read_text(encoding="utf-8"))
        return 0

    monkeypatch.setenv("SARJ_STANDARDS_BOOTSTRAPPED", "1")
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- upgrade orchestration and failure interception is the behavior under test.
        lifecycle, "execute", execute_after_migration
    )

    status = _main(["update", str(tmp_path)])

    assert status == 0
    assert len(observed_packages) == 1
    assert manifest.typescript_peers()["@sarj/eslint-plugin"] in observed_packages[0]


def test_update_blocks_untranslated_nested_eslint_during_schema_migration(tmp_path: Path) -> None:
    selected = tmp_path / "apps" / "dashboard"
    selected.mkdir(parents=True)
    (selected / "package.json").write_text('{"name":"dashboard"}\n', encoding="utf-8")
    (selected / "eslint.config.mjs").write_text(
        'import strict from "./eslint.strict.mjs";\nexport default strict;\n',
        encoding="utf-8",
    )
    nested = selected / "packages" / "legacy"
    nested.mkdir(parents=True)
    (nested / "package.json").write_text('{"name":"independent"}\n', encoding="utf-8")
    nested_config = nested / "eslint.config.mjs"
    original_nested = "export default makeIndependentPolicy();\n"
    nested_config.write_text(original_nested, encoding="utf-8")
    (tmp_path / "package.json").write_text('{"name":"workspace","private":true}\n', encoding="utf-8")
    (tmp_path / "package-lock.json").write_text('{"lockfileVersion":3}\n', encoding="utf-8")
    (tmp_path / manifest.MANIFEST_NAME).write_text(
        'bundle = "7.5.4"\nprofile = "standard"\nrule_profile = "all"\nschema = 3\n\n'
        "[capabilities]\ndisable = []\n\n[artifacts]\ndurable = []\n\n"
        '[dest]\npython = "."\ntypescript = "apps/dashboard"\n\n[hooks]\nmanager = "none"\n',
        encoding="utf-8",
    )

    before = (tmp_path / manifest.MANIFEST_NAME).read_bytes()
    status = _main(["update", "--offline", "--no-install", str(tmp_path)])

    assert status == 2
    assert (tmp_path / manifest.MANIFEST_NAME).read_bytes() == before
    assert nested_config.read_text(encoding="utf-8") == original_nested


def test_update_refuses_to_discard_a_legacy_python_baseline(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "fixture"\nversion = "0.0.0"\n',
        encoding="utf-8",
    )
    baseline = tmp_path / "python-baseline.json"
    baseline.write_text('{"service.py":{"SARJ012":1}}\n', encoding="utf-8")
    manifest_path = tmp_path / manifest.MANIFEST_NAME
    manifest_path.write_text(
        'version = "0.42.0"\nconfigs = ["ruff"]\n\n'
        '[dest]\npython = "."\ntypescript = "."\n\n'
        '[gradual]\npython_baseline = "python-baseline.json"\n',
        encoding="utf-8",
    )
    before = manifest_path.read_bytes()

    status = _main(["update", "--offline", "--no-install", str(tmp_path)])

    assert status == 2
    assert "cannot losslessly migrate legacy [gradual].python_baseline" in capsys.readouterr().err
    assert manifest_path.read_bytes() == before
    assert baseline.read_text(encoding="utf-8") == '{"service.py":{"SARJ012":1}}\n'


@pytest.mark.parametrize("mode", ["--check", "--preserve-baselines"])
def test_update_check_explains_the_safe_legacy_migration(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], mode: str
) -> None:
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "fixture"\nversion = "0.0.0"\n',
        encoding="utf-8",
    )
    (tmp_path / manifest.MANIFEST_NAME).write_text(
        'version = "0.42.0"\nconfigs = ["ruff"]\n\n[dest]\npython = "."\ntypescript = "."\n',
        encoding="utf-8",
    )

    before = {path: path.read_bytes() for path in tmp_path.iterdir() if path.is_file()}
    status = _main(["update", "--offline", mode, "--no-install", str(tmp_path)])

    error = capsys.readouterr().err
    assert status == 2
    assert "code-standards doctor --repair --no-install" in error
    assert {path: path.read_bytes() for path in tmp_path.iterdir() if path.is_file()} == before


@pytest.mark.parametrize("check", [False, True])
def test_update_rejects_invalid_repository_configuration(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    check: bool,
) -> None:
    _outdated_python_repo(tmp_path)
    (tmp_path / "package.json").write_text("", encoding="utf-8")
    arguments = ["update", "--offline", "--no-install", str(tmp_path)]
    if check:
        arguments.insert(2, "--check")

    status = _main(arguments)

    error = capsys.readouterr().err
    assert status == 2
    assert "doctor.package-json.invalid" in error


@pytest.mark.parametrize("invalid", [False, True])
def test_update_preview_reuses_the_plans_diagnosis_and_preserves_invalid_blockers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], *, invalid: bool
) -> None:
    _outdated_python_repo(tmp_path)
    if invalid:
        (tmp_path / "package.json").write_text("", encoding="utf-8")
    original = doctor.diagnose
    observed: list[Path] = []

    def diagnose(root: Path) -> list[doctor.Finding]:
        observed.append(root)
        return original(root)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- observe the real diagnosis at the complete CLI boundary
        doctor, "diagnose", diagnose
    )

    status = _main(["update", "--offline", "--check", str(tmp_path)])

    assert observed == [tmp_path.resolve()]
    assert status == (2 if invalid else 1)
    if invalid:
        assert "doctor.package-json.invalid" in capsys.readouterr().err


def test_upgrade_plan_retains_findings_without_changing_the_drift_contract(tmp_path: Path) -> None:
    _outdated_python_repo(tmp_path)

    plan = upgrade.build_plan(tmp_path)

    assert plan.preflight_findings
    assert plan.preexisting_drift == frozenset(
        (finding.id, finding.where) for finding in plan.preflight_findings if finding.level is doctor.Level.DRIFT
    )


def test_current_no_install_update_reports_selected_native_install_work(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _outdated_python_repo(tmp_path)
    assert upgrade.apply(upgrade.build_plan(tmp_path), install=False) == 0
    capsys.readouterr()

    status = _main(["update", "--offline", "--no-install", str(tmp_path)])

    output = capsys.readouterr().out
    assert status == 0
    assert output.startswith("current:")
    assert "setup is incomplete (1 setup command(s) skipped;" in output
    assert "mise --no-config --no-env --no-hooks install" in output
    assert "aqua:rhysd/actionlint@1.7.12" in output
    assert "uv sync" not in output


def test_upgrade_no_install_explains_incomplete_setup_and_next_command(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _outdated_python_repo(tmp_path)
    _add_legacy_in_project_tool(tmp_path)

    status = _main(["upgrade", "--offline", "--no-install", "--dest", str(tmp_path)])

    output = capsys.readouterr().out
    assert status == 0
    assert "updated configuration:" in output
    assert "setup is incomplete" in output
    assert "pending: doctor.python.legacy-in-project-tool" in output
    assert "the isolated launcher owns the tool runtime" in output
    assert "then `code-standards doctor`" in output
    assert "upgraded:" not in output


def test_update_no_install_prints_a_clean_typescript_lock_command(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "package.json").write_text('{"name":"web"}\n', encoding="utf-8")
    assert _main(["init", "--dest", str(tmp_path), "--no-install"]) == 0
    capsys.readouterr()

    status = _main(["update", "--offline", "--no-install", str(tmp_path)])

    output = capsys.readouterr().out
    assert status == 0
    assert "setup is incomplete (2 setup command(s) skipped; 0 finding(s) pending)" in output
    assert "npm install --ignore-scripts --no-audit --no-fund" in output


def test_offline_update_never_executes_install_commands(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    (tmp_path / "package.json").write_text('{"name":"web"}\n', encoding="utf-8")
    assert _main(["setup", "--dest", str(tmp_path), "--no-install"]) == 0
    capsys.readouterr()

    def forbidden(_commands: Iterable[lifecycle.Command]) -> int:
        pytest.fail("offline update attempted to execute an installer")

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- upgrade orchestration and failure interception is the behavior under test.
        lifecycle, "execute", forbidden
    )

    assert _main(["update", "--offline", str(tmp_path)]) == 0
    assert "npm install --ignore-scripts --no-audit --no-fund" in capsys.readouterr().out


def test_upgrade_with_install_still_rolls_back_dependency_drift(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _outdated_python_repo(tmp_path)
    plan = upgrade.build_plan(tmp_path)
    before = {path: path.read_bytes() for path in tmp_path.iterdir() if path.is_file()}
    finding = doctor.Finding(
        doctor.Level.DRIFT,
        "pyproject.toml",
        "forced missing dependency",
        "doctor.python.legacy-in-project-tool",
    )

    def execute(_commands: Iterable[lifecycle.Command]) -> int:
        return 0

    def diagnose(_root: Path) -> list[doctor.Finding]:
        return [finding]

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- upgrade orchestration and failure interception is the behavior under test.
        upgrade.lifecycle, "execute", execute
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- upgrade orchestration and failure interception is the behavior under test.
        doctor, "diagnose", diagnose
    )

    assert upgrade.apply(plan, install=True) == 1
    assert {path: path.read_bytes() for path in tmp_path.iterdir() if path.is_file()} == before


def test_upgrade_no_install_rolls_back_when_dependency_and_configuration_drift_remain(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _outdated_python_repo(tmp_path)
    plan = upgrade.build_plan(tmp_path)
    before = {path: path.read_bytes() for path in tmp_path.iterdir() if path.is_file()}
    findings = [
        doctor.Finding(
            doctor.Level.DRIFT,
            "pyproject.toml",
            "forced missing dependency",
            "doctor.python.legacy-in-project-tool",
        ),
        doctor.Finding(doctor.Level.DRIFT, "oxlint.config.mts", "forced broken wiring", "doctor.typescript.wiring"),
    ]

    def diagnose(_root: Path) -> list[doctor.Finding]:
        return findings

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- upgrade orchestration and failure interception is the behavior under test.
        doctor, "diagnose", diagnose
    )

    assert upgrade.apply(plan, install=False) == 1
    assert {path: path.read_bytes() for path in tmp_path.iterdir() if path.is_file()} == before


@pytest.mark.parametrize(
    "finding_id",
    [
        "doctor.typescript.shadowed-config",
        "doctor.precommit.rev",
        "doctor.pyright.deprecated",
        "doctor.ruff.authority",
    ],
)
def test_current_bundle_repairs_keep_and_report_manual_debt(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str], finding_id: str
) -> None:
    _outdated_python_repo(tmp_path)
    assert upgrade.apply(upgrade.build_plan(tmp_path), install=False) == 0
    plan = upgrade.build_plan(tmp_path)
    finding = doctor.Finding(doctor.Level.DRIFT, "consumer.file", "manual migration remains", finding_id)

    def diagnosed(_root: Path) -> list[doctor.Finding]:
        return [finding]

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- upgrade orchestration and failure interception is the behavior under test.
        doctor, "diagnose", diagnosed
    )

    assert upgrade.apply(plan, install=False) == 0
    capsys.readouterr()

    assert _main(["update", "--offline", "--no-install", str(tmp_path)]) == 0
    assert f"drift: {finding_id} consumer.file -- manual migration remains" in capsys.readouterr().out


def test_current_bundle_blocks_unresolved_retired_rule_debt(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _outdated_python_repo(tmp_path)
    assert upgrade.apply(upgrade.build_plan(tmp_path), install=False) == 0
    plan = upgrade.build_plan(tmp_path)
    finding = doctor.Finding(
        doctor.Level.DRIFT,
        "consumer.file: @sarj/prefer-string-literal-union x1",
        "manual migration remains",
        "doctor.rule.retired",
    )

    def diagnosed(_root: Path) -> list[doctor.Finding]:
        return [finding]

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- upgrade orchestration and failure interception is the behavior under test.
        doctor, "diagnose", diagnosed
    )

    assert upgrade.apply(plan, install=False) == 2


def test_upgrade_removes_retired_ratchet_budget_with_source_suppression(tmp_path: Path) -> None:
    _outdated_python_repo(tmp_path)
    source = tmp_path / "service.py"
    source.write_text("import logging  # sarj-noqa: SARJ052 -- SDK log bridge\n", encoding="utf-8")
    budget = tmp_path / "suppression-baseline.json"
    budget.write_text(
        '{"schema_version": 1, "codes": {"sarj-noqa:SARJ052": 1, "noqa:F401": 1}, "packages": {"backend": 2}}\n',
        encoding="utf-8",
    )

    plan = upgrade.build_plan(tmp_path)

    assert {path for path, _ in plan.suppression_writes} == {source, budget}
    assert upgrade.unsafe_retired_findings(plan) == []
    assert upgrade.apply(plan, install=False) == 0
    assert source.read_text(encoding="utf-8") == "import logging\n"
    assert json.loads(budget.read_text(encoding="utf-8")) == {
        "schema_version": 1,
        "codes": {"noqa:F401": 1},
        "packages": {"backend": 2},
    }
    assert not [finding for finding in doctor.diagnose(tmp_path) if finding.id == "doctor.rule.retired"]


@pytest.mark.parametrize("failure", ["concurrent-edit", "postflight"])
def test_ratchet_migration_preserves_source_and_budget_on_failure(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, failure: str
) -> None:
    _outdated_python_repo(tmp_path)
    source = tmp_path / "service.py"
    original_source = "import logging  # sarj-noqa: SARJ052 -- SDK log bridge\n"
    source.write_text(original_source, encoding="utf-8")
    budget = tmp_path / "suppression-baseline.json"
    original_budget = '{"schema_version": 1, "codes": {"sarj-noqa:SARJ052": 1}}\n'
    budget.write_text(original_budget, encoding="utf-8")
    plan = upgrade.build_plan(tmp_path)

    def drift(_root: Path) -> list[doctor.Finding]:
        return [doctor.Finding(doctor.Level.DRIFT, "test", "forced postflight failure")]

    if failure == "concurrent-edit":
        original_budget += "\n"
        budget.write_text(original_budget, encoding="utf-8")
        expected_status = 2
    else:
        monkeypatch.setattr(  # sarj-noqa: SARJ445 -- upgrade orchestration and failure interception is the behavior under test.
            doctor, "diagnose", drift
        )
        expected_status = 1

    assert upgrade.apply(plan, install=False) == expected_status
    assert source.read_text(encoding="utf-8") == original_source
    assert budget.read_text(encoding="utf-8") == original_budget


def test_upgrade_transactionally_migrates_retired_source_suppressions(tmp_path: Path) -> None:
    _outdated_python_repo(tmp_path)
    source = tmp_path / "service.ts"
    source.write_text(
        "// eslint-disable-next-line unicorn/no-null, @sarj/prefer-string-literal-union -- legacy\n"
        "export const value = null;\n",
        encoding="utf-8",
    )

    plan = upgrade.build_plan(tmp_path)

    assert plan.suppression_writes == [
        (
            source,
            "// eslint-disable-next-line unicorn/no-null -- legacy\nexport const value = null;\n",
        )
    ]
    assert upgrade.unsafe_retired_findings(plan) == []
    assert upgrade.apply(plan, install=False) == 0
    assert source.read_text(encoding="utf-8") == (
        "// eslint-disable-next-line unicorn/no-null -- legacy\nexport const value = null;\n"
    )
    assert not [finding for finding in doctor.diagnose(tmp_path) if finding.id == "doctor.rule.retired"]


def test_upgrade_transactionally_migrates_the_known_renamed_eslint_config_key(tmp_path: Path) -> None:
    _outdated_python_repo(tmp_path)
    config = tmp_path / "apps" / "web" / "eslint.config.js"
    config.parent.mkdir(parents=True)
    config.write_text(
        "export default [{ rules: { '@sarj/zod-naming-convention': 'error' } }];\n",
        encoding="utf-8",
    )

    plan = upgrade.build_plan(tmp_path)

    assert plan.suppression_writes == [
        (
            config,
            "export default [{ rules: { '@sarj/require-pascal-case-zod-schema-name': 'error' } }];\n",
        )
    ]
    assert upgrade.unsafe_retired_findings(plan) == []
    assert upgrade.apply(plan, install=False) == 0
    assert "@sarj/require-pascal-case-zod-schema-name" in config.read_text(encoding="utf-8")


def test_upgrade_rejects_a_stale_config_migration_without_clobbering_it(tmp_path: Path) -> None:
    _outdated_python_repo(tmp_path)
    config = tmp_path / "eslint.config.mjs"
    config.write_text(
        "export default [{ rules: { '@sarj/zod-naming-convention': 'error' } }];\n",
        encoding="utf-8",
    )
    plan = upgrade.build_plan(tmp_path)
    concurrent = "export default [{ rules: {} }]; // user edit\n"
    config.write_text(concurrent, encoding="utf-8")

    assert upgrade.apply(plan, install=False) == 2
    assert config.read_text(encoding="utf-8") == concurrent


def test_upgrade_does_not_overwrite_a_concurrent_edit_after_writing_a_pin(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _outdated_python_repo(tmp_path)
    _add_legacy_in_project_tool(tmp_path)
    pin = tmp_path / "pyproject.toml"
    suppression = tmp_path / "service.py"
    suppression.write_text("value = 1  # sarj-noqa: SARJ061\n", encoding="utf-8")
    plan = upgrade.build_plan(tmp_path)
    assert any(path == pin for path, _contents in plan.pin_writes)
    original_write = upgrade.transaction.atomic_write_text

    def fail_after_concurrent_pin_edit(root: Path, path: Path, contents: str) -> None:
        if path == suppression:
            pin.write_text("consumer concurrent edit\n", encoding="utf-8")
            raise _LaterWriteError
        original_write(root, path, contents)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- upgrade orchestration and failure interception is the behavior under test.
        upgrade.transaction, "atomic_write_text", fail_after_concurrent_pin_edit
    )

    with pytest.raises(OSError, match="changed concurrently after the standards write"):
        upgrade.apply(plan, install=False)
    assert pin.read_text(encoding="utf-8") == "consumer concurrent edit\n"


def test_upgrade_check_explains_doctor_drift_when_bundle_is_current(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _outdated_python_repo(tmp_path)
    assert upgrade.apply(upgrade.build_plan(tmp_path), install=False) == 0
    finding = doctor.Finding(
        doctor.Level.DRIFT,
        "package.json: eslint",
        "expected exact tested peer",
        "doctor.typescript.peer",
        "run `sarj-standards update`",
    )

    def diagnosed(_root: Path) -> list[doctor.Finding]:
        return [finding]

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- upgrade orchestration and failure interception is the behavior under test.
        doctor, "diagnose", diagnosed
    )

    status = _main(["upgrade", "--offline", "--check", "--dest", str(tmp_path)])

    output = capsys.readouterr().out
    assert status == 1
    assert "already matches standards" not in output
    assert "bundle current:" in output
    assert "doctor found 1 configuration drift" in output
    assert "drift: doctor.typescript.peer package.json: eslint" in output
    assert "fix: run `sarj-standards update`" in output


def test_upgrade_rolls_back_every_touched_file_when_postflight_fails(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _outdated_python_repo(tmp_path)
    before = {path: path.read_bytes() for path in tmp_path.iterdir() if path.is_file()}
    plan = upgrade.build_plan(tmp_path)

    def drift(_root: Path) -> list[doctor.Finding]:
        return [doctor.Finding(doctor.Level.DRIFT, "test", "forced postflight failure")]

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- upgrade orchestration and failure interception is the behavior under test.
        doctor, "diagnose", drift
    )
    assert upgrade.apply(plan, install=False) == 1
    assert {path: path.read_bytes() for path in tmp_path.iterdir() if path.is_file()} == before


def test_upgrade_rejects_a_manifest_destination_outside_the_repo(tmp_path: Path) -> None:
    outside = tmp_path.parent / "outside"
    outside.mkdir(exist_ok=True)
    adopted = manifest.Manifest(
        version="0.0.1",
        configs=("ruff",),
        python_dest="../outside",
        typescript_dest=".",
    )
    (tmp_path / manifest.MANIFEST_NAME).write_text(adopted.render(), encoding="utf-8")

    with pytest.raises(ValueError, match="escapes repository root"):
        upgrade.build_plan(tmp_path)


def test_upgrade_does_not_block_on_retired_ids_in_a_config_it_will_replace(tmp_path: Path) -> None:
    _outdated_python_repo(tmp_path)
    (tmp_path / ".ruff-strict.toml").write_text(
        "# sarj-noqa: SARJ061\n",
        encoding="utf-8",
    )

    plan = upgrade.build_plan(tmp_path)

    assert upgrade.unsafe_retired_findings(plan) == []


def test_upgrade_respects_explicit_doctor_fixture_exclusions(tmp_path: Path) -> None:
    _outdated_python_repo(tmp_path)
    fixture = tmp_path / "tests" / "retired_fixture.py"
    fixture.parent.mkdir()
    fixture.write_text("# sarj-noqa: SARJ061\n", encoding="utf-8")
    manifest_path = tmp_path / manifest.MANIFEST_NAME
    manifest_path.write_text(
        f'{manifest_path.read_text(encoding="utf-8")}\n[doctor]\nexclude = ["tests/retired_fixture.py"]\n',
        encoding="utf-8",
    )

    assert upgrade.unsafe_retired_findings(upgrade.build_plan(tmp_path)) == []


def test_upgrade_rejects_a_symlinked_manifest_without_touching_its_target(tmp_path: Path) -> None:
    _outdated_python_repo(tmp_path)
    manifest_path = tmp_path / manifest.MANIFEST_NAME
    outside = tmp_path.parent / f"{tmp_path.name}-manifest.toml"
    outside.write_bytes(manifest_path.read_bytes())
    manifest_path.unlink()
    manifest_path.symlink_to(outside)
    before = outside.read_bytes()

    with pytest.raises(OSError, match="symlink"):
        upgrade.build_plan(tmp_path)
    assert outside.read_bytes() == before


def test_upgrade_rolls_back_new_lockfile_and_interrupt(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _outdated_python_repo(tmp_path)

    def interrupted(_commands: Iterable[lifecycle.Command]) -> int:
        (tmp_path / "uv.lock").write_text("partial\n", encoding="utf-8")
        raise KeyboardInterrupt

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- upgrade orchestration and failure interception is the behavior under test.
        upgrade.lifecycle, "execute", interrupted
    )

    assert upgrade.apply(upgrade.build_plan(tmp_path)) == 130
    assert not (tmp_path / "uv.lock").exists()


def test_upgrade_refreshes_every_doctor_owned_pin_site_without_thrashing(tmp_path: Path) -> None:
    _outdated_python_repo(tmp_path)
    python_lint = manifest.installed_versions()["sarj-python-lint"]
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(
        pyproject.read_text(encoding="utf-8").replace(
            '[project]\nname = "app"\nversion = "0.1.0"',
            '[project]\nname = "app"\nversion = "0.1.0"\ndependencies = ["sarj-python-lint==0.1.0"]',
        ),
        encoding="utf-8",
    )
    (tmp_path / ".pre-commit-config.yaml").write_text(
        "repos:\n"
        "  - repo: local\n"
        "    hooks:\n"
        "      - id: sarj-standards-drift\n"
        "        entry: uvx --from sarj-standards==0.1.0 sarj-standards doctor\n"
        "        language: system\n"
        "        pass_filenames: false\n"
        "      - id: sarj-standards-check\n"
        "        entry: uvx --from sarj-standards==0.1.0 sarj-standards check\n"
        "        language: system\n",
        encoding="utf-8",
    )
    workflows = tmp_path / ".github" / "workflows"
    workflows.mkdir(parents=True)
    (workflows / "standards.yml").write_text(
        "jobs:\n  lint:\n    steps:\n      - run: uvx --from sarj-standards==0.1.0 sarj-standards check\n",
        encoding="utf-8",
    )
    (tmp_path / "requirements-dev.txt").write_text("sarj-python-lint>=0.1.0\n", encoding="utf-8")
    (tmp_path / "package.json").write_text(
        '{"scripts":{"lint":"uvx --from sarj-standards==0.1.0 sarj-standards check ."}}\n',
        encoding="utf-8",
    )

    plan = upgrade.build_plan(tmp_path)

    assert "refresh code-standards version pin" in upgrade.render(plan.changes)
    status = upgrade.apply(plan, install=False)
    remaining = [finding for finding in doctor.diagnose(tmp_path) if finding.level is doctor.Level.DRIFT]
    assert status == 0, remaining
    precommit = (tmp_path / ".pre-commit-config.yaml").read_text(encoding="utf-8")
    workflow = (workflows / "standards.yml").read_text(encoding="utf-8")
    package_json = (tmp_path / "package.json").read_text(encoding="utf-8")
    assert BOOTSTRAP_COMMAND in precommit
    assert "sarj-standards-drift" not in precommit
    repository_launcher = BOOTSTRAP_COMMAND
    assert repository_launcher in workflow
    assert repository_launcher in package_json
    assert "sarj-standards==" not in workflow + package_json
    assert "verbose: true" in (tmp_path / ".pre-commit-config.yaml").read_text(encoding="utf-8")
    assert f"sarj-python-lint=={python_lint}" in pyproject.read_text(encoding="utf-8")
    assert f"sarj-python-lint=={python_lint}" in (tmp_path / "requirements-dev.txt").read_text(encoding="utf-8")
    assert {finding.id for finding in doctor.diagnose(tmp_path) if finding.level is doctor.Level.DRIFT} == set()


def test_upgrade_migrates_plain_official_remote_umbrella_hook(tmp_path: Path) -> None:
    _outdated_python_repo(tmp_path)
    config = tmp_path / ".pre-commit-config.yaml"
    config.write_text(
        "repos:\n"
        "  - repo: https://github.com/pre-commit/pre-commit-hooks\n"
        "    rev: v5.0.0\n"
        "    hooks:\n"
        "      - id: trailing-whitespace\n"
        "  - repo: 'https://github.com/sarj-ai/standards.git'\n"
        "    rev: standards-v0.1.0\n"
        "    hooks:\n"
        "      - id: sarj-standards\n"
        "\n"
        "# Keep this pre-commit setting comment.\n"
        "default_stages: [pre-commit, pre-push]\n"
        "ci:\n"
        "  autofix_prs: false\n",
        encoding="utf-8",
    )

    assert upgrade.apply(upgrade.build_plan(tmp_path), install=False) == 0

    migrated = config.read_text(encoding="utf-8")
    assert "pre-commit/pre-commit-hooks" in migrated
    assert "github.com/sarj-ai/standards" not in migrated
    assert migrated.count("id: sarj-standards-check") == 1
    assert "check --staged --" in migrated
    assert "# Keep this pre-commit setting comment." in migrated
    assert "default_stages: [pre-commit, pre-push]" in migrated
    assert "  autofix_prs: false" in migrated
    before = migrated
    assert upgrade.apply(upgrade.build_plan(tmp_path), install=False) == 0
    assert config.read_text(encoding="utf-8") == before


def test_upgrade_consolidates_plain_official_per_rule_hooks(tmp_path: Path) -> None:
    _outdated_python_repo(tmp_path)
    config = tmp_path / ".pre-commit-config.yaml"
    config.write_text(
        "repos:\n"
        "  - repo: https://github.com/sarj-ai/standards\n"
        "    rev: python-v0.51.0\n"
        "    hooks:\n"
        "      - id: sarj-no-comment-cruft\n"
        "      - id: sarj-no-sequential-await\n",
        encoding="utf-8",
    )

    assert upgrade.apply(upgrade.build_plan(tmp_path), install=False) == 0

    migrated = config.read_text(encoding="utf-8")
    assert "github.com/sarj-ai/standards" not in migrated
    assert "sarj-no-comment-cruft" not in migrated
    assert "sarj-no-sequential-await" not in migrated
    assert migrated.count("id: sarj-standards-check") == 1
    assert "check --staged --" in migrated


@pytest.mark.parametrize("item_indent", [0, 4])
def test_upgrade_preserves_existing_precommit_repo_indentation(tmp_path: Path, item_indent: int) -> None:
    _outdated_python_repo(tmp_path)
    config = tmp_path / ".pre-commit-config.yaml"
    item = " " * item_indent
    field = " " * (item_indent + 2)
    hook = " " * (item_indent + 4)
    config.write_text(
        "repos:\n"
        f"{item}- repo: https://github.com/sarj-ai/standards\n"
        f"{field}rev: standards-v0.1.0\n"
        f"{field}hooks:\n"
        f"{hook}- id: sarj-standards\n",
        encoding="utf-8",
    )

    assert upgrade.apply(upgrade.build_plan(tmp_path), install=False) == 0

    migrated = config.read_text(encoding="utf-8")
    loaded: object = yaml.safe_load(migrated)  # pyright: ignore[reportAny] -- validate the emitted YAML boundary.
    assert isinstance(loaded, dict)
    assert f"{item}- repo: local\n" in migrated
    assert migrated.count("id: sarj-standards-check") == 1


def test_upgrade_refuses_to_expand_custom_remote_hook_scope(tmp_path: Path) -> None:
    _outdated_python_repo(tmp_path)
    config = tmp_path / ".pre-commit-config.yaml"
    config.write_text(
        "repos:\n"
        "  - repo: https://github.com/sarj-ai/standards\n"
        "    rev: python-v0.1.0\n"
        "    hooks:\n"
        "      - id: sarj-no-comment-cruft\n"
        "        exclude: ^generated/\n",
        encoding="utf-8",
    )
    before = config.read_bytes()

    with pytest.raises(ValueError, match="preserve its scope manually"):
        upgrade.build_plan(tmp_path)

    assert config.read_bytes() == before


def test_upgrade_rolls_back_a_migrated_workflow_pin_on_postflight_failure(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _outdated_python_repo(tmp_path)
    workflow = tmp_path / ".github" / "workflows" / "standards.yml"
    workflow.parent.mkdir(parents=True)
    workflow.write_text(
        "jobs:\n  lint:\n    steps:\n      - run: uvx --from sarj-standards==0.1.0 sarj-standards verify\n",
        encoding="utf-8",
    )
    before = workflow.read_bytes()
    plan = upgrade.build_plan(tmp_path)

    def drift(_root: Path) -> list[doctor.Finding]:
        return [doctor.Finding(doctor.Level.DRIFT, "test", "forced postflight failure")]

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- upgrade orchestration and failure interception is the behavior under test.
        doctor, "diagnose", drift
    )

    assert upgrade.apply(plan, install=False) == 1
    assert workflow.read_bytes() == before


def test_upgrade_surfaces_incomplete_rollback(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _outdated_python_repo(tmp_path)
    plan = upgrade.build_plan(tmp_path)
    conflict = tmp_path / manifest.MANIFEST_NAME

    def failed_apply(
        _plan: upgrade.UpgradePlan,
        _file_transaction: transaction.FileTransaction,
        *,
        install: bool,  # ruff: ignore[unused-function-parameter] -- The upgrade transaction fixes this keyword.
    ) -> int:
        return 1

    def incomplete(_transaction: transaction.FileTransaction) -> transaction.RollbackReport:
        return transaction.RollbackReport((transaction.RollbackIssue(conflict, "changed concurrently"),))

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- upgrade orchestration and failure interception is the behavior under test.
        upgrade, "_apply_and_validate", failed_apply
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- upgrade orchestration and failure interception is the behavior under test.
        transaction.FileTransaction, "rollback", incomplete
    )

    with pytest.raises(OSError, match=r"upgrade recovery incomplete.*changed concurrently"):
        upgrade.apply(plan, install=False)


def _commit(root: Path) -> None:
    identity = ("-c", "user.name=Standards Test", "-c", "user.email=standards-test@example.invalid")
    subprocess.run(("git", "init", "--quiet"), cwd=root, check=True)
    subprocess.run(("git", "add", "."), cwd=root, check=True)
    subprocess.run(
        ("git", *identity, "-c", "commit.gpgsign=false", "commit", "--quiet", "--no-verify", "-m", "fixture"),
        cwd=root,
        check=True,
    )


def test_upgrade_shows_the_planned_changes_before_the_installer_can_print(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _outdated_python_repo(tmp_path)
    written = io.BytesIO()
    shown: list[str] = []

    def apply_after_preview(
        _plan: upgrade.UpgradePlan, *, install: bool = True, preserve_baselines: bool = False
    ) -> int:
        assert not install
        assert not preserve_baselines
        shown.append(written.getvalue().decode())
        return 0

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- observes what an installer sharing the descriptor would follow.
        upgrade, "apply", apply_after_preview
    )

    with redirect_stdout(io.TextIOWrapper(written, encoding="utf-8")):
        assert _main(["upgrade", "--offline", "--no-install", "--dest", str(tmp_path)]) == 0
    assert len(shown) == 1
    assert "update: " in shown[0]
