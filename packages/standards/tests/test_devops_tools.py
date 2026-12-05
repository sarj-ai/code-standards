from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time
from types import MappingProxyType
from typing import TYPE_CHECKING

import pytest

from sarj_standards.libs.adoption import devops, doctor, lifecycle, manifest
from sarj_standards.libs.linting import devops_tools, shell_ast
from sarj_standards.libs.linting.devops_tools import NativeToolError, checked_tool, installed_compose_version
from sarj_standards.libs.linting.external import ProcessOutput, run_process
from sarj_standards.libs.linting.process import (
    ProcessCancelledError,
    ProcessCapabilities,
    ProcessRequest,
    RequestExecutor,
    initialize_process_cancellation,
)
from tests.process_fakes import FakeProcessExecutor


if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence


def test_required_tools_match_dockerfile_variants_and_skip_ignore_files(tmp_path: Path) -> None:
    variant = tmp_path / "python/integration/Dockerfile.migrate"
    variant.parent.mkdir(parents=True)
    variant.write_text("FROM scratch\n", encoding="utf-8")
    ignored = tmp_path / "Dockerfile.migrate.dockerignore"
    ignored.write_text("target\n", encoding="utf-8")
    assert devops.required_tools(tmp_path, (variant,), capabilities=("hadolint",)) == ("hadolint",)
    assert devops.required_tools(tmp_path, (ignored,), capabilities=("hadolint",)) == ()
    assert devops.required_tools(tmp_path, (variant,), capabilities=()) == ()
    commands = devops.install_commands(tmp_path, (variant,), capabilities=("hadolint",))
    assert commands[0].argv[-1] == "aqua:hadolint/hadolint@2.15.1"
    assert devops.install_commands(tmp_path, (ignored,), capabilities=("hadolint",)) == ()


@pytest.mark.parametrize(
    ("name", "expected"),
    [("dev.tfvars", ("terraform",)), ("routing.tftest.hcl", ("terraform",)), ("dev.tfvars.json", ())],
)
def test_variable_and_test_only_projects_provision_the_native_formatter(
    tmp_path: Path, name: str, expected: tuple[str, ...]
) -> None:
    path = tmp_path / name
    path.write_text("{}\n", encoding="utf-8")
    assert devops.required_tools(tmp_path, (path,), capabilities=("terraform", "tflint")) == expected
    assert devops.required_tools(tmp_path, (path,), capabilities=("tflint",)) == ()


def test_disabled_source_controls_do_not_provision_shell_parser(tmp_path: Path) -> None:
    workflow = tmp_path / ".github/workflows/ci.yml"
    workflow.parent.mkdir(parents=True)
    workflow.write_text(
        "on: push\njobs:\n  check:\n    runs-on: ubuntu-latest\n    steps:\n      - run: echo fixture\n",
        encoding="utf-8",
    )
    assert devops.required_tools(tmp_path, (workflow,), capabilities=("yamllint",)) == ()
    assert devops.install_commands(tmp_path, (workflow,), capabilities=()) == ()
    assert devops.required_tools(tmp_path, (workflow,), capabilities=("shellcheck",)) == ("shfmt",)
    assert devops.required_tools(tmp_path, (workflow,), capabilities=("actionlint",)) == (
        "actionlint",
        "shellcheck",
        "shfmt",
    )


def test_consumer_compose_version_changes_attestation_and_setup(tmp_path: Path) -> None:
    def runner(argv: Sequence[str], *, cwd: Path) -> ProcessOutput:
        assert argv == ("docker", "compose", "version", "--format", "json")
        assert cwd == tmp_path
        return ProcessOutput(0, '{"version":"v2.39.4"}', "")

    assert (
        checked_tool("docker", root=tmp_path, runner=FakeProcessExecutor(runner), expected_version="2.39.4").version
        == "2.39.4"
    )
    assert installed_compose_version(tmp_path, runner=FakeProcessExecutor(runner)) == "2.39.4"
    adopted = manifest.Manifest("8.2.0", (), ".", ".", compose_version="2.39.4")
    (tmp_path / manifest.MANIFEST_NAME).write_text(adopted.render(), encoding="utf-8")
    compose = tmp_path / "compose.yaml"
    compose.write_text("services: {}\n", encoding="utf-8")
    assert manifest.load(tmp_path) == adopted
    commands = devops.install_commands(tmp_path, (compose,))
    assert commands[0].argv[-1] == "github:docker/compose@2.39.4"


@pytest.mark.parametrize("version", ["v2.39.4", "latest", "2.39", "2.39.4-beta", "02.39.4", "2.39.4;echo x"])
def test_consumer_compose_pin_requires_exact_semver(tmp_path: Path, version: str) -> None:
    adopted = manifest.Manifest("8.2.0", (), ".", ".", compose_version=version)
    (tmp_path / manifest.MANIFEST_NAME).write_text(adopted.render(), encoding="utf-8")
    with pytest.raises(ValueError, match="exact semantic version"):
        manifest.load(tmp_path)


def test_non_compose_tool_cannot_override_catalog_pin(tmp_path: Path) -> None:
    with pytest.raises(NativeToolError, match="Only Compose"):
        checked_tool("helm", root=tmp_path, expected_version="1.2.3")


def test_native_version_timeout_has_an_owned_tool_error(tmp_path: Path) -> None:
    def runner(argv: Sequence[str], *, cwd: Path) -> ProcessOutput:
        assert argv == ("helm", "version", "--short")
        return run_process((sys.executable, "-c", "import time; time.sleep(10)"), cwd=cwd, timeout_seconds=0.05)

    with pytest.raises(NativeToolError, match="query timed out") as caught:
        checked_tool("helm", root=tmp_path, runner=FakeProcessExecutor(runner))
    assert isinstance(caught.value.__cause__, subprocess.TimeoutExpired)


@pytest.mark.parametrize("installed_version", ["4.3.2", "4.0.0"])
def test_timed_out_path_tool_preserves_pinned_mise_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, installed_version: str
) -> None:
    binary_directory = tmp_path / "bin"
    binary_directory.mkdir()
    suffix = ".exe" if sys.platform == "win32" else ""
    stalled = binary_directory / f"helm{suffix}"
    mise = binary_directory / f"mise{suffix}"
    installation = tmp_path / "installed"
    installation.mkdir()
    installed = installation / f"helm{suffix}"
    for executable in (stalled, mise, installed):
        executable.write_text("native protocol fixture", encoding="utf-8")
        executable.chmod(0o755)
    monkeypatch.setenv("PATH", str(binary_directory))
    calls: list[tuple[str, ...]] = []

    def resolve(request: ProcessRequest) -> ProcessOutput:
        assert request.cwd == tmp_path
        assert request.timeout_seconds == 5
        calls.append(tuple(request.argv))
        if request.argv[0] == str(stalled):
            raise subprocess.TimeoutExpired(request.argv, request.timeout_seconds)
        if request.argv[0] == str(mise):
            path = installation if request.argv[4] == "where" else installed
            return ProcessOutput(0, f"{path}\n", "")
        assert request.argv == (str(installed), "version", "--short")
        return ProcessOutput(0, f"v{installed_version}\n", "")

    if installed_version == "4.3.2":
        assert (
            checked_tool("helm", root=tmp_path, runner=RequestExecutor(resolve, ProcessCapabilities())).executable
            == installed
        )
    else:
        with pytest.raises(NativeToolError, match=r"exact version 4\.3\.2"):
            checked_tool("helm", root=tmp_path, runner=RequestExecutor(resolve, ProcessCapabilities()))
    reference = "aqua:helm/helm@4.3.2"
    assert calls == [
        (str(stalled), "version", "--short"),
        (str(mise), "--no-config", "--no-env", "--no-hooks", "where", reference),
        (str(mise), "--no-config", "--no-env", "--no-hooks", "which", "--tool", reference, "helm"),
        (str(installed), "version", "--short"),
    ]


@pytest.mark.parametrize(
    "payload", ['{"version":"v5.6.1","extra":true}', '[{"version":"v5.6.1"}]', '{"version":"v5.6.1 v5.6.1"}', "v5.6.1"]
)
def test_compose_ambiguous_version_protocol_is_rejected(tmp_path: Path, payload: str) -> None:
    def runner(argv: Sequence[str], *, cwd: Path) -> ProcessOutput:
        assert argv[0] == "docker"
        assert cwd == tmp_path
        return ProcessOutput(0, payload, "")

    with pytest.raises(NativeToolError, match=r"Compose|exact version"):
        checked_tool("docker", root=tmp_path, runner=FakeProcessExecutor(runner))


def test_unparseable_path_compose_preserves_pinned_mise_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    binary_directory = tmp_path / "bin"
    binary_directory.mkdir()
    suffix = ".exe" if sys.platform == "win32" else ""
    multicall = binary_directory / f"docker{suffix}"
    mise = binary_directory / f"mise{suffix}"
    installation = tmp_path / "installed"
    installation.mkdir()
    installed = installation / f"docker-compose{suffix}"
    for executable in (multicall, mise, installed):
        executable.write_text("native protocol fixture", encoding="utf-8")
        executable.chmod(0o755)
    monkeypatch.setenv("PATH", str(binary_directory))
    calls: list[tuple[str, ...]] = []

    def resolve(request: ProcessRequest) -> ProcessOutput:
        assert request.cwd == tmp_path
        assert request.timeout_seconds == 5
        calls.append(tuple(request.argv))
        if request.argv[0] == str(multicall):
            return ProcessOutput(127, "", 'unsupported argv0 "docker-tools"\n')
        if request.argv[0] == str(mise):
            path = installation if request.argv[4] == "where" else installed
            return ProcessOutput(0, f"{path}\n", "")
        assert request.argv == (str(installed), "version", "--format", "json")
        return ProcessOutput(0, '{"version":"v5.6.1"}\n', "")

    tool = checked_tool(
        "docker", root=tmp_path, runner=RequestExecutor(resolve, ProcessCapabilities()), expected_version="5.6.1"
    )
    assert tool.executable == installed
    assert tool.standalone_compose
    reference = "github:docker/compose@5.6.1"
    assert calls == [
        (str(multicall), "compose", "version", "--format", "json"),
        (str(mise), "--no-config", "--no-env", "--no-hooks", "where", reference),
        (str(mise), "--no-config", "--no-env", "--no-hooks", "which", "--tool", reference, "docker-compose"),
        (str(installed), "version", "--format", "json"),
    ]


def test_tools_only_requires_existing_current_manifest(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="existing current-schema"):
        devops.setup_tools_only(tmp_path)
    (tmp_path / manifest.MANIFEST_NAME).write_text('schema = 3\nbundle = "8.2.0"\n', encoding="utf-8")
    with pytest.raises(ValueError, match="schema"):
        devops.setup_tools_only(tmp_path)


@pytest.mark.parametrize("install_status", [0, 7])
@pytest.mark.parametrize("security", [(), ("checkov",), ("zizmor",), ("checkov", "zizmor")])
def test_tools_only_install_preserves_files_and_never_installs_hooks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, install_status: int, security: tuple[str, ...]
) -> None:
    adopted = manifest.Manifest("9.29.6", security, ".", ".")
    path = tmp_path / manifest.MANIFEST_NAME
    path.write_text(adopted.render(), encoding="utf-8")
    workflow = tmp_path / ".github" / "workflows" / "standards.yml"
    workflow.parent.mkdir(parents=True)
    workflow.write_text(
        "on: push\njobs:\n  test:\n    runs-on: ubuntu-latest\n    steps:\n      - run: echo fixture\n",
        encoding="utf-8",
    )
    infrastructure = tmp_path / "main.tf"
    infrastructure.write_text('resource "terraform_data" "fixture" {}\n', encoding="utf-8")
    before = {file: file.read_bytes() for file in (path, workflow, infrastructure)}
    commands: list[lifecycle.Command] = []
    attested: list[Path] = []

    def install(planned: Iterable[lifecycle.Command]) -> int:
        commands.extend(planned)
        return install_status

    def attest(root: Path, files: Sequence[Path]) -> tuple[doctor.Finding, ...]:
        assert root == tmp_path
        assert workflow in files
        attested.append(root)
        return ()

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- intercept native installer dispatch; injecting a replacement dispatcher would bypass the public setup boundary under test.
        lifecycle, "execute", install
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- observe global attestation dispatch; injecting findings would bypass the public setup boundary under test.
        devops, "health_findings", attest
    )
    result = devops.setup_tools_only(tmp_path)
    assert result.status == install_status
    assert result.findings == ()
    selected = [name for name in ("zizmor", "checkov") if name in security]
    assert [command.label for command in commands] == [
        "Pinned native DevOps tools",
        "Pinned TFLint Google plugin",
        *(f"prepare pinned {name}" for name in selected),
    ]
    assert "aqua:rhysd/actionlint@1.7.12" in commands[0].argv
    assert commands[0].argv[:5] == ("mise", "--no-config", "--no-env", "--no-hooks", "install")
    assert [command.argv for command in commands[2:]] == [
        ("uvx", "--no-config", "--isolated", "--python", "3.12", "--from", f"{name}=={version}", name, "--version")
        for name, version in (("zizmor", "1.33.1"), ("checkov", "3.4.11"))
        if name in security
    ]
    assert attested == ([tmp_path] if install_status == 0 else [])
    assert {file: file.read_bytes() for file in before} == before


@pytest.mark.parametrize(
    ("name", "relative"),
    [
        ("helm", "helm"),
        ("helm", "bin/helm"),
        ("helm", "darwin-arm64/helm"),
        ("helm", "linux-amd64/helm"),
        ("shellcheck", "shellcheck-v0.11.0/shellcheck"),
    ],
)
def test_mise_resolves_backend_archive_layout_without_installing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str, relative: str
) -> None:
    installation = tmp_path / "installed"
    executable = installation / relative
    executable.parent.mkdir(parents=True)
    executable.write_text("native fixture")
    mise = tmp_path / "bin/mise"
    mise.parent.mkdir()
    mise.write_text("native protocol runner fixture")
    mise.chmod(0o755)
    monkeypatch.setenv("PATH", str(mise.parent))
    calls: list[tuple[str, ...]] = []
    tool = devops_tools.TOOLS[name]
    reference = f"{devops_tools.MISE_REFS[name]}@{tool.version}"

    def resolve(argv: Sequence[str], *, cwd: Path) -> ProcessOutput:
        assert cwd == tmp_path
        calls.append(tuple(argv))
        if argv[4] == "where":
            return ProcessOutput(0, f"{installation}\n", "")
        assert argv[4:] == ("which", "--tool", reference, name)
        return ProcessOutput(0, f"{executable}\n", "")

    result = devops_tools._mise_tool(tool, root=tmp_path, runner=FakeProcessExecutor(resolve))  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- focused native locator contract, separate from unchanged attestation protocol.
    assert result.executable == executable.resolve()
    assert calls == [
        (str(mise), "--no-config", "--no-env", "--no-hooks", "where", reference),
        (str(mise), "--no-config", "--no-env", "--no-hooks", "which", "--tool", reference, name),
    ]


@pytest.mark.parametrize(
    "case", ["relative", "multiline", "missing", "directory", "escape", "symlink-escape", "failure"]
)
def test_mise_rejects_ambiguous_or_escaping_executable_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    installation = tmp_path / "installed"
    installation.mkdir()
    executable = installation / "helm"
    outside = tmp_path / "outside"
    outside.write_text("native fixture")
    if case == "directory":
        executable.mkdir()
    elif case == "symlink-escape":
        executable.symlink_to(outside)
    elif case != "missing":
        executable.write_text("native fixture")
    payload = f"{executable}\n"
    match case:
        case "relative":
            payload = "installed/helm\n"
        case "multiline":
            payload += f"{outside}\n"
        case "escape":
            payload = f"{outside}\n"
        case _:
            pass
    mise = tmp_path / "bin/mise"
    mise.parent.mkdir()
    mise.write_text("native protocol runner fixture")
    mise.chmod(0o755)
    monkeypatch.setenv("PATH", str(mise.parent))

    def resolve(argv: Sequence[str], *, cwd: Path) -> ProcessOutput:
        assert cwd == tmp_path
        if argv[4] == "where":
            return ProcessOutput(0, f"{installation}\n", "")
        return ProcessOutput(1 if case == "failure" else 0, payload, "")

    with pytest.raises((OSError, ValueError)):
        devops_tools._mise_tool(devops_tools.TOOLS["helm"], root=tmp_path, runner=FakeProcessExecutor(resolve))  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- malformed native locator protocol must fail closed before attestation.


@pytest.mark.parametrize("managed", [False, True], ids=("runtime", "managed"))
@pytest.mark.parametrize(
    ("name", "stdout", "elapsed", "error"),
    [
        pytest.param("knip", "6.48.0\n", 6, None, id="six-second-exact-knip"),
        pytest.param("knip", "6.42.0\n", 6, "exact version 6.48.0", id="slow-wrong-knip"),
        pytest.param("knip", "6.48.0\n", 16, "timed out after 15", id="knip-exceeds-owned-bound"),
        pytest.param("helm", "v4.3.2\n", 6, "timed out after 5", id="other-tool-keeps-short-bound"),
        pytest.param("docker", '{"version":"v5.6.1"}\n', 6, "timed out after 5", id="compose-keeps-short-bound"),
    ],
)
def test_version_deadline_accepts_slow_knip_without_relaxing_other_native_contracts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    name: str,
    stdout: str,
    elapsed: int,
    error: str | None,
    managed: bool,
) -> None:
    # An aliased Knip gets its semantic budget; a non-Knip named "knip" does not.
    executable = tmp_path / ("renamed-native-launcher" if name == "knip" else "knip")
    executable.write_text("controlled native process fixture", encoding="utf-8")
    executable.chmod(0o755)
    calls: list[tuple[tuple[str, ...], float]] = []

    def which(command: str, *, path: str | None = None) -> str | None:
        assert path is None or sys.executable.startswith(path)
        return str(executable) if command == name else None

    def native_process(request: ProcessRequest) -> ProcessOutput:
        assert request.cwd == tmp_path
        calls.append((tuple(request.argv), request.timeout_seconds))
        # Model the bounded OS runner, not the attestation's choice of deadline.
        if elapsed > request.timeout_seconds:
            raise subprocess.TimeoutExpired(request.argv, request.timeout_seconds)
        return ProcessOutput(0, stdout, "")

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- model executable discovery for the public managed/runtime attestation boundary.
        "shutil.which", which
    )
    tool = devops_tools.TOOLS[name]
    executor = RequestExecutor(native_process, ProcessCapabilities())

    def attest() -> devops_tools.NativeTool:
        return (
            checked_tool(name, root=tmp_path, runner=executor)
            if managed
            else devops_tools.checked_runtime_tool(tool, root=tmp_path, runner=executor)
        )

    if error is None:
        installed = attest()
        assert installed.executable == executable.resolve()
        assert installed.version == "6.48.0"
    else:
        with pytest.raises(NativeToolError, match=error):
            attest()
    assert calls == [((str(executable), *tool.version_args), 15 if name == "knip" else 5)]


def test_managed_knip_keeps_mise_queries_short_before_attesting_aliased_native_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    directory = tmp_path / "bin"
    directory.mkdir()
    mise = directory / "mise"
    mise.write_text("controlled mise fixture", encoding="utf-8")
    mise.chmod(0o755)
    installation = tmp_path / "installed"
    installation.mkdir()
    executable = installation / "renamed-native-launcher"
    executable.write_text("controlled native fixture", encoding="utf-8")
    executable.chmod(0o755)
    calls: list[tuple[tuple[str, ...], float]] = []

    def which(command: str, *, path: str | None = None) -> str | None:
        assert path is None or sys.executable.startswith(path)
        return str(mise) if command == "mise" else None

    def native_process(request: ProcessRequest) -> ProcessOutput:
        assert request.cwd == tmp_path
        calls.append((tuple(request.argv), request.timeout_seconds))
        if request.argv[0] == str(mise):
            target = installation if request.argv[4] == "where" else executable
            return ProcessOutput(0, f"{target}\n", "")
        if request.timeout_seconds < 6:
            raise subprocess.TimeoutExpired(request.argv, request.timeout_seconds)
        return ProcessOutput(0, "6.48.0\n", "")

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- isolate managed executable lookup from the host environment.
        "shutil.which", which
    )
    executor = RequestExecutor(native_process, ProcessCapabilities())
    result = checked_tool("knip", root=tmp_path, runner=executor)

    assert result.executable == executable.resolve()
    assert calls == [
        ((str(mise), "--no-config", "--no-env", "--no-hooks", "where", "npm:knip@6.48.0"), 5),
        ((str(mise), "--no-config", "--no-env", "--no-hooks", "which", "--tool", "npm:knip@6.48.0", "knip"), 5),
        ((str(executable), "--version"), 15),
    ]


def _stage_shfmt(staged: Path, probes: Path, version_command: str) -> None:
    staged.write_text(
        "#!/bin/sh\n"
        f'if [ "$1" = --version ]; then printf probe >> "{probes}"; {version_command}; fi\n'
        """printf '{"Type":"File","Stmts":[]}'\n""",
        encoding="utf-8",
    )
    staged.chmod(0o755)


def _write_shfmt(executable: Path, probes: Path, version_command: str) -> None:
    staged = executable.with_name(f"{executable.name}.staged")
    _stage_shfmt(staged, probes, version_command)
    staged.replace(executable)


def _local_shfmt(directory: Path, version_command: str) -> Path:
    executable = directory / "bin" / "shfmt"
    executable.parent.mkdir(parents=True)
    probes = directory / "probes.log"
    _write_shfmt(executable, probes, version_command)
    return probes


def _versioned_root(directory: Path, version: str) -> Path:
    directory.mkdir()
    (directory / "VERSION").write_text(f"{version}\n", encoding="utf-8")
    return directory


def _failed_parse_seconds(match: str) -> float:
    started = time.monotonic()
    with pytest.raises(shell_ast.ShellParseError, match=match):
        shell_ast.parse_shell("make test")
    return time.monotonic() - started


@pytest.mark.skipif(sys.platform == "win32", reason="the local shfmt fixture is a POSIX script")
def test_local_shfmt_is_attested_once_per_process_across_parses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    probes = _local_shfmt(tmp_path, "echo v3.14.1; exit 0")
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    monkeypatch.chdir(tmp_path)

    assert [shell_ast.parse_shell("make test")["Type"] for _ in range(25)] == ["File"] * 25
    assert [shell_ast.make_shell_parser()("make lint")["Type"] for _ in range(5)] == ["File"] * 5
    assert probes.read_text(encoding="utf-8") == "probe"


@pytest.mark.skipif(sys.platform == "win32", reason="the local shfmt fixture is a POSIX script")
def test_local_shfmt_with_wrong_version_fails_every_parse(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    probes = _local_shfmt(tmp_path, "echo v3.13.0; exit 0")
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    monkeypatch.chdir(tmp_path)

    _failed_parse_seconds(r"shfmt 3\.13\.0 is installed; exact version 3\.14\.1")
    _failed_parse_seconds(r"shfmt 3\.13\.0 is installed; exact version 3\.14\.1")
    assert probes.read_text(encoding="utf-8") == "probeprobe"


@pytest.mark.skipif(sys.platform == "win32", reason="the local shfmt fixture is a POSIX script")
def test_hanging_local_shfmt_probe_fails_within_its_bound(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    probes = _local_shfmt(tmp_path, f"exec {shutil.which('sleep')} 30")
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- shorten the owned version deadline so a real hung probe stays fast.
        devops_tools, "_VERSION_QUERY_TIMEOUTS", MappingProxyType({"shfmt": 2})
    )

    assert max(_failed_parse_seconds(r"shfmt query timed out after 2\.0 seconds") for _ in range(2)) < 5
    assert probes.read_text(encoding="utf-8") == "probeprobe"


@pytest.mark.skipif(sys.platform == "win32", reason="the local shfmt fixture is a POSIX script")
def test_local_attestation_is_not_reused_from_another_working_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    current = _local_shfmt(tmp_path / "current", "echo v3.14.1")
    stale = _local_shfmt(tmp_path / "stale", "echo v3.13.0")
    monkeypatch.setenv("PATH", "bin")
    monkeypatch.chdir(tmp_path / "current")
    assert checked_tool("shfmt", root=tmp_path).executable == (tmp_path / "current/bin/shfmt").resolve()

    monkeypatch.chdir(tmp_path / "stale")
    with pytest.raises(NativeToolError, match=r"shfmt 3\.13\.0 is installed; exact version 3\.14\.1"):
        checked_tool("shfmt", root=tmp_path)
    assert [current.read_text(encoding="utf-8"), stale.read_text(encoding="utf-8")] == ["probe", "probe"]


@pytest.mark.skipif(sys.platform == "win32", reason="the local shfmt fixture is a POSIX script")
def test_local_attestation_is_not_reused_for_another_probe_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    probes = _local_shfmt(tmp_path, 'read -r version < VERSION; echo "v$version"')
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    current = _versioned_root(tmp_path / "current", "3.14.1")
    stale = _versioned_root(tmp_path / "stale", "3.13.0")

    assert checked_tool("shfmt", root=current).executable == (tmp_path / "bin/shfmt").resolve()
    with pytest.raises(NativeToolError, match=r"shfmt 3\.13\.0 is installed; exact version 3\.14\.1"):
        checked_tool("shfmt", root=stale)
    assert probes.read_text(encoding="utf-8") == "probeprobe"


@pytest.mark.skipif(sys.platform == "win32", reason="the local shfmt fixture is a POSIX script")
def test_concurrent_first_callers_share_one_local_probe(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    probes = _local_shfmt(tmp_path, f"{shutil.which('sleep')} 0.5; echo v3.14.1")
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    start = threading.Barrier(8, timeout=30)

    def attest(_caller: int) -> Path | None:
        start.wait()
        return checked_tool("shfmt", root=tmp_path).executable

    with ThreadPoolExecutor(max_workers=8) as callers:
        executables = set(callers.map(attest, range(8)))

    assert executables == {(tmp_path / "bin/shfmt").resolve()}
    assert probes.read_text(encoding="utf-8") == "probe"


@pytest.mark.skipif(sys.platform == "win32", reason="the local shfmt fixture is a POSIX script")
def test_replaced_local_executable_is_attested_again(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    probes = _local_shfmt(tmp_path, "echo v3.14.1")
    executable = tmp_path / "bin/shfmt"
    monkeypatch.setenv("PATH", str(executable.parent))
    assert checked_tool("shfmt", root=tmp_path).executable == executable.resolve()
    assert checked_tool("shfmt", root=tmp_path).executable == executable.resolve()

    _write_shfmt(executable, probes, "echo v3.13.0")
    with pytest.raises(NativeToolError, match=r"shfmt 3\.13\.0 is installed; exact version 3\.14\.1"):
        checked_tool("shfmt", root=tmp_path)
    assert probes.read_text(encoding="utf-8") == "probeprobe"


@pytest.mark.skipif(sys.platform == "win32", reason="the local mise and shfmt fixtures are POSIX scripts")
def test_mise_resolved_shfmt_is_looked_up_and_attested_once_per_process(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    installation = tmp_path / "installed"
    probes = _local_shfmt(installation, "echo v3.14.1")
    lookups = tmp_path / "lookups.log"
    mise = tmp_path / "tools/mise"
    mise.parent.mkdir()
    mise.write_text(
        "#!/bin/sh\n"
        f'printf "%s " "$4" >> "{lookups}"\n'
        f'case "$4" in where) echo "{installation}" ;; which) echo "{installation}/bin/shfmt" ;; *) exit 1 ;; esac\n',
        encoding="utf-8",
    )
    mise.chmod(0o755)
    monkeypatch.setenv("PATH", str(mise.parent))
    monkeypatch.chdir(tmp_path)

    assert [shell_ast.parse_shell("make test")["Type"] for _ in range(25)] == ["File"] * 25
    assert [shell_ast.make_shell_parser()("make lint")["Type"] for _ in range(5)] == ["File"] * 5
    assert lookups.read_text(encoding="utf-8") == "where which "
    assert probes.read_text(encoding="utf-8") == "probe"


@pytest.mark.skipif(sys.platform == "win32", reason="the local shfmt fixture is a POSIX script")
def test_callers_waiting_on_a_hung_probe_share_its_single_timeout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    probes = _local_shfmt(tmp_path, f"exec {shutil.which('sleep')} 30")
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- shorten the owned version deadline so a real hung probe stays fast.
        devops_tools, "_VERSION_QUERY_TIMEOUTS", MappingProxyType({"shfmt": 2})
    )
    start = threading.Barrier(3, timeout=30)

    def attest(_caller: int) -> float:
        start.wait()
        started = time.monotonic()
        with pytest.raises(NativeToolError, match=r"shfmt query timed out after 2\.0 seconds"):
            checked_tool("shfmt", root=tmp_path)
        return time.monotonic() - started

    with ThreadPoolExecutor(max_workers=3) as callers:
        elapsed = list(callers.map(attest, range(3)))

    assert max(elapsed) < 3.5
    assert probes.read_text(encoding="utf-8") == "probe"
    with pytest.raises(NativeToolError, match="query timed out"):
        checked_tool("shfmt", root=tmp_path)
    assert probes.read_text(encoding="utf-8") == "probeprobe"


@pytest.mark.skipif(sys.platform == "win32", reason="the local shfmt fixture is a POSIX script")
def test_executable_replaced_during_its_probe_is_attested_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    executable = tmp_path / "bin/shfmt"
    upgrade = tmp_path / "bin/shfmt.upgrade"
    probes = _local_shfmt(tmp_path, f'{shutil.which("mv")} "{upgrade}" "$0"; echo v3.14.1')
    _stage_shfmt(upgrade, probes, "echo v3.13.0")
    monkeypatch.setenv("PATH", str(executable.parent))

    assert checked_tool("shfmt", root=tmp_path).executable == executable.resolve()
    assert not upgrade.exists()
    with pytest.raises(NativeToolError, match=r"shfmt 3\.13\.0 is installed; exact version 3\.14\.1"):
        checked_tool("shfmt", root=tmp_path)
    assert probes.read_text(encoding="utf-8") == "probeprobe"


@pytest.mark.skipif(sys.platform == "win32", reason="the local shfmt fixture is a POSIX script")
def test_executable_without_a_unique_inode_is_attested_on_every_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    probes = _local_shfmt(tmp_path, "echo v3.14.1")
    executable = tmp_path / "bin/shfmt"
    monkeypatch.setenv("PATH", str(executable.parent))
    native_stat = Path.stat

    def stat_without_inode(path: Path, *, follow_symlinks: bool = True) -> os.stat_result:
        status = native_stat(path, follow_symlinks=follow_symlinks)
        return os.stat_result((status.st_mode, 0, *tuple(status)[2:]), {"st_mtime_ns": status.st_mtime_ns})

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- model Windows file systems that report no unique st_ino.
        Path, "stat", stat_without_inode
    )
    assert checked_tool("shfmt", root=tmp_path).executable == executable.resolve()
    modified_ns = native_stat(executable).st_mtime_ns
    _write_shfmt(executable, probes, "echo v3.13.0")
    os.utime(executable, ns=(modified_ns, modified_ns))

    with pytest.raises(NativeToolError, match=r"shfmt 3\.13\.0 is installed; exact version 3\.14\.1"):
        checked_tool("shfmt", root=tmp_path)
    assert probes.read_text(encoding="utf-8") == "probeprobe"


def _hung_shfmt(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    probes = _local_shfmt(tmp_path, f"exec {shutil.which('sleep')} 30")
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- shorten the owned version deadline so a real hung probe stays fast.
        devops_tools, "_VERSION_QUERY_TIMEOUTS", MappingProxyType({"shfmt": 2})
    )
    return probes


def _await_first_probe(probes: Path) -> None:
    deadline = time.monotonic() + 10
    while not probes.exists():
        assert time.monotonic() < deadline, "the owning caller never started its probe"
        time.sleep(0.01)
    time.sleep(0.3)


def _attest_with(cancellation: threading.Event | None, root: Path) -> None:
    initialize_process_cancellation(cancellation)
    checked_tool("shfmt", root=root)


@pytest.mark.skipif(sys.platform == "win32", reason="the local shfmt fixture is a POSIX script")
def test_cancelled_waiter_leaves_an_in_flight_probe_promptly(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    probes = _hung_shfmt(tmp_path, monkeypatch)
    cancellation = threading.Event()

    with ThreadPoolExecutor(max_workers=2) as callers:
        owner = callers.submit(_attest_with, None, tmp_path)
        _await_first_probe(probes)
        started = time.monotonic()
        waiter = callers.submit(_attest_with, cancellation, tmp_path)
        time.sleep(0.3)
        cancellation.set()
        with pytest.raises(ProcessCancelledError):
            waiter.result()
        assert time.monotonic() - started < 1
        with pytest.raises(NativeToolError, match="query timed out"):
            owner.result()

    assert probes.read_text(encoding="utf-8") == "probe"


@pytest.mark.skipif(sys.platform == "win32", reason="the local shfmt fixture is a POSIX script")
def test_owner_cancellation_is_not_shared_with_waiting_callers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    probes = _hung_shfmt(tmp_path, monkeypatch)
    cancellation = threading.Event()

    with ThreadPoolExecutor(max_workers=2) as callers:
        owner = callers.submit(_attest_with, cancellation, tmp_path)
        _await_first_probe(probes)
        waiter = callers.submit(_attest_with, None, tmp_path)
        time.sleep(0.3)
        cancellation.set()
        with pytest.raises(ProcessCancelledError):
            owner.result()
        with pytest.raises(NativeToolError, match="query timed out"):
            waiter.result()

    assert probes.read_text(encoding="utf-8") == "probeprobe"
