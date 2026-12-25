from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING

import pytest

from sarj_standards.api import Standards
from sarj_standards.cli import main as cli
from sarj_standards.libs.adoption.manifest import Manifest, load
from sarj_standards.libs.diagnostics.unfinished import unfinished_steps_text
from sarj_standards.libs.linting import autofix, needed_tools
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


@pytest.fixture
def guarded_repo(tmp_path: Path) -> Path:
    root = tmp_path / "guarded"
    root.mkdir()
    (root / "source.py").write_text("value = 1\n")
    (root / "pyproject.toml").write_text('[project]\nname = "fixture"\nversion = "0.0.0"\nrequires-python = ">=3.14"\n')
    _git(root, "init", "-q")
    _commit(root, main=_GUARDED)
    assert cli.main(["--root", str(root), "setup", "--no-install"]) == 0
    revision = subprocess.run(
        ("git", "rev-parse", "HEAD"), cwd=root, check=True, capture_output=True, text=True
    ).stdout.strip()
    (root / CONTRACT_PATH).write_text(CoreIAC(root).initialize(["main.tf"], original_revision=revision))
    adoption = root / ".sarj-standards.toml"
    adoption.write_text(f'{adoption.read_text()}\n[iac.no-terraform-guard-blocks]\ncontracts = "{CONTRACT_PATH}"\n')
    _commit(root)
    return root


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


def test_a_check_keeps_its_findings_and_names_the_download(tmp_path: Path) -> None:
    clone = _grown_partial_clone(tmp_path)
    (clone / "pyproject.toml").write_text(
        '[project]\nname = "fixture"\nversion = "0.0.0"\nrequires-python = ">=3.14"\n'
    )
    (clone / "bad.py").write_text("from __future__ import annotations\n")
    _git(clone, "add", "--all")

    report = Standards(clone).analyze(["bad.py"], staged=True)

    assert report.exit_code == 2
    assert "SARJ714" in {item.code for tool in report.tools for item in tool.diagnostics}
    text = unfinished_steps_text(report)
    assert "Terraform guards were not judged" in text
    subprocess.run(("sh", "-c", text.splitlines()[-1]), cwd=clone, check=True)
    repaired = Standards(clone).analyze(["bad.py"], staged=True)
    assert "guard-contract-failure" not in {issue.kind for issue in repaired.issues}
    assert "Terraform guards" not in unfinished_steps_text(repaired)


def test_a_terraform_commit_names_the_download_instead_of_failing_its_fixes(tmp_path: Path) -> None:
    clone = _grown_partial_clone(tmp_path)
    before = (clone / "main.tf").read_bytes()

    with pytest.raises(ValueError, match=r"missing.*\nthe Terraform guards were not judged") as stopped:
        autofix.run(clone, [str(clone / "main.tf")], trusted=False, typescript=False)

    assert (clone / "main.tf").read_bytes() == before
    subprocess.run(("sh", "-c", str(stopped.value).splitlines()[-1]), cwd=clone, check=True)
    assert autofix.run(clone, [str(clone / "main.tf")], trusted=False, typescript=False).status == 0
    (clone / "main.tf").write_text(_GUARDED.replace("var.approved", "true") + _GREW)
    with pytest.raises(ValueError, match="new or changed Terraform guard contract"):
        autofix.run(clone, [str(clone / "main.tf")], trusted=False, typescript=False)


def test_a_waiting_check_lists_the_download(tmp_path: Path) -> None:
    clone = _grown_partial_clone(tmp_path)

    missing = needed_tools.missing_tools_text(needed_tools.missing_tools(clone, [], trusted=False, typescript=False))

    assert "missing in this partial Git clone: older Terraform file versions" in missing
    assert "git fetch" in missing


def test_the_command_works_from_a_folder_and_with_unusual_log_settings(tmp_path: Path) -> None:
    clone = _grown_partial_clone(tmp_path)
    folder = clone / "docs"
    folder.mkdir()
    _git(clone, "config", "log.showRoot", "false")
    _git(clone, "config", "log.diffMerges", "off")
    history = _undownloaded(clone)

    assert history is not None
    subprocess.run(("sh", "-c", history.download), cwd=folder, check=True)
    assert CoreIAC(clone).prepare() is not None


def test_the_command_fetches_nothing_when_nothing_is_missing(tmp_path: Path) -> None:
    clone = _grown_partial_clone(tmp_path)
    history = _undownloaded(clone)
    assert history is not None
    subprocess.run(("sh", "-c", history.download), cwd=clone, check=True)
    _git(clone, "remote", "set-url", "origin", (tmp_path / "gone").as_uri())

    subprocess.run(("sh", "-c", history.download), cwd=clone, check=True)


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


def _with_a_changed_manifest(tmp_path: Path) -> Path:
    clone = _clone(_published(tmp_path))
    manifest = clone / CONTRACT_PATH
    manifest.write_text(manifest.read_text().replace("protected", "renamed"))
    _git(clone, "add", "--all")
    return clone


def _restore_command(text: str) -> str:
    return text[text.index("git restore") :].splitlines()[0]


def _restored_as_advised(clone: Path) -> bool:
    folder = clone / "docs"
    folder.mkdir()
    with pytest.raises(ValueError, match="immutable guard contract manifest was changed") as stopped:
        CoreIAC(clone, staged=True).prepare()
    subprocess.run(("sh", "-c", _restore_command(str(stopped.value))), cwd=folder, check=True)
    return CoreIAC(clone, staged=True).prepare() is not None


def test_a_changed_manifest_names_the_command_that_restores_it(tmp_path: Path) -> None:
    assert _restored_as_advised(_with_a_changed_manifest(tmp_path))


def test_the_command_also_restores_a_manifest_changed_in_an_earlier_commit(tmp_path: Path) -> None:
    clone = _with_a_changed_manifest(tmp_path)
    _commit(clone)

    assert _restored_as_advised(clone)


def test_a_partial_clone_keeps_the_restore_command_on_its_own_line(tmp_path: Path) -> None:
    clone = _grown_partial_clone(tmp_path)
    manifest = clone / CONTRACT_PATH
    original = manifest.read_text()
    manifest.write_text(original.replace("protected", "renamed"))
    _git(clone, "add", "--all")

    with pytest.raises(ValueError, match="guards were not judged") as stopped:
        autofix.run(clone, [str(clone / "main.tf")], trusted=False, typescript=False, staged=True)

    subprocess.run(("sh", "-c", _restore_command(str(stopped.value))), cwd=clone, check=True)
    assert manifest.read_text() == original


def test_a_manifest_changed_on_a_merged_branch_gets_no_command_that_cannot_help(tmp_path: Path) -> None:
    origin = _published(tmp_path)
    _git(origin, "switch", "-q", "-c", "side")
    manifest = origin / CONTRACT_PATH
    manifest.write_text(manifest.read_text() + "\n")
    _commit(origin)
    _git(origin, "switch", "-q", "--orphan", "target")
    (origin / "readme.txt").write_text("target\n")
    _commit(origin)
    _git(origin, "merge", "-q", "--no-ff", "--allow-unrelated-histories", "-m", "promote", "side")

    with pytest.raises(ValueError, match="changed on the merged branch") as stopped:
        CoreIAC(origin).prepare()

    assert "git restore" not in str(stopped.value)


def test_a_failed_git_query_stops_a_terraform_commit_without_a_traceback(
    guarded_repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def unanswered(_self: CoreIAC) -> None:
        raise subprocess.TimeoutExpired(("git", "log"), 10)

    (guarded_repo / "main.tf").write_text(_GUARDED + _GREW)
    (guarded_repo / "requirements-pending.in").write_text("pytz==2026.1\n")
    _git(guarded_repo, "add", "--all")
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- a Git query that never answers cannot be produced in a small repository.
        CoreIAC, "prepare", unanswered
    )
    capsys.readouterr()

    assert cli.main(["--root", str(guarded_repo), "check", "--staged", "--fix"]) == 2

    output = capsys.readouterr()
    assert "LIB008" in output.out
    assert "cannot apply safe fixes: Command" in output.err


def test_a_removed_guard_needs_no_manifest_change(tmp_path: Path) -> None:
    clone = _clone(_published(tmp_path))
    (clone / "main.tf").write_text('variable "approved" {\n  type = bool\n}\n')
    _git(clone, "add", "--all")

    assert CoreIAC(clone, staged=True).prepare() is not None


@pytest.mark.parametrize("planted", [False, True])
def test_a_terraform_commit_with_a_changed_manifest_hides_no_finding(
    guarded_repo: Path, capsys: pytest.CaptureFixture[str], *, planted: bool
) -> None:
    root = guarded_repo
    manifest = root / CONTRACT_PATH
    manifest.write_text(manifest.read_text().replace("protected", "renamed"))
    (root / "main.tf").write_text(_GUARDED + _GREW)
    (root / "requirements-pending.in").write_text("pytz==2026.1\n" if planted else "packaging==26.3\n")
    _git(root, "add", "--all")
    capsys.readouterr()

    assert cli.main(["--root", str(root), "check", "--staged", "--fix"]) == 2

    output = capsys.readouterr()
    assert ("LIB008" in output.out) is planted
    assert "cannot apply safe fixes: immutable guard contract manifest was changed" in output.err
    assert "SARJ222" in output.out
    assert "SARJ222 findings above may include guards that are already accepted" in output.out
    subprocess.run(("sh", "-c", _restore_command(output.err)), cwd=root, check=True)
    repaired = _checked(root, capsys)
    assert "immutable guard" not in repaired
    assert "SARJ222" not in repaired


def _checked(root: Path, capsys: pytest.CaptureFixture[str]) -> str:
    cli.main(["--root", str(root), "check", "--staged", "--fix"])
    output = capsys.readouterr()
    return output.out + output.err


@pytest.mark.parametrize(
    "arguments",
    [
        pytest.param(("--format", "json"), id="json"),
        pytest.param(("--rule", "iac:canonical-terraform-declarations"), id="one-rule"),
    ],
)
def test_other_runs_with_a_changed_manifest_still_fail(guarded_repo: Path, arguments: tuple[str, ...]) -> None:
    root = guarded_repo
    manifest = root / CONTRACT_PATH
    manifest.write_text(manifest.read_text().replace("protected", "renamed"))
    (root / "main.tf").write_text(_GUARDED + _GREW)
    _git(root, "add", "--all")

    assert cli.main(["--root", str(root), "check", "--staged", "--fix", *arguments]) == 2
