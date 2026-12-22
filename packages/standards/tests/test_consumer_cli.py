from __future__ import annotations

from dataclasses import replace
import json
import os
import subprocess
import sys
from typing import TYPE_CHECKING, Unpack

import pytest

from sarj_standards import __version__
from sarj_standards.api import Standards
import sarj_standards.cli.main as cli
from sarj_standards.libs.adoption import devops, manifest
from sarj_standards.libs.adoption.manifest import as_table, list_field
from sarj_standards.libs.json_boundary import parse_json
from sarj_standards.libs.linting.analysis import report_from_tools
from sarj_standards.libs.linting.devops_tools import TOOLS
from sarj_standards.libs.linting.external import ProcessOutput
from sarj_standards.libs.linting.policy import Policy
from sarj_standards.libs.typed_containers import is_object_list, is_object_mapping
from tests.process_fakes import FakeProcessExecutor


if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path
    from typing import Never

    from sarj_standards.libs.adoption.doctor import Finding
    from sarj_standards.libs.diagnostics import AnalysisReport
    from sarj_standards.libs.linting.external import ProcessExecutor
    from tests.call_contracts import CanonicalCheckOptions, StandardsAnalyzeOptions


PUBLIC_COMMANDS = (
    "setup",
    "analyze",
    "check",
    "commit-message",
    "validate-slack-automations",
    "fix",
    "doctor",
    "update",
    "ratchet",
    "exclude",
    "show",
    "maintain",
)
REMOVED_ALIASES = ("init", "sync", "verify", "format", "inspect", "upgrade", "repo", "list", "path", "peers")
_EXIT_STATUS_BY_COMMAND = """
import json
import sys

from sarj_standards.__main__ import main


def exit_status(command):
    try:
        return main([command])
    except SystemExit as exc:
        return exc.code


print(json.dumps({command: exit_status(command) for command in sys.argv[1:]}))
"""


def _use_workflow_health_runner(monkeypatch: pytest.MonkeyPatch, root: Path, runner: ProcessExecutor) -> None:
    health = devops.health_findings

    def attest(selected_root: Path, files: Sequence[Path]) -> tuple[Finding, ...]:
        assert selected_root == root.resolve()
        assert root / ".github" / "workflows" / "standards.yml" in files
        return health(selected_root, files, runner=runner)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- inject the external version-query protocol while retaining actual native health validation and CLI gating.
        devops, "health_findings", attest
    )


def _workflow_version_output(argv: Sequence[str]) -> ProcessOutput:
    outputs = {
        "actionlint": TOOLS["actionlint"].version + "\n",
        "shellcheck": "version: " + TOOLS["shellcheck"].version + "\n",
        "shfmt": "v" + TOOLS["shfmt"].version + "\n",
    }
    assert argv[0] in outputs
    assert tuple(argv) == (argv[0], *TOOLS[argv[0]].version_args)
    return ProcessOutput(0, outputs[argv[0]], "")


@pytest.fixture
def native_workflow_versions(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Routing fixtures adopt workflows without provisioning native executables."""

    def version_query(argv: Sequence[str], *, cwd: Path) -> ProcessOutput:
        assert cwd == tmp_path.resolve()
        return _workflow_version_output(argv)

    _use_workflow_health_runner(monkeypatch, tmp_path, FakeProcessExecutor(version_query))


def _git_environment() -> dict[str, str]:
    return {
        key: value
        for key, value in os.environ.items()  # ruff: ignore[banned-api] — fixture must remove hook-owned Git variables.
        if not key.startswith("GIT_")
    }


def _help(*parts: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "sarj_standards", *parts, "--help"],
        check=False,
        capture_output=True,
        text=True,
    )


def test_top_level_help_exposes_only_the_clean_public_verbs() -> None:
    result = _help()
    assert result.returncode == 0
    assert all(command in result.stdout for command in PUBLIC_COMMANDS)
    assert "Commands:" in result.stdout


def test_removed_aliases_fail_with_a_usage_error() -> None:
    result = subprocess.run(
        [sys.executable, "-c", _EXIT_STATUS_BY_COMMAND, *REMOVED_ALIASES],
        check=True,
        capture_output=True,
        text=True,
    )
    assert parse_json(result.stdout) == dict.fromkeys(REMOVED_ALIASES, 2)


def test_setup_uses_one_global_repository_root(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "fixture"\nversion = "0.0.0"\nrequires-python = ">=3.14"\n',
        encoding="utf-8",
    )
    assert cli.main(["--root", str(tmp_path), "setup", "--no-install"]) == 0
    assert (tmp_path / ".sarj-standards.toml").is_file()
    assert (tmp_path / ".github" / "workflows" / "standards.yml").is_file()


@pytest.mark.parametrize(
    ("operands", "expected_status", "expected_completion", "unknown_files"),
    [
        pytest.param(("--root=operand.py",), 1, "complete", 0, id="literal-root-equals-operand"),
        pytest.param(("--root", "ordinary.py"), 2, "partial", 1, id="literal-root-operand-and-ordinary-file"),
    ],
)
def test_root_named_file_operands_remain_literal_after_separator(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    *,
    operands: tuple[str, ...],
    expected_status: int,
    expected_completion: str,
    unknown_files: int,
) -> None:
    contents = "__all__ = []\n"
    for name in operands:
        (tmp_path / name).write_text(contents, encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    status = cli.main(["analyze", "--format", "json", "--", *operands])

    captured = capsys.readouterr()
    payload = parse_json(captured.out)
    assert is_object_mapping(payload), captured.out
    assert status == expected_status, payload
    assert payload.get("exitCode") == expected_status, payload
    assert payload.get("root") == ".", payload
    assert payload.get("completion") == expected_completion, payload
    expected_coverage = (
        [
            {
                "source": "sarj-standards",
                "reason": "no bundled analyzer accepts the selected file type",
                "fileCount": unknown_files,
                "disposition": "failed",
            }
        ]
        if unknown_files
        else []
    )
    assert payload.get("coverage") == expected_coverage, payload
    diagnostics = payload.get("diagnostics")
    assert is_object_list(diagnostics), payload
    assert any(is_object_mapping(item) and item.get("code") == "SARJ438" for item in diagnostics), payload
    assert not captured.err
    assert all((tmp_path / name).read_text(encoding="utf-8") == contents for name in operands)


def test_tools_only_requires_adoption_without_creating_wiring(tmp_path: Path) -> None:
    assert cli.main(["--root", str(tmp_path), "setup", "--tools-only"]) == 2
    assert not tuple(tmp_path.iterdir())


def test_tools_only_preserves_native_installation_failure_status(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[Path] = []

    def install(root: Path) -> devops.ToolsSetupResult:
        seen.append(root)
        return devops.ToolsSetupResult(2, ())

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- public CLI installer lookup is tested; injection would bypass dispatch.
        devops, "setup_tools_only", install
    )
    assert cli.main(["--root", str(tmp_path), "setup", "--tools-only"]) == 2
    assert seen == [tmp_path.resolve()]
    assert not tuple(tmp_path.iterdir())


def test_tools_only_rejects_adoption_options(tmp_path: Path) -> None:
    assert cli.main(["--root", str(tmp_path), "setup", "--tools-only", "--no-install"]) == 2
    assert not tuple(tmp_path.iterdir())


@pytest.mark.usefixtures("native_workflow_versions")
def test_global_root_is_equally_valid_after_the_command(tmp_path: Path) -> None:
    (tmp_path / "package.json").write_text('{"name":"fixture"}\n', encoding="utf-8")

    assert cli.main(["setup", "--root", str(tmp_path), "--no-install"]) == 0
    assert cli.main(["doctor", "--root", str(tmp_path)]) == 0
    assert cli.main(["exclude", "list", "--root", str(tmp_path)]) == 0


@pytest.mark.usefixtures("native_workflow_versions")
def test_global_root_equals_form_is_valid_after_the_command(tmp_path: Path) -> None:
    (tmp_path / "package.json").write_text('{"name":"fixture"}\n', encoding="utf-8")

    assert cli.main(["setup", f"--root={tmp_path}", "--no-install"]) == 0
    assert cli.main(["doctor", f"--root={tmp_path}"]) == 0
    assert cli.main(["exclude", "list", f"--root={tmp_path}"]) == 0


@pytest.mark.usefixtures("native_workflow_versions")
def test_yarn_workspace_setup_and_doctor_share_the_workspace_peer_set(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    web = tmp_path / "apps" / "web"
    source = web / "src"
    source.mkdir(parents=True)
    (tmp_path / "package.json").write_text(
        json.dumps(
            {
                "name": "workspace",
                "private": True,
                "packageManager": "yarn@4.15.0",
                "workspaces": ["apps/*"],
            }
        )
        + "\n",
        encoding="utf-8",
    )
    (tmp_path / "yarn.lock").write_text("__metadata:\n  version: 8\n", encoding="utf-8")
    # The TypeScript tools run from node_modules/.bin, so Plug'n'Play is not supported.
    (tmp_path / ".yarnrc.yml").write_text("nodeLinker: node-modules\n", encoding="utf-8")
    (web / "package.json").write_text('{"name":"web","private":true,"type":"module"}\n', encoding="utf-8")
    (source / "index.ts").write_text("export {};\n", encoding="utf-8")
    binaries = tmp_path / "test-bin"
    binaries.mkdir()
    # The install links a stand-in oxfmt; post-install seeding formats the new config and the repository with it.
    oxfmt = "#!" + sys.executable + "\nimport sys\nraise SystemExit(0)\n"
    yarn_shim = binaries / "yarn_shim.py"
    yarn_shim.write_text(
        "from pathlib import Path\n"
        "import json\n"
        "import sys\n"
        "arguments = sys.argv[1:]\n"
        "if arguments[:1] == ['install']:\n"
        "    package = Path('package.json')\n"
        "    data = json.loads(package.read_text())\n"
        "    if data.get('resolutions') == {}:\n"
        "        del data['resolutions']\n"
        "        package.write_text(json.dumps(data, indent=2) + '\\n')\n"
        "    binary = Path('node_modules/.bin/oxfmt')\n"
        "    binary.parent.mkdir(parents=True, exist_ok=True)\n"
        f"    binary.write_text({oxfmt!r})\n"
        "    binary.chmod(0o755)\n"
        "    raise SystemExit(0)\n"
        "raise SystemExit(127)\n",
        encoding="utf-8",
    )
    if sys.platform == "win32":
        pytest.skip("the stand-in oxfmt is a POSIX script")
    yarn = binaries / "yarn"
    yarn.write_text(f"#!{sys.executable}\n{yarn_shim.read_text(encoding='utf-8')}", encoding="utf-8")
    yarn.chmod(0o755)
    monkeypatch.setenv(
        "PATH",
        f"{binaries}{os.pathsep}{os.environ['PATH']}",  # ruff: ignore[banned-api] -- retain the test runner's tool path behind the fake Yarn executable.
    )

    assert (
        cli.main(
            [
                "--root",
                str(tmp_path),
                "setup",
                "--hooks",
                "none",
                "--typescript-dest",
                "apps/web",
            ]
        )
        == 0
    )
    assert "note: oxfmt formatted 0 file(s) once" in capsys.readouterr().out
    assert cli.main(["--root", str(tmp_path), "doctor"]) == 0
    assert cli.main(["--root", str(tmp_path), "update", "--check", "--offline", "--no-install"]) == 0

    root_package: object = json.loads((tmp_path / "package.json").read_text(encoding="utf-8"))  # pyright: ignore[reportAny] -- inspect the stdlib decoder's untyped JSON payload before asserting the serialized contract.
    web_package: object = json.loads((web / "package.json").read_text(encoding="utf-8"))  # pyright: ignore[reportAny] -- inspect the stdlib decoder's untyped JSON payload before asserting the serialized contract.
    assert "resolutions" not in as_table(root_package)
    assert manifest.typescript_peers().items() <= manifest.table_field(as_table(web_package), "devDependencies").items()
    assert (web / "oxfmt.config.mts").is_file()


def test_unified_ratchet_initializes_and_checks_a_suppression_budget(tmp_path: Path) -> None:
    package = tmp_path / "service"
    package.mkdir()
    (package / "app.py").write_text("value = 1  # noqa: E501\n", encoding="utf-8")

    assert cli.main(["--root", str(tmp_path), "ratchet", "init"]) == 0
    assert (tmp_path / "suppression-baseline.json").is_file()
    assert cli.main(["--root", str(tmp_path), "ratchet", "check"]) == 0


def test_show_config_and_state_are_first_class(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["show", "config", "ruff"]) == 0
    assert capsys.readouterr().out.strip().endswith("ruff.strict.toml")
    assert cli.main(["--root", str(tmp_path), "show", "state"]) == 0
    state: object = json.loads(capsys.readouterr().out)  # pyright: ignore[reportAny] -- inspect the stdlib decoder's untyped JSON payload before asserting the serialized contract.
    assert as_table(state).get("adopted_version") is None


def test_check_rejects_paths_outside_the_repository(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    outside = tmp_path.parent / "outside.py"
    outside.write_text("value = 1\n", encoding="utf-8")
    assert cli.main(["--root", str(tmp_path), "check", str(outside)]) == 2
    assert "escapes repository root" in capsys.readouterr().err


@pytest.mark.parametrize("output_format", ["json", "sarif"])
def test_machine_check_serializes_invalid_explicit_paths(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    output_format: str,
) -> None:
    status = cli.main(["--root", str(tmp_path), "check", "--format", output_format, "missing.py"])

    output = capsys.readouterr()
    assert status == 2
    assert output.out
    assert not output.err
    assert "invalid-input" in output.out


def test_machine_check_tells_an_unadopted_repository_to_run_setup(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    status = cli.main(["--root", str(tmp_path), "check", "--format", "json"])

    output = capsys.readouterr()
    assert status == 1
    assert "doctor.manifest.absent" in output.out
    assert "code-standards setup" in output.out
    assert "code-standards update" not in output.out


@pytest.mark.parametrize("output_format", ["json", "sarif", "github"])
@pytest.mark.usefixtures("native_workflow_versions")
def test_staged_adoption_drift_uses_the_requested_machine_format(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    output_format: str,
) -> None:
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname="fixture"\nversion="0"\nrequires-python=">=3.14"\n',
        encoding="utf-8",
    )
    git_environment = _git_environment()
    subprocess.run(("git", "init"), cwd=tmp_path, check=True, capture_output=True, env=git_environment)
    assert cli.main(["--root", str(tmp_path), "setup", "--no-install"]) == 0
    capsys.readouterr()
    config = tmp_path / ".ruff-strict.toml"
    config.write_text("# stale\n", encoding="utf-8")
    subprocess.run(
        ("git", "add", ".ruff-strict.toml"),
        cwd=tmp_path,
        check=True,
        capture_output=True,
        env=git_environment,
    )

    status = cli.main(["--root", str(tmp_path), "check", "--staged", "--format", output_format])

    output = capsys.readouterr()
    assert status == 1
    assert not output.err
    if output_format == "github":
        assert output.out.startswith("::error")
    else:
        assert json.loads(output.out)


def test_machine_check_output_is_written_atomically(tmp_path: Path) -> None:
    source = tmp_path / "source.py"
    source.write_text("value = 1\n", encoding="utf-8")
    assert cli.main(["--root", str(tmp_path), "check", "--format", "json", "--output", "report.json", "source.py"]) == 0
    assert json.loads((tmp_path / "report.json").read_text(encoding="utf-8"))["schemaVersion"] == 1


def test_machine_check_creates_a_safe_nested_report_directory(tmp_path: Path) -> None:
    source = tmp_path / "source.py"
    source.write_text("value = 1\n", encoding="utf-8")

    status = cli.main(
        ["--root", str(tmp_path), "check", "--format", "sarif", "--output", "reports/standards.sarif", "source.py"]
    )

    assert status == 0
    assert json.loads((tmp_path / "reports" / "standards.sarif").read_text(encoding="utf-8"))["version"] == "2.1.0"


@pytest.mark.usefixtures("native_workflow_versions")
def test_full_machine_check_runs_doctor_and_config_sync_gates(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "fixture"\nversion = "0.0.0"\nrequires-python = ">=3.14"\n',
        encoding="utf-8",
    )
    assert cli.main(["--root", str(tmp_path), "setup", "--no-install"]) == 0
    capsys.readouterr()
    (tmp_path / ".ruff-strict.toml").write_text("# stale\n", encoding="utf-8")

    status = cli.main(["--root", str(tmp_path), "check", "--format", "json"])

    payload: object = json.loads(capsys.readouterr().out)  # pyright: ignore[reportAny] -- inspect the stdlib decoder's untyped JSON payload before asserting the serialized contract.
    document = as_table(payload)
    diagnostics = tuple(as_table(item) for item in list_field(document, "diagnostics"))
    assert status == 1
    assert document.get("schemaVersion") == 1
    assert document.get("exitCode") == 1
    assert any(item.get("source") == "sarj-standards-doctor" for item in diagnostics)


@pytest.mark.usefixtures("native_workflow_versions")
def test_empty_pull_request_scope_does_not_expand_to_the_repository(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "fixture"\nversion = "0.0.0"\nrequires-python = ">=3.14"\n',
        encoding="utf-8",
    )
    git_environment = _git_environment()
    subprocess.run(("git", "init"), cwd=tmp_path, check=True, capture_output=True, env=git_environment)
    assert cli.main(["--root", str(tmp_path), "setup", "--no-install"]) == 0
    capsys.readouterr()
    monkeypatch.setenv("SARJ_REACT_DOCTOR_BASE", "f" * 40)

    def no_changed_files(_root: Path, _base: str) -> list[str]:
        return []

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- intercepts consumer path routing
        cli, "_changed_file_names", no_changed_files
    )
    seen: list[Sequence[str] | None] = []
    original = Standards.analyze

    def capture_paths(
        self: Standards, paths: Sequence[str] | None = None, **kwargs: Unpack[StandardsAnalyzeOptions]
    ) -> AnalysisReport:
        seen.append(paths)
        return original(self, paths, **kwargs)

    monkeypatch.setattr(Standards, "analyze", capture_paths)  # sarj-noqa: SARJ445 -- intercepts consumer path routing

    status = cli.main(["--root", str(tmp_path), "check", "--format", "json"])

    assert status == 0
    assert seen == [()]
    assert json.loads(capsys.readouterr().out)["diagnostics"] == []


@pytest.fixture
def react_doctor_policy(tmp_path: Path) -> Policy:
    adopted = manifest.Manifest(
        version=__version__,
        configs=(),
        python_dest=".",
        typescript_dest=".",
        excluded_paths=("generated/**", "package.json"),
    )
    return Policy.from_manifest(tmp_path, adopted)


@pytest.mark.parametrize(
    ("paths", "expected"),
    [
        (("generated/client.ts",), False),
        (("generated/deleted.tsx",), False),
        (("src/component.tsx",), True),
        (("src/deleted.tsx",), True),
        (("generated/client.ts", "src/component.tsx"), True),
        (("generated/client.ts", "package.json"), True),
        (("package.json",), True),
        (("web/tsconfig.json",), True),
        ((".oxlintrc.json",), True),
        (("web/oxlint.config.mts",), True),
        (("oxlint-suppressions.json",), True),
        (("web/doctor.config.json",), True),
        (("next.config.mjs",), True),
        (("bun.lock",), True),
        (("README.md",), False),
        ((), False),
    ],
)
def test_react_doctor_trigger_respects_source_policy_and_keeps_metadata_and_deletions(
    paths: tuple[str, ...], expected: bool, react_doctor_policy: Policy
) -> None:
    trigger = cli._react_doctor_triggered_by  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- exercise the internal _react_doctor_triggered_by contract directly with controlled fixture data.
    assert trigger(paths, policy=react_doctor_policy) is expected


def test_react_doctor_trigger_ignores_unsafe_source_symlink(tmp_path: Path, react_doctor_policy: Policy) -> None:
    (tmp_path / "linked.tsx").symlink_to(tmp_path.parent / "outside.tsx")
    trigger = cli._react_doctor_triggered_by  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- exercise trigger routing on a temporary symlink without invoking an analyzer.
    assert not trigger(("linked.tsx",), policy=react_doctor_policy)


@pytest.mark.usefixtures("native_workflow_versions")
def test_staged_excluded_typescript_does_not_force_react_doctor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname="fixture"\nversion="0"\nrequires-python=">=3.14"\n', encoding="utf-8"
    )
    git_environment = _git_environment()
    subprocess.run(("git", "init"), cwd=tmp_path, check=True, capture_output=True, env=git_environment)
    assert cli.main(["--root", str(tmp_path), "setup", "--no-install"]) == 0
    capsys.readouterr()
    adopted = manifest.load(tmp_path)
    assert adopted is not None
    manifest.manifest_path(tmp_path).write_text(
        replace(adopted, excluded_paths=("generated/**",)).render(), encoding="utf-8"
    )
    generated = tmp_path / "generated" / "client.ts"
    generated.parent.mkdir()
    generated.write_text("export const version = 1;\n", encoding="utf-8")
    subprocess.run(
        ("git", "add", "generated/client.ts"),
        cwd=tmp_path,
        check=True,
        capture_output=True,
        env=git_environment,
    )
    triggered: list[bool] = []

    def capture_check(_root: Path, _paths: Sequence[str] | None, **kwargs: Unpack[CanonicalCheckOptions]) -> int:
        triggered.append(kwargs.get("react_doctor_triggered", False))
        return 0

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- inspect the CLI's analyzer selection without launching external tools.
        cli, "_run_canonical_check", capture_check
    )

    assert cli.main(["--root", str(tmp_path), "check", "--staged"]) == 0
    assert triggered == [False]


@pytest.mark.usefixtures("native_workflow_versions")
def test_non_default_push_runs_adoption_gate_without_expanding_to_repository(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "fixture"\nversion = "0.0.0"\nrequires-python = ">=3.14"\n',
        encoding="utf-8",
    )
    git_environment = _git_environment()
    subprocess.run(("git", "init"), cwd=tmp_path, check=True, capture_output=True, env=git_environment)
    assert cli.main(["--root", str(tmp_path), "setup", "--no-install"]) == 0
    capsys.readouterr()
    event = tmp_path / "push.json"
    event.write_text(
        json.dumps({"ref": "refs/heads/standards-rollout/current", "repository": {"default_branch": "main"}}),
        encoding="utf-8",
    )
    monkeypatch.setenv("GITHUB_EVENT_NAME", "push")
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event))
    seen: list[Sequence[str] | None] = []
    original = Standards.analyze

    def capture_paths(
        self: Standards, paths: Sequence[str] | None = None, **kwargs: Unpack[StandardsAnalyzeOptions]
    ) -> AnalysisReport:
        seen.append(paths)
        return original(self, paths, **kwargs)

    monkeypatch.setattr(Standards, "analyze", capture_paths)  # sarj-noqa: SARJ445 -- intercepts consumer path routing

    status = cli.main(["--root", str(tmp_path), "check", "--format", "json"])

    assert status == 0
    assert seen == [()]
    assert json.loads(capsys.readouterr().out)["diagnostics"] == []


@pytest.mark.parametrize("branch", ["main", "preview"])
@pytest.mark.parametrize("scope", ["committed-base", "missing-revision", "--invalid-option"])
@pytest.mark.usefixtures("native_workflow_versions")
def test_non_default_push_honors_explicit_change_scope(
    branch: str,
    scope: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "fixture"\nversion = "0.0.0"\nrequires-python = ">=3.14"\n',
        encoding="utf-8",
    )
    git_environment = _git_environment()

    def git(*args: str) -> str:
        return subprocess.run(
            ("git", "-c", "user.name=CI Test", "-c", "user.email=ci@example.com", *args),
            cwd=tmp_path,
            check=True,
            capture_output=True,
            text=True,
            env=git_environment,
        ).stdout.strip()

    git("init")
    assert cli.main(["--root", str(tmp_path), "setup", "--no-install"]) == 0
    capsys.readouterr()
    source = tmp_path / "source.py"
    source.write_text("value = 1\n", encoding="utf-8")
    (tmp_path / "unchanged.py").write_text("value = 2\n", encoding="utf-8")
    git("add", ".")
    git("commit", "--no-verify", "-m", "Initial fixture")
    base = git("rev-parse", "HEAD")
    source.write_text("value = 3\n", encoding="utf-8")
    git("add", "source.py")
    git("commit", "--no-verify", "-m", "Change source")
    event = tmp_path / "push.json"
    event.write_text(
        json.dumps({"ref": f"refs/heads/{branch}", "repository": {"default_branch": "dev"}}),
        encoding="utf-8",
    )
    monkeypatch.setenv("GITHUB_EVENT_NAME", "push")
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event))
    monkeypatch.setenv("SARJ_STANDARDS_BASE", base if scope == "committed-base" else scope)
    seen: list[Sequence[str] | None] = []

    def capture_paths(
        self: Standards, paths: Sequence[str] | None = None, **_kwargs: Unpack[StandardsAnalyzeOptions]
    ) -> AnalysisReport:
        seen.append(paths)
        return report_from_tools(self.root, ())

    monkeypatch.setattr(Standards, "analyze", capture_paths)  # sarj-noqa: SARJ445 -- intercepts consumer path routing
    status = cli.main(["--root", str(tmp_path), "check", "--format", "json"])
    document: object = json.loads(capsys.readouterr().out)  # pyright: ignore[reportAny] -- inspect the stdlib decoder's untyped JSON payload before asserting the serialized contract.
    payload = as_table(document)
    if scope == "committed-base":
        assert status == 0
        assert seen == [[str(source)]]
    else:
        assert status == 2
        assert seen == []
        assert payload["exitCode"] == 2


@pytest.mark.usefixtures("native_workflow_versions")
def test_pull_request_scope_ignores_changed_files_without_an_analyzer(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "fixture"\nversion = "0.0.0"\nrequires-python = ">=3.14"\n',
        encoding="utf-8",
    )
    git_environment = _git_environment()
    subprocess.run(("git", "init"), cwd=tmp_path, check=True, capture_output=True, env=git_environment)
    assert cli.main(["--root", str(tmp_path), "setup", "--no-install"]) == 0
    capsys.readouterr()
    monkeypatch.setenv("SARJ_REACT_DOCTOR_BASE", "f" * 40)

    def changed_metadata(_root: Path, _base: str) -> list[str]:
        return ["pyproject.toml", "packages/standards/uv.lock"]

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- intercepts consumer path routing
        cli, "_changed_file_names", changed_metadata
    )

    status = cli.main(["--root", str(tmp_path), "check", "--format", "json"])

    assert status == 0
    payload: object = json.loads(capsys.readouterr().out)  # pyright: ignore[reportAny] -- inspect the stdlib decoder's untyped JSON payload before asserting the serialized contract.
    assert as_table(payload).get("diagnostics") == []


@pytest.mark.usefixtures("native_workflow_versions")
def test_explicit_repository_root_keeps_the_machine_adoption_gate(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "fixture"\nversion = "0.0.0"\nrequires-python = ">=3.14"\n',
        encoding="utf-8",
    )
    assert cli.main(["--root", str(tmp_path), "setup", "--no-install"]) == 0
    capsys.readouterr()
    (tmp_path / ".ruff-strict.toml").write_text("# stale\n", encoding="utf-8")

    status = cli.main(["--root", str(tmp_path), "check", "--format", "json", str(tmp_path)])

    assert status == 1
    assert "sarj-standards-doctor" in capsys.readouterr().out


@pytest.mark.parametrize("arguments", [(".",), ("--trust-repository-code", ".")], ids=("root", "rollout-root"))
@pytest.mark.usefixtures("native_workflow_versions")
def test_explicit_repository_root_overrides_pull_request_change_scope(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    arguments: tuple[str, ...],
) -> None:
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "fixture"\nversion = "0.0.0"\nrequires-python = ">=3.14"\n',
        encoding="utf-8",
    )
    assert cli.main(["--root", str(tmp_path), "setup", "--no-install"]) == 0
    capsys.readouterr()
    monkeypatch.setenv("SARJ_STANDARDS_BASE", "f" * 40)

    def changed_files_must_not_run(_root: Path, _base: str) -> list[str]:
        pytest.fail("an explicit repository-root input must bypass pull-request change scoping")

    selected: list[Sequence[str] | None] = []

    def capture_check(_root: Path, paths: Sequence[str] | None, **_kwargs: Unpack[CanonicalCheckOptions]) -> int:
        selected.append(paths)
        return 0

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- intercepts consumer path routing
        cli, "_changed_file_names", changed_files_must_not_run
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- intercepts consumer path routing
        cli, "_run_canonical_check", capture_check
    )

    assert cli.main(["--root", str(tmp_path), "check", *arguments]) == 0
    assert selected == [None]


def test_check_rejects_output_outside_repository_before_analysis(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    source = tmp_path / "source.py"
    source.write_text("value = 1\n", encoding="utf-8")

    def forbidden_analysis(
        _self: Standards, _paths: Sequence[str] | None = None, **_kwargs: Unpack[StandardsAnalyzeOptions]
    ) -> Never:
        pytest.fail("analysis ran before report output validation")

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- intercepts consumer path routing
        Standards, "analyze", forbidden_analysis
    )

    status = cli.main(["--root", str(tmp_path), "check", "--format", "json", "--output", "../report.json", "source.py"])

    assert status == 2
    assert "report output must stay inside repository root" in capsys.readouterr().err


@pytest.mark.parametrize("health_state", ["missing", "wrong-version", "nonzero-exit"])
def test_native_workflow_health_failure_blocks_cli_before_analysis(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    health_state: str,
) -> None:
    (tmp_path / "package.json").write_text('{"name":"fixture"}\n', encoding="utf-8")
    assert cli.main(["--root", str(tmp_path), "setup", "--no-install"]) == 0
    capsys.readouterr()
    queries: list[tuple[str, ...]] = []

    def version_query(argv: Sequence[str], *, cwd: Path) -> ProcessOutput:
        assert cwd == tmp_path.resolve()
        assert argv[0] in {"actionlint", "shellcheck", "shfmt"}
        assert tuple(argv) == (argv[0], *TOOLS[argv[0]].version_args)
        queries.append(tuple(argv))
        if health_state == "missing":
            message = "fixture native executable is missing"
            raise FileNotFoundError(message)
        output = _workflow_version_output(argv)
        if health_state == "wrong-version":
            return ProcessOutput(0, output.stdout.replace(TOOLS[argv[0]].version, "0.0.0"), "")
        return ProcessOutput(7, output.stdout, "")

    analyzed: list[Sequence[str] | None] = []

    def forbidden_analysis(
        _self: Standards,
        paths: Sequence[str] | None = None,
        **_kwargs: Unpack[StandardsAnalyzeOptions],
    ) -> Never:
        analyzed.append(paths)
        pytest.fail("native health drift must block the analyzer")

    _use_workflow_health_runner(monkeypatch, tmp_path, FakeProcessExecutor(version_query))
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- assert public CLI health gating before analyzer dispatch.
        Standards, "analyze", forbidden_analysis
    )
    assert cli.main(["--root", str(tmp_path), "doctor"]) == 1
    capsys.readouterr()
    assert cli.main(["--root", str(tmp_path), "check", "--format", "json"]) == 1
    payload: object = json.loads(capsys.readouterr().out)  # pyright: ignore[reportAny] -- inspect the stdlib decoder's untyped JSON payload before asserting the serialized contract.
    diagnostics = tuple(as_table(item) for item in list_field(as_table(payload), "diagnostics"))
    assert {item.get("ruleId") for item in diagnostics} == {
        "doctor.devops.actionlint.version",
        "doctor.devops.shellcheck.version",
        "doctor.devops.shfmt.version",
    }
    assert queries == [
        (name, *TOOLS[name].version_args) for _ in range(2) for name in ("actionlint", "shellcheck", "shfmt")
    ]
    assert analyzed == []
