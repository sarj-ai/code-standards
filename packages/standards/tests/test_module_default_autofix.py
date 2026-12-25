from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING

import pytest

from sarj_standards import api
from sarj_standards.cli.main import main as cli_main
from sarj_standards.libs.adoption import manifest
from sarj_standards.libs.diagnostics import baseline
from sarj_standards.libs.linting import autofix
from sarj_standards.libs.linting.policy import Policy
from sarj_standards.libs.staged_git import isolated_environment


if TYPE_CHECKING:
    from pathlib import Path


_RULE = "iac:no-unused-module-default"
_CALLER = 'module "child" {\n  source = "./child"\n  size   = 1\n}\n'
_DECLARATION = 'variable "size" {\n  type    = number\n  default = 2\n}\n'
_OPTIONAL = 'variable "optional" {\n  description = "Optional name"\n  type        = string\n  default     = ""\n}\n'
_LEDGER = "diagnostic-baseline.json"
_REQUIRED = 'variable "size" {\n  type = number\n}\n'


def _git(root: Path, *arguments: str) -> bytes:
    return subprocess.check_output(("git", "-C", str(root), *arguments), env=isolated_environment(), timeout=10)


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    _git(tmp_path, "init", "--quiet", "--template=")
    _git(tmp_path, "config", "user.name", "Private fixture")
    _git(tmp_path, "config", "user.email", "fixture@example.invalid")
    (tmp_path / "child").mkdir()
    (tmp_path / "main.tf").write_text(_CALLER)
    (tmp_path / "child/variables.tf").write_text(_DECLARATION)
    _git(tmp_path, "add", ".")
    return tmp_path


def _child(root: Path) -> dict[str, str]:
    return {path.name: path.read_bytes().decode() for path in (root / "child").iterdir()}


@pytest.fixture
def accepted_repository(repository: Path) -> Path:
    (repository / "child/variables.tf").write_text(f"{_OPTIONAL}\n{_DECLARATION}")
    (repository / "main.tf").write_text(_CALLER.replace("  size ", '  optional = "a"\n  size '))
    _git(repository, "add", ".")
    _git(repository, "commit", "--quiet", "-m", "modules")
    accepted = api.Standards(repository).analyze(["."], mode=api.AnalysisMode.RAW, rules=[_RULE]).diagnostics
    (repository / _LEDGER).write_text(
        baseline.render(
            accepted,
            bundle_version=api.__version__,
            consumer_base_sha="0" * 40,
            catalog_digest=baseline.bundled_catalog_digest(),
        )
    )
    adopted = manifest.Manifest(manifest.adopted_version(), (), ".", ".", diagnostic_baseline=_LEDGER)
    (repository / manifest.MANIFEST_NAME).write_text(adopted.render())
    _git(repository, "add", ".")
    _git(repository, "commit", "--quiet", "-m", "accepted")
    return repository


@pytest.mark.parametrize("staged", [False, True])
def test_an_overridden_default_is_deleted_without_touching_the_index(repository: Path, *, staged: bool) -> None:
    path = repository / "child/variables.tf"
    index = _git(repository, "write-tree")
    assert autofix.fix_paths(repository, (str(path),), staged=staged) == (path,)
    assert _child(repository) == {"variables.tf": _REQUIRED}
    assert _git(repository, "write-tree") == index
    _git(repository, "add", ".")
    assert autofix.fix_paths(repository, (str(path),), staged=staged) == ()


def test_a_module_that_was_not_selected_stays(repository: Path) -> None:
    assert autofix.fix_paths(repository, (str(repository / "main.tf"),), staged=True) == ()
    assert _child(repository) == {"variables.tf": _DECLARATION}


@pytest.mark.parametrize("staged", [False, True])
def test_a_caller_outside_the_index_keeps_the_default(repository: Path, *, staged: bool) -> None:
    (repository / "new").mkdir()
    (repository / "new/main.tf").write_text('module "again" {\n  source = "../child"\n}\n')
    assert autofix.fix_paths(repository, (str(repository / "child/variables.tf"),), staged=staged) == ()


def test_a_staged_caller_that_relies_on_the_default_counts(repository: Path) -> None:
    (repository / "main.tf").write_text(_CALLER.replace("  size   = 1\n", ""))
    _git(repository, "add", ".")
    (repository / "main.tf").write_text(_CALLER)
    assert autofix.fix_paths(repository, (str(repository / "child/variables.tf"),), staged=True) == ()


@pytest.mark.parametrize("staged", [False, True])
def test_a_tracked_caller_missing_on_disk_keeps_the_default(repository: Path, *, staged: bool) -> None:
    (repository / "other").mkdir()
    (repository / "other/main.tf").write_text('module "again" {\n  source = "../child"\n}\n')
    _git(repository, "add", ".")
    (repository / "other/main.tf").unlink()
    assert autofix.fix_paths(repository, (str(repository / "child/variables.tf"),), staged=staged) == ()


@pytest.mark.parametrize("name", ["terragrunt.hcl", "main.tofu", "main.tfcomponent.hcl"])
def test_callers_of_other_tools_keep_the_default(repository: Path, name: str) -> None:
    (repository / name).write_text("")
    assert autofix.fix_paths(repository, (str(repository / "child/variables.tf"),), staged=True) == ()


def test_an_ignored_link_in_the_module_raises_nothing(repository: Path) -> None:
    (repository / ".gitignore").write_text("x.tf\n")
    (repository / "child/x.tf").symlink_to(repository / "main.tf")
    _git(repository, "add", ".")
    assert autofix.fix_paths(repository, (str(repository / "child/variables.tf"),), staged=True) == ()


def test_a_partly_staged_declaration_stays(repository: Path) -> None:
    path = repository / "child/variables.tf"
    path.write_text(f"{_DECLARATION}\nlocals {{}}\n")
    assert autofix.fix_paths(repository, (str(path),), staged=True) == ()


def test_an_unreadable_module_graph_stops_nothing(repository: Path) -> None:
    (repository / "broken").mkdir()
    (repository / "broken/main.tf").write_text('variable "open" {\n')
    _git(repository, "add", ".")
    assert autofix.fix_paths(repository, (str(repository / "child/variables.tf"),), staged=True) == ()


def test_an_excluded_rule_changes_nothing(repository: Path) -> None:
    policy = Policy.from_manifest(
        repository,
        manifest.Manifest(manifest.adopted_version(), (), ".", ".", excluded_rules=(_RULE,)),
    )
    assert autofix.fix_paths(repository, (str(repository / "child/variables.tf"),), policy=policy, staged=True) == ()


def test_a_declaration_loses_its_default_after_it_moved(repository: Path) -> None:
    (repository / "child/variables.tf").write_text('variable "name" {\n  type = string\n}\n')
    (repository / "child/main.tf").write_text(_DECLARATION)
    (repository / "main.tf").write_text(_CALLER.replace("size   = 1", 'name = "a"\n  size = 1'))
    _git(repository, "add", ".")
    paths = [str(repository / "child" / name) for name in ("main.tf", "variables.tf")]
    autofix.fix_paths(repository, paths, staged=True)
    assert _child(repository) == {
        "main.tf": "",
        "variables.tf": f'variable "name" {{\n  type = string\n}}\n\n{_REQUIRED}',
    }


def test_baseline_fix_removes_the_accepted_finding(
    accepted_repository: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ledger = accepted_repository / _LEDGER
    assert len(baseline.load(ledger)) == 2
    assert cli_main(["--root", str(accepted_repository), "baseline", "fix", "--rule", _RULE, "child"]) == 0
    assert "Fixed 1 file(s) and removed 1 accepted diagnostic(s)." in capsys.readouterr().out
    assert _child(accepted_repository) == {"variables.tf": f"{_OPTIONAL}\n{_REQUIRED}"}
    assert len(baseline.load(ledger)) == 1


def test_baseline_fix_needs_committed_files(accepted_repository: Path, capsys: pytest.CaptureFixture[str]) -> None:
    with (accepted_repository / "child/variables.tf").open("a") as file:
        file.write("\n")
    edited = _child(accepted_repository)
    assert cli_main(["--root", str(accepted_repository), "baseline", "fix", "--rule", _RULE, "child"]) == 2
    assert "commit or undo these changes first: child/variables.tf" in capsys.readouterr().err
    assert _child(accepted_repository) == edited
