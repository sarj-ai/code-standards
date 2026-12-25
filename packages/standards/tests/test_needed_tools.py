from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from typing import TYPE_CHECKING

import pytest

from sarj_standards.api import Standards, TrustMode
from sarj_standards.cli import main as cli
from sarj_standards.libs.linting import needed_tools, security_tools
from sarj_standards.libs.linting.devops_tools import TOOLS


if TYPE_CHECKING:
    from pathlib import Path


_WORKFLOW = "on: push\njobs:\n  a:\n    runs-on: ubuntu-latest\n    steps:\n      - run: echo hi\n"
_NEEDS = {
    "app.ts": ("export const value = 1;\n", {"oxlint", "tsgolint", "oxfmt"}),
    "run.sh": ("#!/bin/bash\necho hi\n", {"shfmt"}),
    ".github/workflows/a.yml": (_WORKFLOW, {"actionlint", "shfmt", "oxfmt"}),
    "Dockerfile": ("FROM scratch\n", {"hadolint"}),
    "vars.tfvars": ("a = 1\n", {"terraform"}),
    "value.py": ("VALUE = 1\n", set[str]()),
    "query.sql": ("select 1;\n", set[str]()),
}


@pytest.fixture
def repository(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    git = shutil.which("git")
    assert git is not None
    tools = tmp_path / "bin"
    tools.mkdir()
    (tools / "git").symlink_to(git)
    root = tmp_path / "repository"
    root.mkdir()
    (root / "pyproject.toml").write_text(
        '[project]\nname = "fixture"\nversion = "0.0.0"\nrequires-python = ">=3.14"\n', encoding="utf-8"
    )
    (root / "package.json").write_text(
        '{"name": "fixture", "private": true, "packageManager": "npm@11.0.0"}\n', encoding="utf-8"
    )
    (root / "tsconfig.json").write_text('{"compilerOptions": {"strict": true}}\n', encoding="utf-8")
    subprocess.run(("git", "init", "-q"), cwd=root, check=True)
    assert cli.main(["--root", str(root), "setup", "--no-install"]) == 0
    monkeypatch.setenv("PATH", str(tools))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    return root


def _add(root: Path, name: str, source: str) -> str:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")
    return str(path)


def _missing(root: Path, *files: str) -> set[str]:
    return {tool.name for tool in needed_tools.missing_tools(root, files, trusted=True, typescript=True)}


@pytest.mark.parametrize("name", _NEEDS)
def test_a_file_asks_only_for_the_tools_its_check_starts(repository: Path, name: str) -> None:
    source, needed = _NEEDS[name]

    assert _missing(repository, _add(repository, name, source)) == needed


@pytest.mark.parametrize("name", _NEEDS)
def test_the_check_cannot_finish_without_a_listed_tool(repository: Path, name: str) -> None:
    source, needed = _NEEDS[name]
    path = _add(repository, name, source)

    report = Standards(repository).analyze([path], external=True, trust=TrustMode.TRUSTED)

    unfinished = " ".join(f"{issue.source} {issue.message}" for issue in report.issues)
    assert {tool for tool in needed if tool not in unfinished} <= {"tsgolint"}


def _install_terraform(repository: Path, *summaries: str) -> None:
    version = TOOLS["terraform"].version
    diagnostics = [{"severity": "error", "summary": summary} for summary in summaries]
    report = {"format_version": "1.0", "valid": not summaries, "diagnostics": diagnostics}
    executable = repository.parent / "bin/terraform"
    executable.write_text(
        f"#!{sys.executable}\nimport sys\n"
        f"print({f'Terraform v{version}'!r} if 'validate' not in sys.argv else {json.dumps(report)!r})\n"
        f"raise SystemExit('validate' in sys.argv and {bool(summaries)})\n",
        encoding="utf-8",
    )
    executable.chmod(0o755)


_ABSENT_PROVIDER = (
    "registry.terraform.io/hashicorp/google: there is no package for registry.terraform.io/hashicorp/google 7.46.2 "
    "cached in .terraform/providers"
)


@pytest.mark.parametrize(
    ("summaries", "expected"),
    [
        pytest.param(("Missing required provider",), True, id="provider"),
        pytest.param(("Module not installed",), True, id="module"),
        pytest.param((_ABSENT_PROVIDER,), True, id="locked-provider"),
        pytest.param(("Duplicate resource",), False, id="finding"),
        pytest.param((), False, id="valid"),
    ],
)
def test_terraform_init_is_missing_only_when_terraform_says_so(
    repository: Path, summaries: tuple[str, ...], *, expected: bool
) -> None:
    path = _add(repository, "iac/module/main.tf", 'resource "google_project_service" "x" {\n  service = "a"\n}\n')
    _install_terraform(repository, *summaries)
    downloads = "Terraform providers and modules"

    assert "terraform" not in _missing(repository, path)
    assert (downloads in _missing(repository, path)) is expected

    (repository / "iac/module/.terraform").mkdir()
    assert (downloads in _missing(repository, path)) is expected


@pytest.mark.parametrize(
    ("installed", "expected"),
    [pytest.param("7.45.0", True, id="older-version"), pytest.param("7.46.2", False, id="locked-version")],
)
def test_a_provider_upgrade_in_the_lock_file_asks_for_a_new_init(
    repository: Path, installed: str, *, expected: bool
) -> None:
    path = _add(repository, "iac/module/main.tf", _TERRAFORM)
    address = "registry.terraform.io/hashicorp/google"
    _add(repository, "iac/module/.terraform.lock.hcl", f'provider "{address}" {{\n  version     = "7.46.2"\n}}\n')
    (repository / "iac/module/.terraform/providers" / address / installed / "linux_amd64").mkdir(parents=True)
    _install_terraform(repository, _ABSENT_PROVIDER)

    assert ("Terraform providers and modules" in _missing(repository, path)) is expected


@pytest.mark.parametrize(
    ("calls", "nested", "expected"),
    [
        pytest.param("", "", False, id="unchanged"),
        pytest.param('module "added" {\n  source = "./child"\n}\n', "", True, id="new-call"),
        pytest.param("", 'module "added" {\n  source = "./deeper"\n}\n', True, id="new-call-in-a-module"),
    ],
)
def test_a_module_added_after_init_asks_for_a_new_init(
    repository: Path, calls: str, nested: str, *, expected: bool
) -> None:
    path = _add(repository, "iac/main.tf", f'module "known" {{\n  source = "./child"\n}}\n{calls}')
    _add(repository, "iac/child/main.tf", f"locals {{\n  a = 1\n}}\n{nested}")
    _add(repository, "iac/.terraform.lock.hcl", "")
    installed = [{"Key": "", "Source": "", "Dir": "."}, {"Key": "known", "Source": "./child", "Dir": "child"}]
    manifest = repository / "iac/.terraform/modules/modules.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_text(json.dumps({"Modules": installed}), encoding="utf-8")
    _install_terraform(repository, "Module not installed")

    assert ("Terraform providers and modules" in _missing(repository, path)) is expected


def test_a_project_that_the_check_can_initialize_itself_needs_no_init(
    repository: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _add(repository, "iac/module/main.tf", _TERRAFORM)
    _install_terraform(repository, _ABSENT_PROVIDER)
    executable = repository.parent / "bin/terraform"
    valid = json.dumps({"format_version": "1.0", "valid": True, "error_count": 0, "diagnostics": []})
    script = executable.read_text(encoding="utf-8").replace(
        "import sys\n",
        "import pathlib, sys\n"
        "if 'validate' in sys.argv and pathlib.Path('.terraform.lock.hcl').exists():\n"
        f"    print({valid!r})\n    raise SystemExit(0)\n",
    )
    executable.write_text(script, encoding="utf-8")
    monkeypatch.setenv("TF_PLUGIN_CACHE_DIR", str(repository.parent / "bin"))
    downloads = "Terraform providers and modules"

    assert downloads in _missing(repository, path)

    _add(repository, "iac/.terraform.lock.hcl", "")
    assert downloads not in _missing(repository, path)


_TERRAFORM = 'resource "google_project_service" "x" {\n  service = "a"\n}\n'


_OFFLINE_MISSES = (
    "error: No solution found when resolving tool dependencies\n  cause: Because there is no version of zizmor==1.33.99",
    "hint: Packages were unavailable because the network was disabled.",
    "Network connectivity is disabled, but the requested data wasn't found in the cache",
    "hint: A managed Python download is available for Python 3.12, but uv is set to offline mode",
)


def _enable(repository: Path, tool: str) -> None:
    adopted = repository / ".sarj-standards.toml"
    adopted.write_text(re.sub(rf'\s*"{tool}",?', "", adopted.read_text(encoding="utf-8")), encoding="utf-8")


def _install_uvx(repository: Path, *installed: str, error: str = _OFFLINE_MISSES[0]) -> None:
    executable = repository.parent / "bin/uvx"
    executable.write_text(
        f"#!{sys.executable}\nimport sys\n"
        f"if '--offline' in sys.argv and not any(name in sys.argv for name in {installed!r}):\n"
        f"    raise SystemExit({error!r})\n",
        encoding="utf-8",
    )
    executable.chmod(0o755)


@pytest.mark.parametrize(
    ("tool", "name", "source"),
    [
        pytest.param("zizmor", ".github/workflows/a.yml", _WORKFLOW, id="zizmor"),
        pytest.param("checkov", "iac/module/main.tf", _TERRAFORM, id="checkov"),
    ],
)
def test_a_pinned_security_tool_outside_the_offline_cache_is_named_with_its_install_command(
    repository: Path, tool: security_tools.SecurityTool, name: str, source: str
) -> None:
    path = _add(repository, name, source)
    _enable(repository, tool)
    _install_uvx(repository)
    install = security_tools.install_command(tool)

    missing = needed_tools.missing_tools(repository, (path,), trusted=False, typescript=True)
    report = Standards(repository).analyze([path], external=True, trust=TrustMode.TRUSTED)

    assert [item.setup for item in missing if item.name == tool] == [install]
    assert "--offline" not in install
    assert [item.message for item in report.issues if item.source == tool and install in item.message]
    assert report.exit_code == 2

    _install_uvx(repository, f"{tool}=={security_tools.VERSIONS[tool]}")
    assert tool not in _missing(repository, path)


@pytest.mark.parametrize("error", _OFFLINE_MISSES)
def test_each_way_uv_reports_an_offline_miss_counts_as_not_installed(repository: Path, error: str) -> None:
    _enable(repository, "zizmor")
    _install_uvx(repository, error=error)

    assert "zizmor" in _missing(repository, _add(repository, ".github/workflows/a.yml", _WORKFLOW))


@pytest.mark.parametrize("tool", security_tools.TOOLS)
def test_a_launcher_that_fails_for_another_reason_keeps_its_own_error(repository: Path, tool: str) -> None:
    paths = [_add(repository, ".github/workflows/a.yml", _WORKFLOW), _add(repository, "iac/module/main.tf", _TERRAFORM)]
    _enable(repository, tool)
    _install_uvx(repository, error="mise ERROR Config files are not trusted")

    report = Standards(repository).analyze(paths, external=True, trust=TrustMode.TRUSTED)

    assert tool not in _missing(repository, *paths)
    messages = [item.message for item in report.issues if item.source == tool]
    assert messages
    assert all("not trusted" in message and "not installed" not in message for message in messages)
    assert report.exit_code == 2


def _install_mise_without_tools(repository: Path, *shims: str) -> None:
    mise = repository.parent / "bin/mise"
    _write_program(mise, 'print("2026.10.11 linux-x64 (2026-10-15)")\nraise SystemExit("where" in sys.argv)\n')
    data = repository.parent / "mise"
    (data / "installs").mkdir(parents=True)
    (data / "shims").mkdir()
    for shim in shims:
        (data / "shims" / shim).symlink_to(mise)


def _write_program(path: Path, body: str) -> None:
    path.write_text(f"#!{sys.executable}\nimport sys\n{body}", encoding="utf-8")
    path.chmod(0o755)


def test_a_mise_shim_without_the_pinned_version_counts_as_not_installed(
    repository: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_mise_without_tools(repository, "hadolint")
    monkeypatch.setenv("PATH", f"{repository.parent / 'mise/shims'}{os.pathsep}{repository.parent / 'bin'}")
    path = _add(repository, "Dockerfile", "FROM scratch\n")

    assert _missing(repository, path) == {"hadolint"}

    report = Standards(repository).analyze([path], external=True, trust=TrustMode.TRUSTED)
    messages = [issue.message for issue in report.issues if issue.source == "hadolint"]
    assert messages == [f"hadolint {TOOLS['hadolint'].version} is missing; run `code-standards setup --tools-only`"]
    assert report.exit_code == 2


@pytest.mark.parametrize("has_mise", [True, False])
def test_another_version_of_a_pinned_tool_counts_as_not_installed(repository: Path, *, has_mise: bool) -> None:
    if has_mise:
        _install_mise_without_tools(repository)
    _write_program(repository.parent / "bin/hadolint", _OTHER_VERSION)
    path = _add(repository, "Dockerfile", "FROM scratch\n")

    assert _missing(repository, path) == {"hadolint"}

    report = Standards(repository).analyze([path], external=True, trust=TrustMode.TRUSTED)
    messages = [issue.message for issue in report.issues if issue.source == "hadolint"]
    found = f"hadolint 2.15.1 is installed; exact version {TOOLS['hadolint'].version} is required"
    assert messages == [f"{found}; run `code-standards setup --tools-only`"]
    assert report.exit_code == 2


_KILLED = "import os, signal\nos.kill(os.getpid(), signal.SIGKILL)\n"
_OTHER_VERSION = 'print("Haskell Dockerfile Linter 2.15.1")\n'


@pytest.mark.parametrize("other", [_KILLED, "raise SystemExit(137)\n"], ids=["killed", "child-killed"])
def test_a_version_query_without_an_answer_does_not_count_as_not_installed(repository: Path, other: str) -> None:
    _write_program(repository.parent / "bin/hadolint", other)

    assert _missing(repository, _add(repository, "Dockerfile", "FROM scratch\n")) == set()


def _tools_only_with_its_own_python(
    repository: Path, path: str, monkeypatch: pytest.MonkeyPatch
) -> subprocess.CompletedProcess[str]:
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join(sys.path))
    python = repository.parent / "venv/python"
    python.parent.mkdir(exist_ok=True)
    python.symlink_to(sys.executable)
    program = "import sys\nfrom sarj_standards.cli.main import main\nraise SystemExit(main(sys.argv[1:]))\n"
    arguments = ("--root", str(repository), "check", "--trust-repository-code", "--tools-only", path)
    return subprocess.run(
        (str(python), "-c", program, *arguments),
        cwd=repository,
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.parametrize(
    ("on_path", "status"),
    [pytest.param(_KILLED, 0, id="unanswered"), pytest.param(_OTHER_VERSION, 69, id="other-version")],
)
def test_an_unanswered_query_outweighs_another_version(
    repository: Path, monkeypatch: pytest.MonkeyPatch, on_path: str, status: int
) -> None:
    (repository.parent / "venv").mkdir()
    _write_program(repository.parent / "venv/hadolint", _OTHER_VERSION)
    _write_program(repository.parent / "bin/hadolint", on_path)

    result = _tools_only_with_its_own_python(repository, _add(repository, "Dockerfile", "FROM scratch\n"), monkeypatch)

    assert (result.returncode, "hadolint" in result.stderr) == (status, status == 69), result.stderr


def test_a_killed_mise_does_not_count_as_not_installed(repository: Path) -> None:
    _write_program(repository.parent / "bin/hadolint", _OTHER_VERSION)
    _write_program(repository.parent / "bin/mise", _KILLED)

    assert _missing(repository, _add(repository, "Dockerfile", "FROM scratch\n")) == set()


@pytest.mark.parametrize(
    ("answer", "missing"),
    [
        pytest.param(f"print('version: {TOOLS['shellcheck'].version}')", "shfmt", id="pinned"),
        pytest.param("import os; os.kill(os.getpid(), 9)", "shfmt", id="killed"),
        pytest.param("raise SystemExit(137)", "shfmt", id="child-killed"),
        pytest.param("print('version: 0.11.0')", "shellcheck, shfmt", id="other-version"),
        pytest.param("raise SystemExit(1)", "shellcheck, shfmt", id="shim-without-a-version"),
    ],
)
def test_a_shell_file_needs_the_shellcheck_that_the_check_starts_by_name(
    repository: Path, monkeypatch: pytest.MonkeyPatch, answer: str, missing: str
) -> None:
    _install_mise_without_tools(repository)
    shim = repository.parent / "mise/shims/shellcheck"
    _write_program(
        repository.parent / "bin/mise",
        f"if sys.argv[0].endswith('/shims/shellcheck'):\n    {answer}\nelse:\n    raise SystemExit(1)\n",
    )
    shim.symlink_to(repository.parent / "bin/mise")
    monkeypatch.setenv("PATH", f"{shim.parent}{os.pathsep}{repository.parent / 'bin'}")

    result = _tools_only_with_its_own_python(
        repository, _add(repository, "run.sh", "#!/bin/bash\necho hi\n"), monkeypatch
    )

    assert f"missing on this machine: {missing}\n" in result.stderr


def test_the_pinned_version_on_the_path_is_enough(repository: Path) -> None:
    version = TOOLS["hadolint"].version
    _write_program(repository.parent / "bin/hadolint", f'print("Haskell Dockerfile Linter {version}")\n')

    assert _missing(repository, _add(repository, "Dockerfile", "FROM scratch\n")) == set()


def test_the_command_lists_each_missing_tool_once_and_judges_nothing(
    repository: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _add(repository, "app.ts", "export const value = 1;\n")
    _add(repository, "run.sh", "#!/bin/bash\necho hi\n")
    _add(repository, "broken.py", "try:\n    pass\nexcept:\n    pass\n")
    subprocess.run(("git", "add", "--all"), cwd=repository, check=True)
    capsys.readouterr()

    status = cli.main(
        ["--root", str(repository), "check", "--staged", "--fix", "--trust-repository-code", "--tools-only"]
    )

    output = capsys.readouterr()
    assert status == 69
    assert not output.out
    assert "your code was not judged" in output.err
    assert "missing in .: oxlint, tsgolint, oxfmt\n" in output.err
    assert output.err.count("npm ci") == 1
    assert output.err.count("code-standards setup --tools-only") == 1


def test_nothing_missing_is_silent(repository: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = _add(repository, "value.py", "VALUE = 1\n")
    capsys.readouterr()

    assert cli.main(["--root", str(repository), "check", "--trust-repository-code", "--tools-only", path]) == 0

    output = capsys.readouterr()
    assert (output.out, output.err) == ("", "")
