from __future__ import annotations

from dataclasses import dataclass, replace
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tomllib
from typing import TYPE_CHECKING, NamedTuple, Unpack

import pytest
import yaml

from sarj_standards import (
    __version__,
    api,
)
from sarj_standards._meta import (
    CONFIGS_DIR,
    OXLINT_STRICT,
    TYPESCRIPT_PEERS,
)
import sarj_standards.cli.main as cli
from sarj_standards.cli.main import main
from sarj_standards.libs.adoption import doctor, hooks as adoption_hooks, lifecycle, manifest, scaffold, service
from sarj_standards.libs.diagnostics import baseline
from sarj_standards.libs.json_boundary import normalize_json_value, parse_json
from sarj_standards.libs.release.process import credential_free_environment
from sarj_standards.libs.repository import hooks as repository_hooks
from sarj_standards.libs.typed_containers import is_object_list
from sarj_standards.libs.yaml_boundary import parse_yaml


if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence

    from pydantic import JsonValue

    from sarj_standards.cli.main import _Args  # pyright: ignore[reportPrivateUsage]  # sarj-noqa: SARJ048 -- mirrors the private callback contract intercepted by this test.
    from tests.call_contracts import SubprocessOptions


REPO_ROOT = Path(__file__).resolve().parents[3]
BOOTSTRAP_COMMAND = "uvx --no-config --isolated --python 3.14 --from sarj-standards-bootstrap code-standards"


@dataclass(slots=True)
class _CallbackState:
    calls: int = 0


def _cli(*args: str, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    environment = dict(os.environ)  # ruff: ignore[banned-api] -- make analyzer discovery match the test interpreter.
    environment["PATH"] = f"{Path(sys.executable).parent}{os.pathsep}{environment.get('PATH', '')}"
    return subprocess.run(
        [sys.executable, "-m", "sarj_standards", *args],
        capture_output=True,
        text=True,
        check=False,
        cwd=cwd,
        env=environment,
    )


def _python_repo(root: Path) -> Path:
    (root / "src").mkdir(parents=True, exist_ok=True)
    (root / "pyproject.toml").write_text('[project]\nname = "app"\nversion = "0.1.0"\nrequires-python = ">=3.14"\n')
    return root


def _typescript_repo(root: Path) -> Path:
    (root / "package.json").write_text('{"name": "web", "private": true}\n')
    return root


def _add_python_bundle_pins(root: Path) -> None:
    bundle = ", ".join(f'"{name}=={pin}"' for name, pin in manifest.installed_versions().items())
    with (root / "pyproject.toml").open("a", encoding="utf-8") as handle:
        handle.write(f"\n[dependency-groups]\ndev = [{bundle}]\n")


def test_doctor_leaves_maintainer_repository_policy_to_maintain_check(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    (tmp_path / ".sarj-standards.toml").write_text("[repository]\n")

    def clean(_args: _Args) -> int:
        return 0

    def sync_cleanly(
        _args: _Args,
        *,
        next_steps: bool,  # ruff: ignore[unused-function-parameter] -- The sync dispatcher fixes this keyword.
    ) -> int:
        return 0

    def no_custom_rules(_root: Path, *, paths: Iterable[str]) -> int:
        assert tuple(paths) == (".",)
        return 0

    def no_verification_commands(_ecosystems: scaffold.Ecosystems) -> list[lifecycle.Command]:
        return []

    def execute_cleanly(_commands: Iterable[lifecycle.Command]) -> int:
        return 0

    monkeypatch.setattr(cli, "cmd_doctor", clean)  # sarj-noqa: SARJ445 -- intercepts setup command dispatch
    monkeypatch.setattr(cli, "cmd_sync", sync_cleanly)  # sarj-noqa: SARJ445 -- intercepts setup command dispatch
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- intercepts setup command dispatch
        lifecycle, "verify_custom_rules", no_custom_rules
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- intercepts setup command dispatch
        lifecycle, "verification_commands", no_verification_commands
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- intercepts setup command dispatch
        lifecycle, "execute", execute_cleanly
    )

    assert cli.main(["--root", str(tmp_path), "doctor"]) == 0


def test_every_oxlint_js_plugin_has_a_pinned_peer() -> None:
    text = OXLINT_STRICT.read_text(encoding="utf-8")
    loaded = {
        *(match.group(1) for match in re.finditer(r'specifier: "([^"]+)"', text)),
        *(match.group(1) for match in re.finditer(r'^import .* from "([^"]+)";', text, re.MULTILINE)),
    }
    pinned = set(manifest.typescript_peers())
    packages = {re.sub(r"^(@[^/]+/[^/]+|[^/]+)(?:/.*)?$", r"\1", name) for name in loaded}
    assert packages - pinned == set(), "oxlint.strict.mts loads a package with no pin in typescript.peers.json"
    assert {"oxlint", "oxfmt", "tsrs", "oxlint-plugin-react-doctor"} <= pinned


def test_python_configs_pin_the_314_language_floor() -> None:
    for config_name in ("ruff.strict.toml", "ruff.application.toml"):
        parsed = manifest.as_table(tomllib.loads((CONFIGS_DIR / config_name).read_text(encoding="utf-8")))
        extended = parsed.get("extend")
        if isinstance(extended, str):
            parsed = manifest.as_table(tomllib.loads((CONFIGS_DIR / extended).read_text(encoding="utf-8")))
        assert parsed["target-version"] == "py314"
    pyright = (CONFIGS_DIR / "pyright.strict.json").read_text(encoding="utf-8")
    assert '"pythonVersion": "3.14"' in pyright  # sarj-noqa: SARJ402 -- exact config text is the compatibility contract


def test_pyright_and_basedpyright_policies_are_explicitly_split() -> None:
    pyright = (CONFIGS_DIR / "pyright.strict.json").read_text(encoding="utf-8")
    basedpyright = (CONFIGS_DIR / "basedpyright.strict.json").read_text(encoding="utf-8")
    based_only = {
        "reportAny",
        "reportEmptyAbstractUsage",
        "reportExplicitAny",
        "reportIgnoreCommentWithoutRule",
        "reportImplicitAbstractClass",
        "reportImplicitRelativeImport",
        "reportIncompatibleUnannotatedOverride",
        "reportInvalidAbstractMethod",
        "reportInvalidCast",
        "reportPrivateLocalImportUsage",
        "reportSelfClsDefault",
        "reportUnannotatedClassAttribute",
        "reportUnsafeMultipleInheritance",
        "strictGenericNarrowing",
    }

    assert (
        '"extends": "./pyright.strict.json"' in basedpyright
    )  # sarj-noqa: SARJ402 -- exact config text is the inheritance contract
    assert (
        '"enableBasedFeatures": false' in basedpyright
    )  # sarj-noqa: SARJ402 -- exact config text is the analyzer contract
    for setting in based_only:
        assert f'"{setting}"' not in pyright  # sarj-noqa: SARJ402 -- exact config text defines the analyzer boundary
        assert f'"{setting}"' in basedpyright  # sarj-noqa: SARJ402 -- exact config text defines the analyzer boundary
    assert (
        '"enableExperimentalFeatures": false' in pyright
    )  # sarj-noqa: SARJ402 -- exact config text is the analyzer contract


def test_python315_watch_profiles_are_advisory_and_isolated() -> None:
    ruff_watch = tomllib.loads((CONFIGS_DIR / "ruff.python315-watch.toml").read_text(encoding="utf-8"))
    based_watch = (CONFIGS_DIR / "basedpyright.python315-watch.json").read_text(encoding="utf-8")

    assert ruff_watch == {
        "extend": "ruff.strict.toml",
        "target-version": "py315",
        "lint": {
            "extend-per-file-ignores": {
                "tests/conftest.py": ["pytest-fixture-autouse"],
            },
        },
    }
    assert (
        '"extends": "./basedpyright.strict.json"' in based_watch
    )  # sarj-noqa: SARJ402 -- exact config text is the watch-profile contract
    assert (
        '"pythonVersion": "3.15"' in based_watch
    )  # sarj-noqa: SARJ402 -- exact config text is the watch-profile contract
    assert (
        '"enableExperimentalFeatures": true' in based_watch
    )  # sarj-noqa: SARJ402 -- exact config text is the watch-profile contract


def test_peer_pins_are_exact_versions_or_official_compiler_aliases() -> None:
    peers = manifest.typescript_peers()
    assert len(peers) >= 9, "every package oxlint.strict.mts loads must be pinned"
    for name, pin in peers.items():
        assert re.fullmatch(r"(?:npm:@typescript/typescript6@)?\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?", pin), (
            f"{name} must be pinned exactly, got {pin}"
        )


def test_react_doctor_config_selects_native_and_security_policy() -> None:
    parsed: object = json.loads((CONFIGS_DIR / "doctor.config.json").read_text(encoding="utf-8"))  # pyright: ignore[reportAny] -- inspect the stdlib decoder's untyped JSON payload before asserting the serialized contract.
    config = manifest.as_table(parsed)

    assert config["warnings"] is False
    assert manifest.table_field(config, "buckets") == {"compiler-cleanup": "off"}
    assert manifest.table_field(config, "ignore") == {"tags": ["design", "test-noise"]}
    assert manifest.table_field(config, "rules") == {
        "react-doctor/no-array-index-as-key": "error",
    }
    assert config["serverAuthFunctionNames"] == ["forRequest"]
    peers = manifest.typescript_peers()
    assert peers["oxlint-plugin-react-doctor"] == "0.9.23"
    assert "react-doctor" not in peers
    assert "eslint-plugin-react-hooks" not in peers


def test_peers_manifest_drops_engine_and_legacy_peer_overrides() -> None:
    assert "eslint" not in manifest.typescript_peers()
    assert manifest.typescript_overrides() == {}


def test_peers_command_prints_one_install_command() -> None:
    proc = _cli("show", "peers")
    assert proc.returncode == 0
    assert "npm install --ignore-scripts --no-audit --no-fund" in proc.stdout
    for name in manifest.typescript_peers():
        assert name in proc.stdout


def test_eslint_plugin_pin_matches_the_published_package() -> None:
    source = REPO_ROOT / "packages" / "typescript" / "package.json"
    if not source.is_file():
        pytest.skip("running against an installed wheel, outside the source tree")
    parsed: object = json.loads(source.read_text(encoding="utf-8"))  # pyright: ignore[reportAny] — untyped stdlib boundary
    package_json = manifest.as_table(parsed)
    assert manifest.typescript_peers()["@sarj/eslint-plugin"] == package_json["version"]


def test_this_repos_own_overrides_are_the_ones_consumers_get() -> None:
    source = REPO_ROOT / "packages" / "typescript" / "package.json"
    if not source.is_file():
        pytest.skip("running against an installed wheel, outside the source tree")
    parsed: object = json.loads(source.read_text(encoding="utf-8"))  # pyright: ignore[reportAny] — untyped stdlib boundary
    own = manifest.table_field(manifest.as_table(parsed), "overrides")
    shipped = manifest.typescript_overrides()
    assert "eslint-plugin-react" not in own
    assert {name: own.get(name) for name in shipped} == shipped


def test_manifest_round_trips(tmp_path: Path) -> None:
    written = manifest.Manifest(
        version="1.2.3",
        configs=("ruff", "pyright"),
        python_dest=".",
        typescript_dest="web",
        ci_bootstrap=("yarn generate",),
        knip_application=True,
    )
    (tmp_path / manifest.MANIFEST_NAME).write_text(written.render())
    assert manifest.load(tmp_path) == written


@pytest.mark.parametrize("declared", ["not a version", "1.2.3 nope", "v"])
def test_manifest_rejects_non_pep440_versions(tmp_path: Path, declared: str) -> None:
    (tmp_path / manifest.MANIFEST_NAME).write_text(f'schema = 4\nbundle = "{declared}"\n')

    with pytest.raises(ValueError, match="valid PEP 440 version"):
        manifest.load(tmp_path)


def test_manifest_defaults_to_standard_profile(tmp_path: Path) -> None:
    (tmp_path / manifest.MANIFEST_NAME).write_text('schema = 4\nbundle = "1.2.3"\n')
    adopted = manifest.load(tmp_path)
    assert adopted is not None
    assert adopted.profile == "standard"
    assert adopted.verify_paths == (".",)


@pytest.mark.parametrize("legacy_profile", ["standard", "application"])
def test_legacy_profile_is_readable_but_not_written(tmp_path: Path, legacy_profile: str) -> None:
    (tmp_path / manifest.MANIFEST_NAME).write_text(f'schema = 4\nbundle = "1.2.3"\nprofile = "{legacy_profile}"\n')
    adopted = manifest.load(tmp_path)
    assert adopted is not None
    assert adopted.profile == legacy_profile
    rendered = tomllib.loads(adopted.render())
    assert "profile" not in rendered
    assert rendered["rule_profile"] == "all"


@pytest.mark.parametrize("section", ["capabilities", "dest", "hooks", "exclude", "ci", "knip"])
def test_manifest_rejects_wrong_typed_optional_tables(tmp_path: Path, section: str) -> None:
    (tmp_path / manifest.MANIFEST_NAME).write_text(
        f'schema = 4\nbundle = "1.2.3"\n{section} = "not-a-table"\n',
        encoding="utf-8",
    )

    with pytest.raises(TypeError, match=rf"manifest \[{section}\] must be a table"):
        manifest.load(tmp_path)


@pytest.mark.parametrize(
    ("declaration", "error", "message"),
    [
        ('application = "true"', TypeError, r"manifest \[knip\].application must be a boolean"),
        ('entry = ["src/index.ts!"]', ValueError, r"manifest \[knip\] supports only the application declaration"),
    ],
    ids=["boolean-required", "unowned-values-preserved-by-refusal"],
)
def test_manifest_rejects_unsupported_application_declarations(
    tmp_path: Path, declaration: str, error: type[Exception], message: str
) -> None:
    _python_repo(tmp_path)
    path = tmp_path / manifest.MANIFEST_NAME
    path.write_text(f'schema = 4\nbundle = "8.47.0"\n[knip]\n{declaration}\n', encoding="utf-8")
    original = path.read_bytes()

    with pytest.raises(error, match=message):
        manifest.load(tmp_path)
    setup = _cli("--root", str(tmp_path), "setup", "--no-install")
    assert setup.returncode == 2, setup.stdout + setup.stderr
    assert "[knip]" in setup.stderr
    assert path.read_bytes() == original


def test_manifest_loads_contained_custom_verification_paths(tmp_path: Path) -> None:
    (tmp_path / manifest.MANIFEST_NAME).write_text(
        'schema = 4\nbundle = "1.2.3"\n[verify]\npaths = ["src", "README.md"]\n'
    )

    adopted = manifest.load(tmp_path)

    assert adopted is not None
    assert adopted.verify_paths == ("src", "README.md")


@pytest.mark.parametrize("command", [" yarn generate", "yarn generate ", "yarn generate\nnext"])
def test_manifest_rejects_unsafe_ci_bootstrap_shape(tmp_path: Path, command: str) -> None:
    rendered = json.dumps(command)
    (tmp_path / manifest.MANIFEST_NAME).write_text(
        f'schema = 4\nbundle = "1.2.3"\n[ci]\nbootstrap = [{rendered}]\n',
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="trimmed single-line"):
        manifest.load(tmp_path)


def test_manifest_round_trips_ci_runner_beside_bootstrap(tmp_path: Path) -> None:
    written = manifest.Manifest(
        version="1.2.3",
        configs=("ruff",),
        python_dest=".",
        typescript_dest=".",
        ci_bootstrap=("yarn generate",),
        ci_runner="blacksmith-2vcpu-ubuntu-2404",
    )
    (tmp_path / manifest.MANIFEST_NAME).write_text(written.render())
    assert manifest.load(tmp_path) == written


@pytest.mark.parametrize("label", ["", "two labels", "-leading", "runner\nnext", "a" * 101])
def test_manifest_rejects_malformed_ci_runner(tmp_path: Path, label: str) -> None:
    (tmp_path / manifest.MANIFEST_NAME).write_text(
        f'schema = 4\nbundle = "1.2.3"\n[ci]\nrunner = {json.dumps(label)}\n',
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="one GitHub Actions runner label"):
        manifest.load(tmp_path)


def test_manifest_rejects_non_string_ci_runner(tmp_path: Path) -> None:
    (tmp_path / manifest.MANIFEST_NAME).write_text(
        'schema = 4\nbundle = "1.2.3"\n[ci]\nrunner = ["blacksmith-2vcpu-ubuntu-2404"]\n',
        encoding="utf-8",
    )

    with pytest.raises(TypeError, match=r"\[ci\]\.runner must be a string"):
        manifest.load(tmp_path)


def test_setup_renders_managed_workflows_on_the_configured_runner(tmp_path: Path) -> None:
    _python_repo(tmp_path)
    assert _cli("--root", str(tmp_path), "setup", "--no-install").returncode == 0
    manifest_file = tmp_path / manifest.MANIFEST_NAME
    manifest_file.write_text(
        manifest_file.read_text(encoding="utf-8") + '\n[ci]\nrunner = "blacksmith-2vcpu-ubuntu-2404"\n',
        encoding="utf-8",
    )

    rerun = _cli("--root", str(tmp_path), "setup", "--no-install")

    assert rerun.returncode == 0, rerun.stdout + rerun.stderr
    workflows = tmp_path / ".github" / "workflows"
    assert "    runs-on: blacksmith-2vcpu-ubuntu-2404\n" in (workflows / "standards.yml").read_text(encoding="utf-8")
    commit_policy = (workflows / "commit-policy.yml").read_text(encoding="utf-8")
    assert "    runs-on: blacksmith-2vcpu-ubuntu-2404-arm\n" in commit_policy
    assert 'runner = "blacksmith-2vcpu-ubuntu-2404"' in manifest_file.read_text(encoding="utf-8")


def test_doctor_reports_commit_policy_drift_after_a_runner_change(tmp_path: Path) -> None:
    subprocess.run(("git", "init", "-q"), cwd=tmp_path, check=True, env={})
    _python_repo(tmp_path)
    assert _cli("--root", str(tmp_path), "setup", "--no-install").returncode == 0
    stale = "the canonical exact-base commit-policy workflow is missing or stale"
    assert stale not in _cli("--root", str(tmp_path), "doctor", "--no-install").stdout
    manifest_file = tmp_path / manifest.MANIFEST_NAME
    manifest_file.write_text(
        manifest_file.read_text(encoding="utf-8") + '\n[ci]\nrunner = "blacksmith-2vcpu-ubuntu-2404"\n',
        encoding="utf-8",
    )

    assert stale in _cli("--root", str(tmp_path), "doctor", "--no-install").stdout


def test_generated_workflows_default_to_github_hosted_linux(tmp_path: Path) -> None:
    _python_repo(tmp_path)

    for workflow in (scaffold.github_ci_workflow(tmp_path), scaffold.commit_policy_github_workflow()):
        assert "    runs-on: ubuntu-latest\n" in workflow
        assert _first_step(workflow) == "      - name: Harden the runner"


@pytest.mark.parametrize("ecosystem", ["python", "typescript"])
def test_generated_workflow_reuses_results_written_only_by_default_branch_pushes(
    tmp_path: Path, ecosystem: str
) -> None:
    (_python_repo if ecosystem == "python" else _typescript_repo)(tmp_path)
    parsed = manifest.as_table(parse_yaml(scaffold.github_ci_workflow(tmp_path)))
    steps = normalize_json_value(manifest.table_field(manifest.table_field(parsed, "jobs"), "standards")["steps"])
    assert isinstance(steps, list)
    named = {item["name"]: item for item in steps if isinstance(item, dict) and isinstance(item.get("name"), str)}
    names = list(named)
    restore, save = named["Restore Standards results"], named["Save trusted Standards results"]
    assert (
        names.index("Restore Standards results")
        < names.index("Run standards")
        < names.index("Save trusted Standards results")
    )
    trusted = (
        "github.event_name == 'push' && github.ref == format('refs/heads/{0}', github.event.repository.default_branch)"
    )
    assert save["if"] == f"vars.STANDARDS_RESULT_CACHE != 'off' && {trusted}"
    assert restore["if"] == "vars.STANDARDS_RESULT_CACHE != 'off'"
    assert restore["continue-on-error"] is save["continue-on-error"] is True
    run_environment = named["Run standards"]["env"]
    assert isinstance(run_environment, dict)
    assert run_environment["SARJ_STANDARDS_RESULT_CACHE_WRITE"] == f"${{{{ {trusted} && '1' || '' }}}}"
    assert isinstance(restore["with"], dict)
    assert isinstance(save["with"], dict)
    assert save["with"]["key"] == "${{ steps.standards-results.outputs.cache-primary-key }}"
    assert restore["with"]["path"] == save["with"]["path"] == "${{ runner.temp }}/standards-results"
    assert str(restore["with"]["key"]).startswith(str(restore["with"]["restore-keys"]))


def test_generated_workflows_on_blacksmith_start_at_checkout(tmp_path: Path) -> None:
    _python_repo(tmp_path)
    runner = "blacksmith-2vcpu-ubuntu-2404"
    (tmp_path / manifest.MANIFEST_NAME).write_text(
        f'schema = 4\nbundle = "1.2.3"\n[ci]\nrunner = "{runner}"\n', encoding="utf-8"
    )

    standards = scaffold.github_ci_workflow(tmp_path)
    commit_policy = scaffold.commit_policy_github_workflow(runner)
    for workflow in (standards, commit_policy):
        assert "harden-runner" not in workflow
    assert _first_step(standards).startswith("      - uses: actions/checkout@")
    assert _first_step(commit_policy).startswith("      - uses: useblacksmith/checkout@")


@pytest.mark.parametrize(
    ("runner", "checkout"),
    [
        ("ubuntu-latest", "actions/checkout@"),
        ("blacksmith-2vcpu-ubuntu-2404", "useblacksmith/checkout@"),
        ("blacksmith-2vcpu-ubuntu-2404-arm", "useblacksmith/checkout@"),
        ("blacksmith-6vcpu-macos-15", "actions/checkout@"),
    ],
)
def test_commit_policy_reuses_the_blacksmith_git_mirror_only_on_blacksmith_linux(runner: str, checkout: str) -> None:
    workflow = scaffold.commit_policy_github_workflow(runner)

    assert (
        f"      - uses: {checkout}"
        in workflow.partition("    steps:\n")[2].partition("        with:\n          ref: ")[0]
    )
    assert workflow.count("checkout@") == 1
    assert (
        "        with:\n"
        "          ref: ${{ github.event.pull_request.merged && github.event.pull_request.head.sha || '' }}\n"
        "          fetch-depth: 0\n"
        "          persist-credentials: false\n"
    ) in workflow


@pytest.mark.parametrize(
    ("runner", "expected"),
    [
        ("ubuntu-latest", "ubuntu-latest"),
        ("blacksmith-2vcpu-ubuntu-2404", "blacksmith-2vcpu-ubuntu-2404-arm"),
        ("blacksmith-4vcpu-ubuntu-2204", "blacksmith-2vcpu-ubuntu-2204-arm"),
        ("blacksmith-2vcpu-ubuntu-2404-arm", "blacksmith-2vcpu-ubuntu-2404-arm"),
        ("blacksmith-6vcpu-macos-15", "blacksmith-6vcpu-macos-15"),
    ],
)
def test_commit_policy_runs_on_the_smallest_blacksmith_arm_runner(runner: str, expected: str) -> None:
    job = _commit_policy_job(scaffold.commit_policy_github_workflow(runner))

    assert job["runs-on"] == expected


def test_commit_policy_metadata_edits_run_the_real_required_check() -> None:
    workflow = scaffold.commit_policy_github_workflow()
    job = _commit_policy_job(workflow)

    assert "if" not in job
    assert job.get("name", "commit-policy-v1") == "commit-policy-v1"
    assert "concurrency" not in _workflow_document(workflow)


def _embedded_commit_policy_repo(root: Path) -> None:
    (root / manifest.MANIFEST_NAME).write_text(
        'schema = 4\nbundle = "1.2.3"\n[ci]\ncommit_policy = "embedded"\nrunner = "blacksmith-2vcpu-ubuntu-2404"\n',
        encoding="utf-8",
    )


def test_embedded_commit_policy_manifest_round_trips(tmp_path: Path) -> None:
    _embedded_commit_policy_repo(tmp_path)

    adopted = manifest.load(tmp_path)

    assert adopted is not None
    assert adopted.ci_commit_policy == "embedded"
    assert 'commit_policy = "embedded"\n' in adopted.render()


def test_manifest_rejects_unknown_commit_policy_mode(tmp_path: Path) -> None:
    (tmp_path / manifest.MANIFEST_NAME).write_text(
        'schema = 4\nbundle = "1.2.3"\n[ci]\ncommit_policy = "off"\n', encoding="utf-8"
    )

    with pytest.raises(ValueError, match=r"\[ci\]\.commit_policy must be one of: workflow, embedded"):
        manifest.load(tmp_path)


def test_embedded_commit_policy_workflow_only_answers_merge_groups(tmp_path: Path) -> None:
    _embedded_commit_policy_repo(tmp_path)

    rendered = scaffold.managed_commit_policy_workflow(tmp_path)
    workflow = _workflow_document(rendered)
    job = _commit_policy_job(rendered)

    assert "on:\n  merge_group:\n    types: [checks_requested]\n\n" in rendered
    assert "pull_request" not in rendered
    assert workflow["permissions"] == {}
    assert job["if"] is False
    assert job["runs-on"] == "blacksmith-2vcpu-ubuntu-2404-arm"


def test_doctor_requires_an_embedded_commit_policy_status_step(tmp_path: Path) -> None:
    _embedded_commit_policy_repo(tmp_path)
    (tmp_path / ".repo-standards").mkdir()
    (tmp_path / ".repo-standards" / "repository.toml").write_text(
        'repository_id = "example"\ncomponents = []\n[commit_message]\nenforcement = "strict"\n', encoding="utf-8"
    )
    workflows = tmp_path / ".github" / "workflows"
    workflows.mkdir(parents=True)
    (workflows / "commit-policy.yml").write_text(scaffold.managed_commit_policy_workflow(tmp_path), encoding="utf-8")
    action = f"sarj-ai/repo-standards/pull-request-commits@{manifest.REPO_STANDARDS_REVISION}"
    step = f"on: pull_request\njobs:\n  check:\n    steps:\n      - uses: {action}\n"
    policy = workflows / "pr-policy.yml"

    policy.write_text(step, encoding="utf-8")
    missing = _embedded_findings(tmp_path)
    reporting = step + "        with:\n          status-context: commit-policy-v1\n"
    policy.write_text(reporting + "        if: github.actor != 'renovate[bot]'\n", encoding="utf-8")
    conditional = _embedded_findings(tmp_path)
    policy.write_text(reporting, encoding="utf-8")
    present = _embedded_findings(tmp_path)

    assert {(finding.id, finding.level) for finding in missing} == {
        ("doctor.ci.commit-policy-embedded", doctor.Level.DRIFT),
        ("doctor.ci.commit-policy", doctor.Level.OK),
    }
    assert {(finding.id, finding.level) for finding in conditional} == {
        (finding.id, finding.level) for finding in missing
    }
    assert {(finding.level, finding.where) for finding in present} == {
        (doctor.Level.OK, ".github/workflows/pr-policy.yml"),
        (doctor.Level.OK, ".github/workflows/commit-policy.yml"),
    }


def _embedded_findings(root: Path) -> list[doctor.Finding]:
    return [
        finding
        for finding in doctor.diagnose_commit_policy(root)
        if finding.id in {"doctor.ci.commit-policy-embedded", "doctor.ci.commit-policy"}
    ]


def _commit_policy_job(
    workflow: str,
) -> dict[  # sarj-noqa: SARJ528 -- workflow YAML assertions retain unchecked native values beyond the selected job fields.
    str, object
]:
    return manifest.as_table(manifest.as_table(_workflow_document(workflow)["jobs"])["commit-policy-v1"])


def _workflow_document(
    workflow: str,
) -> dict[  # sarj-noqa: SARJ528 -- PyYAML workflow values remain native Python values until each fixture assertion checks a field.
    str, object
]:
    parsed: object = yaml.safe_load(workflow)  # pyright: ignore[reportAny] -- narrowed below.
    return manifest.as_table(parsed)


def _first_step(workflow: str) -> str:
    return workflow.partition("    steps:\n")[2].splitlines()[0]


def test_manifest_rejects_custom_verification_path_escape(tmp_path: Path) -> None:
    (tmp_path / manifest.MANIFEST_NAME).write_text('schema = 4\nbundle = "1.2.3"\n[verify]\npaths = ["../outside"]\n')

    with pytest.raises(ValueError, match="escapes repository root"):
        manifest.load(tmp_path)


@pytest.mark.parametrize("escape", ["parent", "absolute"])
@pytest.mark.parametrize("kind", ["swift", "kotlin"])
def test_manifest_rejects_mobile_destination_escape(tmp_path: Path, kind: str, escape: str) -> None:
    destination = "../outside" if escape == "parent" else str(tmp_path.parent)
    (tmp_path / manifest.MANIFEST_NAME).write_text(
        f'schema = 4\nbundle = "1.2.3"\n[dest]\n{kind} = {json.dumps(destination)}\n',
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match=rf"\[dest\]\.{kind}.*repository root"):
        manifest.load(tmp_path)


@pytest.mark.parametrize("kind", ["swift", "kotlin"])
def test_manifest_rejects_mobile_destination_symlink_escape(tmp_path: Path, kind: str) -> None:
    outside = tmp_path.parent / f"{tmp_path.name}-outside"
    outside.mkdir()
    (tmp_path / "mobile").symlink_to(outside, target_is_directory=True)
    (tmp_path / manifest.MANIFEST_NAME).write_text(
        f'schema = 4\nbundle = "1.2.3"\n[dest]\n{kind} = "mobile"\n',
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match=rf"\[dest\]\.{kind} escapes the repository root"):
        manifest.load(tmp_path)


def test_manifest_rejects_unknown_profile(tmp_path: Path) -> None:
    (tmp_path / manifest.MANIFEST_NAME).write_text('schema = 4\nbundle = "1.2.3"\nprofile = "library"\n')
    with pytest.raises(ValueError, match=r"profile.*standard, application"):
        manifest.load(tmp_path)


def test_manifest_renders_as_valid_toml() -> None:
    rendered = manifest.Manifest(version="1.2.3", configs=("ruff",), python_dest=".", typescript_dest=".").render()
    parsed = tomllib.loads(rendered)
    assert parsed["schema"] == 4
    assert parsed["dest"]["swift"] == "."
    assert parsed["dest"]["kotlin"] == "."
    assert parsed["bundle"] == "1.2.3"
    assert parsed["capabilities"]["disable"] == [
        "pyright",
        "typescript",
        "swiftformat",
        "swiftlint",
        "ktlint",
        "detekt",
        "mobile-security",
        "markdownlint",
        "shellcheck",
        "taplo",
        "yamllint",
        "zizmor",
        "checkov",
        "jscpd",
        "knip",
        "sqlfluff",
    ]


def test_missing_manifest_is_not_an_error(tmp_path: Path) -> None:
    assert manifest.load(tmp_path) is None


def test_manifest_renders_formatter_stable_owned_fields(tmp_path: Path) -> None:
    adopted = manifest.Manifest(
        version=manifest.adopted_version(),
        configs=manifest.ALL_CONFIGS,
        python_dest=".",
        typescript_dest=".",
        excluded_paths=("generated/**",),
        exclusion_overrides=(manifest.ExclusionOverride(("tests/**",), ("python:SARJ012",), "legacy fixture"),),
        durable_artifacts=("docs/" + "x" * 70, "docs/short"),
    )
    rendered = adopted.render()
    expected = (
        "# Managed by `code-standards setup`; commit this file.\n"
        f'bundle = "{manifest.adopted_version()}"\nrule_profile = "all"\nschema = 4\n\n'
        '[capabilities]\ndisable = ["jscpd", "knip", "sqlfluff"]\n\n'
        '[artifacts]\ndurable = [\n  "docs/xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx",\n'
        '  "docs/short",\n]\n\n'
        '[dest]\nkotlin = "."\npython = "."\nswift = "."\ntypescript = "."\n\n'
        '[hooks]\nmanager = "pre-commit"\n\n'
        '[exclude]\npaths = ["generated/**"]\nrules = []\n\n'
        '[[exclude.overrides]]\npaths = ["tests/**"]\nreason = "legacy fixture"\nrules = ["python:SARJ012"]\n'
    )
    assert rendered == expected
    (tmp_path / manifest.MANIFEST_NAME).write_text(rendered, encoding="utf-8")
    reloaded = manifest.load(tmp_path)
    assert reloaded is not None
    assert reloaded == adopted
    assert reloaded.render() == rendered


@pytest.mark.parametrize("operation", ["setup", "update"])
def test_manifest_setup_and_update_preserve_extensions_and_formatting(tmp_path: Path, operation: str) -> None:
    _exercise_manifest_formatting(tmp_path, operation)


def _exercise_manifest_formatting(tmp_path: Path, operation: str) -> None:
    assert _cli("--root", str(tmp_path), "setup", "--config", "taplo", "--no-install").returncode == 0
    path = tmp_path / manifest.MANIFEST_NAME
    extension = '\n# Consumer-maintained values stay byte-for-byte intact.\n[repository]\ncustom = "fixture"\n'
    original = path.read_text(encoding="utf-8")
    path.write_text(
        original.replace(manifest.adopted_version(), "0.0.1") + "\n[knip]\napplication = true\n" + extension,
        encoding="utf-8",
    )
    options = ("--config", "taplo") if operation == "setup" else ("--offline",)

    first = _cli("--root", str(tmp_path), operation, *options, "--no-install")

    assert first.returncode == 0, first.stderr
    updated = path.read_text(encoding="utf-8")
    assert updated.endswith(extension)
    adopted = manifest.load(tmp_path)
    assert adopted is not None
    assert adopted.knip_application
    assert updated == adopted.render() + extension
    repeated = _cli("--root", str(tmp_path), operation, *options, "--no-install")
    assert repeated.returncode == 0, repeated.stderr
    assert path.read_text(encoding="utf-8") == updated


@pytest.mark.parametrize("operation", ["setup", "update"])
def test_generated_manifest_passes_real_taplo(tmp_path: Path, operation: str) -> None:
    taplo = shutil.which("taplo")
    if taplo is None:
        pytest.skip("requires the Taplo formatter")
    _exercise_manifest_formatting(tmp_path, operation)
    path = tmp_path / manifest.MANIFEST_NAME
    before = path.read_text(encoding="utf-8")

    formatted = subprocess.run(
        (taplo, "fmt", "--check", manifest.MANIFEST_NAME), cwd=tmp_path, capture_output=True, text=True, check=False
    )

    assert formatted.returncode == 0, formatted.stderr
    assert path.read_text(encoding="utf-8") == before


@pytest.mark.parametrize("length", [65, 66, 67])
def test_manifest_array_wrap_boundary(tmp_path: Path, length: int) -> None:
    adopted = manifest.Manifest("8.1.4", ("taplo",), ".", ".", durable_artifacts=("x" * length,))
    rendered = adopted.render()
    multiline = length == 67
    assert ("durable = [\n" in rendered) is multiline
    (tmp_path / manifest.MANIFEST_NAME).write_text(rendered, encoding="utf-8")
    assert manifest.load(tmp_path) == adopted


def test_manifest_string_literals_round_trip_without_reformatting_extensions(tmp_path: Path) -> None:
    values = ('docs/café/😀/"quoted"', "docs/back\\slash", "docs/line\nbreak", "docs/delete\x7fcharacter")
    adopted = manifest.Manifest(
        "8.1.4",
        ("taplo",),
        'src/😀/"quoted"',
        ".",
        durable_artifacts=values,
        exclusion_overrides=(manifest.ExclusionOverride(("tests/**",), ("python:SARJ012",), 'Reason 😀 "quoted"'),),
    )
    rendered = adopted.render()
    assert "café/😀" in rendered
    assert r"\u007f" in rendered
    assert r"\"quoted\"" in rendered
    (tmp_path / manifest.MANIFEST_NAME).write_text(rendered, encoding="utf-8")
    assert manifest.load(tmp_path) == adopted


@pytest.mark.parametrize(
    "values",
    [
        pytest.param(("x" * 65,), id="below-width"),
        pytest.param(("x" * 66,), id="exact-width"),
        pytest.param(("x" * 67,), id="above-width"),
        pytest.param(('café/😀/"quoted"', "back\\slash"), id="escaped-unicode"),
        pytest.param(("é" * 35,), id="multibyte-character-width"),
        pytest.param(("😀" * 20,), id="non-bmp-character-width"),
        pytest.param(("delete\x7fcharacter",), id="escaped-delete-character"),
    ],
)
def test_manifest_literals_pass_real_taplo(tmp_path: Path, values: tuple[str, ...]) -> None:
    taplo = shutil.which("taplo")
    if taplo is None:
        pytest.skip("requires the Taplo formatter")
    adopted = manifest.Manifest("8.1.4", ("taplo",), ".", ".", durable_artifacts=values)
    (tmp_path / manifest.MANIFEST_NAME).write_text(adopted.render(), encoding="utf-8")
    (tmp_path / ".taplo.toml").write_bytes((CONFIGS_DIR / "taplo.strict.toml").read_bytes())

    formatted = subprocess.run(
        (taplo, "fmt", "--check", manifest.MANIFEST_NAME), cwd=tmp_path, capture_output=True, text=True, check=False
    )

    assert formatted.returncode == 0, formatted.stderr


def test_malformed_manifest_is_reported_not_ignored(tmp_path: Path) -> None:
    (tmp_path / manifest.MANIFEST_NAME).write_text("configs = 3\n")
    with pytest.raises(ValueError, match=r"schema.*equal 4"):
        manifest.load(tmp_path)


@pytest.mark.parametrize(
    "text",
    [
        'version = "1.2.3"\nconfigs = ["ruff"]\n',
        'schema = 1\nversion = "1.2.3"\nconfigs = ["ruff"]\n',
        'schema = 2\nbundle = "1.2.3"\n[capabilities]\ndisable = []\n',
        'schema = 3\nbundle = "1.2.3"\n[capabilities]\ndisable = []\n',
    ],
)
def test_manifest_rejects_every_obsolete_schema(tmp_path: Path, text: str) -> None:
    (tmp_path / manifest.MANIFEST_NAME).write_text(text)

    with pytest.raises(ValueError, match=r"schema.*equal 4"):
        manifest.load(tmp_path)


def test_setup_one_way_migrates_the_final_schema_less_manifest(tmp_path: Path) -> None:
    _python_repo(tmp_path)
    (tmp_path / manifest.MANIFEST_NAME).write_text(
        'version = "0.42.0"\nconfigs = ["ruff"]\n\n[dest]\npython = "."\ntypescript = "."\n',
        encoding="utf-8",
    )

    proc = _cli("--root", str(tmp_path), "setup", "--no-install")

    assert proc.returncode == 0, proc.stderr
    adopted = manifest.load(tmp_path)
    assert adopted is not None
    assert adopted.version == manifest.adopted_version()
    assert adopted.configs == ("ruff",)
    assert "schema = 4" in (tmp_path / manifest.MANIFEST_NAME).read_text(encoding="utf-8")


def test_schema_three_manifest_is_available_to_setup_without_enabling_mobile_tools(tmp_path: Path) -> None:
    (tmp_path / manifest.MANIFEST_NAME).write_text(
        'schema = 3\nbundle = "1.2.3"\nprofile = "application"\n'
        '[capabilities]\ndisable = ["ruff"]\n'
        '[dest]\npython = "backend"\ntypescript = "web"\n'
        "[knip]\napplication = true\n",
        encoding="utf-8",
    )

    adopted = manifest.load_for_setup(tmp_path)

    assert adopted is not None
    assert adopted.profile == "application"
    assert adopted.knip_application
    assert adopted.python_dest == "backend"
    assert adopted.typescript_dest == "web"
    assert adopted.swift_dest == "."
    assert adopted.kotlin_dest == "."
    assert set(manifest.SWIFT_CONFIGS + manifest.KOTLIN_CONFIGS + manifest.MOBILE_CONFIGS).isdisjoint(adopted.configs)


@pytest.mark.parametrize(("schema", "bundle"), [(3, "7.7.0"), (4, "7.32.14")])
@pytest.mark.parametrize(
    ("retired", "active"),
    [
        ("python:SARJ014", "python:SARJ012"),
        ("python:SARJ449", "python:SARJ012"),
        ("sql:SARJ110", "sql:SARJ108"),
        ("sql:require-lock-timeout", "sql:SARJ108"),
    ],
)
def test_setup_discards_removed_rule_exclusions(
    tmp_path: Path, schema: int, bundle: str, retired: str, active: str
) -> None:
    _python_repo(tmp_path)
    manifest_path = tmp_path / manifest.MANIFEST_NAME
    mobile = ', "swiftformat", "swiftlint", "ktlint", "detekt", "mobile-security"' if schema == 4 else ""
    manifest_path.write_text(
        f'schema = {schema}\nbundle = "{bundle}"\n'
        f'[capabilities]\ndisable = ["pyright", "typescript", "markdownlint", "shellcheck", "taplo", "yamllint"{mobile}]\n'
        f'[exclude]\npaths = ["generated/**"]\nrules = ["{active}", "{retired}"]\n'
        f'[[exclude.overrides]]\npaths = ["tests/old/**"]\nrules = ["{retired}"]\nreason = "retired"\n'
        f'[[exclude.overrides]]\npaths = ["tests/**"]\nrules = ["{active}", "{retired}"]\n'
        'reason = "mixed"\n',
        encoding="utf-8",
    )
    if schema == manifest.MANIFEST_SCHEMA:
        with pytest.raises(ValueError, match=f"unknown Standards rule exclusion: {retired}"):
            manifest.load(tmp_path)

    proc = _cli("--root", str(tmp_path), "setup", "--no-install")

    assert proc.returncode == 0, proc.stderr
    assert "migrated the manifest to the current schema and rule catalog" in proc.stdout
    migrated = manifest.load(tmp_path)
    assert migrated is not None
    assert migrated.excluded_paths == ("generated/**",)
    assert migrated.excluded_rules == (active,)
    assert migrated.exclusion_overrides == (manifest.ExclusionOverride(("tests/**",), (active,), "mixed"),)
    updated = manifest_path.read_text(encoding="utf-8")
    assert retired not in updated
    assert manifest.load_for_setup(tmp_path) == migrated
    repeated = _cli("--root", str(tmp_path), "setup", "--no-install")
    assert repeated.returncode == 0, repeated.stderr
    assert manifest_path.read_text(encoding="utf-8") == updated


@pytest.mark.parametrize(
    ("exclusions", "message"),
    [
        ('rules = ["python:SARJ449", "python:SARJ999"]', "unknown Standards rule exclusion: python:SARJ999"),
        ('rules = ["sql:SARJ110", "sql:SARJ999"]', "unknown Standards rule exclusion: sql:SARJ999"),
        ('rules = ["sql:SARJ110", "sql:SARJ1100"]', "unknown Standards rule exclusion: sql:SARJ1100"),
        ('rules = ["code:SARJ449"]', "must use a canonical engine:rule selector"),
        ('rules = ["python:SARJ449", 449]', "must contain only non-empty strings"),
        (
            'rules = ["python:SARJ449", "python:no-typed-doc-sections"]',
            "unknown Standards rule exclusion: python:no-typed-doc-sections",
        ),
        (
            (
                'rules = ["python:SARJ449"]\n[[exclude.overrides]]\npaths = ["tests/**"]\n'
                'rules = ["python:SARJ449"]\nreason = ""'
            ),
            "must set non-empty paths, rules, and reason",
        ),
        (
            (
                'rules = ["python:SARJ449"]\n[[exclude.overrides]]\npaths = ["../outside"]\n'
                'rules = ["python:SARJ449"]\nreason = "retired"'
            ),
            "must be a repository-relative denylist pattern",
        ),
    ],
)
def test_setup_rejects_invalid_exclusions_alongside_removed_rules(
    tmp_path: Path, exclusions: str, message: str
) -> None:
    path = tmp_path / manifest.MANIFEST_NAME
    source = f'schema = 4\nbundle = "8.0.0"\n[exclude]\n{exclusions}\n'
    path.write_text(source, encoding="utf-8")

    with pytest.raises((TypeError, ValueError), match=message):
        manifest.load_for_setup(tmp_path)

    assert path.read_text(encoding="utf-8") == source


def test_setup_snapshot_discards_removed_exclusions_without_weakening_strict_load(tmp_path: Path) -> None:
    manifest_path = tmp_path / manifest.MANIFEST_NAME
    original = 'schema = 4\nbundle = "7.32.14"\n[exclude]\nrules = ["python:SARJ449"]\n'
    manifest_path.write_text(original, encoding="utf-8")

    migrated = manifest.load_for_setup(tmp_path)

    assert migrated is not None
    assert migrated.excluded_rules == ()
    assert manifest_path.read_text(encoding="utf-8") == original
    with pytest.raises(ValueError, match="unknown Standards rule exclusion: python:SARJ449"):
        manifest.load(tmp_path)


@pytest.mark.parametrize("schema", [3, 4])
def test_setup_rejects_unknown_exclusions_without_rewriting_manifest(tmp_path: Path, schema: int) -> None:
    _python_repo(tmp_path)
    manifest_path = tmp_path / manifest.MANIFEST_NAME
    original = f'schema = {schema}\nbundle = "7.7.0"\n[exclude]\nrules = ["python:SARJ999999"]\n'
    manifest_path.write_text(original, encoding="utf-8")

    proc = _cli("--root", str(tmp_path), "setup", "--no-install")

    assert proc.returncode == 2
    assert "unknown Standards rule exclusion: python:SARJ999999" in proc.stderr
    assert manifest_path.read_text(encoding="utf-8") == original


def test_setup_losslessly_rerenders_schema_three_as_schema_four(tmp_path: Path) -> None:
    _python_repo(tmp_path)
    baseline = tmp_path / "diagnostics.json"
    baseline.write_text("{}\n", encoding="utf-8")
    manifest_path = tmp_path / manifest.MANIFEST_NAME
    manifest_path.write_text(
        'schema = 3\nbundle = "1.2.3"\nprofile = "application"\nrule_profile = "all"\n'
        '[capabilities]\ndisable = ["pyright", "typescript", "markdownlint", "shellcheck", "taplo", "yamllint"]\n'
        '[dest]\npython = "."\ntypescript = "."\n'
        '[hooks]\nmanager = "none"\n'
        '[verify]\npaths = ["src"]\n'
        '[exclude]\npaths = ["generated/**"]\nrules = ["python:SARJ012"]\n'
        '[text]\nexclude = ["CHANGELOG.md"]\n'
        '[doctor]\nexclude = ["vendor/**"]\n'
        '[baseline]\ndiagnostics = "diagnostics.json"\n'
        '[ci]\nbootstrap = ["uv sync --frozen"]\n'
        "# Consumer repository policy must survive the owned schema migration.\n"
        '[repository]\ncanonical_config_dir = "policy"\n'
        '[[repository.filename_rules]]\nglob = "src/**"\npattern = "^[a-z]+$"\n',
        encoding="utf-8",
    )

    proc = _cli("--root", str(tmp_path), "setup", "--no-install")

    assert proc.returncode == 0, proc.stderr
    migrated = manifest.load(tmp_path)
    assert migrated is not None
    assert "profile" not in tomllib.loads(manifest_path.read_text())
    assert migrated.configs == ("ruff",)
    assert migrated.verify_paths == ("src",)
    assert migrated.hook_manager == "none"
    assert migrated.excluded_paths == ("generated/**",)
    assert migrated.excluded_rules == ("python:SARJ012",)
    assert migrated.text_excluded_paths == ("CHANGELOG.md",)
    assert migrated.doctor_excluded_paths == ("vendor/**",)
    assert migrated.diagnostic_baseline == "diagnostics.json"
    assert migrated.ci_bootstrap == ("uv sync --frozen",)
    migrated_text = manifest_path.read_text(encoding="utf-8")
    assert "schema = 4" in migrated_text
    assert "# Consumer repository policy must survive" in migrated_text
    assert '[repository]\ncanonical_config_dir = "policy"' in migrated_text
    assert '[[repository.filename_rules]]\nglob = "src/**"' in migrated_text
    assert "migrated the manifest to the current schema and rule catalog" in proc.stdout


def test_setup_fails_closed_on_unowned_top_level_manifest_scalars(tmp_path: Path) -> None:
    _python_repo(tmp_path)
    path = tmp_path / manifest.MANIFEST_NAME
    path.write_text(
        'schema = 3\nbundle = "1.2.3"\nconsumer_mode = "strict"\n'
        '[capabilities]\ndisable = ["pyright", "typescript", "markdownlint", "shellcheck", "taplo", "yamllint"]\n',
        encoding="utf-8",
    )
    before = path.read_bytes()

    proc = _cli("--root", str(tmp_path), "setup", "--no-install")

    assert proc.returncode == 2
    assert "cannot safely rewrite unowned top-level manifest key 'consumer_mode'" in proc.stderr
    assert path.read_bytes() == before


def test_swift_defaults_are_language_wide_while_other_mobile_tools_require_mobile_projects() -> None:
    generic = manifest.default_configs(
        has_python=False,
        has_typescript=False,
        has_swift=True,
        has_kotlin=True,
        has_mobile=False,
    )
    mobile = manifest.default_configs(
        has_python=False,
        has_typescript=False,
        has_swift=True,
        has_kotlin=True,
        has_mobile=True,
    )

    assert set(manifest.SWIFT_CONFIGS).issubset(generic)
    assert set(manifest.KOTLIN_CONFIGS + manifest.MOBILE_CONFIGS).isdisjoint(generic)
    assert mobile[:5] == ("swiftformat", "swiftlint", "ktlint", "detekt", "mobile-security")


def test_setup_preserves_compatible_policy_from_the_schema_less_manifest(tmp_path: Path) -> None:
    _python_repo(tmp_path)
    manifest_path = tmp_path / manifest.MANIFEST_NAME
    manifest_path.write_text(
        'version = "0.42.0"\nconfigs = [\n  "ruff",\n]\nprofile = "application"\n\n'
        '[dest]\npython = "."\ntypescript = "."\n\n'
        '[verify]\npaths = ["src"]\n\n'
        '[hooks]\nmanager = "none"\n\n'
        '[exclude]\npaths = ["generated/**"]\nrules = ["python:SARJ012"]\n\n'
        '[[exclude.overrides]]\npaths = ["tests/**"]\nrules = ["python:SARJ012"]\nreason = "legacy fixtures"\n\n'
        "[knip]\napplication = true\n\n"
        '# Keep consumer documentation intact.\n[consumer]\nkeep = true\nnotes = """\nprofile = "application"\n"""\n',
        encoding="utf-8",
    )

    proc = _cli("--root", str(tmp_path), "setup", "--no-install")

    assert proc.returncode == 0, proc.stderr
    adopted = manifest.load(tmp_path)
    assert adopted is not None
    assert "profile" not in tomllib.loads(manifest_path.read_text())
    consumer = manifest.table_field(manifest.as_table(tomllib.loads(manifest_path.read_text())), "consumer")
    assert consumer["notes"] == 'profile = "application"\n'
    assert "# Keep consumer documentation intact." in manifest_path.read_text()
    assert adopted.verify_paths == ("src",)
    assert adopted.hook_manager == "none"
    assert adopted.knip_application
    assert adopted.excluded_paths == ("generated/**",)
    assert adopted.excluded_rules == ("python:SARJ012",)
    assert adopted.exclusion_overrides == (
        manifest.ExclusionOverride(("tests/**",), ("python:SARJ012",), "legacy fixtures"),
    )
    assert "[consumer]\nkeep = true" in manifest_path.read_text(encoding="utf-8")
    assert not (tmp_path / ".pre-commit-config.yaml").exists()


def test_setup_refuses_to_discard_a_schema_less_python_baseline(tmp_path: Path) -> None:
    _python_repo(tmp_path)
    baseline = tmp_path / "python-baseline.json"
    baseline.write_text('{"src/app.py":{"SARJ012":1}}\n', encoding="utf-8")
    manifest_path = tmp_path / manifest.MANIFEST_NAME
    manifest_path.write_text(
        'version = "0.42.0"\nconfigs = ["ruff"]\n\n'
        '[dest]\npython = "."\ntypescript = "."\n\n'
        '[gradual]\npython_baseline = "python-baseline.json"\n',
        encoding="utf-8",
    )
    before = manifest_path.read_bytes()

    proc = _cli("--root", str(tmp_path), "setup", "--no-install")

    assert proc.returncode == 2
    assert "cannot losslessly migrate legacy [gradual].python_baseline" in proc.stderr
    assert manifest_path.read_bytes() == before
    assert baseline.read_text(encoding="utf-8") == '{"src/app.py":{"SARJ012":1}}\n'


def test_doctor_repair_uses_the_same_one_way_manifest_migration(tmp_path: Path) -> None:
    _typescript_repo(tmp_path)
    (tmp_path / manifest.MANIFEST_NAME).write_text(
        'version = "0.42.0"\nconfigs = ["eslint"]\n\n[dest]\npython = "."\ntypescript = "."\n',
        encoding="utf-8",
    )

    proc = _cli("doctor", "--root", str(tmp_path), "--repair", "--no-install")

    assert proc.returncode == 0, proc.stderr
    adopted = manifest.load(tmp_path)
    assert adopted is not None
    assert adopted.version == manifest.adopted_version()


def test_fix_rejects_an_unadopted_repository_with_setup_guidance(tmp_path: Path) -> None:
    _python_repo(tmp_path)

    proc = _cli("--root", str(tmp_path), "fix")

    assert proc.returncode == 2
    assert not proc.stdout
    assert "code-standards setup" in proc.stderr


def test_check_preserves_invalid_configuration_exit_status(tmp_path: Path) -> None:
    (tmp_path / manifest.MANIFEST_NAME).write_text("schema = [", encoding="utf-8")

    proc = _cli("--root", str(tmp_path), "check")

    assert proc.returncode == 2
    assert "doctor.manifest.invalid" in proc.stdout


def test_doctor_repair_does_not_repeat_the_same_manifest_parse_error(tmp_path: Path) -> None:
    (tmp_path / manifest.MANIFEST_NAME).write_text("schema = [", encoding="utf-8")

    proc = _cli("--root", str(tmp_path), "doctor", "--repair", "--no-install")

    assert proc.returncode == 2
    assert proc.stderr.count("Invalid value") == 1


def test_setup_does_not_reinterpret_a_versioned_obsolete_schema(tmp_path: Path) -> None:
    _python_repo(tmp_path)
    original = 'schema = 1\nversion = "0.42.0"\nconfigs = ["ruff"]\n'
    (tmp_path / manifest.MANIFEST_NAME).write_text(original, encoding="utf-8")

    proc = _cli("--root", str(tmp_path), "setup", "--no-install")

    assert proc.returncode == 2
    assert (tmp_path / manifest.MANIFEST_NAME).read_text(encoding="utf-8") == original


@pytest.mark.parametrize("field", ["version", "configs", "gradual"])
def test_schema_three_rejects_removed_fields(tmp_path: Path, field: str) -> None:
    suffix = '[gradual]\npython_baseline = "baseline.json"\n' if field == "gradual" else f'{field} = "removed"\n'
    (tmp_path / manifest.MANIFEST_NAME).write_text(f'schema = 3\nbundle = "1.2.3"\n{suffix}')

    with pytest.raises(ValueError, match=f"removed manifest fields: {field}"):
        manifest.load_for_setup(tmp_path)


@pytest.mark.parametrize(
    ("python", "typescript", "expected"),
    [
        (True, False, ("ruff", "pyright", "markdownlint", "shellcheck", "taplo", "yamllint")),
        (False, True, ("typescript", "markdownlint", "shellcheck", "taplo", "yamllint")),
        (True, True, ("ruff", "pyright", "typescript", "markdownlint", "shellcheck", "taplo", "yamllint")),
    ],
)
def test_config_set_follows_the_detected_ecosystems(
    *, python: bool, typescript: bool, expected: tuple[str, ...]
) -> None:
    assert manifest.default_configs(has_python=python, has_typescript=typescript) == expected


def test_doctor_respects_the_manifests_config_set(tmp_path: Path) -> None:
    _python_repo(tmp_path)
    assert _cli("--root", str(tmp_path), "setup", "--no-install").returncode == 0
    assert not (tmp_path / "eslint.strict.mjs").exists()

    proc = _cli("--root", str(tmp_path), "doctor")
    assert proc.returncode == 0, proc.stdout
    assert "0 drifted" in proc.stdout


def test_doctor_fails_when_a_synced_config_is_edited(tmp_path: Path) -> None:
    _python_repo(tmp_path)
    assert _cli("--root", str(tmp_path), "setup", "--no-install").returncode == 0
    with (tmp_path / ".ruff-strict.toml").open("a") as handle:
        handle.write("\n# local edit\n")

    proc = _cli("--root", str(tmp_path), "doctor")
    assert proc.returncode == 1
    assert "drifted" in proc.stdout


def test_doctor_fails_when_the_basedpyright_companion_is_edited(tmp_path: Path) -> None:
    _python_repo(tmp_path)
    assert _cli("--root", str(tmp_path), "setup", "--no-install").returncode == 0
    with (tmp_path / ".basedpyright-strict.json").open("a") as handle:
        handle.write("\n// local edit\n")

    proc = _cli("--root", str(tmp_path), "doctor")
    assert proc.returncode == 1
    assert ".basedpyright-strict.json" in proc.stdout
    assert "drifted" in proc.stdout


def test_doctor_fails_when_the_syncpack_companion_is_edited(tmp_path: Path) -> None:
    _typescript_repo(tmp_path)
    assert _cli("--root", str(tmp_path), "setup", "--no-install").returncode == 0
    (tmp_path / "syncpack.strict.mts").write_text("export default {};\n")

    proc = _cli("--root", str(tmp_path), "doctor")
    assert proc.returncode == 1
    assert "syncpack.strict.mts" in proc.stdout
    assert "syncpack companion config differs from the installed bundle" in proc.stdout


def test_setup_accepts_several_configs(tmp_path: Path) -> None:
    _python_repo(tmp_path)
    assert (
        _cli("--root", str(tmp_path), "setup", "--config", "ruff", "--config", "pyright", "--no-install").returncode
        == 0
    )
    assert (tmp_path / ".ruff-strict.toml").is_file()
    assert (tmp_path / ".pyright-strict.json").is_file()
    assert (tmp_path / ".basedpyright-strict.json").is_file()
    assert not (tmp_path / "eslint.strict.mjs").exists()


def test_init_writes_the_whole_python_wiring(tmp_path: Path) -> None:
    _python_repo(tmp_path)
    proc = _cli("--root", str(tmp_path), "setup", "--no-install")
    assert proc.returncode == 0, proc.stderr

    assert (tmp_path / ".ruff-strict.toml").is_file()
    assert (tmp_path / ".pyright-strict.json").is_file()
    assert (tmp_path / ".basedpyright-strict.json").is_file()
    assert (tmp_path / manifest.MANIFEST_NAME).is_file()
    assert (tmp_path / ".pre-commit-config.yaml").is_file()
    assert '"extends": ".basedpyright-strict.json"' in (tmp_path / "pyrightconfig.json").read_text()

    pyproject = tomllib.loads((tmp_path / "pyproject.toml").read_text())
    assert pyproject["tool"]["ruff"]["extend"] == ".ruff-strict.toml"


def test_init_wires_an_empty_pyright_config(tmp_path: Path) -> None:
    _python_repo(tmp_path)
    (tmp_path / "pyrightconfig.json").write_text("{}\n", encoding="utf-8")

    proc = _cli("--root", str(tmp_path), "setup", "--no-install")

    assert proc.returncode == 0, proc.stderr
    assert json.loads((tmp_path / "pyrightconfig.json").read_text()) == {
        "extends": ".basedpyright-strict.json",
        "pythonVersion": "3.14",
    }


@pytest.mark.parametrize("table", ["pyright", "basedpyright"])
def test_init_refuses_a_pyproject_pyright_authority_that_cannot_extend_json(tmp_path: Path, table: str) -> None:
    _python_repo(tmp_path)
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(
        f'{pyproject.read_text(encoding="utf-8")}\n[tool.{table}]\nextends = ".pyright-strict.json"\n',
        encoding="utf-8",
    )

    proc = _cli("--root", str(tmp_path), "setup", "--no-install")

    assert proc.returncode == 2
    assert "cannot inherit the canonical JSON configuration" in proc.stderr
    assert not (tmp_path / "pyrightconfig.json").exists()


def test_init_refuses_to_replace_an_existing_pyright_parent(tmp_path: Path) -> None:
    _python_repo(tmp_path)
    config = tmp_path / "pyrightconfig.json"
    original = '{"extends": "./company-pyright.json"}\n'
    config.write_text(original, encoding="utf-8")

    proc = _cli("--root", str(tmp_path), "setup", "--no-install")

    assert proc.returncode == 2
    assert "already extends" in proc.stderr
    assert config.read_text(encoding="utf-8") == original
    assert not (tmp_path / manifest.MANIFEST_NAME).exists()


def test_init_refuses_to_create_a_competing_config_beside_pyright_jsonc(tmp_path: Path) -> None:
    _python_repo(tmp_path)
    config = tmp_path / "pyrightconfig.jsonc"
    original = '{ /* keep this comment */ "typeCheckingMode": "strict" }\n'
    config.write_text(original, encoding="utf-8")

    proc = _cli("--root", str(tmp_path), "setup", "--no-install")

    assert proc.returncode == 2
    assert "pyrightconfig.jsonc" in proc.stderr
    assert config.read_text(encoding="utf-8") == original
    assert not (tmp_path / "pyrightconfig.json").exists()


@pytest.mark.parametrize(
    "requires_python",
    [">=3.10", ">=3.16", ">=4", "not-a-spec"],
)
def test_init_rejects_a_consumer_outside_the_python314_policy_floor(tmp_path: Path, requires_python: str) -> None:
    _python_repo(tmp_path)
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(
        pyproject.read_text(encoding="utf-8").replace(
            'requires-python = ">=3.14"', f'requires-python = "{requires_python}"'
        ),
        encoding="utf-8",
    )

    proc = _cli("--root", str(tmp_path), "setup", "--no-install")

    assert proc.returncode == 2
    assert "Python Standards profile" in proc.stderr
    assert not (tmp_path / ".ruff-strict.toml").exists()
    assert not (tmp_path / "pyrightconfig.json").exists()


@pytest.mark.parametrize("existing", [False, True])
def test_setup_adopts_python315_without_changing_the_shared_314_floor(tmp_path: Path, existing: bool) -> None:
    _python_repo(tmp_path)
    pyproject = tmp_path / "pyproject.toml"
    text = pyproject.read_text(encoding="utf-8").replace('">=3.14"', '">=3.15,<3.16"')
    if existing:
        text += '\n[tool.ruff]\nextend = ".ruff-strict.toml"\ntarget-version = "py314"\n'
        (tmp_path / "pyrightconfig.json").write_text(
            '{"extends": ".basedpyright-strict.json", "pythonVersion": "3.14"}\n', encoding="utf-8"
        )
    pyproject.write_text(text, encoding="utf-8")

    result = _cli("--root", str(tmp_path), "setup", "--no-install")

    assert result.returncode == 0, result.stderr
    project = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    assert project["tool"]["ruff"]["target-version"] == "py315"
    assert json.loads((tmp_path / "pyrightconfig.json").read_text(encoding="utf-8"))["pythonVersion"] == "3.15"
    assert tomllib.loads((tmp_path / ".ruff-strict.toml").read_text(encoding="utf-8"))["target-version"] == "py314"
    before = pyproject.read_text(encoding="utf-8")
    repeated = _cli("--root", str(tmp_path), "setup", "--no-install")
    assert repeated.returncode == 0, repeated.stderr
    assert pyproject.read_text(encoding="utf-8") == before


def test_init_rejects_a_python_project_without_requires_python(tmp_path: Path) -> None:
    _python_repo(tmp_path)
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(
        pyproject.read_text(encoding="utf-8").replace('requires-python = ">=3.14"\n', ""),
        encoding="utf-8",
    )

    proc = _cli("--root", str(tmp_path), "setup", "--no-install")

    assert proc.returncode == 2
    assert "requires-python must be a valid specifier targeting Python 3.14 or 3.15" in proc.stderr


def test_init_migrates_the_legacy_pyright_parent_idempotently(tmp_path: Path) -> None:
    _python_repo(tmp_path)
    config = tmp_path / "pyrightconfig.json"
    config.write_text('{"extends": ".pyright-strict.json", "include": ["src"]}\n', encoding="utf-8")

    first = _cli("--root", str(tmp_path), "setup", "--no-install")
    second = _cli("--root", str(tmp_path), "setup", "--no-install")

    assert first.returncode == 0, first.stderr
    assert second.returncode == 0, second.stderr
    assert json.loads(config.read_text(encoding="utf-8")) == {
        "extends": ".basedpyright-strict.json",
        "include": ["src"],
        "pythonVersion": "3.14",
    }


def test_legacy_setup_profile_selects_canonical_artifacts(tmp_path: Path) -> None:
    _python_repo(tmp_path)
    proc = _cli("--root", str(tmp_path), "setup", "--profile", "application", "--no-install")
    assert proc.returncode == 0, proc.stderr

    adopted = manifest.load(tmp_path)
    assert adopted is not None
    assert "profile" not in tomllib.loads((tmp_path / manifest.MANIFEST_NAME).read_text())
    expected = CONFIGS_DIR / "ruff.strict.toml"
    assert (
        tmp_path / ".ruff-strict.toml"
    ).read_bytes() == expected.read_bytes()  # sarj-noqa: SARJ402 -- generated config bytes are the adoption contract


def test_setup_explicit_configs_update_manifest_without_losing_exclusions(tmp_path: Path) -> None:
    _typescript_repo(tmp_path)
    first = _cli("--root", str(tmp_path), "setup", "--config", "markdownlint", "--no-install")
    assert first.returncode == 0, first.stderr
    assert _cli("--root", str(tmp_path), "exclude", "add", "path", "generated/**").returncode == 0

    second = _cli("--root", str(tmp_path), "setup", "--config", "typescript", "--no-install")

    assert second.returncode == 0, second.stderr
    adopted = manifest.load(tmp_path)
    assert adopted is not None
    assert adopted.configs == ("typescript",)
    assert adopted.excluded_paths == ("generated/**",)
    assert (tmp_path / "oxlint.strict.mts").is_file()


def test_setup_preserves_every_supported_manifest_policy_section(tmp_path: Path) -> None:
    _typescript_repo(tmp_path)
    first = _cli("--root", str(tmp_path), "setup", "--config", "markdownlint", "--no-install")
    assert first.returncode == 0, first.stderr
    path = tmp_path / manifest.MANIFEST_NAME
    adopted = manifest.load(tmp_path)
    assert adopted is not None
    current = replace(
        adopted,
        durable_artifacts=("evidence/**",),
        knip_application=True,
        terraform_guard_contracts=".sarj-terraform-guards.json",
        terraform_module_summaries=True,
    ).render()
    path.write_text(
        f'{current}\n[text]\nexclude = ["templates/**"]\n\n[doctor]\nexclude = ["tests/fixtures/**"]\n'
        '\n[baseline]\ndiagnostics = "quality/diagnostics.json"\n'
        '\n[ci]\nbootstrap = ["yarn generate"]\n',
        encoding="utf-8",
    )

    second = _cli("--root", str(tmp_path), "setup", "--config", "typescript", "--no-install")

    assert second.returncode == 0, second.stderr
    adopted = manifest.load(tmp_path)
    assert adopted is not None
    assert adopted.durable_artifacts == ("evidence/**",)
    assert adopted.text_excluded_paths == ("templates/**",)
    assert adopted.doctor_excluded_paths == ("tests/fixtures/**",)
    assert adopted.diagnostic_baseline == "quality/diagnostics.json"
    assert adopted.terraform_guard_contracts == ".sarj-terraform-guards.json"
    assert adopted.terraform_module_summaries
    assert adopted.ci_bootstrap == ("yarn generate",)
    assert adopted.knip_application


def test_sync_uses_canonical_config_with_legacy_profile(tmp_path: Path) -> None:
    _typescript_repo(tmp_path)
    assert _cli("--root", str(tmp_path), "setup", "--profile", "application", "--no-install").returncode == 0
    assert (
        (tmp_path / "oxlint.strict.mts").read_bytes() == OXLINT_STRICT.read_bytes()
    )  # sarj-noqa: SARJ402 -- generated config bytes are the adoption contract
    assert _cli("--root", str(tmp_path), "doctor").returncode == 0


@pytest.mark.parametrize("profile", ["standard", "application"])
def test_all_adopted_ruff_configs_reject_preferred_stack_import(tmp_path: Path, profile: str) -> None:
    pytest.importorskip("ruff", reason="ruff not installed in this env")
    _python_repo(tmp_path)
    assert _cli("--root", str(tmp_path), "setup", "--profile", profile, "--no-install").returncode == 0
    probe = tmp_path / "probe.py"
    probe.write_text("import argparse\n")

    proc = subprocess.run(
        [sys.executable, "-m", "ruff", "check", "--no-cache", str(probe)],
        capture_output=True,
        text=True,
        cwd=tmp_path,
        check=False,
    )

    assert proc.returncode == 1
    assert "banned-api: `argparse` is banned" in proc.stdout
    assert "LIB001" in proc.stdout


@pytest.mark.parametrize("profile", ["standard", "application"])
def test_adopted_ruff_uses_the_python314_target_for_str_enum_modernization(
    tmp_path: Path,
    profile: str,
) -> None:
    pytest.importorskip("ruff", reason="ruff not installed in this env")
    _python_repo(tmp_path)
    assert _cli("--root", str(tmp_path), "setup", "--profile", profile, "--no-install").returncode == 0
    package = tmp_path / "src" / "app"
    package.mkdir()
    (package / "__init__.py").touch()
    (package / "status.py").write_text(
        'from enum import Enum\n\n\nclass Status(str, Enum):\n    ACTIVE = "active"\n    INACTIVE = "inactive"\n',
        encoding="utf-8",
    )

    proc = subprocess.run(
        [sys.executable, "-m", "ruff", "check", "--no-cache", "--output-format", "json", "."],
        capture_output=True,
        text=True,
        cwd=tmp_path,
        check=False,
    )
    assert proc.stdout.count('"code": "UP042"') == 1
    assert proc.returncode == 1


def test_init_keeps_standards_out_of_the_consumer_environment(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _python_repo(tmp_path)
    commands: list[lifecycle.Command] = []

    def execute(planned: Iterable[lifecycle.Command]) -> int:
        commands.extend(planned)
        return 0

    monkeypatch.setattr(lifecycle, "execute", execute)  # sarj-noqa: SARJ445 -- intercepts setup command dispatch

    assert main(["--root", str(tmp_path), "setup", "--no-install"]) == 0
    assert commands == []
    assert "sarj-standards" not in (tmp_path / "pyproject.toml").read_text(encoding="utf-8")


def test_init_no_install_prints_every_skipped_setup_command(tmp_path: Path) -> None:
    _python_repo(tmp_path)
    (tmp_path / ".git").mkdir()

    proc = _cli("--root", str(tmp_path), "setup", "--no-install")

    assert proc.returncode == 0, proc.stderr
    assert "dependency and hook installation was skipped" in proc.stdout
    assert "uv add --dev" not in proc.stdout
    assert "pre-commit install" in proc.stdout
    hook = (tmp_path / ".pre-commit-config.yaml").read_text(encoding="utf-8")
    assert BOOTSTRAP_COMMAND in hook


def test_inspect_reports_detected_adoption(tmp_path: Path) -> None:
    _python_repo(tmp_path)
    assert _cli("--root", str(tmp_path), "setup", "--no-install").returncode == 0

    parsed: object = json.loads(lifecycle.inspection_json(tmp_path))  # pyright: ignore[reportAny] -- untyped stdlib boundary
    inspected = manifest.as_table(parsed)

    assert inspected["adopted_version"] == __version__
    assert inspected["profile"] == "standard"
    assert inspected["python_root"] == "."


def test_init_writes_a_typescript_entrypoint_with_an_override_seam(tmp_path: Path) -> None:
    _typescript_repo(tmp_path)
    proc = _cli("--root", str(tmp_path), "setup", "--no-install")
    assert proc.returncode == 0, proc.stderr

    entrypoint = (tmp_path / "oxlint.config.mts").read_text()
    assert 'import { createConfig, ignorePatterns } from "./oxlint.strict.mts"' in entrypoint
    assert "extends: [managed]" in entrypoint
    assert "ignorePatterns: [\n    ...ignorePatterns,\n  ]" in entrypoint
    assert 'testFrameworks: ["vitest", "bun", "node", "testing-library", "playwright"]' in entrypoint
    assert "repository-specific decision" in entrypoint
    assert "unicorn/filename-case" in entrypoint
    assert (tmp_path / "oxlint.strict.mts").read_bytes() == OXLINT_STRICT.read_bytes()
    assert (tmp_path / "oxfmt.strict.mts").read_bytes() == (CONFIGS_DIR / "oxfmt.strict.mts").read_bytes()
    # No formatter to migrate: the default style is seeded without running oxfmt.
    assert 'from "./oxfmt.strict.mts"' in (tmp_path / "oxfmt.config.mts").read_text(encoding="utf-8")
    assert json.loads((tmp_path / "doctor.config.json").read_text(encoding="utf-8")) == json.loads(
        (CONFIGS_DIR / "doctor.config.json").read_text(encoding="utf-8")
    )
    assert not (tmp_path / ".ruff-strict.toml").exists()
    scripts = manifest.table_field(
        manifest.as_table(parse_json((tmp_path / "package.json").read_text(encoding="utf-8"))), "scripts"
    )
    assert scripts["lint"] == "code-standards check --trust-repository-code"
    assert scripts["format"] == "oxfmt"
    assert scripts["format:check"] == "oxfmt --check"
    repository = tomllib.loads((tmp_path / ".repo-standards/repository.toml").read_text(encoding="utf-8"))
    assert "repository/artifacts/untyped-javascript" not in repository.get("enabled_rules", [])
    assert "javascript" not in repository
    before = (tmp_path / "oxlint.config.mts").read_bytes()
    assert _cli("--root", str(tmp_path), "setup", "--no-install").returncode == 0
    assert (tmp_path / "oxlint.config.mts").read_bytes() == before
    assert not list(tmp_path.glob("eslint.*"))


def test_syncpack_preset_drift_is_detected_and_repaired_without_replacing_local_groups(tmp_path: Path) -> None:
    _typescript_repo(tmp_path)
    consumer = tmp_path / ".syncpackrc.ts"
    consumer.write_text('import strict from "./syncpack.strict.mts";\nexport default strict;\n')
    original = consumer.read_bytes()
    plan = service.plan_sync(tmp_path, configs=("typescript",))
    assert service.apply_sync(plan, force=True).status == 0
    shared = tmp_path / "syncpack.strict.mts"
    assert shared.read_bytes() == (CONFIGS_DIR / "syncpack.strict.mts").read_bytes()
    shared.write_text("export default {};\n")
    assert service.apply_sync(plan, check=True).status == 1
    assert service.apply_sync(plan, force=True).status == 0
    assert service.apply_sync(plan, check=True).status == 0
    assert consumer.read_bytes() == original


@pytest.mark.parametrize(
    ("root_fields", "workspace_fields", "status"),
    [
        ({"dependencies": {"example": "1.0.0"}}, {"dependencies": {"example": "1.0.0"}}, 0),
        ({"dependencies": {"example": "1.0.0"}}, {"dependencies": {"example": "2.0.0"}}, 1),
        ({"resolutions": {"example": ">=2.0.0 <3"}}, {"dependencies": {"example": "1.0.0"}}, 0),
        ({"packageManager": "yarn@4.18.1"}, {"packageManager": "yarn@4.17.0"}, 1),
    ],
    ids=["matching-runtime", "mismatched-runtime", "security-floor", "package-manager-drift"],
)
def test_syncpack_native_policy_preserves_boundaries_and_rejects_version_drift(
    tmp_path: Path, root_fields: dict[str, JsonValue], workspace_fields: dict[str, JsonValue], status: int
) -> None:
    (tmp_path / "package.json").write_text(
        json.dumps(
            {
                "name": "root",
                "version": "1.0.0",
                "private": True,
                "type": "module",
                "workspaces": ["packages/*"],
                **root_fields,
            }
        )
    )
    workspace = tmp_path / "packages/example"
    workspace.mkdir(parents=True)
    (workspace / "package.json").write_text(json.dumps({"name": "workspace", "version": "1.0.0", **workspace_fields}))
    shutil.copyfile(CONFIGS_DIR / "syncpack.strict.mts", tmp_path / "syncpack.strict.mts")
    (tmp_path / ".syncpackrc.ts").write_text('import strict from "./syncpack.strict.mts";\nexport default strict;\n')
    command = REPO_ROOT / "packages/typescript/node_modules/.bin/syncpack"
    result = subprocess.run(
        [str(command), "lint", "--no-ansi"], cwd=tmp_path, check=False, capture_output=True, text=True, timeout=30
    )
    assert result.returncode == status, result.stdout + result.stderr


def test_generated_typescript_entrypoint_is_compiler_checked(tmp_path: Path) -> None:
    modules = REPO_ROOT / "packages/typescript/node_modules"
    compiler = modules / ".bin/tsrs"
    if shutil.which("node") is None or not compiler.is_file() or not (modules / "oxlint").is_dir():
        pytest.skip("requires the repository's locked tsrs and Oxlint")
    _typescript_repo(tmp_path)
    (tmp_path / "node_modules").symlink_to(modules, target_is_directory=True)
    assert _cli("--root", str(tmp_path), "setup", "--no-install").returncode == 0
    assert (tmp_path / "oxlint.strict.mts").read_bytes() == OXLINT_STRICT.read_bytes()
    entrypoint = tmp_path / "oxlint.config.mts"
    before = entrypoint.read_text(encoding="utf-8")
    assert "extends: [managed]" in before
    # Both the synced preset and the repository-owned entrypoint stay type-checked.
    command = (
        str(compiler),
        "--strict",
        "--noEmit",
        "--allowImportingTsExtensions",
        "--skipLibCheck",
        "--target",
        "ES2025",
        "--module",
        "Preserve",
        "--moduleResolution",
        "Bundler",
        "--types",
        "node",
        str(entrypoint),
    )
    accepted = subprocess.run(command, cwd=tmp_path, capture_output=True, text=True, check=False, timeout=60)
    assert accepted.returncode == 0, accepted.stdout + accepted.stderr
    for rejected in (
        before.replace("overrides: [\n", "overrides: [\n    { files: 17 },\n"),
        before.replace("createConfig()", 'createConfig({ testFrameworks: ["jest"] })'),
    ):
        assert rejected != before
        entrypoint.write_text(rejected, encoding="utf-8")
        invalid = subprocess.run(command, cwd=tmp_path, capture_output=True, text=True, check=False, timeout=60)
        assert invalid.returncode != 0, "the entrypoint and the preset factory options must keep their types"


def test_init_gives_a_typescript_repo_everything_npm_needs(tmp_path: Path) -> None:
    _typescript_repo(tmp_path)
    proc = _cli("--root", str(tmp_path), "setup", "--no-install")
    assert "npm install --ignore-scripts" in proc.stdout
    parsed: object = json.loads(  # pyright: ignore[reportAny] -- untyped stdlib boundary
        (tmp_path / "package.json").read_text(encoding="utf-8")
    )
    package = manifest.as_table(parsed)
    assert manifest.table_field(package, "devDependencies") == manifest.typescript_peers()


def test_setup_converges_peers_duplicated_across_dependency_sections(tmp_path: Path) -> None:
    _typescript_repo(tmp_path)
    peers = manifest.typescript_peers()
    package_path = tmp_path / "package.json"
    package_path.write_text(
        json.dumps(
            {
                "name": "web",
                "dependencies": {
                    "@sarj/eslint-plugin": peers["@sarj/eslint-plugin"],
                    "oxlint": peers["oxlint"],
                    "runtime": "1.0.0",
                },
                "devDependencies": {"@sarj/eslint-plugin": "8.0.0", "oxlint": "8.0.0", "test-only": "1.0.0"},
            }
        ),
        encoding="utf-8",
    )

    proc = _cli("--root", str(tmp_path), "setup", "--no-install")

    assert proc.returncode == 0, proc.stderr
    parsed: object = json.loads(package_path.read_text(encoding="utf-8"))  # pyright: ignore[reportAny] -- inspect the stdlib decoder's untyped JSON payload before asserting the serialized contract.
    package = manifest.as_table(parsed)
    runtime = manifest.table_field(package, "dependencies")
    development = manifest.table_field(package, "devDependencies")
    assert runtime["@sarj/eslint-plugin"] == peers["@sarj/eslint-plugin"]
    assert runtime["oxlint"] == peers["oxlint"]
    assert runtime["runtime"] == "1.0.0"
    assert "@sarj/eslint-plugin" not in development
    assert "oxlint" not in development
    assert development["test-only"] == "1.0.0"
    assert _cli("--root", str(tmp_path), "setup", "--no-install").returncode == 0


@pytest.mark.parametrize(
    ("lockfile", "declared", "expected"),
    [
        pytest.param("package-lock.json", "1.91.0", manifest.typescript_peers()["oxlint"], id="moves-with-oxlint"),
        pytest.param("package-lock.json", "^1.91.0", manifest.typescript_peers()["oxlint"], id="pins-a-range"),
        pytest.param("package-lock.json", "workspace:*", "workspace:*", id="keeps-a-local-package"),
        pytest.param("package-lock.json", None, None, id="is-not-added"),
        pytest.param("pnpm-lock.yaml", "1.91.0", "1.91.0", id="pnpm-age-exemption-does-not-cover-it"),
        pytest.param("yarn.lock", "1.91.0", "1.91.0", id="yarn-age-exemption-does-not-cover-it"),
    ],
)
def test_setup_moves_oxlint_plugins_with_oxlint_where_both_face_the_same_age_gate(
    tmp_path: Path, lockfile: str, declared: str | None, expected: str | None
) -> None:
    _typescript_repo(tmp_path)
    (tmp_path / "package-lock.json").unlink(missing_ok=True)
    (tmp_path / lockfile).write_text("{}\n" if lockfile.endswith(".json") else "", encoding="utf-8")
    package_path = tmp_path / "package.json"
    companions = {} if declared is None else {"@oxlint/plugins": declared}
    package_path.write_text(json.dumps({"name": "web", "devDependencies": {"oxlint": "1.91.0", **companions}}))

    proc = _cli("--root", str(tmp_path), "setup", "--no-install")

    assert proc.returncode == 0, proc.stderr
    development = manifest.table_field(manifest.as_table(parse_json(package_path.read_text())), "devDependencies")
    assert development["oxlint"] == manifest.typescript_peers()["oxlint"]
    assert development.get("@oxlint/plugins") == expected


def test_setup_refuses_to_major_bump_lint_tooling_in_runtime_dependencies(tmp_path: Path) -> None:
    _typescript_repo(tmp_path)
    package_path = tmp_path / "package.json"
    original = json.dumps(
        {
            "name": "web",
            "dependencies": {"oxlint": "^0.0.0", "runtime": "1.0.0"},
        }
    )
    package_path.write_text(original, encoding="utf-8")

    proc = _cli("--root", str(tmp_path), "setup", "--no-install")

    assert proc.returncode == 2
    assert "will not silently change its major version" in proc.stderr
    assert "Move lint tooling to devDependencies" in proc.stderr
    assert package_path.read_text(encoding="utf-8") == original


def test_setup_conservatively_excludes_detected_generated_python_clients(tmp_path: Path) -> None:
    python = tmp_path / "python"
    python.mkdir()
    _python_repo(python)

    platform = python / "platform_client"
    package = platform / "platform_client"
    package.mkdir(parents=True)
    (package / "client.py").write_text("CLIENT = object()\n", encoding="utf-8")
    (platform / "codegen.config.yml").write_text("package_name_override: platform_client\n", encoding="utf-8")
    (platform / "generate.py").write_text("# invokes openapi-python-client\n", encoding="utf-8")
    (platform / "pyproject.toml").write_text(
        '[project]\nname = "platform-client"\ndescription = "Generated API client"\n'
        '[tool.hatch.build.targets.wheel]\npackages = ["platform_client"]\n',
        encoding="utf-8",
    )

    sdk = python / "sdk"
    generated_source = sdk / "src" / "sdk" / "client.py"
    generated_source.parent.mkdir(parents=True)
    generated_source.write_text(
        '"""Code generated by Speakeasy (https://speakeasy.com). DO NOT EDIT."""\n', encoding="utf-8"
    )
    (sdk / ".speakeasy").mkdir()
    (sdk / ".speakeasy" / "gen.yaml").write_text("configVersion: 2.0.0\n", encoding="utf-8")
    (sdk / "pyproject.toml").write_text('[project]\nname = "sdk"\n', encoding="utf-8")

    manual = python / "manual_sdk"
    (manual / "src" / "manual_sdk").mkdir(parents=True)
    (manual / ".speakeasy").mkdir()
    (manual / ".speakeasy" / "gen.yaml").write_text("configVersion: 2.0.0\n", encoding="utf-8")
    (manual / "src" / "manual_sdk" / "client.py").write_text("# maintained by hand\n", encoding="utf-8")
    (manual / "pyproject.toml").write_text('[project]\nname = "manual-sdk"\n', encoding="utf-8")

    proc = _cli("--root", str(tmp_path), "setup", "--no-install")

    assert proc.returncode == 0, proc.stderr
    adopted = manifest.load(tmp_path)
    assert adopted is not None
    assert adopted.excluded_paths == (
        "python/platform_client/platform_client/**",
        "python/sdk/**",
    )


def test_init_prints_a_ci_snippet_with_the_unified_gate(tmp_path: Path) -> None:
    _python_repo(tmp_path)
    proc = _cli("--root", str(tmp_path), "setup", "--no-install")
    assert ".github/workflows/standards.yml" in proc.stdout
    assert "add this CI step" not in proc.stdout


def test_ci_snippet_for_a_typescript_repo_does_not_require_a_python_project(
    tmp_path: Path,
) -> None:
    _typescript_repo(tmp_path)
    proc = _cli("--root", str(tmp_path), "setup", "--no-install")
    workflow = (tmp_path / ".github" / "workflows" / "standards.yml").read_text(encoding="utf-8")
    assert "uv run --frozen" not in proc.stdout
    assert ".github/workflows/standards.yml" in proc.stdout
    assert "fetch-depth: 0" in workflow
    assert "  push:\n    branches: [main]\n" in workflow
    assert "  merge_group:\n" in workflow
    assert "(github.event.pull_request.base.sha || github.event.merge_group.base_sha ||" in workflow
    assert "check --staged" not in workflow


def test_generated_ci_base_expression_passes_native_actionlint(tmp_path: Path) -> None:
    _python_repo(tmp_path)
    workflow = tmp_path / ".github" / "workflows" / "standards.yml"
    workflow.parent.mkdir(parents=True)
    workflow.write_text(scaffold.github_ci_workflow(tmp_path), encoding="utf-8")
    actionlint = shutil.which("actionlint")
    assert actionlint is not None, "native actionlint is required for generated workflow validation"
    completed = subprocess.run(
        (actionlint, str(workflow)), cwd=tmp_path, check=False, capture_output=True, text=True, timeout=30
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr


@pytest.mark.parametrize(
    ("event", "created", "base_kind", "expected_base_present", "expected_exit", "expected_baselined"),
    [
        pytest.param("push", "true", "zero", False, 0, 1, id="initial-push"),
        pytest.param("push", "false", "head", True, 0, 1, id="ordinary-push"),
        pytest.param("pull_request", "", "head", True, 0, 1, id="pull-request"),
        pytest.param("merge_group", "", "head", True, 0, 1, id="merge-group"),
        pytest.param("pull_request", "true", "zero", True, 1, 0, id="nonpush-zero-fails-closed"),
        pytest.param("push", "false", "zero", True, 1, 0, id="noncreated-zero-fails-closed"),
        pytest.param("push", "true", "malformed", True, 1, 0, id="malformed-base-fails-closed"),
        pytest.param("workflow_dispatch", "", "missing", False, 0, 1, id="dispatch-without-base"),
    ],
)
def test_generated_ci_initial_push_keeps_native_baseline_boundaries(
    tmp_path: Path,
    event: str,
    created: str,
    base_kind: str,
    *,
    expected_base_present: bool,
    expected_exit: int,
    expected_baselined: int,
) -> None:
    _python_repo(tmp_path)
    (tmp_path / "app.py").write_text("logger.info('inherited', token=token)\n", encoding="utf-8")
    adopted = manifest.Manifest(
        __version__, (), ".", ".", hook_manager="none", diagnostic_baseline="diagnostic-baseline.json"
    )
    (tmp_path / manifest.MANIFEST_NAME).write_text(adopted.render(), encoding="utf-8")
    report = api.Standards(tmp_path).analyze(["app.py"], mode=api.AnalysisMode.RAW, rules=["python:no-secret-in-log"])
    assert len(report.diagnostics) == 1
    (tmp_path / "diagnostic-baseline.json").write_text(
        baseline.render(
            report.diagnostics,
            bundle_version=__version__,
            consumer_base_sha="0" * 40,
            catalog_digest=baseline.bundled_catalog_digest(),
        ),
        encoding="utf-8",
    )
    for arguments in (
        ("init", "-q"),
        ("add", "."),
        ("-c", "user.name=CI Test", "-c", "user.email=ci@example.invalid", "commit", "-qm", "initial"),
    ):
        subprocess.run(("git", *arguments), cwd=tmp_path, check=True, capture_output=True)
    head = subprocess.check_output(("git", "rev-parse", "HEAD"), cwd=tmp_path, text=True).strip()
    parsed = manifest.as_table(parse_yaml(scaffold.github_ci_workflow(tmp_path)))
    job = manifest.table_field(manifest.table_field(parsed, "jobs"), "standards")
    steps = normalize_json_value(job["steps"])
    assert isinstance(steps, list)
    step = next(item for item in steps if isinstance(item, dict) and item.get("name") == "Run standards")
    assert isinstance(step, dict)
    assert step["shell"] == "bash"
    assert isinstance(step["env"], dict)
    assert step["env"]["SARJ_STANDARDS_BASE"] == (
        "${{ !(github.event_name == 'push' && github.event.created && "
        "github.event.before == '0000000000000000000000000000000000000000') && "
        "(github.event.pull_request.base.sha || github.event.merge_group.base_sha || "
        "github.event.before) || '' }}"
    )
    command = step["run"]
    assert isinstance(command, str)
    native_command = f"{BOOTSTRAP_COMMAND} check --trust-repository-code --format github"
    assert command.count(native_command) == 1
    probe = (
        "import json, os; from sarj_standards import api; "
        "report = api.Standards('.').analyze(['app.py'], rules=['python:no-secret-in-log']); "
        "print(json.dumps({'base': os.environ.get('SARJ_STANDARDS_BASE'), "
        "'baselined': sum(tool.baselined_count for tool in report.tools), "
        "'completion': report.completion.value})); raise SystemExit(report.exit_code)"
    )
    command = command.replace(native_command, shlex.join((sys.executable, "-c", probe)))
    environment = credential_free_environment()
    environment["GITHUB_EVENT_NAME"] = event
    selected = {"zero": "0" * 40, "head": head, "malformed": "not-a-commit", "missing": None}[base_kind]
    event_file = tmp_path / "github-event.json"
    event_file.write_text(
        json.dumps(
            {
                "push": {"created": created == "true", "before": selected},
                "pull_request": {"pull_request": {"base": {"sha": selected}}},
                "merge_group": {"merge_group": {"base_sha": selected}},
                "workflow_dispatch": {},
            }[event]
        ),
        encoding="utf-8",
    )
    environment["GITHUB_EVENT_PATH"] = str(event_file)
    # GitHub resolves the declarative expression before launching the native command.
    environment["SARJ_STANDARDS_BASE"] = selected if expected_base_present and selected is not None else ""
    completed = subprocess.run(
        ("bash", "--noprofile", "--norc", "-e", "-o", "pipefail", "-c", command),
        cwd=tmp_path,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert completed.returncode == expected_exit, completed.stderr
    observed = parse_json(completed.stdout)
    assert isinstance(observed, dict)
    assert observed == {
        "base": selected if expected_base_present else "",
        "baselined": expected_baselined,
        "completion": "complete",
    }


def test_setup_repairs_an_outdated_managed_yarn_workflow(tmp_path: Path) -> None:
    package = _typescript_repo(tmp_path) / "package.json"
    package.write_text('{"name":"web","private":true,"packageManager":"yarn@4.15.0"}\n', encoding="utf-8")
    (tmp_path / "yarn.lock").write_text("__metadata:\n  version: 8\n", encoding="utf-8")
    first = _cli("--root", str(tmp_path), "setup", "--no-install")
    workflow = tmp_path / ".github" / "workflows" / "standards.yml"
    workflow.write_text(
        workflow.read_text(encoding="utf-8").replace("--mode=skip-build", "--mode=skip-builds"),
        encoding="utf-8",
    )

    second = _cli("--root", str(tmp_path), "setup", "--no-install")

    assert first.returncode == 0, first.stderr
    assert second.returncode == 0, second.stderr
    assert "--mode=skip-builds" not in workflow.read_text(encoding="utf-8")
    assert "--mode=skip-build" in workflow.read_text(encoding="utf-8")


def test_nested_python_project_uses_the_same_isolated_launcher(tmp_path: Path) -> None:
    python = tmp_path / "python"
    python.mkdir()
    _python_repo(python)

    plan = scaffold.build_plan(tmp_path, force=False)
    hook = next(contents for path, contents in plan.writes if path.name == ".pre-commit-config.yaml")
    snippet = scaffold.ci_snippet()

    expected = BOOTSTRAP_COMMAND
    assert expected in hook
    assert expected in snippet
    assert "--project python" not in hook


def test_init_is_idempotent(tmp_path: Path) -> None:
    _python_repo(tmp_path)
    assert _cli("--root", str(tmp_path), "setup", "--no-install").returncode == 0
    before = (tmp_path / "pyproject.toml").read_text()

    second = _cli("--root", str(tmp_path), "setup", "--no-install")
    assert second.returncode == 0
    assert (tmp_path / "pyproject.toml").read_text() == before
    assert "already extends" in second.stdout


def test_init_dry_run_writes_nothing(tmp_path: Path) -> None:
    _python_repo(tmp_path)
    proc = _cli("--root", str(tmp_path), "setup", "--dry-run", "--no-install")
    assert proc.returncode == 0
    assert "would write" in proc.stdout
    assert not (tmp_path / ".ruff-strict.toml").exists()
    assert not (tmp_path / manifest.MANIFEST_NAME).exists()


def test_init_on_an_empty_directory_adopts_repository_wide_policy(tmp_path: Path) -> None:
    proc = _cli("--root", str(tmp_path), "setup", "--no-install")
    assert proc.returncode == 0, proc.stderr
    assert "adopting repository-wide policy" in proc.stdout
    assert (tmp_path / ".repo-standards" / "repository.toml").is_file()
    assert (tmp_path / ".pre-commit-config.yaml").is_file()
    commit_policy = tmp_path / ".github" / "workflows" / "commit-policy.yml"
    assert commit_policy.is_file()
    assert (
        f"sarj-ai/repo-standards/pull-request-commits@{manifest.REPO_STANDARDS_REVISION}"
        f" # v{manifest.REPO_STANDARDS_ACTION_VERSION}" in commit_policy.read_text(encoding="utf-8")
    )


def test_commit_policy_only_preserves_existing_language_tooling_and_lefthook_jobs(tmp_path: Path) -> None:
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text("[tool.pyright]\nextends = 'custom.json'\n", encoding="utf-8")
    package = tmp_path / "package.json"
    package.write_text('{"devDependencies":{"eslint":"1.0.0"}}\n', encoding="utf-8")
    lefthook = tmp_path / "lefthook.yml"
    original_lefthook = (
        "pre-commit:\n  commands:\n    consumer:\n      run: custom-check\n"
        "pre-push:\n  commands:\n    consumer:\n      run: custom-push\n"
    )
    lefthook.write_text(original_lefthook, encoding="utf-8")

    first = _cli(
        "--root",
        str(tmp_path),
        "setup",
        "--commit-policy-only",
        "--hooks",
        "lefthook",
        "--no-install",
    )
    converged = lefthook.read_text(encoding="utf-8")
    second = _cli(
        "--root",
        str(tmp_path),
        "setup",
        "--commit-policy-only",
        "--hooks",
        "lefthook",
        "--no-install",
    )

    assert first.returncode == 0, first.stderr
    assert second.returncode == 0, second.stderr
    assert "scope: commit policy only" in first.stdout
    assert pyproject.read_text(encoding="utf-8") == "[tool.pyright]\nextends = 'custom.json'\n"
    assert package.read_text(encoding="utf-8") == '{"devDependencies":{"eslint":"1.0.0"}}\n'
    assert original_lefthook in converged
    assert converged.count("repo-standards-commit-message") == 1
    assert lefthook.read_text(encoding="utf-8") == converged
    assert not (tmp_path / manifest.MANIFEST_NAME).exists()
    assert (tmp_path / ".repo-standards" / "repository.toml").is_file()
    assert (tmp_path / ".github" / "workflows" / "commit-policy.yml").is_file()


def test_commit_policy_only_rejects_language_configuration_options(tmp_path: Path) -> None:
    result = _cli(
        "--root",
        str(tmp_path),
        "setup",
        "--commit-policy-only",
        "--config",
        "ruff",
        "--no-install",
    )

    assert result.returncode == 2
    assert "cannot be combined" in result.stderr
    assert not (tmp_path / ".repo-standards").exists()


def test_doctor_repairs_commit_policy_only_without_full_adoption_manifest(
    tmp_path: Path,
) -> None:
    subprocess.run(("git", "init", "-q"), cwd=tmp_path, check=True, env={})
    setup = _cli("--root", str(tmp_path), "setup", "--commit-policy-only", "--no-install")
    assert setup.returncode == 0, setup.stderr
    config = tmp_path / ".pre-commit-config.yaml"
    config.unlink()

    repaired = _cli("--root", str(tmp_path), "doctor", "--repair", "--no-install")

    assert repaired.returncode == 0, repaired.stdout + repaired.stderr
    assert "doctor.manifest.absent" not in repaired.stdout
    assert "stages: [commit-msg]" in config.read_text(encoding="utf-8")
    assert not (tmp_path / manifest.MANIFEST_NAME).exists()


def test_init_adopts_shared_configs_without_an_ecosystem(tmp_path: Path) -> None:
    proc = _cli(
        "--root",
        str(tmp_path),
        "setup",
        "--config",
        "markdownlint",
        "--config",
        "taplo",
        "--config",
        "yamllint",
        "--no-install",
    )

    assert proc.returncode == 0, proc.stderr
    adopted = manifest.load(tmp_path)
    assert adopted is not None
    assert adopted.configs == ("markdownlint", "taplo", "yamllint")
    assert (tmp_path / ".markdownlint.yaml").is_file()
    assert (tmp_path / ".taplo.toml").is_file()
    assert (tmp_path / ".yamllint.yaml").is_file()
    assert (tmp_path / ".pre-commit-config.yaml").is_file()


@pytest.mark.parametrize(
    "config",
    ["ruff", "pyright", "typescript", "swiftformat", "swiftlint", "ktlint", "detekt", "mobile-security"],
)
def test_init_rejects_ecosystem_config_without_its_project(tmp_path: Path, config: str) -> None:
    proc = _cli("--root", str(tmp_path), "setup", "--config", config, "--no-install")

    assert proc.returncode == 2
    assert "ecosystem-specific" in proc.stderr
    assert not (tmp_path / manifest.MANIFEST_NAME).exists()


def test_init_rejects_mobile_config_in_an_unrelated_python_project(tmp_path: Path) -> None:
    _python_repo(tmp_path)

    proc = _cli("--root", str(tmp_path), "setup", "--config", "swiftlint", "--no-install")

    assert proc.returncode == 2
    assert "ecosystem-specific" in proc.stderr
    assert not (tmp_path / manifest.MANIFEST_NAME).exists()


def test_generated_precommit_block_carries_no_rev(tmp_path: Path) -> None:
    _python_repo(tmp_path)
    assert _cli("--root", str(tmp_path), "setup", "--no-install").returncode == 0
    generated = (tmp_path / ".pre-commit-config.yaml").read_text()
    assert "rev:" not in generated
    assert "repo: local" in generated
    assert f"{BOOTSTRAP_COMMAND} check --staged --fix --trust-repository-code" in generated
    assert "always_run: true" in generated
    assert "files:" not in generated
    assert generated.count("id: sarj-standards-check") == 1
    assert generated.count("id: repo-standards-commit-message") == 1
    assert f"entry: {BOOTSTRAP_COMMAND} commit-message" in generated
    assert "stages: [commit-msg]" in generated
    repository_manifest = (tmp_path / ".repo-standards" / "repository.toml").read_text()
    assert 'repository_id = "' in repository_manifest
    assert "schema_version" not in repository_manifest


def test_setup_migrates_a_repository_manifest_without_explicit_commit_message_config(
    tmp_path: Path,
) -> None:
    path = tmp_path / ".repo-standards" / "repository.toml"
    path.parent.mkdir()
    path.write_text('schema_version = 5\nrepository_id = "example"\ncomponents = []\n')

    result = _cli("--root", str(tmp_path), "setup", "--commit-policy-only", "--no-install")

    assert result.returncode == 0, result.stderr
    assert path.read_text(encoding="utf-8") == 'repository_id = "example"\ncomponents = []\n'


def test_setup_migrates_a_versioned_repository_manifest(tmp_path: Path) -> None:
    path = tmp_path / ".repo-standards" / "repository.toml"
    path.parent.mkdir()
    path.write_text(
        'schema_version = 6 # retired\nrepository_id = "example"\ncomponents = []\n'
        '[commit_message]\nenforcement = "strict"\n',
        encoding="utf-8",
    )

    first = _cli("--root", str(tmp_path), "setup", "--commit-policy-only", "--no-install")
    second = _cli("--root", str(tmp_path), "setup", "--commit-policy-only", "--no-install")

    assert first.returncode == 0, first.stderr
    assert second.returncode == 0, second.stderr
    assert path.read_text(encoding="utf-8") == (
        'repository_id = "example"\ncomponents = []\n[commit_message]\nenforcement = "strict"\n'
    )


def test_doctor_reports_a_duplicate_direct_repo_standards_hook(tmp_path: Path) -> None:
    _python_repo(tmp_path)
    assert _cli("--root", str(tmp_path), "setup", "--no-install").returncode == 0
    config = tmp_path / ".pre-commit-config.yaml"
    config.write_text(
        config.read_text(encoding="utf-8")
        + "\n  - repo: https://github.com/sarj-ai/repo-standards\n"
        + "    rev: 0123456789abcdef0123456789abcdef01234567\n"
        + "    hooks:\n"
        + "      - id: repo-standards-check\n"
        + "        entry: repo-standards check . --staged\n",
        encoding="utf-8",
    )

    result = _cli("--root", str(tmp_path), "doctor")

    assert result.returncode == 1
    assert "doctor.hooks.repository-duplicate" in result.stdout


def test_doctor_requires_the_managed_repository_manifest(tmp_path: Path) -> None:
    _python_repo(tmp_path)
    assert _cli("--root", str(tmp_path), "setup", "--no-install").returncode == 0
    (tmp_path / ".repo-standards" / "repository.toml").unlink()

    result = _cli("--root", str(tmp_path), "doctor")

    assert result.returncode == 1
    assert "doctor.commit-policy.manifest" in result.stdout


def test_duplicate_repository_check_detection_uses_command_semantics(tmp_path: Path) -> None:
    (tmp_path / "lefthook.yml").write_text(
        "pre-commit:\n  commands:\n    repository:\n      run: make check-repo-standards\n",
        encoding="utf-8",
    )

    assert adoption_hooks.runs_direct_repo_standards_check(tmp_path)

    (tmp_path / "lefthook.yml").unlink()
    (tmp_path / ".pre-commit-config.yaml").write_text(
        "repos:\n  - repo: local\n    hooks:\n      - id: repo-standards-check\n        entry: unrelated-command\n",
        encoding="utf-8",
    )

    assert not adoption_hooks.runs_direct_repo_standards_check(tmp_path)


def test_setup_replaces_the_canonical_direct_repo_standards_hook(tmp_path: Path) -> None:
    _python_repo(tmp_path)
    config = tmp_path / ".pre-commit-config.yaml"
    config.write_text(
        "repos:\n"
        "  - repo: https://github.com/sarj-ai/repo-standards\n"
        "    rev: 0123456789abcdef0123456789abcdef01234567\n"
        "    hooks:\n"
        "      - id: repo-standards-check\n",
        encoding="utf-8",
    )

    result = _cli("--root", str(tmp_path), "setup", "--no-install")

    assert result.returncode == 0, result.stderr
    updated = config.read_text(encoding="utf-8")
    assert "github.com/sarj-ai/repo-standards" not in updated
    assert updated.count("id: sarj-standards-check") == 1
    assert "id: repo-standards-check" not in updated


@pytest.mark.parametrize("heading", ["repos: []\n", "repos: [] # keep this comment\n"])
def test_init_opens_an_inline_empty_precommit_repo_list(tmp_path: Path, heading: str) -> None:
    _python_repo(tmp_path)
    config = tmp_path / ".pre-commit-config.yaml"
    config.write_text(heading, encoding="utf-8")

    proc = _cli("--root", str(tmp_path), "setup", "--no-install")

    assert proc.returncode == 0, proc.stderr
    updated = config.read_text(encoding="utf-8")
    assert "repos: []" not in updated
    assert "id: sarj-standards-check" in updated
    if "#" in heading:
        assert "# keep this comment" in updated


def test_init_preserves_an_existing_lefthook_manager(tmp_path: Path) -> None:
    _python_repo(tmp_path)
    (tmp_path / "lefthook.yml").write_text(
        "pre-commit:\n  commands:\n    standards:\n      run: sarj-standards check --staged\n", encoding="utf-8"
    )

    proc = _cli("--root", str(tmp_path), "setup", "--no-install")

    assert proc.returncode == 0, proc.stderr
    assert not (tmp_path / ".pre-commit-config.yaml").exists()
    adopted = manifest.load(tmp_path)
    assert adopted is not None
    assert adopted.hook_manager == "lefthook"
    assert adoption_hooks.lefthook_runs_commit_message_check(tmp_path)


@pytest.mark.parametrize("layout", ["commands", "jobs"])
def test_init_preserves_existing_lefthook_commit_message_commands(tmp_path: Path, layout: str) -> None:
    _python_repo(tmp_path)
    existing = (
        "  commands:\n    consumer:\n      run: consumer-lint {1}\n"
        if layout == "commands"
        else "  jobs:\n    - name: consumer\n      run: consumer-lint {1}\n"
    )
    (tmp_path / "lefthook.yml").write_text(
        "pre-commit:\n  commands:\n    consumer:\n      run: true\ncommit-msg:\n" + existing,
        encoding="utf-8",
    )

    proc = _cli("--root", str(tmp_path), "setup", "--no-install")

    assert proc.returncode == 0, proc.stderr
    updated = (tmp_path / "lefthook.yml").read_text(encoding="utf-8")
    assert "consumer-lint {1}" in updated
    assert updated.count('code-standards commit-message "{1}"') == 1
    assert adoption_hooks.lefthook_runs_commit_message_check(tmp_path)


def test_switching_to_lefthook_retires_only_the_generated_precommit_hook(tmp_path: Path) -> None:
    _python_repo(tmp_path)
    assert _cli("--root", str(tmp_path), "setup", "--no-install").returncode == 0
    config = tmp_path / ".pre-commit-config.yaml"
    original = config.read_text(encoding="utf-8")
    config.write_text(
        original.replace(
            "      - id: sarj-standards-check\n",
            "      - id: keep-consumer-hook\n"
            "        name: keep consumer hook\n"
            "        entry: true\n"
            "        language: system\n"
            "      - id: sarj-standards-check\n",
        ),
        encoding="utf-8",
    )
    (tmp_path / "lefthook.yml").write_text(
        "pre-commit:\n  jobs:\n    - name: consumer\n      run: true\n",
        encoding="utf-8",
    )

    proc = _cli("--root", str(tmp_path), "setup", "--hooks", "lefthook", "--no-install")

    assert proc.returncode == 0, proc.stderr
    updated = config.read_text(encoding="utf-8")
    assert "id: keep-consumer-hook" in updated
    assert "id: sarj-standards-check" not in updated
    assert "id: sarj-standards-drift" not in updated
    assert "id: repo-standards-commit-message" not in updated
    assert adoption_hooks.lefthook_runs_staged_check(tmp_path)
    assert adoption_hooks.lefthook_runs_commit_message_check(tmp_path)
    adopted = manifest.load(tmp_path)
    assert adopted is not None
    assert adopted.hook_manager == "lefthook"
    assert not [finding for finding in doctor.diagnose(tmp_path) if finding.id == "doctor.hooks.manager-conflict"]


def test_switching_to_lefthook_refuses_a_customized_generated_precommit_hook(tmp_path: Path) -> None:
    _python_repo(tmp_path)
    assert _cli("--root", str(tmp_path), "setup", "--no-install").returncode == 0
    config = tmp_path / ".pre-commit-config.yaml"
    config.write_text(
        config.read_text(encoding="utf-8").replace(
            "        stages: [pre-commit]\n",
            "        stages: [pre-commit]\n        args: [--consumer-scope]\n",
        ),
        encoding="utf-8",
    )
    (tmp_path / "lefthook.yml").write_text(
        "pre-commit:\n  jobs:\n    - name: consumer\n      run: true\n",
        encoding="utf-8",
    )

    proc = _cli("--root", str(tmp_path), "setup", "--hooks", "lefthook", "--no-install")

    assert proc.returncode == 2
    assert "consumer-owned keys: args" in proc.stderr
    assert "id: sarj-standards-check" in config.read_text(encoding="utf-8")


def test_init_accepts_a_runner_wrapped_lefthook_command(tmp_path: Path) -> None:
    _python_repo(tmp_path)
    (tmp_path / "lefthook.yml").write_text(
        "pre-commit:\n  commands:\n    standards:\n"
        "      run: uv run --frozen sarj-standards check --staged -- {staged_files}\n",
        encoding="utf-8",
    )

    proc = _cli("--root", str(tmp_path), "setup", "--no-install")

    assert proc.returncode == 0, proc.stderr


@pytest.mark.parametrize(
    "run",
    [
        "echo 'sarj-standards check --staged'",
        "printf 'sarj-standards check --staged'",
        "true && sarj-standards check --staged",
    ],
)
def test_init_repairs_inert_or_compound_lefthook_commands(tmp_path: Path, run: str) -> None:
    _python_repo(tmp_path)
    (tmp_path / "lefthook.yml").write_text(
        f"pre-commit:\n  commands:\n    standards:\n      run: {run}\n",
        encoding="utf-8",
    )

    proc = _cli("--root", str(tmp_path), "setup", "--no-install")

    assert proc.returncode == 0, proc.stderr
    updated = (tmp_path / "lefthook.yml").read_text(encoding="utf-8")
    assert f"{BOOTSTRAP_COMMAND} check --staged --fix --trust-repository-code" in updated


def test_init_repairs_a_commented_out_lefthook_command(tmp_path: Path) -> None:
    _python_repo(tmp_path)
    (tmp_path / "lefthook.yml").write_text(
        "pre-commit:\n  commands: {}\n# sarj-standards check --staged\n",
        encoding="utf-8",
    )

    proc = _cli("--root", str(tmp_path), "setup", "--no-install")

    assert proc.returncode == 0, proc.stderr
    updated = (tmp_path / "lefthook.yml").read_text(encoding="utf-8")
    assert "# sarj-standards check --staged" in updated
    assert f"{BOOTSTRAP_COMMAND} check --staged --fix --trust-repository-code" in updated


def test_init_rejects_malformed_lefthook_yaml(tmp_path: Path) -> None:
    _python_repo(tmp_path)
    (tmp_path / "lefthook.yml").write_text(
        "pre-commit:\n  commands: [\n    # sarj-standards check --staged\n",
        encoding="utf-8",
    )

    proc = _cli("--root", str(tmp_path), "setup", "--no-install")

    assert proc.returncode == 2
    assert "cannot safely wire lefthook.yml" in proc.stderr


def test_init_can_explicitly_disable_hook_management(tmp_path: Path) -> None:
    _python_repo(tmp_path)

    proc = _cli("--root", str(tmp_path), "setup", "--hooks", "none", "--no-install")

    assert proc.returncode == 0, proc.stderr
    assert not (tmp_path / ".pre-commit-config.yaml").exists()
    adopted = manifest.load(tmp_path)
    assert adopted is not None
    assert adopted.hook_manager == "none"


def test_init_repairs_unwired_but_rejects_missing_lefthook_management(tmp_path: Path) -> None:
    _python_repo(tmp_path)
    missing = _cli("--root", str(tmp_path), "setup", "--hooks", "lefthook", "--no-install")
    assert missing.returncode == 2
    assert "requires lefthook" in missing.stderr

    (tmp_path / "lefthook.yml").write_text("pre-commit:\n  commands: {}\n", encoding="utf-8")
    unwired = _cli("--root", str(tmp_path), "setup", "--hooks", "lefthook", "--no-install")
    assert unwired.returncode == 0, unwired.stderr
    assert f"{BOOTSTRAP_COMMAND} check --staged --fix --trust-repository-code" in (tmp_path / "lefthook.yml").read_text(
        encoding="utf-8"
    )


def test_init_repairs_final_lefthook_commands_key_without_a_newline(tmp_path: Path) -> None:
    _python_repo(tmp_path)
    config = tmp_path / "lefthook.yml"
    config.write_text("pre-commit:\n  commands:", encoding="utf-8")

    proc = _cli("--root", str(tmp_path), "setup", "--hooks", "lefthook", "--no-install")

    assert proc.returncode == 0, proc.stderr
    assert adoption_hooks.lefthook_runs_staged_check(tmp_path)


def test_init_preserves_and_extends_lefthook_v2_jobs(tmp_path: Path) -> None:
    _python_repo(tmp_path)
    config = tmp_path / "lefthook.yml"
    original_job = "    - name: existing\n      run: make lint\n"
    config.write_text(f"pre-commit:\n  jobs:\n{original_job}\npre-push:\n  commands: {{}}\n", encoding="utf-8")

    proc = _cli("--root", str(tmp_path), "setup", "--hooks", "lefthook", "--no-install")

    assert proc.returncode == 0, proc.stderr
    updated = config.read_text(encoding="utf-8")
    assert original_job in updated
    assert f"- name: sarj-standards\n      run: {BOOTSTRAP_COMMAND}" in updated
    assert f"{BOOTSTRAP_COMMAND} check --staged --fix --trust-repository-code" in updated
    assert "pre-push:\n  commands: {}" in updated
    assert adoption_hooks.lefthook_runs_staged_check(tmp_path)


def test_nested_lefthook_v2_job_can_already_run_staged_check(tmp_path: Path) -> None:
    _python_repo(tmp_path)
    config = tmp_path / "lefthook.yml"
    original = (
        "pre-commit:\n  jobs:\n    - name: checks\n      group:\n        jobs:\n"
        "          - name: standards\n            run: sarj-standards check --staged\n"
    )
    config.write_text(original, encoding="utf-8")

    proc = _cli("--root", str(tmp_path), "setup", "--hooks", "lefthook", "--no-install")

    assert proc.returncode == 0, proc.stderr
    updated = config.read_text(encoding="utf-8")
    assert updated != original
    assert f"{BOOTSTRAP_COMMAND} check --staged --fix --trust-repository-code" in updated


def test_lefthook_cycle_fails_closed_without_recursing(tmp_path: Path) -> None:
    (tmp_path / "lefthook.yml").write_text(
        "pre-commit:\n  jobs: &jobs\n    - name: recursive\n      group:\n        jobs: *jobs\n",
        encoding="utf-8",
    )

    assert not adoption_hooks.lefthook_runs_staged_check(tmp_path)


def test_generated_precommit_block_discovers_its_own_index(tmp_path: Path) -> None:
    _typescript_repo(tmp_path)
    assert _cli("--root", str(tmp_path), "setup", "--no-install").returncode == 0

    generated = (tmp_path / ".pre-commit-config.yaml").read_text()
    assert "files:" not in generated
    assert "pass_filenames: false" in generated
    assert "always_run: true" in generated


def test_init_writes_the_npm_overrides_into_package_json(tmp_path: Path) -> None:
    _typescript_repo(tmp_path)
    proc = _cli("--root", str(tmp_path), "setup", "--no-install")
    assert proc.returncode == 0, proc.stderr

    parsed: object = json.loads((tmp_path / "package.json").read_text(encoding="utf-8"))  # pyright: ignore[reportAny] — untyped stdlib boundary
    written = manifest.as_table(parsed)
    overrides = manifest.table_field(written, "overrides")
    assert set(overrides) == set(manifest.typescript_overrides())
    assert "eslint-plugin-react" not in overrides
    assert written["name"] == "web", "the consumer's own keys must survive the merge"


def test_init_preserves_tab_indented_package_json(tmp_path: Path) -> None:
    package = tmp_path / "package.json"
    package.write_text('{\n\t"name": "web",\n\t"private": true\n}\n', encoding="utf-8")
    (tmp_path / "package-lock.json").write_text('{"lockfileVersion":3}\n', encoding="utf-8")

    proc = _cli("--root", str(tmp_path), "setup", "--no-install")

    assert proc.returncode == 0, proc.stderr
    updated = package.read_text(encoding="utf-8")
    assert '\n\t"devDependencies": {' in updated
    assert '\n\t\t"@sarj/eslint-plugin":' in updated
    assert '\n  "devDependencies": {' not in updated


def test_pull_request_change_scope_selects_only_files_changed_from_the_exact_base(tmp_path: Path) -> None:
    subprocess.run(("git", "init", "-q"), cwd=tmp_path, check=True)
    subprocess.run(("git", "config", "user.email", "test@example.com"), cwd=tmp_path, check=True)
    subprocess.run(("git", "config", "user.name", "Test"), cwd=tmp_path, check=True)
    changed = tmp_path / "changed.py"
    unchanged = tmp_path / "unchanged.py"
    changed.write_text("before\n", encoding="utf-8")
    unchanged.write_text("same\n", encoding="utf-8")
    former_link = tmp_path / "former_link.py"
    former_link.symlink_to("unchanged.py")
    subprocess.run(("git", "add", "."), cwd=tmp_path, check=True)
    subprocess.run(("git", "commit", "-qm", "base"), cwd=tmp_path, check=True)
    base = subprocess.run(
        ("git", "rev-parse", "HEAD"),
        cwd=tmp_path,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    changed.write_text("after\n", encoding="utf-8")
    former_link.unlink()
    former_link.write_text("own content\n", encoding="utf-8")
    subprocess.run(("git", "add", "."), cwd=tmp_path, check=True)
    subprocess.run(("git", "commit", "-qm", "change"), cwd=tmp_path, check=True)

    selected = cli._changed_file_paths(  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- exercise the internal _changed_file_paths contract directly with controlled fixture data.
        tmp_path,
        base,
    )

    assert selected == [str(changed.resolve()), str(former_link.resolve())]
    assert str(unchanged.resolve()) not in selected


def test_init_does_not_clobber_a_consumers_existing_overrides(tmp_path: Path) -> None:
    (tmp_path / "package.json").write_text(
        json.dumps({"name": "web", "overrides": {"left-pad": "1.3.0"}}, indent=2) + "\n"
    )
    assert _cli("--root", str(tmp_path), "setup", "--no-install").returncode == 0

    parsed: object = json.loads((tmp_path / "package.json").read_text(encoding="utf-8"))  # pyright: ignore[reportAny] — untyped stdlib boundary
    overrides = manifest.table_field(manifest.as_table(parsed), "overrides")
    assert overrides["left-pad"] == "1.3.0"
    assert "eslint-plugin-react" not in overrides


def test_init_leaves_a_package_json_that_already_has_the_overrides_alone(
    tmp_path: Path,
) -> None:
    _typescript_repo(tmp_path)
    assert _cli("--root", str(tmp_path), "setup", "--no-install").returncode == 0
    before = (tmp_path / "package.json").read_text(encoding="utf-8")

    second = _cli("--root", str(tmp_path), "setup", "--no-install")
    assert second.returncode == 0
    assert (tmp_path / "package.json").read_text(encoding="utf-8") == before
    assert "already pins the tested TypeScript peers and npm overrides" in second.stdout


def test_init_wires_the_subproject_that_actually_installs_the_typescript_tools(tmp_path: Path) -> None:
    (tmp_path / "web").mkdir()
    (tmp_path / "web" / "package.json").write_text('{"name": "web"}\n')
    (tmp_path / "web" / "package-lock.json").write_text("{}\n")
    proc = _cli("--root", str(tmp_path), "setup", "--no-install")
    assert proc.returncode == 0, proc.stderr

    assert (tmp_path / "web" / "oxlint.config.mts").is_file()
    assert (tmp_path / "web" / "oxlint.strict.mts").is_file()
    assert not (tmp_path / "oxlint.config.mts").exists()

    parsed: object = json.loads((tmp_path / "web" / "package.json").read_text(encoding="utf-8"))  # pyright: ignore[reportAny] — untyped stdlib boundary
    assert "eslint-plugin-react" not in manifest.table_field(manifest.as_table(parsed), "overrides")


def test_doctor_reads_the_subproject_destinations_back_out_of_the_manifest(
    tmp_path: Path,
) -> None:
    (tmp_path / "web").mkdir()
    (tmp_path / "web" / "package.json").write_text('{"name": "web"}\n')
    (tmp_path / "web" / "pnpm-lock.yaml").write_text("lockfileVersion: '9.0'\n")
    assert _cli("--root", str(tmp_path), "setup", "--no-install").returncode == 0

    proc = _cli("--root", str(tmp_path), "doctor")
    assert proc.returncode == 0, proc.stdout
    assert "0 drifted" in proc.stdout


def test_doctor_keeps_shared_configs_at_repo_root_after_subproject_adoption(
    tmp_path: Path,
) -> None:
    project = tmp_path / "python" / "api"
    project.mkdir(parents=True)
    (project / "pyproject.toml").write_text('[project]\nname = "api"\nversion = "0.1.0"\nrequires-python = ">=3.14"\n')
    assert _cli("--root", str(tmp_path), "setup", "--no-install").returncode == 0

    second = _cli("--root", str(tmp_path), "doctor")

    assert second.returncode == 0, second.stdout
    assert (tmp_path / ".markdownlint.yaml").is_file()
    assert str(project / ".markdownlint.yaml") not in second.stdout


#: A hook that does not say `pass_filenames: false` receives the staged files pre-commit matched for it, so replaying
#: one without a path is not the command that actually runs.
_PRECOMMIT_HOOK = re.compile(r"entry:\s*(?P<entry>.+?)\n(?P<rest>(?:\s+\w[^\n]*\n)*)", re.MULTILINE)


class _PrecommitEntry(NamedTuple):
    command: str
    passes_filenames: bool


def _precommit_entries(config: str) -> list[_PrecommitEntry]:
    return [
        _PrecommitEntry(match.group("entry").strip(), "pass_filenames: false" in match.group("rest"))
        for match in _PRECOMMIT_HOOK.finditer(config)
    ]


def test_the_generated_precommit_hook_actually_runs(tmp_path: Path) -> None:
    _python_repo(tmp_path)
    (tmp_path / "src" / "app.py").write_text("VALUE: int = 1\n")
    assert _cli("--root", str(tmp_path), "setup", "--no-install").returncode == 0
    environment = {
        name: value
        for name, value in os.environ.items()  # ruff: ignore[banned-api] -- isolate fixture Git from enclosing hooks.
        if not name.startswith("GIT_")
    }
    subprocess.run(("git", "init", "-q"), cwd=tmp_path, check=True, env=environment)
    subprocess.run(("git", "add", "."), cwd=tmp_path, check=True, env=environment)
    message = tmp_path / "COMMIT_EDITMSG"
    message.write_text("feat: add typed value\n", encoding="utf-8")

    entries = _precommit_entries((tmp_path / ".pre-commit-config.yaml").read_text())
    assert len(entries) == 2, "one hook per Git stage avoids duplicate work within either stage"
    for entry, pass_filenames_false in entries:
        # Run the CLI the hook names, through the interpreter the tests already use, so this exercises the generated
        # command shape without needing a network fetch or a uv-managed virtualenv inside tmp_path.
        subcommand = entry.rsplit(" code-standards ", 1)[1].split()
        if subcommand == ["commit-message"]:
            subcommand.append(str(message))
        elif not pass_filenames_false:
            subcommand.append("src/app.py")
        proc = _cli(*subcommand, cwd=tmp_path)
        assert proc.returncode == 0, f"{entry!r} failed: {proc.stdout}{proc.stderr}"


def test_generated_check_hook_shows_passing_warnings(tmp_path: Path) -> None:
    _python_repo(tmp_path)

    assert _cli("--root", str(tmp_path), "setup", "--no-install").returncode == 0

    config = (tmp_path / ".pre-commit-config.yaml").read_text(encoding="utf-8")
    check_block = config.split("id: sarj-standards-check", 1)[1]
    assert "verbose: true" in check_block


def test_doctor_detects_a_disabled_generated_precommit_hook(tmp_path: Path) -> None:
    _python_repo(tmp_path)
    assert _cli("--root", str(tmp_path), "setup", "--no-install").returncode == 0
    config = tmp_path / ".pre-commit-config.yaml"
    config.write_text(
        config.read_text(encoding="utf-8").replace(
            "check --staged --fix --trust-repository-code", "echo standards-disabled"
        ),
        encoding="utf-8",
    )

    findings = doctor.diagnose(tmp_path)

    assert [finding for finding in findings if finding.id == "doctor.hooks.precommit"]


def test_doctor_detects_competing_canonical_hook_managers(tmp_path: Path) -> None:
    _python_repo(tmp_path)
    assert _cli("--root", str(tmp_path), "setup", "--no-install").returncode == 0
    (tmp_path / "lefthook.yml").write_text(
        "pre-commit:\n  jobs:\n    - name: standards\n"
        f"      run: {BOOTSTRAP_COMMAND} check --staged --fix --trust-repository-code\n",
        encoding="utf-8",
    )

    conflicts = [finding for finding in doctor.diagnose(tmp_path) if finding.id == "doctor.hooks.manager-conflict"]

    assert len(conflicts) == 1
    assert conflicts[0].level is doctor.Level.DRIFT
    assert "canonical lefthook Standards hook is also active" in conflicts[0].detail


def test_lefthook_replaces_one_semantic_staged_command_with_a_stale_bootstrap_pin(tmp_path: Path) -> None:
    config = tmp_path / "lefthook.yml"
    stale = BOOTSTRAP_COMMAND.replace("==2.0.3", "==1.9.0")
    config.write_text(
        "pre-commit:\n  jobs:\n    - name: standards\n"
        f"      run: {stale} check --staged --fix --trust-repository-code -- {{staged_files}}\n",
        encoding="utf-8",
    )

    write = adoption_hooks.wire_lefthook_staged_check(tmp_path)

    assert write.path == config
    assert BOOTSTRAP_COMMAND in write.contents
    assert "==1.9.0" not in write.contents
    assert write.contents.count("check --staged") == 1


def test_lefthook_refuses_duplicate_semantic_staged_commands_even_with_stale_pins(tmp_path: Path) -> None:
    config = tmp_path / "lefthook.yml"
    first = BOOTSTRAP_COMMAND.replace("==2.0.3", "==1.8.0")
    second = BOOTSTRAP_COMMAND.replace("==2.0.3", "==1.9.0")
    config.write_text(
        "pre-commit:\n  jobs:\n"
        f"    - name: first\n      run: {first} check --staged --fix --trust-repository-code -- {{staged_files}}\n"
        f"    - name: second\n      run: {second} check --staged --fix --trust-repository-code -- {{staged_files}}\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="multiple staged Standards commands"):
        adoption_hooks.wire_lefthook_staged_check(tmp_path)


def test_doctor_detects_a_precommit_migration_chain_with_legacy_lefthook(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _python_repo(tmp_path)
    assert _cli("--root", str(tmp_path), "setup", "--no-install").returncode == 0
    subprocess.run(("git", "init", "-q"), cwd=tmp_path, check=True, env={})
    hook = tmp_path / ".git" / "hooks" / "pre-commit"
    hook.write_text("#!/bin/sh\n# pre_commit hook-type=pre-commit\n", encoding="utf-8")
    hook.chmod(0o755)
    hook.with_name("pre-commit.legacy").write_text(
        "#!/bin/sh\nexport LEFTHOOK_BIN=.git/hooks/.sarj-lefthook\n",
        encoding="utf-8",
    )
    hook.with_name("pre-commit.legacy").chmod(0o755)
    durable = tmp_path / ".git" / "hooks" / ".sarj-lefthook"
    durable.write_text("#!/bin/sh\n", encoding="utf-8")
    durable.chmod(0o755)

    def durable_environment(path: Path) -> bool:
        return path == durable.parent / "pre-commit.legacy"

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- intercepts setup command dispatch
        repository_hooks,
        "has_durable_environment",
        durable_environment,
    )

    conflicts = [finding for finding in doctor.diagnose(tmp_path) if finding.id == "doctor.hooks.manager-conflict"]

    assert len(conflicts) == 1
    assert conflicts[0].level is doctor.Level.DRIFT
    assert "installed hook chain includes lefthook" in conflicts[0].detail


def test_doctor_warns_when_selected_lefthook_is_not_installed(tmp_path: Path) -> None:
    _python_repo(tmp_path)
    subprocess.run(("git", "init", "-q"), cwd=tmp_path, check=True, env={})
    (tmp_path / "lefthook.yml").write_text(
        "pre-commit:\n  jobs:\n    - name: consumer\n      run: true\n",
        encoding="utf-8",
    )
    assert _cli("--root", str(tmp_path), "setup", "--hooks", "lefthook", "--no-install").returncode == 0

    warnings = [finding for finding in doctor.diagnose(tmp_path) if finding.id == "doctor.hooks.lefthook-install"]

    assert len(warnings) == 1
    assert warnings[0].level is doctor.Level.WARN
    assert warnings[0].remediation == "run `code-standards maintain hooks install`"


def test_doctor_rejects_a_nondurable_lefthook_launcher(tmp_path: Path) -> None:
    _python_repo(tmp_path)
    subprocess.run(("git", "init", "-q"), cwd=tmp_path, check=True, env={})
    (tmp_path / "lefthook.yml").write_text(
        "pre-commit:\n  jobs:\n    - name: consumer\n      run: true\n",
        encoding="utf-8",
    )
    assert _cli("--root", str(tmp_path), "setup", "--hooks", "lefthook", "--no-install").returncode == 0
    hook = tmp_path / ".git" / "hooks" / "pre-commit"
    hook.write_text("#!/bin/sh\nexec lefthook run pre-commit\n", encoding="utf-8")

    warnings = [finding for finding in doctor.diagnose(tmp_path) if finding.id == "doctor.hooks.lefthook-install"]

    assert len(warnings) == 1


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("verbose: true", "verbose: false"),
        ("stages: [pre-commit]", "stages: [pre-push]"),
        ("pass_filenames: false", "pass_filenames: true"),
        ("require_serial: true", "require_serial: false"),
        ("always_run: true", "always_run: false"),
    ],
)
def test_doctor_rejects_inert_or_semantically_changed_precommit_hook(tmp_path: Path, old: str, new: str) -> None:
    _python_repo(tmp_path)
    assert _cli("--root", str(tmp_path), "setup", "--no-install").returncode == 0
    config = tmp_path / ".pre-commit-config.yaml"
    contents = config.read_text(encoding="utf-8")
    assert old in contents
    config.write_text(contents.replace(old, new), encoding="utf-8")

    findings = doctor.diagnose(tmp_path)

    assert [finding for finding in findings if finding.id == "doctor.hooks.precommit"]


def test_doctor_warns_when_the_checkout_hook_is_not_installed(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    consumer = _python_repo(tmp_path / "consumer")
    outer = tmp_path / "outer"
    outer.mkdir()
    subprocess.run(("git", "init", "-q"), cwd=consumer, check=True, env={})
    subprocess.run(("git", "init", "-q"), cwd=outer, check=True, env={})
    monkeypatch.setenv("GIT_DIR", str(outer / ".git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(outer))
    assert _cli("--root", str(consumer), "setup", "--no-install").returncode == 0

    findings = doctor.diagnose(consumer)

    assert [
        finding
        for finding in findings
        if finding.id == "doctor.hooks.precommit-install" and finding.level is doctor.Level.WARN
    ]
    hook_location = subprocess.run(
        ("git", "rev-parse", "--git-path", "hooks/pre-commit"),
        cwd=consumer,
        check=True,
        capture_output=True,
        env={},
        text=True,
    ).stdout.strip()
    hook = Path(hook_location)
    if not hook.is_absolute():
        hook = consumer / hook
    hook.parent.mkdir(parents=True, exist_ok=True)
    uvx_directory = consumer / "managed-bin"
    uvx_directory.mkdir()
    uvx = uvx_directory / "uvx"
    uvx.write_text("#!/bin/sh\n", encoding="utf-8")
    uvx.chmod(0o755)
    hook.write_text(
        "#!/bin/sh\n"
        f'export PATH={uvx_directory.as_posix()}:"$PATH" # sarj-standards: uvx-path\n'
        "# pre_commit hook-type=pre-commit\n",
        encoding="utf-8",
    )
    hook.chmod(0o755)
    assert not [finding for finding in doctor.diagnose(consumer) if finding.id == "doctor.hooks.precommit-install"]


def test_doctor_repair_installs_missing_precommit_and_commit_message_hooks(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    consumer = _python_repo(tmp_path / "consumer")
    subprocess.run(("git", "init", "-q"), cwd=consumer, check=True, env={})
    assert _cli("--root", str(consumer), "setup", "--no-install").returncode == 0

    def install(_commands: Iterable[lifecycle.Command]) -> int:
        hooks_dir = consumer / ".git" / "hooks"
        uvx_directory = consumer / "managed-bin"
        uvx_directory.mkdir()
        uvx = uvx_directory / "uvx"
        uvx.write_text("#!/bin/sh\n", encoding="utf-8")
        uvx.chmod(0o755)
        for hook_type in ("pre-commit", "commit-msg"):
            (hooks_dir / hook_type).write_text(
                "#!/bin/sh\n"
                f'export PATH={uvx_directory.as_posix()}:"$PATH" # sarj-standards: uvx-path\n'
                f"# pre_commit hook-type={hook_type}\n",
                encoding="utf-8",
            )
            (hooks_dir / hook_type).chmod(0o755)
        return 0

    monkeypatch.setattr(lifecycle, "execute", install)  # sarj-noqa: SARJ445 -- intercepts setup command dispatch

    repaired = main(["--root", str(consumer), "doctor", "--repair"])

    assert repaired == 0
    findings = doctor.diagnose(consumer)
    assert not [
        finding
        for finding in findings
        if finding.id in {"doctor.hooks.precommit-install", "doctor.hooks.commit-message-install"}
    ]


@pytest.mark.parametrize("operation", ["setup", "update", "doctor"])
def test_lefthook_setup_update_and_doctor_converge_installed_hooks(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    operation: str,
) -> None:
    subprocess.run(("git", "init", "-q"), cwd=tmp_path, check=True, env={})
    (tmp_path / "lefthook.yml").write_text(
        "pre-commit:\n  commands:\n    consumer:\n      run: true\n"
        "pre-push:\n  commands:\n    consumer:\n      run: true\n",
        encoding="utf-8",
    )
    if operation != "setup":
        assert main(["--root", str(tmp_path), "setup", "--hooks", "lefthook", "--no-install"]) == 0
    callback_state = _CallbackState(calls=0)
    hooks_dir = tmp_path / ".git" / "hooks"
    durable = hooks_dir / ".sarj-lefthook"
    uvx_directory = tmp_path / "managed-bin"
    uvx_directory.mkdir()
    uvx = uvx_directory / "uvx"
    uvx.write_text("#!/bin/sh\n", encoding="utf-8")
    uvx.chmod(0o755)

    def install(commands: Iterable[lifecycle.Command]) -> int:
        planned = tuple(commands)
        assert [command.label for command in planned] == ["Pinned native DevOps tools", "Lefthook repository hooks"]
        callback_state.calls += 1
        durable.write_text("pinned lefthook", encoding="utf-8")
        durable.chmod(0o755)
        for hook_type in ("pre-commit", "commit-msg", "pre-push"):
            hook = hooks_dir / hook_type
            hook.write_text(
                f"#!/bin/sh\nexport LEFTHOOK_BIN={durable.as_posix()}\n"
                f'export PATH={uvx_directory.as_posix()}:"$PATH" # sarj-standards: uvx-path\n'
                + (repository_hooks.empty_index_gate(tmp_path) if hook_type == "pre-commit" else "")
                + repository_hooks.managed_hook_call(hook_type)
                + "\n",
                encoding="utf-8",
            )
            hook.chmod(0o755)
        return 0

    monkeypatch.setattr(lifecycle, "execute", install)  # sarj-noqa: SARJ445 -- intercepts setup command dispatch

    def durable_binary(path: Path) -> bool:
        return path == durable

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- intercepts setup command dispatch
        repository_hooks, "is_durable_binary", durable_binary
    )
    monkeypatch.setenv("SARJ_STANDARDS_BOOTSTRAPPED", "1")
    argv = {
        "setup": ["--root", str(tmp_path), "setup", "--hooks", "lefthook"],
        "update": ["--root", str(tmp_path), "update"],
        "doctor": ["--root", str(tmp_path), "doctor", "--repair"],
    }[operation]

    assert main(argv) == 0
    assert callback_state.calls == 1
    assert all((hooks_dir / hook_type).is_file() for hook_type in ("pre-commit", "commit-msg", "pre-push"))
    assert all(
        (hooks_dir / hook_type).read_text(encoding="utf-8").count("# sarj-standards: uvx-path") == 1
        for hook_type in ("pre-commit", "commit-msg", "pre-push")
    )
    install_ids = {
        "doctor.hooks.precommit-install",
        "doctor.hooks.lefthook-install",
        "doctor.hooks.commit-message-install",
    }
    assert not [finding for finding in doctor.diagnose(tmp_path) if finding.id in install_ids]


def test_doctor_repair_converges_configuration_without_installing(tmp_path: Path) -> None:
    _python_repo(tmp_path)
    assert _cli("--root", str(tmp_path), "setup", "--no-install").returncode == 0
    config = tmp_path / ".pre-commit-config.yaml"
    config.write_text(
        config.read_text(encoding="utf-8").replace("stages: [pre-commit]", "stages: [pre-push]"),
        encoding="utf-8",
    )

    repaired = _cli("--root", str(tmp_path), "doctor", "--repair", "--no-install")

    assert repaired.returncode == 0, repaired.stdout + repaired.stderr
    assert "stages: [pre-commit]" in config.read_text(encoding="utf-8")


def test_doctor_repair_restores_owned_config_while_reporting_manual_retired_rule_debt(tmp_path: Path) -> None:
    _python_repo(tmp_path)
    assert _cli("--root", str(tmp_path), "setup", "--no-install").returncode == 0
    config = tmp_path / ".ruff-strict.toml"
    config.unlink()
    retired = "@sarj/no-" + "unsafe-cast"
    (tmp_path / "legacy-eslint.config.mjs").write_text(f'export default [{{ rules: {{ "{retired}": "off" }} }}];\n')

    repaired = _cli("--root", str(tmp_path), "doctor", "--repair", "--no-install")

    assert repaired.returncode == 1
    assert config.is_file()
    assert "doctor.rule.retired" in repaired.stdout


def test_init_migrates_existing_generated_hooks_to_one_staged_hook(tmp_path: Path) -> None:
    _python_repo(tmp_path)
    config = tmp_path / ".pre-commit-config.yaml"
    config.write_text(
        "repos:\n"
        "  - repo: local\n"
        "    hooks:\n"
        "      - id: sarj-standards-drift\n"
        "        entry: sarj-standards doctor\n"
        "      - id: sarj-standards-check\n"
        "        entry: sarj-standards check\n",
        encoding="utf-8",
    )

    assert _cli("--root", str(tmp_path), "setup", "--no-install").returncode == 0

    updated = config.read_text(encoding="utf-8")
    document = manifest.as_table(parse_yaml(updated))
    staged_hooks = [
        hook
        for repository in manifest.list_field(document, "repos")
        for item in manifest.list_field(manifest.as_table(repository), "hooks")
        if (hook := manifest.as_table(item)).get("id") == "sarj-standards-check"
    ]
    assert len(staged_hooks) == 1
    assert staged_hooks[0].get("verbose") is True
    assert updated.count("id: sarj-standards-check") == 1
    assert "id: sarj-standards-drift" not in updated
    assert "check --staged" in updated


def test_setup_migrates_plain_official_per_rule_hooks_to_umbrella(tmp_path: Path) -> None:
    _python_repo(tmp_path)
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

    assert _cli("--root", str(tmp_path), "setup", "--no-install").returncode == 0

    updated = config.read_text(encoding="utf-8")
    assert "github.com/sarj-ai/standards" not in updated
    assert "sarj-no-comment-cruft" not in updated
    assert "sarj-no-sequential-await" not in updated
    assert updated.count("id: sarj-standards-check") == 1


def test_init_consolidates_owned_hooks_across_local_repository_blocks(tmp_path: Path) -> None:
    _python_repo(tmp_path)
    config = tmp_path / ".pre-commit-config.yaml"
    config.write_text(
        "repos:\n"
        "  - repo: local\n"
        "    hooks:\n"
        "      - id: keep-first\n"
        "        entry: true\n"
        "      - id: sarj-standards-drift\n"
        "        entry: sarj-standards doctor\n"
        "  - repo: local\n"
        "    hooks:\n"
        "      - id: sarj-standards-check\n"
        "        entry: sarj-standards check\n"
        "      - id: keep-second\n"
        "        entry: true\n",
        encoding="utf-8",
    )

    assert _cli("--root", str(tmp_path), "setup", "--no-install").returncode == 0
    first = config.read_text(encoding="utf-8")
    assert first.count("id: sarj-standards-check") == 1
    assert "id: sarj-standards-drift" not in first
    assert "id: keep-first" in first
    assert "id: keep-second" in first
    assert not [
        finding
        for finding in doctor.diagnose(tmp_path)
        if finding.id == "doctor.hooks.precommit" and finding.level is doctor.Level.DRIFT
    ]

    assert _cli("--root", str(tmp_path), "update", "--offline", "--no-install").returncode == 0
    assert config.read_text(encoding="utf-8") == first


def test_init_refuses_to_discard_custom_local_hook_scope(tmp_path: Path) -> None:
    _python_repo(tmp_path)
    config = tmp_path / ".pre-commit-config.yaml"
    config.write_text(
        "repos:\n"
        "  - repo: local\n"
        "    hooks:\n"
        "      - id: sarj-standards-check\n"
        "        entry: sarj-standards check --staged --\n"
        "        exclude: ^generated/\n",
        encoding="utf-8",
    )
    before = config.read_bytes()

    result = _cli("--root", str(tmp_path), "setup", "--no-install")

    assert result.returncode == 2
    assert "customized local Sarj hook (exclude)" in result.stderr
    assert config.read_bytes() == before


def test_init_preserves_custom_legacy_hook_and_adds_commit_message_policy(tmp_path: Path) -> None:
    _python_repo(tmp_path)
    config = tmp_path / ".pre-commit-config.yaml"
    legacy = (
        "repos:\n"
        "  - repo: local\n"
        "    hooks:\n"
        "      - id: sarj-standards\n"
        "        entry: custom-standards --changed\n"
        "        language: system\n"
        "        exclude: ^generated/\n"
        "default_stages: [pre-commit]\n"
    )
    config.write_text(legacy, encoding="utf-8")

    first = _cli("--root", str(tmp_path), "setup", "--no-install")
    updated = config.read_text(encoding="utf-8")
    second = _cli("--root", str(tmp_path), "setup", "--no-install")

    assert first.returncode == 0, first.stderr
    assert second.returncode == 0, second.stderr
    assert "custom-standards --changed" in updated
    assert updated.count("id: repo-standards-commit-message") == 1
    assert yaml.safe_load(updated)["default_stages"] == ["pre-commit"]
    assert config.read_text(encoding="utf-8") == updated


@pytest.mark.parametrize(
    "contents",
    [
        "repos:\n  - [\n",
        "repos:\n  - repo: local\n    hooks: []\nrepos:\n",
        'repos: []\n"repos": []\n',
        'repos: []\n"re\\u0070os": []\n',
        "repos: []\n!!str repos: []\n",
        "repos:\n  - repo: local\n    hooks: []\n    hooks: []\n",
    ],
    ids=[
        "malformed",
        "duplicate-top-level-repos",
        "quoted-duplicate-top-level-repos",
        "escaped-duplicate-top-level-repos",
        "tagged-duplicate-top-level-repos",
        "nested-duplicate-hooks",
    ],
)
def test_init_rejects_ambiguous_precommit_yaml_without_partial_adoption(
    tmp_path: Path,
    contents: str,
) -> None:
    _python_repo(tmp_path)
    config = tmp_path / ".pre-commit-config.yaml"
    config.write_text(contents, encoding="utf-8")

    result = _cli("--root", str(tmp_path), "setup", "--no-install")

    assert result.returncode == 2
    assert config.read_text(encoding="utf-8") == contents
    assert not (tmp_path / ".repo-standards" / "repository.toml").exists()


def test_init_preserves_crlf_when_adding_commit_messages_to_a_legacy_hook(tmp_path: Path) -> None:
    _python_repo(tmp_path)
    config = tmp_path / ".pre-commit-config.yaml"
    original = (
        b"repos:\r\n"
        b"  - repo: local\r\n"
        b"    hooks:\r\n"
        b"      - id: sarj-standards\r\n"
        b"        entry: custom-standards --changed\r\n"
        b"default_stages: [pre-commit]\r\n"
    )
    config.write_bytes(original)

    result = _cli("--root", str(tmp_path), "setup", "--no-install")

    assert result.returncode == 0, result.stderr
    updated = config.read_bytes()
    assert updated.startswith(original.split(b"default_stages", maxsplit=1)[0])
    assert b"\n" not in updated.replace(b"\r\n", b"")
    assert updated.count(b"id: repo-standards-commit-message") == 1


@pytest.mark.parametrize("scalar_key", ["entry", "description"])
def test_init_never_treats_managed_hook_text_inside_a_block_scalar_as_owned(
    tmp_path: Path,
    scalar_key: str,
) -> None:
    _python_repo(tmp_path)
    config = tmp_path / ".pre-commit-config.yaml"
    consumer_scalar = (
        "repos:\n"
        "  - repo: local\n"
        "    hooks:\n"
        "      - id: consumer-hook\n"
        f"        {scalar_key}: |\n"
        "          first line\n"
        "          - id: sarj-standards-drift\n"
    )
    config.write_text(consumer_scalar, encoding="utf-8")

    result = _cli("--root", str(tmp_path), "setup", "--no-install")

    assert result.returncode == 0, result.stderr
    updated = config.read_text(encoding="utf-8")
    assert consumer_scalar in updated
    assert updated.count("id: consumer-hook") == 1
    assert updated.count("id: repo-standards-commit-message") == 1


def test_init_preserves_zero_indented_precommit_repository_style(tmp_path: Path) -> None:
    _python_repo(tmp_path)
    config = tmp_path / ".pre-commit-config.yaml"
    config.write_text(
        "default_language_version:\n  python: python3\nrepos:\n- repo: local\n  hooks:\n"
        "  - id: existing\n    name: existing\n    entry: true\n    language: system\n",
        encoding="utf-8",
    )

    assert _cli("--root", str(tmp_path), "setup", "--no-install").returncode == 0

    parsed: object = yaml.safe_load(config.read_text(encoding="utf-8"))  # pyright: ignore[reportAny] -- narrowed below.
    repositories = manifest.list_field(manifest.as_table(parsed), "repos")
    assert len(repositories) == 2
    assert adoption_hooks.precommit_runs_staged_check(tmp_path)


def test_init_refuses_to_create_duplicate_ruff_additive_keys(tmp_path: Path) -> None:
    _python_repo(tmp_path)
    pyproject = tmp_path / "pyproject.toml"
    current = pyproject.read_text(encoding="utf-8")
    pyproject.write_text(
        f'{current}\n[tool.ruff.lint]\nselect = ["E4"]\nextend-select = ["ASYNC"]\n',
        encoding="utf-8",
    )
    before = pyproject.read_bytes()

    result = _cli("--root", str(tmp_path), "setup", "--no-install")

    assert result.returncode == 2
    assert "defines both select/extend-select" in result.stderr
    assert pyproject.read_bytes() == before


def test_init_deduplicates_redundant_select_all_before_extending_ruff(tmp_path: Path) -> None:
    _python_repo(tmp_path)
    pyproject = tmp_path / "pyproject.toml"
    current = pyproject.read_text(encoding="utf-8")
    pyproject.write_text(
        f'{current}\n[tool.ruff.lint]\nselect = ["ALL"]\nextend-select = ["ASYNC"]\n',
        encoding="utf-8",
    )

    result = _cli("--root", str(tmp_path), "setup", "--no-install")

    assert result.returncode == 0, result.stderr
    parsed = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    tool = manifest.table_field(manifest.as_table(parsed), "tool")
    ruff = manifest.table_field(tool, "ruff")
    assert "select" not in manifest.table_field(ruff, "lint")


def test_a_typescript_only_precommit_hook_does_not_invoke_uv_run(tmp_path: Path) -> None:
    _typescript_repo(tmp_path)
    assert _cli("--root", str(tmp_path), "setup", "--no-install").returncode == 0

    generated = (tmp_path / ".pre-commit-config.yaml").read_text()
    assert "uv run --frozen" not in generated
    assert BOOTSTRAP_COMMAND in generated
    # `check` runs the Python/SQL/IaC registries; a TypeScript repo has nothing
    # to feed them, and a hook that lints nothing is a hook that hides.
    assert f"{BOOTSTRAP_COMMAND} check" in generated


@pytest.mark.parametrize("ecosystem", ["python", "typescript"])
def test_show_ci_renders_a_complete_versioned_workflow(tmp_path: Path, ecosystem: str) -> None:
    if ecosystem == "python":
        _python_repo(tmp_path)
    else:
        _typescript_repo(tmp_path)
    assert _cli("--root", str(tmp_path), "setup", "--no-install").returncode == 0

    rendered = _cli("--root", str(tmp_path), "show", "ci")

    assert rendered.returncode == 0, rendered.stderr
    workflow = _workflow_document(rendered.stdout)
    assert manifest.as_table(workflow["permissions"]) == {"contents": "read"}
    assert "env" not in workflow or "GITHUB_TOKEN" not in manifest.as_table(workflow["env"])
    job = manifest.as_table(manifest.as_table(workflow["jobs"])["standards"])
    assert "env" not in job or "GITHUB_TOKEN" not in manifest.as_table(job["env"])
    steps = job["steps"]
    assert is_object_list(steps)
    step_tables = [manifest.as_table(step) for step in steps]
    token_steps = [step for step in step_tables if "env" in step and "GITHUB_TOKEN" in manifest.as_table(step["env"])]
    assert len(token_steps) == 1
    assert token_steps[0].get("name") == "Install and attest applicable native tools"
    assert token_steps[0].get("run") == f"{BOOTSTRAP_COMMAND} setup --tools-only"
    assert manifest.as_table(token_steps[0].get("env")) == {
        "GITHUB_TOKEN": "${{ github.server_url == 'https://github.com' && github.token || '' }}"
    }
    assert "actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1" in rendered.stdout
    assert "astral-sh/setup-uv@36300bab3f61b84e19f32b6bd26b7897f3c7e951 # v10.4.2" in rendered.stdout
    uv_config = manifest.as_table(tomllib.loads((REPO_ROOT / "uv.toml").read_text(encoding="utf-8")))
    uv_required = manifest.text_field(uv_config, "required-version")
    assert uv_required is not None
    uv_version = uv_required.removeprefix("==")
    assert f"version: '{uv_version}'" in rendered.stdout
    assert f"{BOOTSTRAP_COMMAND} check" in rendered.stdout
    if ecosystem == "python":
        assert "uv sync --locked" not in rendered.stdout
    else:
        assert "actions/setup-node@8fccf151e3ba8038c300f83b40c8fd1e94f9c5ce # v7.2.0" in rendered.stdout
        assert "npm ci --no-audit --no-fund" in rendered.stdout


def test_show_ci_syncs_every_uv_workspace_package_and_runs_configured_bootstrap(tmp_path: Path) -> None:
    python = tmp_path / "python"
    python.mkdir()
    (python / "pyproject.toml").write_text(
        "[project]\nname='root'\nversion='0'\n[tool.uv.workspace]\nmembers=['packages/*']\n",
        encoding="utf-8",
    )
    (python / "uv.lock").write_text("version = 1\n", encoding="utf-8")
    adopted = manifest.Manifest(
        __version__,
        manifest.default_configs(has_python=True, has_typescript=False),
        "python",
        ".",
        ci_bootstrap=("uv run --project python generate-api", "yarn generate"),
    )
    (tmp_path / manifest.MANIFEST_NAME).write_text(adopted.render(), encoding="utf-8")

    rendered = _cli("--root", str(tmp_path), "show", "ci")

    assert rendered.returncode == 0, rendered.stderr
    assert "uv sync --locked --project python --all-packages" in rendered.stdout
    assert "run: |\n          uv run --project python generate-api" in rendered.stdout
    assert "run: |\n          yarn generate" in rendered.stdout


def test_show_ci_preserves_github_expressions_in_bootstrap_shell_commands(tmp_path: Path) -> None:
    command = 'bash -c \'base="${{ github.event.pull_request.base.sha || github.event.before }}"; echo "$base"\''
    adopted = manifest.Manifest(
        __version__,
        manifest.default_configs(has_python=False, has_typescript=False),
        ".",
        ".",
        ci_bootstrap=(command,),
    )
    (tmp_path / manifest.MANIFEST_NAME).write_text(adopted.render(), encoding="utf-8")

    rendered = _cli("--root", str(tmp_path), "show", "ci")

    assert rendered.returncode == 0, rendered.stderr
    assert f"run: |\n          {command}" in rendered.stdout
    assert f'run: "{command}' not in rendered.stdout


def test_generated_ci_is_recognized_as_an_executable_standards_gate(tmp_path: Path) -> None:
    _python_repo(tmp_path)
    assert _cli("--root", str(tmp_path), "setup", "--no-install").returncode == 0

    assert scaffold.standards_check_workflows(tmp_path) == (tmp_path / ".github" / "workflows" / "standards.yml",)


@pytest.mark.parametrize(
    "command",
    [
        "echo sarj-standards check",
        "# sarj-standards check",
        "false && sarj-standards check",
        "uvx echo sarj-standards check",
        "uvx --from sarj-standards==5.14.1 sarj-standards check",
        "sarj-standards --help check",
    ],
)
def test_ci_detection_rejects_inert_standards_text(tmp_path: Path, command: str) -> None:
    workflows = tmp_path / ".github" / "workflows"
    workflows.mkdir(parents=True)
    (workflows / "inert.yml").write_text(
        f"jobs:\n  lint:\n    steps:\n      - run: |\n          {command}\n",
        encoding="utf-8",
    )

    assert scaffold.standards_check_workflows(tmp_path) == ()


def test_detection_finds_a_package_json_in_a_subproject(tmp_path: Path) -> None:
    _python_repo(tmp_path)
    (tmp_path / "services" / "web").mkdir(parents=True)
    (tmp_path / "services" / "web" / "package.json").write_text("{}\n")
    found = scaffold.detect(tmp_path)
    assert (found.python, found.typescript) == (True, True)
    assert found.python_root == tmp_path
    assert found.typescript_root == tmp_path / "services" / "web"


@pytest.mark.parametrize("marker", ["Package.swift", "Bank.xcodeproj"])
def test_detection_finds_explicit_swift_project_markers(marker: str, tmp_path: Path) -> None:
    project = tmp_path / "mobile" / "ios"
    project.mkdir(parents=True)
    target = project / marker
    if marker == "Package.swift":
        target.write_text("let package = Package(platforms: [.iOS(.v16)])\n", encoding="utf-8")
    else:
        target.mkdir()
        (target / "project.pbxproj").write_text("IPHONEOS_DEPLOYMENT_TARGET = 16.0;\n", encoding="utf-8")

    found = scaffold.detect(tmp_path)

    assert found.swift
    assert found.swift_root == project
    assert found.mobile


def test_detection_finds_workspace_with_mobile_xcode_project(tmp_path: Path) -> None:
    project = tmp_path / "mobile" / "ios"
    project.mkdir(parents=True)
    (project / "Bank.xcworkspace").mkdir()
    xcode_project = project / "Bank.xcodeproj"
    xcode_project.mkdir()
    (xcode_project / "project.pbxproj").write_text(
        'SUPPORTED_PLATFORMS = "iphoneos iphonesimulator";\n',
        encoding="utf-8",
    )

    found = scaffold.detect(tmp_path)

    assert found.swift
    assert found.swift_root == project
    assert found.mobile


@pytest.mark.parametrize(
    "project_source",
    [
        "",
        "SDKROOT = macosx;\nMACOSX_DEPLOYMENT_TARGET = 15.0;\n",
        "/* IPHONEOS_DEPLOYMENT_TARGET = 16.0; */\nSDKROOT = macosx;\n",
    ],
)
def test_detection_rejects_non_mobile_xcode_projects(project_source: str, tmp_path: Path) -> None:
    project = tmp_path / "desktop"
    project.mkdir()
    (project / "Desktop.xcworkspace").mkdir()
    xcode_project = project / "Desktop.xcodeproj"
    xcode_project.mkdir()
    (xcode_project / "project.pbxproj").write_text(project_source, encoding="utf-8")

    found = scaffold.detect(tmp_path)

    assert not found.swift
    assert found.swift_root is None
    assert not found.mobile


def test_detection_accepts_large_mobile_xcode_projects(tmp_path: Path) -> None:
    project = tmp_path / "mobile" / "Bank.xcodeproj"
    project.mkdir(parents=True)
    (project / "project.pbxproj").write_text(
        "IPHONEOS_DEPLOYMENT_TARGET = 16.0;\n" + ("A" * (1024 * 1024)),
        encoding="utf-8",
    )

    assert scaffold.detect(tmp_path).swift


def test_detection_keeps_server_swift_packages_off(tmp_path: Path) -> None:
    (tmp_path / "Package.swift").write_text(
        '// swift-tools-version: 6.2\nlet package = Package(name: "Service")\n',
        encoding="utf-8",
    )
    (tmp_path / "Sources").mkdir()
    (tmp_path / "Sources/Service.swift").touch()

    found = scaffold.detect(tmp_path)

    assert not found.swift
    assert found.swift_root is None
    assert not found.mobile


@pytest.mark.parametrize(
    "suffix",
    [" // someday: .iOS(.v16)", '\nlet documentation = ".iOS(.v16)"'],
)
def test_detection_ignores_swift_mobile_markers_in_comments_and_strings(suffix: str, tmp_path: Path) -> None:
    (tmp_path / "Package.swift").write_text(f'let package = Package(name: "Service"){suffix}\n', encoding="utf-8")

    assert not scaffold.detect(tmp_path).swift


@pytest.mark.parametrize(
    "plugin",
    [
        'id("com.android.application")',
        'id("com.android.library")',
        'id("org.jetbrains.kotlin.android")',
        "alias(libs.plugins.android.application)",
    ],
)
def test_detection_finds_android_gradle_plugins(plugin: str, tmp_path: Path) -> None:
    project = tmp_path / "mobile"
    project.mkdir()
    (project / "settings.gradle.kts").touch()
    (project / "build.gradle.kts").write_text(f"plugins {{ {plugin} }}\n", encoding="utf-8")

    found = scaffold.detect(tmp_path)

    assert found.kotlin
    assert found.kotlin_root == project
    assert found.mobile


def test_detection_does_not_treat_unused_version_catalog_plugins_as_mobile(tmp_path: Path) -> None:
    project = tmp_path / "android"
    catalog = project / "gradle" / "libs.versions.toml"
    catalog.parent.mkdir(parents=True)
    catalog.write_text(
        "# Centralized plugin aliases.\n[plugins]\n"
        'android-application = { id = "com.android.application", version = "8.8.0" }\n',
        encoding="utf-8",
    )
    (project / "settings.gradle.kts").touch()

    found = scaffold.detect(tmp_path)

    assert not found.kotlin
    assert found.kotlin_root is None


@pytest.mark.parametrize("target", ["androidTarget()", "iosArm64()", "iosSimulatorArm64()"])
def test_detection_finds_kmp_mobile_target(target: str, tmp_path: Path) -> None:
    project = tmp_path / "shared"
    project.mkdir()
    (project / "build.gradle.kts").write_text(
        f'plugins {{ id("org.jetbrains.kotlin.multiplatform") }}\nkotlin {{ {target} }}\n',
        encoding="utf-8",
    )

    found = scaffold.detect(tmp_path)

    assert found.kotlin
    assert found.kotlin_root == project


def test_detection_finds_modern_android_kmp_plugin(tmp_path: Path) -> None:
    (tmp_path / "build.gradle.kts").write_text(
        'plugins { id("org.jetbrains.kotlin.multiplatform"); '
        'id("com.android.kotlin.multiplatform.library") }\nkotlin { android { } }\n',
        encoding="utf-8",
    )

    assert scaffold.detect(tmp_path).kotlin


@pytest.mark.parametrize(
    "gradle",
    [
        'plugins { id("org.jetbrains.kotlin.jvm") }\n',
        'plugins { id("org.jetbrains.kotlin.multiplatform") }\nkotlin { jvm() }\n',
        '// id("com.android.application")\nplugins { id("org.jetbrains.kotlin.jvm") }\n',
        'plugins { id("org.jetbrains.kotlin.jvm") } // id("com.android.application")\n',
        'plugins { id("org.jetbrains.kotlin.jvm") }\nval docs = "use com.android.application"\n',
        'plugins { id("com.android.application") version "9.0" apply false }\n',
    ],
)
def test_detection_keeps_generic_kotlin_projects_off(gradle: str, tmp_path: Path) -> None:
    (tmp_path / "build.gradle.kts").write_text(gradle, encoding="utf-8")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "Service.kt").touch()

    found = scaffold.detect(tmp_path)

    assert not found.kotlin
    assert found.kotlin_root is None
    assert not found.mobile


def test_detection_finds_kotlin_android_shorthand(tmp_path: Path) -> None:
    (tmp_path / "build.gradle.kts").write_text('plugins { kotlin("android") }\n', encoding="utf-8")

    assert scaffold.detect(tmp_path).kotlin


def test_detection_collapses_android_modules_to_their_gradle_build_root(tmp_path: Path) -> None:
    (tmp_path / "settings.gradle.kts").write_text('include(":app", ":core")\n', encoding="utf-8")
    for module, plugin in (("app", "com.android.application"), ("core", "com.android.library")):
        path = tmp_path / module
        path.mkdir()
        (path / "build.gradle.kts").write_text(f'plugins {{ id("{plugin}") }}\n', encoding="utf-8")

    proc = _cli("--root", str(tmp_path), "setup", "--no-install")

    assert proc.returncode == 0, proc.stderr
    adopted = manifest.load(tmp_path)
    assert adopted is not None
    assert adopted.kotlin_dest == "."


def test_setup_fails_closed_for_multiple_mobile_projects_without_an_explicit_root(tmp_path: Path) -> None:
    for name in ("consumer", "merchant"):
        project = tmp_path / name
        project.mkdir()
        (project / "Package.swift").write_text("let package = Package(platforms: [.iOS(.v16)])\n", encoding="utf-8")

    proc = _cli("--root", str(tmp_path), "setup", "--no-install")

    assert proc.returncode == 2
    assert "multiple independent Swift mobile roots" in proc.stderr
    assert "--swift-dest" in proc.stderr


def test_setup_accepts_one_explicit_mobile_root_in_an_ambiguous_monorepo(tmp_path: Path) -> None:
    for name in ("consumer", "merchant"):
        project = tmp_path / name
        project.mkdir()
        (project / "Package.swift").write_text("let package = Package(platforms: [.iOS(.v16)])\n", encoding="utf-8")

    proc = _cli("--root", str(tmp_path), "setup", "--swift-dest", "consumer", "--no-install")

    assert proc.returncode == 0, proc.stderr
    adopted = manifest.load(tmp_path)
    assert adopted is not None
    assert adopted.swift_dest == "consumer"


def test_setup_accepts_an_explicit_macos_swift_package_without_mobile_security(tmp_path: Path) -> None:
    project = tmp_path / "macos" / "Monitor"
    project.mkdir(parents=True)
    (project / "Package.swift").write_text(
        "let package = Package(platforms: [.macOS(.v15)])\n",
        encoding="utf-8",
    )

    proc = _cli("--root", str(tmp_path), "setup", "--swift-dest", "macos/Monitor", "--no-install")

    assert proc.returncode == 0, proc.stderr
    adopted = manifest.load(tmp_path)
    assert adopted is not None
    assert adopted.swift_dest == "macos/Monitor"
    assert "swiftformat" in adopted.configs
    assert "swiftlint" in adopted.configs
    assert "mobile-security" not in adopted.configs
    assert (project / ".swiftformat").is_file()
    assert (project / ".swiftlint.yml").is_file()
    assert not (tmp_path / ".mobsf").exists()
    workflow = (tmp_path / ".github" / "workflows" / "standards.yml").read_text(encoding="utf-8")
    assert "runs-on: macos-15" in workflow


def test_adopted_manifest_reloads_an_explicit_macos_swift_package(tmp_path: Path) -> None:
    project = tmp_path / "desktop"
    project.mkdir()
    (project / "Package.swift").write_text("let package = Package(platforms: [.macOS(.v15)])\n", encoding="utf-8")
    adopted = manifest.Manifest(
        version=manifest.adopted_version(),
        configs=("swiftformat", "swiftlint"),
        python_dest=".",
        typescript_dest=".",
        swift_dest="desktop",
    )

    detected = scaffold.detect_adopted(tmp_path, adopted)

    assert detected.swift
    assert detected.swift_root == project
    assert not detected.mobile


def test_setup_accepts_an_explicit_macos_xcode_project(tmp_path: Path) -> None:
    project = tmp_path / "desktop"
    xcode = project / "Monitor.xcodeproj"
    xcode.mkdir(parents=True)
    (xcode / "project.pbxproj").write_text(
        "SDKROOT = macosx;\nMACOSX_DEPLOYMENT_TARGET = 15.0;\n",
        encoding="utf-8",
    )

    proc = _cli("--root", str(tmp_path), "setup", "--swift-dest", "desktop", "--no-install")

    assert proc.returncode == 0, proc.stderr
    adopted = manifest.load(tmp_path)
    assert adopted is not None
    assert adopted.swift_dest == "desktop"
    assert "swiftformat" in adopted.configs
    assert "swiftlint" in adopted.configs
    assert "mobile-security" not in adopted.configs


def test_setup_rejects_an_ancestor_as_an_explicit_mobile_root(tmp_path: Path) -> None:
    project = tmp_path / "apps" / "consumer"
    project.mkdir(parents=True)
    (project / "Package.swift").write_text("let package = Package(platforms: [.iOS(.v16)])\n", encoding="utf-8")

    proc = _cli("--root", str(tmp_path), "setup", "--swift-dest", "apps", "--no-install")

    assert proc.returncode == 2
    assert "must be one exact configured Swift project root" in proc.stderr


def test_setup_rejects_an_incompatible_unowned_mobile_ci_gate(tmp_path: Path) -> None:
    (tmp_path / "Package.swift").write_text("let package = Package(platforms: [.iOS(.v16)])\n", encoding="utf-8")
    workflow = tmp_path / ".github/workflows/custom.yml"
    workflow.parent.mkdir(parents=True)
    workflow.write_text(
        "name: custom\non: [push]\njobs:\n  standards:\n    runs-on: ubuntu-latest\n"
        f"    steps:\n      - run: {BOOTSTRAP_COMMAND} check --trust-repository-code\n",
        encoding="utf-8",
    )

    proc = _cli("--root", str(tmp_path), "setup", "--no-install")

    assert proc.returncode == 2
    assert "lacks required mobile runner prerequisites" in proc.stderr


def test_setup_does_not_borrow_mobile_prerequisites_from_unrelated_workflow_jobs(tmp_path: Path) -> None:
    (tmp_path / "Package.swift").write_text("let package = Package(platforms: [.iOS(.v16)])\n", encoding="utf-8")
    workflow = tmp_path / ".github/workflows/custom.yml"
    workflow.parent.mkdir(parents=True)
    workflow.write_text(
        f"""name: custom
on: [push]
jobs:
  standards:
    runs-on: ubuntu-latest
    steps:
      - run: {BOOTSTRAP_COMMAND} check --trust-repository-code
  unrelated:
    runs-on: macos-15
    steps:
      - uses: actions/setup-java@b6effb05e454b25005698d916606bdc6ffcbf961
        with:
          distribution: temurin
          java-version: '21'
      - run: echo unrelated
""",
        encoding="utf-8",
    )

    proc = _cli("--root", str(tmp_path), "setup", "--no-install")

    assert proc.returncode == 2
    assert "lacks required mobile runner prerequisites" in proc.stderr


def test_detection_ignores_vendored_mobile_markers(tmp_path: Path) -> None:
    package = tmp_path / "Pods" / "SDK"
    package.mkdir(parents=True)
    (package / "Package.swift").write_text("let package = Package(platforms: [.iOS(.v16)])\n", encoding="utf-8")

    assert not scaffold.detect(tmp_path).swift


@pytest.mark.parametrize(
    ("project_file", "detected", "expected_configs"),
    [
        ("Package.swift", "swift", manifest.SWIFT_CONFIGS),
        ("build.gradle.kts", "kotlin-mobile", manifest.KOTLIN_CONFIGS),
    ],
)
def test_setup_adopts_mobile_configs_and_staged_hook_only_for_configured_projects(
    project_file: str,
    detected: str,
    expected_configs: tuple[str, ...],
    tmp_path: Path,
) -> None:
    contents = (
        'plugins { id("com.android.application") }\n'
        if project_file == "build.gradle.kts"
        else "// swift-tools-version: 6.2\nlet package = Package(platforms: [.iOS(.v16)])\n"
    )
    (tmp_path / project_file).write_text(contents, encoding="utf-8")

    proc = _cli("--root", str(tmp_path), "setup", "--no-install")

    assert proc.returncode == 0, proc.stderr
    assert f"detected: {detected}" in proc.stdout
    adopted = manifest.load(tmp_path)
    assert adopted is not None
    assert set(expected_configs + manifest.MOBILE_CONFIGS).issubset(adopted.configs)
    hook = (tmp_path / ".pre-commit-config.yaml").read_text(encoding="utf-8")
    assert "files:" not in hook
    assert "pass_filenames: false" in hook
    workflow = (tmp_path / ".github/workflows/standards.yml").read_text(encoding="utf-8")
    assert "timeout-minutes: 60" in workflow
    if detected == "swift":
        assert "runs-on: macos-15" in workflow
    else:
        assert "runs-on: ubuntu-latest" in workflow
        assert "actions/setup-java@d1374f8ac74474200d16ef8ecee22c7ae7a51880" in workflow
        assert "distribution: temurin" in workflow
        assert "java-version: '21'" in workflow


def test_setup_adopts_repository_policy_without_treating_generic_kotlin_as_mobile(tmp_path: Path) -> None:
    (tmp_path / "build.gradle.kts").write_text(
        'plugins { id("org.jetbrains.kotlin.jvm") }\n',
        encoding="utf-8",
    )
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "Service.kt").touch()

    proc = _cli("--root", str(tmp_path), "setup", "--no-install")

    assert proc.returncode == 0
    assert "detected: nothing" in proc.stdout
    assert (tmp_path / manifest.MANIFEST_NAME).is_file()
    assert (tmp_path / ".repo-standards" / "repository.toml").is_file()
    assert not (tmp_path / ".swiftlint.yml").exists()


def test_init_fails_loudly_on_independent_project_roots(tmp_path: Path) -> None:
    for name in ("api", "worker"):
        project = tmp_path / name
        project.mkdir()
        _python_repo(project)

    proc = _cli("--root", str(tmp_path), "setup", "--no-install")

    assert proc.returncode == 2
    assert "multiple independent Python roots" in proc.stderr
    assert "--python-dest" in proc.stderr
    assert not (tmp_path / manifest.MANIFEST_NAME).exists()


def test_explicit_project_root_resolves_independent_root_ambiguity(tmp_path: Path) -> None:
    for name in ("api", "worker"):
        project = tmp_path / name
        project.mkdir()
        _python_repo(project)

    proc = _cli("--root", str(tmp_path), "setup", "--python-dest", "api", "--no-install")

    assert proc.returncode == 0, proc.stderr
    assert (tmp_path / "api" / ".ruff-strict.toml").is_file()
    assert not (tmp_path / "worker" / ".ruff-strict.toml").exists()


def test_detection_ignores_node_modules(tmp_path: Path) -> None:
    (tmp_path / "node_modules" / "left-pad").mkdir(parents=True)
    (tmp_path / "node_modules" / "left-pad" / "package.json").write_text("{}\n")
    assert scaffold.detect(tmp_path).typescript is False


def test_detection_ignores_xcode_source_package_checkouts(tmp_path: Path) -> None:
    checkout = tmp_path / "SourcePackages" / "checkouts" / "dependency"
    checkout.mkdir(parents=True)
    (checkout / "Package.swift").touch()
    (checkout / "package.json").write_text("{}\n", encoding="utf-8")

    found = scaffold.detect(tmp_path)

    assert not found.swift
    assert not found.typescript


def test_doctor_accepts_isolated_python_adoption_without_consumer_bundle(tmp_path: Path) -> None:
    _python_repo(tmp_path)
    assert _cli("--root", str(tmp_path), "setup", "--no-install").returncode == 0
    proc = _cli("--root", str(tmp_path), "doctor")
    assert proc.returncode == 0, proc.stdout
    assert "doctor.python.legacy-in-project-tool" not in proc.stdout


def test_doctor_explains_source_controlled_config_drift(tmp_path: Path) -> None:
    _python_repo(tmp_path)
    assert _cli("--root", str(tmp_path), "setup", "--no-install").returncode == 0
    target = tmp_path / ".ruff-strict.toml"
    source = tmp_path / "canonical-ruff.toml"
    source.write_text("stale\n", encoding="utf-8")
    target.unlink()
    target.symlink_to(source.name)

    proc = _cli("--root", str(tmp_path), "doctor")

    assert proc.returncode == 1, proc.stdout
    assert "doctor.config.source-drift" in proc.stdout
    assert "update or rebase the Standards source checkout" in proc.stdout


def test_doctor_migrates_the_exact_in_project_bundle(tmp_path: Path) -> None:
    _python_repo(tmp_path)
    assert _cli("--root", str(tmp_path), "setup", "--no-install").returncode == 0
    _add_python_bundle_pins(tmp_path)

    proc = _cli("--root", str(tmp_path), "doctor")

    assert proc.returncode == 1, proc.stdout
    assert "doctor.python.legacy-in-project-tool" in proc.stdout
    assert "uv remove --dev code-standards" in proc.stdout


def test_doctor_accepts_exact_local_bundle_projects_for_source_workspace(tmp_path: Path) -> None:
    versions = manifest.installed_versions()
    first_name, first_version = next(iter(versions.items()))
    (tmp_path / "src").mkdir()
    (tmp_path / "pyproject.toml").write_text(
        f'[project]\nname = "{first_name}"\nversion = "{first_version}"\nrequires-python = ">=3.14"\n',
        encoding="utf-8",
    )
    assert _cli("--root", str(tmp_path), "setup", "--no-install").returncode == 0
    for name, package_version in tuple(versions.items())[1:]:
        project = tmp_path / "packages" / name
        project.mkdir(parents=True, exist_ok=True)
        (project / "pyproject.toml").write_text(
            f'[project]\nname = "{name}"\nversion = "{package_version}"\n',
            encoding="utf-8",
        )

    proc = _cli("--root", str(tmp_path), "doctor")

    assert proc.returncode == 0, proc.stdout
    assert "doctor.python.legacy-in-project-tool" not in proc.stdout


@pytest.mark.parametrize("contents", ["{\n", "[]\n"], ids=["malformed", "non-object"])
def test_doctor_rejects_an_invalid_adopted_typescript_package_json(tmp_path: Path, contents: str) -> None:
    _typescript_repo(tmp_path)
    assert _cli("--root", str(tmp_path), "setup", "--no-install").returncode == 0
    (tmp_path / "package.json").write_text(contents, encoding="utf-8")

    proc = _cli("--root", str(tmp_path), "doctor")

    assert proc.returncode == 2
    assert "doctor.package-json.invalid package.json" in proc.stdout
    assert "fix: repair package.json, then rerun doctor" in proc.stdout


def test_doctor_rejects_non_exact_python_bundle_range(tmp_path: Path) -> None:
    _python_repo(tmp_path)
    assert _cli("--root", str(tmp_path), "setup", "--no-install").returncode == 0
    versions = manifest.installed_versions()
    bundle = ", ".join(f'"{name}{">=" if name == "code-standards" else "=="}{pin}"' for name, pin in versions.items())
    with (tmp_path / "pyproject.toml").open("a", encoding="utf-8") as handle:
        handle.write(f"\n[dependency-groups]\ndev = [{bundle}]\n")

    proc = _cli("--root", str(tmp_path), "doctor")

    assert proc.returncode == 1, proc.stdout
    assert "exact `==` pins" in proc.stdout
    assert "doctor.python.legacy-in-project-tool" in proc.stdout


def test_doctor_catches_a_stale_pyproject_pin(tmp_path: Path) -> None:
    _python_repo(tmp_path)
    (tmp_path / "requirements.txt").write_text("sarj-python-lint==0.25.0\n")
    proc = _cli("--root", str(tmp_path), "doctor")
    assert proc.returncode == 1
    assert "sarj-python-lint==0.25.0" in proc.stdout


def test_doctor_catches_a_ci_pin_that_differs_from_the_pyproject_pin(tmp_path: Path) -> None:
    _python_repo(tmp_path)
    workflows = tmp_path / ".github" / "workflows"
    workflows.mkdir(parents=True)
    (workflows / "ci.yml").write_text(
        "jobs:\n  lint:\n    steps:\n      - run: uvx --from sarj-python-lint==0.12.2 sarj-python-lint check .\n"
    )
    proc = _cli("--root", str(tmp_path), "doctor")
    assert proc.returncode == 1
    assert "ci.yml" in proc.stdout
    assert "0.12.2" in proc.stdout


def test_doctor_catches_a_stale_package_script_pin(tmp_path: Path) -> None:
    _typescript_repo(tmp_path)
    (tmp_path / "package.json").write_text(
        '{"scripts":{"lint:sarj":"uvx --from sarj-standards==0.1.0 sarj-standards check ."}}\n'
    )

    proc = _cli("--root", str(tmp_path), "doctor")

    assert proc.returncode == 1
    assert "package.json: sarj-standards==0.1.0" in proc.stdout


@pytest.mark.parametrize(
    "repository",
    [
        "https://github.com/not-sarj-ai/standards",
        "https://github.com/sarj-ai/standards-fork",
    ],
)
def test_doctor_does_not_claim_lookalike_precommit_repositories(tmp_path: Path, repository: str) -> None:
    _python_repo(tmp_path)
    (tmp_path / ".pre-commit-config.yaml").write_text(
        f"repos:\n  - repo: {repository}\n    rev: stale\n    hooks:\n      - id: sarj-standards\n",
        encoding="utf-8",
    )

    proc = _cli("--root", str(tmp_path), "doctor")

    assert "rev stale" not in proc.stdout


def test_init_does_not_rewrite_a_remote_hook_with_a_generated_id(tmp_path: Path) -> None:
    _python_repo(tmp_path)
    config = tmp_path / ".pre-commit-config.yaml"
    remote = (
        "  - repo: https://github.com/example/custom-hooks\n"
        "    rev: v1\n"
        "    hooks:\n"
        "      - id: sarj-standards-check\n"
        "        args: [--custom]\n"
    )
    config.write_text(f"repos:\n{remote}", encoding="utf-8")

    assert _cli("--root", str(tmp_path), "setup", "--no-install").returncode == 0

    generated = config.read_text(encoding="utf-8")
    assert remote in generated
    assert generated.count("id: sarj-standards-check") == 2
    assert "args: [--custom]" in generated


def test_init_recognizes_a_quoted_commented_local_generated_hook(tmp_path: Path) -> None:
    _python_repo(tmp_path)
    config = tmp_path / ".pre-commit-config.yaml"
    config.write_text(
        "repos:\n"
        "  - repo: local\n"
        "    hooks:\n"
        "      - id: 'sarj-standards-check' # generated\n"
        "        entry: stale\n"
        "        language: system\n",
        encoding="utf-8",
    )

    assert _cli("--root", str(tmp_path), "setup", "--no-install").returncode == 0

    generated = config.read_text(encoding="utf-8")
    assert generated.count("id: sarj-standards-check") == 1
    assert "entry: stale" not in generated


def test_doctor_catches_a_stale_eslint_plugin_pin(tmp_path: Path) -> None:
    _typescript_repo(tmp_path)
    (tmp_path / "package.json").write_text(
        json.dumps({"name": "web", "devDependencies": {"@sarj/eslint-plugin": "2.16.0"}})
    )
    proc = _cli("--root", str(tmp_path), "doctor")
    assert proc.returncode == 1
    assert "2.16.0" in proc.stdout


@pytest.mark.parametrize(
    "operator",
    ["", "=", "=="],
    ids=["bare", "equals", "double-equals"],
)
def test_doctor_accepts_only_exact_spellings_of_the_tested_floor(tmp_path: Path, operator: str) -> None:
    floor = manifest.typescript_peers()["@sarj/eslint-plugin"]
    _typescript_repo(tmp_path)
    (tmp_path / "package.json").write_text(
        json.dumps({"name": "web", "devDependencies": {"@sarj/eslint-plugin": f"{operator}{floor}"}})
    )
    proc = _cli("--root", str(tmp_path), "doctor")
    assert "matches the tested peer set" in proc.stdout, proc.stdout
    assert "tested against" not in proc.stdout, proc.stdout


@pytest.mark.parametrize("operator", ["^", "~", ">=", ">", "<", "~=", "v"])
def test_doctor_rejects_ranges_even_when_they_name_the_tested_floor(tmp_path: Path, operator: str) -> None:
    floor = manifest.typescript_peers()["@sarj/eslint-plugin"]
    _typescript_repo(tmp_path)
    (tmp_path / "package.json").write_text(
        json.dumps({"name": "web", "devDependencies": {"@sarj/eslint-plugin": f"{operator}{floor}"}})
    )

    proc = _cli("--root", str(tmp_path), "doctor")

    assert proc.returncode == 1
    assert "tested against" in proc.stdout


def test_doctor_still_reports_a_range_that_is_not_the_floor(tmp_path: Path) -> None:
    floor = manifest.typescript_peers()["@sarj/eslint-plugin"]
    _typescript_repo(tmp_path)
    (tmp_path / "package.json").write_text(
        json.dumps({"name": "web", "devDependencies": {"@sarj/eslint-plugin": f"^~{floor}"}})
    )
    proc = _cli("--root", str(tmp_path), "doctor")
    assert proc.returncode == 1
    assert "tested against" in proc.stdout, proc.stdout


@pytest.mark.parametrize("specifier", ["file:../plugin", "link:../plugin", "workspace:*"])
def test_doctor_warns_that_a_local_eslint_plugin_checkout_is_unverified(tmp_path: Path, specifier: str) -> None:
    (tmp_path / "package.json").write_text(
        json.dumps({"name": "web", "devDependencies": {"@sarj/eslint-plugin": specifier}})
    )
    proc = _cli("--root", str(tmp_path), "doctor")
    assert proc.returncode == 1
    assert "doctor.typescript.plugin-unverified" in proc.stdout


def test_doctor_verifies_an_in_repository_file_plugin_at_the_tested_version(tmp_path: Path) -> None:
    floor = manifest.typescript_peers()["@sarj/eslint-plugin"]
    plugin = tmp_path / "packages" / "typescript"
    plugin.mkdir(parents=True)
    (plugin / "package.json").write_text(
        json.dumps({"name": "@sarj/eslint-plugin", "version": floor}),
        encoding="utf-8",
    )
    app = tmp_path / "apps" / "docs"
    app.mkdir(parents=True)
    (app / "package.json").write_text(
        json.dumps(
            {
                "name": "docs",
                "devDependencies": {"@sarj/eslint-plugin": "file:../../packages/typescript"},
            }
        ),
        encoding="utf-8",
    )

    findings = doctor.diagnose(tmp_path)

    plugin_findings = [finding for finding in findings if finding.where.startswith("apps/docs/package.json")]
    assert [(finding.level, finding.id) for finding in plugin_findings] == [
        (doctor.Level.OK, "doctor.typescript.plugin")
    ]


def test_adopted_workspace_checks_the_install_root_not_nested_plugin_ranges(tmp_path: Path) -> None:
    web = tmp_path / "web"
    package = web / "packages" / "legacy"
    package.mkdir(parents=True)
    (web / "package.json").write_text(
        json.dumps({"name": "web", "packageManager": "yarn@4.8.1", "workspaces": ["packages/*"]}),
        encoding="utf-8",
    )
    (web / "yarn.lock").write_text("", encoding="utf-8")
    (package / "package.json").write_text(
        json.dumps({"name": "legacy", "devDependencies": {"@sarj/eslint-plugin": "^0.2.0"}}),
        encoding="utf-8",
    )
    assert _cli("--root", str(tmp_path), "setup", "--no-install").returncode == 0

    findings = doctor.diagnose(tmp_path)

    assert not [finding for finding in findings if finding.where.startswith("web/packages/legacy/package.json")]
    assert not [finding for finding in findings if finding.id == "doctor.typescript.peer"]
    parsed: object = json.loads(  # pyright: ignore[reportAny] -- untyped stdlib boundary
        (web / "package.json").read_text(encoding="utf-8")
    )
    install_package = manifest.as_table(parsed)
    assert manifest.table_field(install_package, "devDependencies") == manifest.typescript_peers()


def test_doctor_skips_vendored_trees(tmp_path: Path) -> None:
    _python_repo(tmp_path)
    buried = tmp_path / "node_modules" / "junk"
    buried.mkdir(parents=True)
    (buried / "pyproject.toml").write_text('deps = ["sarj-python-lint==0.1.0"]\n')
    proc = _cli("--root", str(tmp_path), "doctor")
    assert "0.1.0" not in proc.stdout


def test_doctor_git_walk_isolates_hook_environment_and_prunes_generated_paths(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    kept = tmp_path / "pyproject.toml"
    skipped = tmp_path / "node_modules" / "junk" / "pyproject.toml"
    generated = tmp_path / ".playwright-mcp" / "page.yml"
    skipped.parent.mkdir(parents=True)
    generated.parent.mkdir()
    kept.write_text('[project]\nname = "app"\nversion = "0.1.0"\n', encoding="utf-8")
    skipped.write_text('deps = ["sarj-python-lint==0.1.0"]\n', encoding="utf-8")
    generated.write_text('entry: "@sarj/no-implicit-attribute-access"\n', encoding="utf-8")
    monkeypatch.setenv("GIT_DIR", "/wrong/repository/.git")
    monkeypatch.setenv("GIT_WORK_TREE", "/wrong/repository")
    monkeypatch.setenv("GIT_PREFIX", "nested/")
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "core.bare")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", "true")

    def git_files(_args: Sequence[str], **kwargs: Unpack[SubprocessOptions]) -> subprocess.CompletedProcess[bytes]:
        assert "env" in kwargs
        environment = kwargs["env"]
        assert isinstance(environment, dict)
        assert "GIT_DIR" not in environment
        assert "GIT_WORK_TREE" not in environment
        assert "GIT_PREFIX" not in environment
        assert "GIT_CONFIG_COUNT" not in environment
        assert "GIT_CONFIG_KEY_0" not in environment
        assert "GIT_CONFIG_VALUE_0" not in environment
        return subprocess.CompletedProcess(
            args=(),
            returncode=0,
            stdout=b"pyproject.toml\0node_modules/junk/pyproject.toml\0.playwright-mcp/page.yml\0",
            stderr=b"",
        )

    monkeypatch.setattr(doctor.subprocess, "run", git_files)  # pyright: ignore[reportPrivateLocalImportUsage]  # sarj-noqa: SARJ445 -- intercepts setup command dispatch

    findings = doctor.diagnose(tmp_path)

    assert not [finding for finding in findings if "node_modules" in finding.where]
    assert not [finding for finding in findings if ".playwright-mcp" in finding.where]


def test_doctor_warns_when_no_manifest_exists(tmp_path: Path) -> None:
    _python_repo(tmp_path)
    proc = _cli("--root", str(tmp_path), "doctor")
    assert proc.returncode == 1, "an unadopted repo requires an actionable init"
    assert "run `code-standards setup`" in proc.stdout
    assert "fix: run `code-standards setup`" in proc.stdout
    assert "fix: run `code-standards update`" not in proc.stdout


def test_doctor_reports_manifest_version_drift(tmp_path: Path) -> None:
    _python_repo(tmp_path)
    (tmp_path / manifest.MANIFEST_NAME).write_text(
        manifest.Manifest(version="0.0.1", configs=("ruff",), python_dest=".", typescript_dest=".").render()
    )
    proc = _cli("--root", str(tmp_path), "doctor")
    assert proc.returncode == 1
    assert __version__ in proc.stdout


def test_doctor_json_has_a_stable_schema_and_actionable_ids(tmp_path: Path) -> None:
    _python_repo(tmp_path)

    proc = _cli("--root", str(tmp_path), "doctor", "--format", "json")

    assert proc.returncode == 1
    payload: dict[str, object] = json.loads(proc.stdout)  # pyright: ignore[reportAny] -- inspect the stdlib decoder's untyped JSON payload before asserting the serialized contract.
    assert payload["schema"] == 1
    assert manifest.as_table(payload["summary"]) == {
        "checked": 1,
        "drifted": 0,
        "warnings": 1,
        "invalid": 0,
    }
    findings = manifest.list_field(payload, "findings")
    first = manifest.as_table(findings[0])
    assert first["id"] == "doctor.manifest.absent"
    assert first["remediation"] == "run `code-standards setup`"


def test_doctor_reports_a_malformed_manifest_without_a_traceback(tmp_path: Path) -> None:
    (tmp_path / manifest.MANIFEST_NAME).write_text("configs = 3\n", encoding="utf-8")

    proc = _cli("--root", str(tmp_path), "doctor")

    assert proc.returncode == 2
    assert "doctor.manifest.invalid" in proc.stdout
    assert "Traceback" not in proc.stderr


def test_doctor_rejects_manifest_destinations_that_escape_the_repo(tmp_path: Path) -> None:
    adopted = manifest.Manifest(
        version=manifest.adopted_version(),
        configs=("ruff",),
        python_dest="..",
        typescript_dest=".",
    )
    (tmp_path / manifest.MANIFEST_NAME).write_text(adopted.render(), encoding="utf-8")

    proc = _cli("--root", str(tmp_path), "doctor")

    assert proc.returncode == 2
    assert "doctor.manifest.destination" in proc.stdout
    assert "escapes the repository root" in proc.stdout


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("sarj-python-lint==0.25.0", {"sarj-python-lint": "0.25.0"}),
        ('"sarj-standards>=0.9.0"', {"sarj-standards": "0.9.0"}),
        ("uvx --from sarj-sql-lint==1.2.3 x", {"sarj-sql-lint": "1.2.3"}),
        ("sarj-iac-lint ~= 0.3.0", {"sarj-iac-lint": "0.3.0"}),
        ("nothing here", {}),
    ],
)
def test_pin_pattern_reads_every_shape_a_pin_takes(text: str, expected: dict[str, str]) -> None:
    assert doctor.parse_pins(text) == expected


def test_rev_pattern_reads_quoted_and_bare_tags() -> None:
    assert doctor.parse_revs('rev: python-v0.19.0\nrev: "standards-v0.10.0"\n') == [
        "python-v0.19.0",
        "standards-v0.10.0",
    ]


@pytest.mark.parametrize(
    "rev",
    ["9d073e83b24cd5af788a61996cd9238d85d927d4", "9d073e8", '"9d073e83b24cd5af788a61996cd9238d85d927d4"'],
)
def test_rev_pattern_reads_a_commit_pin(rev: str) -> None:
    assert doctor.parse_revs(f"rev: {rev}\n") == [rev.strip('"')]


def test_rev_pattern_is_not_fooled_by_a_version_tag() -> None:
    assert doctor.parse_revs("rev: v6.0.0\n") == []


#: Doctor output is illustrative and excluded from documented-pin checks.
_DOCTOR_OUTPUT_LINE = re.compile(r"^(?:ok|warn|drift)\s", re.MULTILINE)


def _documented_pins(text: str) -> dict[str, str]:
    instructions = "\n".join(line for line in text.splitlines() if not _DOCTOR_OUTPUT_LINE.match(line))
    pins = doctor.parse_pins(instructions)
    if plugin := re.search(r"@sarj/eslint-plugin@(?P<version>\d+\.\d+\.\d+)", instructions):
        pins["@sarj/eslint-plugin"] = plugin.group("version")
    return pins


@pytest.mark.parametrize(
    "readme",
    [REPO_ROOT / "README.md", REPO_ROOT / "packages" / "standards" / "README.md"],
)
def test_readme_never_advertises_a_version_that_is_not_shipping(readme: Path) -> None:
    if not readme.is_file():
        pytest.skip(f"{readme} not present")
    current = {
        **manifest.installed_versions(),
        "@sarj/eslint-plugin": manifest.typescript_peers()["@sarj/eslint-plugin"],
    }
    stale = {
        name: pin
        for name, pin in _documented_pins(readme.read_text(encoding="utf-8")).items()
        if name in current and pin != current[name]
    }
    assert stale == {}, f"{readme.name} documents versions that are no longer shipping: {stale}"


def test_peers_json_documents_why_each_ceiling_exists() -> None:
    parsed: object = json.loads(TYPESCRIPT_PEERS.read_text(encoding="utf-8"))  # pyright: ignore[reportAny] — untyped stdlib boundary
    data = manifest.as_table(parsed)
    peers = manifest.table_field(data, "peers")
    ceilings = manifest.table_field(data, "ceilings")
    assert ceilings, "a pin below latest is a claim; it has to carry its evidence"
    for name, reason in ceilings.items():
        assert name in peers
        assert isinstance(reason, str)
        assert len(reason) > 40, f"{name}'s ceiling needs a real explanation"


def test_the_manifest_filename_is_a_stable_public_contract() -> None:
    assert manifest.MANIFEST_NAME == ".sarj-standards.toml"


def test_release_version_detection_does_not_short_circuit_git_diff() -> None:
    workflow = (REPO_ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    assert "| grep -q" not in workflow  # sarj-noqa: SARJ402 -- workflow text is the release-policy contract


def test_doctor_treats_a_repository_that_was_never_setup_as_drift(tmp_path: Path) -> None:
    proc = _cli("--root", str(tmp_path), "doctor")
    assert proc.returncode == 1, proc.stdout
    assert "doctor.manifest.absent" in proc.stdout


def test_doctor_rejects_zero_warning_budget_for_an_adopted_typescript_consumer(tmp_path: Path) -> None:
    _typescript_repo(tmp_path)
    assert _cli("--root", str(tmp_path), "setup", "--config", "typescript", "--no-install").returncode == 0
    package = tmp_path / "package.json"
    parsed = manifest.as_table(json.loads(package.read_text(encoding="utf-8")))  # pyright: ignore[reportAny] -- inspect the stdlib decoder's untyped JSON payload before asserting the serialized contract.
    parsed["scripts"] = {"lint": "oxlint --max-warnings 0"}
    package.write_text(json.dumps(parsed), encoding="utf-8")

    findings = doctor.diagnose_adoption_health(tmp_path)

    assert any(item.id == "doctor.typescript.warning-exit" and item.level is doctor.Level.DRIFT for item in findings)


def test_doctor_allows_oxlint_warnings_to_remain_nonblocking(tmp_path: Path) -> None:
    _typescript_repo(tmp_path)
    assert _cli("--root", str(tmp_path), "setup", "--config", "typescript", "--no-install").returncode == 0
    package = tmp_path / "package.json"
    parsed = manifest.as_table(json.loads(package.read_text(encoding="utf-8")))  # pyright: ignore[reportAny] -- inspect the stdlib decoder's untyped JSON payload before asserting the serialized contract.
    parsed["scripts"] = {
        "lint": "oxlint",
        "unrelated": "echo oxlint-config && other-tool --max-warnings 0",
    }
    package.write_text(json.dumps(parsed), encoding="utf-8")

    findings = doctor.diagnose_adoption_health(tmp_path)

    assert not any(item.id == "doctor.typescript.warning-exit" for item in findings)


def test_doctor_reports_drift_after_a_synced_config_is_deleted(tmp_path: Path) -> None:
    _python_repo(tmp_path)
    assert _cli("--root", str(tmp_path), "setup", "--no-install").returncode == 0
    (tmp_path / ".ruff-strict.toml").unlink()

    proc = _cli("--root", str(tmp_path), "doctor")
    assert proc.returncode == 1, proc.stdout
    assert ".ruff-strict.toml" in proc.stdout


def test_doctor_rejects_an_oxlint_import_whose_strict_target_is_missing(tmp_path: Path) -> None:
    _typescript_repo(tmp_path)
    setup = _cli("--root", str(tmp_path), "setup", "--no-install")
    assert setup.returncode == 0, setup.stderr
    (tmp_path / "oxlint.strict.mts").unlink()

    proc = _cli("--root", str(tmp_path), "doctor")

    assert proc.returncode == 1
    assert "doctor.config.missing" in proc.stdout
    assert "doctor.typescript.wiring" in proc.stdout
    assert "does not reach the managed oxlint.strict.mts" in proc.stdout


def test_init_refuses_to_replace_unadopted_configs_without_force(tmp_path: Path) -> None:
    _python_repo(tmp_path)
    strict = tmp_path / ".ruff-strict.toml"
    strict.write_text("stale\n", encoding="utf-8")

    proc = _cli("--root", str(tmp_path), "setup", "--no-install")

    assert proc.returncode == 2
    assert "refusing to overwrite pre-existing lint configuration" in proc.stderr
    assert strict.read_text(encoding="utf-8") == "stale\n"
    assert not (tmp_path / manifest.MANIFEST_NAME).exists()


def test_init_force_replaces_reviewed_unadopted_config(tmp_path: Path) -> None:
    _python_repo(tmp_path)
    strict = tmp_path / ".ruff-strict.toml"
    strict.write_text("stale\n", encoding="utf-8")

    proc = _cli("--root", str(tmp_path), "setup", "--force", "--no-install")

    assert proc.returncode == 0, proc.stderr
    assert strict.read_text(encoding="utf-8") != "stale\n"
    assert (tmp_path / manifest.MANIFEST_NAME).is_file()


#: Hand-edited fixtures for files owned by `init`.
_SCAFFOLDED_FILES = {
    manifest.MANIFEST_NAME: (
        f'# hand-edited\nschema = {manifest.MANIFEST_SCHEMA}\nbundle = "7.6.3"\nprofile = "standard"\n'
        'rule_profile = "all"\n\n'
        '[capabilities]\ndisable = []\n\n[dest]\npython = "."\ntypescript = "."\nswift = "."\nkotlin = "."\n\n'
        '[hooks]\nmanager = "pre-commit"\n'
    ),
    "pyrightconfig.json": '{ "typeCheckingMode": "standard" }\n',
    "eslint.config.mjs": "export default [];  // hand-rolled\n",
}


def _repo_with_hand_edited_files(root: Path) -> Path:
    _python_repo(root)
    _typescript_repo(root)
    for name, body in _SCAFFOLDED_FILES.items():
        (root / name).write_text(body)
    return root


def test_init_preserves_an_existing_manifest_without_force(tmp_path: Path) -> None:
    _repo_with_hand_edited_files(tmp_path)
    (tmp_path / "eslint.config.mjs").unlink()
    proc = _cli("--root", str(tmp_path), "setup", "--no-install")
    assert proc.returncode == 0, proc.stderr
    path = tmp_path / manifest.MANIFEST_NAME
    assert path.read_text() == _SCAFFOLDED_FILES[manifest.MANIFEST_NAME]
    assert f"skip:  {path}" in proc.stdout


def test_init_blocks_unmanaged_lint_before_wiring_other_configs(tmp_path: Path) -> None:
    _repo_with_hand_edited_files(tmp_path)

    proc = _cli("--root", str(tmp_path), "setup", "--no-install")

    assert proc.returncode == 2
    assert "port the repository overrides" in proc.stderr
    assert "setup made no changes" in proc.stderr
    for name, original in _SCAFFOLDED_FILES.items():
        assert (tmp_path / name).read_text() == original
    assert not (tmp_path / "oxlint.config.mts").exists()


@pytest.mark.parametrize("suffix", ["js", "cjs", "mjs", "ts", "mts", "cts"])
def test_setup_refuses_unmanaged_eslint_without_changing_files(tmp_path: Path, suffix: str) -> None:
    _typescript_repo(tmp_path)
    entrypoint = tmp_path / f"eslint.config.{suffix}"
    entrypoint.write_text("export default [];\n", encoding="utf-8")

    proc = _cli("--root", str(tmp_path), "setup", "--no-install")

    assert proc.returncode == 2
    assert "port the repository overrides" in proc.stderr
    assert entrypoint.read_text(encoding="utf-8") == "export default [];\n"
    assert not (tmp_path / "oxlint.config.mts").exists()
    assert _cli("--root", str(tmp_path), "setup", "--no-install").returncode == 2


def test_setup_translates_a_standards_eslint_config_into_the_oxlint_entrypoint(tmp_path: Path) -> None:
    _typescript_repo(tmp_path)
    (tmp_path / "eslint.strict.ts").write_text("export default [];\n", encoding="utf-8")
    entrypoint = tmp_path / "eslint.config.js"
    entrypoint.write_text(
        'import { defineConfig } from "eslint/config";\nimport strict from "./eslint.strict.ts";\n'
        'export default defineConfig([\n  ...strict,\n  { files: ["src/**"], rules: { "no-console": "off" } },\n]);\n',
        encoding="utf-8",
    )

    proc = _cli("--root", str(tmp_path), "setup", "--no-install")

    assert proc.returncode == 0, proc.stderr
    assert not entrypoint.exists()
    assert not (tmp_path / "eslint.strict.ts").exists()
    translated = (tmp_path / "oxlint.config.mts").read_text(encoding="utf-8")
    assert '"src/**"' in translated
    assert '"no-console": "off"' in translated
    assert "translated eslint.config.js into oxlint.config.mts" in proc.stdout


def test_init_accepts_an_oxlint_entrypoint_that_reexports_a_wired_local_config(tmp_path: Path) -> None:
    _typescript_repo(tmp_path)
    packages = tmp_path / "packages"
    packages.mkdir()
    (tmp_path / "oxlint.config.mts").write_text(
        'export { default } from "./packages/oxlint.config.base.mts";\n',
        encoding="utf-8",
    )
    base = packages / "oxlint.config.base.mts"
    base.write_text(
        'import { defineConfig } from "oxlint";\nimport { createConfig } from "../oxlint.strict.mts";\n'
        "export default defineConfig({ extends: [createConfig()] });\n",
        encoding="utf-8",
    )

    proc = _cli("--root", str(tmp_path), "setup", "--no-install")

    assert proc.returncode == 0, proc.stderr
    assert "already extends oxlint.strict.mts" in proc.stdout
    assert (tmp_path / "oxlint.config.mts").read_text(encoding="utf-8") == (
        'export { default } from "./packages/oxlint.config.base.mts";\n'
    )


def test_setup_rejects_an_oxlint_entrypoint_that_does_not_extend_the_preset(tmp_path: Path) -> None:
    _typescript_repo(tmp_path)
    (tmp_path / ".oxlintrc.json").write_text('{"rules": {}}\n', encoding="utf-8")

    proc = _cli("--root", str(tmp_path), "setup", "--no-install")

    assert proc.returncode == 2
    assert "cannot safely wire" in proc.stderr
    assert not (tmp_path / manifest.MANIFEST_NAME).exists()


def test_setup_accepts_nested_eslint_configs_that_reexport_repository_policy(tmp_path: Path) -> None:
    _typescript_repo(tmp_path)
    (tmp_path / "eslint.config.mjs").write_text(
        'import strict from "./eslint.strict.mjs";\nexport default [...strict];\n', encoding="utf-8"
    )
    nested = tmp_path / "apps" / "web"
    nested.mkdir(parents=True)
    (nested / "eslint.config.mjs").write_text('export { default } from "../../eslint.config.mjs";\n', encoding="utf-8")

    proc = _cli("--root", str(tmp_path), "setup", "--no-install")

    assert proc.returncode == 0, proc.stderr
    assert not (nested / "eslint.config.mjs").exists()
    assert not (tmp_path / "eslint.config.mjs").exists()
    assert (tmp_path / "oxlint.config.mts").is_file()


def test_setup_rejects_a_nested_oxlint_config_that_would_shadow_the_policy(tmp_path: Path) -> None:
    _typescript_repo(tmp_path)
    nested = tmp_path / "apps" / "legacy"
    nested.mkdir(parents=True)
    config = nested / ".oxlintrc.json"
    config.write_text('{"rules": {}}\n', encoding="utf-8")

    proc = _cli("--root", str(tmp_path), "setup", "--no-install")

    assert proc.returncode == 2
    assert "nested Oxlint config in apps/legacy would shadow Standards" in proc.stderr
    assert config.read_text(encoding="utf-8") == '{"rules": {}}\n'


def test_setup_with_an_explicit_typescript_destination_preserves_independent_eslint_roots(tmp_path: Path) -> None:
    selected = tmp_path / "apps" / "dashboard"
    selected.mkdir(parents=True)
    (selected / "package.json").write_text('{"name":"dashboard"}\n', encoding="utf-8")
    independent = tmp_path / "apps" / "independent"
    independent.mkdir(parents=True)
    (independent / "package.json").write_text('{"name":"independent"}\n', encoding="utf-8")
    config = independent / "eslint.config.mjs"
    original = "export default makeIndependentPolicy();\n"
    config.write_text(original, encoding="utf-8")

    proc = _cli(
        "--root",
        str(tmp_path),
        "setup",
        "--typescript-dest",
        "apps/dashboard",
        "--config",
        "typescript",
        "--hooks",
        "none",
        "--no-install",
    )

    assert proc.returncode == 0, proc.stderr
    assert config.read_text(encoding="utf-8") == original


def test_setup_blocks_untranslated_nested_eslint_configs(tmp_path: Path) -> None:
    _typescript_repo(tmp_path)
    nested = tmp_path / "apps" / "legacy"
    nested.mkdir(parents=True)
    config = nested / "eslint.config.mjs"
    original = "const eslintConfig = { rules: {} };\nexport default eslintConfig;\n"
    config.write_text(original, encoding="utf-8")

    proc = _cli("--root", str(tmp_path), "setup", "--no-install")

    assert proc.returncode == 2
    assert "port its overrides" in proc.stderr
    assert "setup made no changes" in proc.stderr
    assert config.read_text(encoding="utf-8") == original
    assert not (tmp_path / "eslint.strict.mjs").exists()


def test_setup_ignores_nested_eslint_when_the_capability_is_not_selected(tmp_path: Path) -> None:
    _typescript_repo(tmp_path)
    nested = tmp_path / "apps" / "legacy"
    nested.mkdir(parents=True)
    config = nested / "eslint.config.mjs"
    original = "export default { rules: {} };\n"
    config.write_text(original, encoding="utf-8")

    proc = _cli("--root", str(tmp_path), "setup", "--config", "markdownlint", "--no-install")

    assert proc.returncode == 0, proc.stderr
    assert config.read_text(encoding="utf-8") == original
    assert not (tmp_path / "eslint.strict.mjs").exists()


@pytest.mark.parametrize(
    ("names", "message"),
    [
        (("eslint.config.js", "eslint.config.mjs"), "multiple ESLint flat configs"),
        ((".oxlintrc.json", "oxlint.config.mts"), "multiple active Oxlint configs"),
    ],
)
def test_init_rejects_ambiguous_lint_entrypoints_without_changes(
    tmp_path: Path, names: tuple[str, str], message: str
) -> None:
    _typescript_repo(tmp_path)
    for name in names:
        (tmp_path / name).write_text("{}\n" if name.endswith(".json") else "export default [];\n", encoding="utf-8")

    proc = _cli("--root", str(tmp_path), "setup", "--no-install")

    assert proc.returncode == 2
    assert message in proc.stderr
    assert not (tmp_path / manifest.MANIFEST_NAME).exists()


def test_an_existing_precommit_config_is_extended_without_losing_hooks(tmp_path: Path) -> None:
    _python_repo(tmp_path)
    existing = (
        "repos:\n"
        "  - repo: https://github.com/astral-sh/ruff-pre-commit\n"
        "    rev: v0.16.0\n"
        "    hooks:\n"
        "      - id: ruff\n"
    )
    config = tmp_path / ".pre-commit-config.yaml"
    config.write_text(existing)

    proc = _cli("--root", str(tmp_path), "setup", "--no-install")
    assert proc.returncode == 0, proc.stderr
    updated = config.read_text()
    assert "id: ruff" in updated
    assert "id: sarj-standards-check" in updated
    assert "check --staged" in updated


def test_init_extends_the_existing_precommit_yml_spelling(tmp_path: Path) -> None:
    _python_repo(tmp_path)
    config = tmp_path / ".pre-commit-config.yml"
    config.write_text("repos:\n", encoding="utf-8")

    proc = _cli("--root", str(tmp_path), "setup", "--no-install")

    assert proc.returncode == 0, proc.stderr
    assert "check --staged" in config.read_text(encoding="utf-8")
    assert not (tmp_path / ".pre-commit-config.yaml").exists()


def test_init_rejects_ambiguous_precommit_config_spellings_without_changes(tmp_path: Path) -> None:
    _python_repo(tmp_path)
    first = tmp_path / ".pre-commit-config.yaml"
    second = tmp_path / ".pre-commit-config.yml"
    first.write_text("repos:\n", encoding="utf-8")
    second.write_text("repos:\n", encoding="utf-8")

    proc = _cli("--root", str(tmp_path), "setup", "--no-install")

    assert proc.returncode == 2
    assert "multiple pre-commit configurations" in proc.stderr
    assert first.read_text(encoding="utf-8") == "repos:\n"
    assert second.read_text(encoding="utf-8") == "repos:\n"


def test_init_preserves_an_existing_baselined_sarj_hook_without_adding_a_bypass(tmp_path: Path) -> None:
    _python_repo(tmp_path)
    config = tmp_path / ".pre-commit-config.yaml"
    config.write_text(
        "repos:\n"
        "  - repo: local\n"
        "    hooks:\n"
        "      - id: sarj-standards\n"
        "        entry: python/check_sarj_standards.py --baseline python/baseline.json\n",
        encoding="utf-8",
    )

    proc = _cli("--root", str(tmp_path), "setup", "--no-install")

    assert proc.returncode == 0, proc.stderr
    updated = config.read_text(encoding="utf-8")
    assert "--baseline python/baseline.json" in updated
    assert "id: sarj-standards-check" not in updated
    assert updated.count("id: repo-standards-commit-message") == 1


def test_a_repo_with_its_own_ruff_table_is_wired_without_losing_settings(tmp_path: Path) -> None:
    _python_repo(tmp_path)
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(
        '[project]\nname = "app"\nversion = "0.1.0"\nrequires-python = ">=3.14"\n\n[tool.ruff]\nline-length = 100\n'
    )

    proc = _cli("--root", str(tmp_path), "setup", "--no-install")
    assert proc.returncode == 0, proc.stderr
    text = pyproject.read_text()
    assert text.count("[tool.ruff]") == 1
    assert tomllib.loads(text)["tool"]["ruff"]["line-length"] == 100
    assert tomllib.loads(text)["tool"]["ruff"]["extend"] == ".ruff-strict.toml"


def test_init_fails_closed_when_ruff_already_extends_another_config(tmp_path: Path) -> None:
    _python_repo(tmp_path)
    pyproject = tmp_path / "pyproject.toml"
    original = (
        '[project]\nname = "app"\nversion = "0.1.0"\nrequires-python = ">=3.14"\n\n[tool.ruff]\nextend = "team.toml"\n'
    )
    pyproject.write_text(original, encoding="utf-8")

    proc = _cli("--root", str(tmp_path), "setup", "--no-install")

    assert proc.returncode == 2
    assert "already extends" in proc.stderr
    assert pyproject.read_text(encoding="utf-8") == original


def test_init_makes_existing_ruff_policy_additive_and_immediately_doctor_clean(tmp_path: Path) -> None:
    _python_repo(tmp_path)
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(
        '[project]\nname = "app"\nversion = "0.1.0"\nrequires-python = ">=3.14"\n\n'
        "[tool.ruff]\nline-length = 88\n\n"
        "[tool.ruff.lint]\n"
        'select = [\n    "ALL",  # keep this comment\n]\n'
        'ignore = ["D"]\n\n'
        '[tool.ruff.lint.isort]\nknown-first-party = ["app"]\n',
        encoding="utf-8",
    )

    proc = _cli("--root", str(tmp_path), "setup", "--no-install")

    assert proc.returncode == 0, proc.stderr
    text = pyproject.read_text(encoding="utf-8")
    parsed = tomllib.loads(text)
    assert parsed["tool"]["ruff"]["lint"]["extend-select"] == ["ALL"]
    assert parsed["tool"]["ruff"]["lint"]["extend-ignore"] == ["D"]
    assert "# keep this comment" in text
    assert "\n\n[tool.ruff]\n" in text
    assert not [finding for finding in doctor.diagnose(tmp_path) if finding.level is doctor.Level.DRIFT]


def test_init_rejects_a_symlinked_mutation_target(tmp_path: Path) -> None:
    outside = tmp_path.parent / f"{tmp_path.name}-outside.toml"
    outside.write_text('[project]\nname = "outside"\n', encoding="utf-8")
    (tmp_path / "pyproject.toml").symlink_to(outside)

    proc = _cli("--root", str(tmp_path), "setup", "--no-install")

    assert proc.returncode == 2
    assert "symlink mutation target" in proc.stderr
    assert outside.read_text(encoding="utf-8") == '[project]\nname = "outside"\n'
    assert not (tmp_path / manifest.MANIFEST_NAME).exists()


def test_init_rejects_a_symlinked_parent_of_a_mutation_target(tmp_path: Path) -> None:
    real = tmp_path / "real"
    real.mkdir()
    (real / "pyproject.toml").write_text('[project]\nname = "app"\nversion = "0.1.0"\n', encoding="utf-8")
    (tmp_path / "python").symlink_to(real, target_is_directory=True)

    proc = _cli("--root", str(tmp_path), "setup", "--python-dest", "python", "--no-install")

    assert proc.returncode == 2
    assert "traverses a symlink or junction" in proc.stderr
    assert not (real / ".ruff-strict.toml").exists()


def test_failed_typescript_install_cleans_new_node_modules_and_normalizes_status(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _typescript_repo(tmp_path)
    plan = service.plan_init(tmp_path, configs=("typescript",), hook_manager="none", force=True)

    def failed_install(_commands: Iterable[lifecycle.Command]) -> int:
        partial = tmp_path / "node_modules" / "partial-install"
        partial.parent.mkdir()
        partial.write_text("partial\n", encoding="utf-8")
        return 1

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- intercepts setup command dispatch
        service.lifecycle, "execute", failed_install
    )

    result = service.apply_init(plan)

    assert result.status == 2
    assert result.failure is service.InitFailure.INSTALL
    assert result.error == "dependency or hook installer exited with status 1"
    assert not (tmp_path / "node_modules").exists()
    assert not (tmp_path / manifest.MANIFEST_NAME).exists()


def test_failed_install_preserves_preexisting_node_modules(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _typescript_repo(tmp_path)
    existing = tmp_path / "node_modules" / "keep.txt"
    existing.parent.mkdir()
    existing.write_text("keep\n", encoding="utf-8")
    plan = service.plan_init(tmp_path, configs=("typescript",), hook_manager="none", force=True)

    def fail_install(_commands: Iterable[lifecycle.Command]) -> int:
        return 1

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- intercepts setup command dispatch
        service.lifecycle, "execute", fail_install
    )

    result = service.apply_init(plan)

    assert result.status == 2
    assert existing.read_text(encoding="utf-8") == "keep\n"


def test_init_does_not_accept_comment_only_ruff_wiring(tmp_path: Path) -> None:
    _python_repo(tmp_path)
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(
        '[project]\nname = "app"\nversion = "0.1.0"\n# extend = ".ruff-strict.toml"\n',
        encoding="utf-8",
    )
    pyproject.write_text(
        pyproject.read_text(encoding="utf-8").replace(
            'version = "0.1.0"\n', 'version = "0.1.0"\nrequires-python = ">=3.14"\n'
        ),
        encoding="utf-8",
    )

    proc = _cli("--root", str(tmp_path), "setup", "--no-install")

    assert proc.returncode == 0, proc.stderr
    assert tomllib.loads(pyproject.read_text(encoding="utf-8"))["tool"]["ruff"]["extend"] == ".ruff-strict.toml"


def test_init_replaces_a_partially_adopted_hook(tmp_path: Path) -> None:
    _python_repo(tmp_path)
    config = tmp_path / ".pre-commit-config.yaml"
    config.write_text(
        "repos:\n  - repo: local\n    hooks:\n      - id: sarj-standards-drift\n        entry: old doctor\n",
        encoding="utf-8",
    )

    proc = _cli("--root", str(tmp_path), "setup", "--no-install")

    assert proc.returncode == 0, proc.stderr
    updated = config.read_text(encoding="utf-8")
    assert "id: sarj-standards-drift" not in updated
    assert updated.count("id: sarj-standards-check") == 1
    assert "check --staged" in updated


@pytest.mark.parametrize(
    ("section", "field"), [("capabilities", "disable"), ("ci", "bootstrap"), ("text", "exclude"), ("exclude", "paths")]
)
@pytest.mark.parametrize("value", ['"ruff"', "42", "false", "{ enabled = true }"])
def test_manifest_rejects_present_non_array_string_lists(tmp_path: Path, section: str, field: str, value: str) -> None:
    (tmp_path / manifest.MANIFEST_NAME).write_text(
        f'schema = 4\nbundle = "1.2.3"\n[{section}]\n{field} = {value}\n',
        encoding="utf-8",
    )

    with pytest.raises(TypeError, match="must be a list of non-empty strings"):
        manifest.load(tmp_path)


def test_manifest_distinguishes_missing_arrays_from_explicit_empty_arrays(tmp_path: Path) -> None:
    path = tmp_path / manifest.MANIFEST_NAME
    path.write_text('schema = 4\nbundle = "1.2.3"\n', encoding="utf-8")
    missing = manifest.load(tmp_path)
    assert missing is not None
    assert missing.durable_artifacts == manifest.DEFAULT_DURABLE_ARTIFACTS
    path.write_text('schema = 4\nbundle = "1.2.3"\n[artifacts]\ndurable = []\n', encoding="utf-8")
    explicit = manifest.load(tmp_path)
    assert explicit is not None
    assert explicit.durable_artifacts == ()
