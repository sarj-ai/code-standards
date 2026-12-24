from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING

import pytest

from sarj_standards.libs.adoption import doctor
from sarj_standards.libs.adoption.manifest import Manifest, load
from sarj_standards.libs.linting import needed_tools
from sarj_standards.libs.linting.guard_history import UndownloadedHistory, undownloaded_history
from sarj_standards.libs.linting.iac_guard_contracts import CONTRACT_PATH, CoreIAC


if TYPE_CHECKING:
    from pathlib import Path


_GUARDED = """variable "approved" {
  type = bool
}
resource "terraform_data" "protected" {
  lifecycle {
    precondition {
      condition = var.approved
      error_message = "Ownership approval is required."
    }
  }
}
"""
_GREW = 'variable "region" {\n  type = string\n}\n'
_FINDING = "doctor.git.undownloaded-guard-history"


def _git(root: Path, *arguments: str) -> None:
    identity = ("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "-c", "commit.gpgsign=false")
    subprocess.run(("git", *identity, *arguments), cwd=root, check=True, capture_output=True)


def _commit(root: Path, **sources: str) -> None:
    for name, source in sources.items():
        (root / f"{name}.tf").write_text(source)
    _git(root, "add", "--all")
    _git(root, "commit", "-qm", "change")


def _published(tmp_path: Path) -> Path:
    origin = tmp_path / "origin"
    origin.mkdir()
    _git(origin, "init", "-q", "--initial-branch=main")
    _git(origin, "config", "uploadpack.allowFilter", "true")
    _git(origin, "config", "uploadpack.allowAnySHA1InWant", "true")
    _commit(origin, main=_GUARDED)
    revision = subprocess.run(
        ("git", "rev-parse", "HEAD"), cwd=origin, check=True, capture_output=True, text=True
    ).stdout.strip()
    contracts = CoreIAC(origin).initialize(["main.tf"], original_revision=revision)
    (origin / CONTRACT_PATH).write_text(contracts)
    (origin / ".sarj-standards.toml").write_text(
        Manifest(
            version="9.4.6", configs=(), python_dest=".", typescript_dest=".", terraform_guard_contracts=CONTRACT_PATH
        ).render()
    )
    _commit(origin)
    return origin


def _clone(origin: Path, *options: str) -> Path:
    clone = origin.parent / "clone"
    _git(origin.parent, "clone", "-q", *options, origin.as_uri(), str(clone))
    return clone


def _undownloaded(clone: Path) -> UndownloadedHistory | None:
    return undownloaded_history(clone, load(clone), staged=True)


def _grown_partial_clone(tmp_path: Path) -> Path:
    origin = _published(tmp_path)
    _commit(origin, main=_GUARDED + _GREW)
    return _clone(origin, "--filter=blob:none")


def test_the_named_command_downloads_what_a_partial_clone_lacks(tmp_path: Path) -> None:
    clone = _grown_partial_clone(tmp_path)
    with pytest.raises(ValueError, match="missing"):
        CoreIAC(clone).prepare()

    history = _undownloaded(clone)

    assert history is not None
    assert history.count == 1
    subprocess.run(("sh", "-c", history.download), cwd=clone, check=True)
    assert _undownloaded(clone) is None
    assert CoreIAC(clone).prepare() is not None


def test_local_commits_do_not_break_the_command(tmp_path: Path) -> None:
    clone = _grown_partial_clone(tmp_path)
    _commit(clone, local='variable "local" {\n  type = string\n}\n')
    _commit(clone, local='variable "local" {\n  type = number\n}\n')
    history = _undownloaded(clone)

    assert history is not None
    subprocess.run(("sh", "-c", history.download), cwd=clone, check=True)
    assert CoreIAC(clone).prepare() is not None


def test_a_commit_and_a_waiting_check_both_say_that_nothing_was_judged(tmp_path: Path) -> None:
    clone = _grown_partial_clone(tmp_path)

    (finding,) = (item for item in doctor.diagnose_adoption_health(clone) if item.id == _FINDING)
    missing = needed_tools.missing_tools_text(needed_tools.missing_tools(clone, [], trusted=False, typescript=False))

    assert finding.level is doctor.Level.DRIFT
    assert "your code was not judged" in finding.detail
    assert finding.remediation is not None
    assert "git fetch" in finding.remediation
    assert "missing in this partial Git clone: older Terraform file versions" in missing


@pytest.mark.parametrize("options", [(), ("--filter=blob:none",)], ids=["full", "partial"])
def test_a_removed_guard_is_still_a_code_problem(tmp_path: Path, options: tuple[str, ...]) -> None:
    clone = _clone(_published(tmp_path), *options)
    (clone / "main.tf").write_text(_GUARDED.replace("var.approved", "true"))
    _git(clone, "add", "--all")

    assert _undownloaded(clone) is None
    with pytest.raises(ValueError, match="new or changed Terraform guard contract"):
        CoreIAC(clone, staged=True).prepare()


def test_a_removed_guard_is_reported_after_the_download(tmp_path: Path) -> None:
    clone = _grown_partial_clone(tmp_path)
    (clone / "main.tf").write_text(_GUARDED.replace("var.approved", "true") + _GREW)
    _git(clone, "add", "--all")
    history = _undownloaded(clone)

    assert history is not None
    subprocess.run(("sh", "-c", history.download), cwd=clone, check=True)
    assert _undownloaded(clone) is None
    with pytest.raises(ValueError, match="new or changed Terraform guard contract"):
        CoreIAC(clone, staged=True).prepare()


def test_a_partial_clone_that_has_what_the_guards_need_is_silent(tmp_path: Path) -> None:
    origin = _published(tmp_path)
    _commit(origin, other='variable "other" {\n  type = string\n}\n')
    _commit(origin, other='variable "other" {\n  type = number\n}\n')

    assert _undownloaded(_clone(origin, "--filter=blob:none")) is None
