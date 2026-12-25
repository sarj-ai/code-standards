from dataclasses import dataclass, replace
import json
import os
from pathlib import Path
import tempfile
from typing import TYPE_CHECKING

import pytest

from sarj_standards.libs.diagnostics import Completion, ToolReport
from sarj_standards.libs.linting import devops_source, devops_tools, result_cache
from sarj_standards.libs.linting.devops_source import analyze_sources
from sarj_standards.libs.linting.external import ProcessExecutor, ProcessOutput, analysis_environment
from sarj_standards.libs.linting.process import ToolResolution
from tests.process_fakes import FakeProcessExecutor


if TYPE_CHECKING:
    from collections.abc import Sequence


_ADDRESS = "registry.terraform.io/hashicorp/google"
_NOT_CHECKED = "Missing required provider; run `terraform -chdir=iac/app init -backend=false`"


def _lock(address: str = _ADDRESS, version: str = "7.46.2") -> str:
    return f'provider "{address}" {{\n  version     = "{version}"\n}}\n'


def _write(root: Path, name: str, source: str) -> Path:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")
    return path


@dataclass(frozen=True, slots=True)
class _Finding:
    summary: str
    filename: str | None = None


def _report(*findings: _Finding) -> ProcessOutput:
    diagnostics = [
        {"severity": "error", "summary": found.summary}
        | ({} if found.filename is None else {"range": {"filename": found.filename, "start": {"line": 1, "column": 1}}})
        for found in findings
    ]
    payload = {
        "format_version": "1.0",
        "valid": not findings,
        "error_count": len(findings),
        "diagnostics": diagnostics,
    }
    return ProcessOutput(int(bool(findings)), json.dumps(payload), "")


class _Terraform:
    def __init__(self, *findings: _Finding, init_exit: int = 0, lock_after_init: str | None = None) -> None:
        self.findings = findings
        self.init_exit = init_exit
        self.lock_after_init = lock_after_init
        self.initialized: list[Path] = []
        self.linked: dict[str, str] = {}
        self.links: set[str] = set()
        self.outside: str | None = None

    def __call__(self, argv: Sequence[str], *, cwd: Path) -> ProcessOutput:
        if "version" in argv:
            return ProcessOutput(0, "Terraform v1.17.3", "")
        if "fmt" in argv:
            return ProcessOutput(0, "", "")
        if "init" in argv:
            self.initialized.append(cwd)
            self.linked = {
                name: (cwd / name).read_text(encoding="utf-8")
                for name in ("main.tf", "../shared/main.tf", ".terraform.lock.hcl")
            }
            self.links = {entry.name for entry in cwd.iterdir() if entry.is_symlink()}
            outside = cwd / "../../../outside.txt"
            self.outside = outside.read_text(encoding="utf-8") if outside.is_file() else None
            if self.lock_after_init is not None:
                (cwd / ".terraform.lock.hcl").write_text(self.lock_after_init, encoding="utf-8")
            return ProcessOutput(self.init_exit, "", "")
        return _report(*self.findings) if cwd in self.initialized else _report(_Finding("Missing required provider"))


@pytest.fixture
def repository(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    providers = tmp_path / "providers"
    providers.mkdir()
    monkeypatch.setenv("TF_PLUGIN_CACHE_DIR", str(providers))
    root = tmp_path / "repository"
    _write(root, "iac/app/main.tf", 'module "shared" {\n  source = "../shared"\n}\n')
    _write(root, "iac/shared/main.tf", "locals {}\n")
    _write(root, "iac/.terraform.lock.hcl", _lock())
    return root


def _validate(root: Path, executor: FakeProcessExecutor) -> ToolReport:
    reports = analyze_sources(
        root=root,
        paths=("iac/app/main.tf",),
        selected=frozenset({"terraform"}),
        trust_repository_code=True,
        runner=executor,
    )
    return next(report for report in reports if report.name == "terraform")


def test_an_uninitialized_project_is_validated_in_a_copy_and_stays_untouched(repository: Path) -> None:
    terraform = _Terraform()
    before = sorted(repository.rglob("*"))

    report = _validate(repository, FakeProcessExecutor(terraform))

    assert report.completion is Completion.COMPLETE
    assert not report.diagnostics
    assert terraform.linked == {
        "main.tf": 'module "shared" {\n  source = "../shared"\n}\n',
        "../shared/main.tf": "locals {}\n",
        ".terraform.lock.hcl": _lock(),
    }
    assert sorted(repository.rglob("*")) == before
    assert not terraform.initialized[0].exists()


def test_the_copy_links_no_state_and_its_init_has_no_network_tools_or_personal_settings(repository: Path) -> None:
    installed = _write(repository, "iac/app/.terraform/providers/known", "").parent
    _write(repository, "iac/app/.terraform.lock.hcl", _lock())
    terraform = _Terraform()
    executor = FakeProcessExecutor(terraform)

    _validate(repository, executor)

    [request] = [request for request in executor.requests if "init" in request.argv]
    assert request.argv[1:] == (
        "init",
        "-backend=false",
        "-input=false",
        "-no-color",
        f"-plugin-dir={(repository.parent / 'providers').resolve()}",
        f"-plugin-dir={installed.resolve()}",
    )
    assert request.timeout_seconds == 60
    assert dict(request.environment) == analysis_environment() | {
        "HTTPS_PROXY": "http://127.0.0.1:9",
        "HTTP_PROXY": "http://127.0.0.1:9",
        "PATH": os.devnull,
        "TF_CLI_CONFIG_FILE": os.devnull,
        "TF_REGISTRY_DISCOVERY_RETRY": "0",
    }
    assert not terraform.links & {".terraform", ".terraform.lock.hcl"}


def test_the_copy_sees_files_outside_the_repository(repository: Path) -> None:
    _write(repository.parent, "outside.txt", "outside\n")
    terraform = _Terraform()

    _validate(repository, FakeProcessExecutor(terraform))

    assert terraform.outside == "outside\n"


def test_a_temporary_folder_inside_the_repository_gets_no_copy(
    repository: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (repository / "tmp").mkdir()
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- tempfile reads its folder once per process.
        tempfile, "tempdir", str(repository / "tmp")
    )
    terraform = _Terraform()

    report = _validate(repository, FakeProcessExecutor(terraform))

    assert not terraform.initialized
    assert [issue.message for issue in report.issues] == [_NOT_CHECKED]


def test_a_user_without_a_home_folder_gets_the_unchecked_result(
    repository: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TF_PLUGIN_CACHE_DIR", "~no-such-user-here/cache")

    report = _validate(repository, FakeProcessExecutor(_Terraform()))

    assert [issue.message for issue in report.issues] == [_NOT_CHECKED]


def test_a_result_from_the_copy_is_never_reused(repository: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SARJ_STANDARDS_RESULT_CACHE", str(repository.parent / "cache"))
    monkeypatch.setenv("SARJ_STANDARDS_RESULT_CACHE_WRITE", "1")
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- editable test installs have no immutable engine record.
        result_cache, "_engine_identity", lambda: "engine"
    )
    executable = _write(repository.parent, "bin/terraform", "")
    tool = replace(devops_tools.TOOLS["terraform"], executable=executable)

    def attested(name: str, *, root: Path, runner: ProcessExecutor) -> devops_tools.NativeTool:
        assert (name, root.is_relative_to(repository), isinstance(runner, FakeProcessExecutor)) == (
            "terraform",
            True,
            True,
        )
        return tool

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- the cache needs an attested executable, not a real Terraform.
        devops_source, "checked_tool", attested
    )
    local = replace(FakeProcessExecutor(_Terraform()).capabilities, tool_resolution=ToolResolution.LOCAL)

    assert not _validate(repository, FakeProcessExecutor(_Terraform(), capabilities=local)).diagnostics
    changed = _validate(repository, FakeProcessExecutor(_Terraform(_Finding("Cycle")), capabilities=local))

    assert [finding.message for finding in changed.diagnostics] == ["Cycle"]


def test_a_real_error_found_in_the_copy_names_the_repository_file(repository: Path) -> None:
    findings = (
        _Finding("Unsupported argument", "main.tf"),
        _Finding("Duplicate local", "../shared/main.tf"),
        _Finding("Cycle"),
    )

    report = _validate(repository, FakeProcessExecutor(_Terraform(*findings)))

    assert report.completion is Completion.COMPLETE
    assert [(finding.message, finding.location.path) for finding in report.diagnostics] == [
        ("Unsupported argument", "iac/app/main.tf"),
        ("Duplicate local", "iac/shared/main.tf"),
        ("Cycle", "iac/app"),
    ]


@pytest.mark.parametrize(
    "terraform",
    [
        pytest.param(_Terraform(init_exit=1), id="init-fails"),
        pytest.param(
            _Terraform(lock_after_init=_lock() + _lock("registry.terraform.io/hashicorp/null")), id="unpinned"
        ),
        pytest.param(_Terraform(lock_after_init=_lock(version="8.0.0")), id="other-version"),
        pytest.param(_Terraform(_Finding("Module not installed")), id="still-missing"),
    ],
)
def test_a_copy_that_cannot_be_trusted_leaves_the_project_unchecked(repository: Path, terraform: _Terraform) -> None:
    report = _validate(repository, FakeProcessExecutor(terraform))

    assert terraform.initialized
    assert report.completion is Completion.FAILED
    assert [issue.message for issue in report.issues] == [_NOT_CHECKED]


@pytest.mark.parametrize("absent", ["iac/.terraform.lock.hcl", "../providers"])
def test_nothing_is_initialized_without_a_lock_file_or_installed_providers(repository: Path, absent: str) -> None:
    path = repository / absent
    path.rename(path.with_name("absent"))
    _write(repository.parent, ".terraform.lock.hcl", _lock())
    terraform = _Terraform()

    report = _validate(repository, FakeProcessExecutor(terraform))

    assert not terraform.initialized
    assert [issue.message for issue in report.issues] == [_NOT_CHECKED]
