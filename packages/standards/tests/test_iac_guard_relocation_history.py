from __future__ import annotations

import subprocess
import sys
from typing import TYPE_CHECKING

from sarj_iac_lint.guard_contracts import GuardContracts

from sarj_standards.libs.adoption.manifest import Manifest
from sarj_standards.libs.linting.iac_guard_contracts import CONTRACT_PATH, CoreIAC
from sarj_standards.libs.staged_git import isolated_environment


if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    import pytest
    from sarj_iac_lint.guard_contracts import GuardContract


_INPUT = """variable "approved" {
  type = bool
  default = false
}
"""
_VALIDATED = """variable "replicas" {
  type = number
  validation {
    condition     = var.replicas > 0
    error_message = "Require a positive replica count."
  }
}
"""


def _git(root: Path, *arguments: str) -> str:
    return subprocess.run(
        [
            "git",
            "-c",
            "user.name=Fixture",
            "-c",
            "user.email=fixture@example.invalid",
            "-c",
            f"core.hooksPath={root / '.git' / 'hooks'}",
            "-c",
            "commit.gpgsign=false",
            "-c",
            "core.autocrlf=false",
            *arguments,
        ],
        cwd=root,
        env=isolated_environment(),
        capture_output=True,
        text=True,
        check=True,
        timeout=10,
    ).stdout.strip()


def _commit(root: Path, message: str) -> None:
    _git(root, "add", "--all")
    _git(root, "commit", "--quiet", "-m", message)


def _adopt(root: Path, source: str) -> None:
    _git(root, "init", "--quiet", "--template=", "--initial-branch=main")
    (root / "main.tf").write_text(source)
    _commit(root, "Original guards")
    revision = _git(root, "rev-parse", "HEAD")
    manifest = CoreIAC(root).initialize(["main.tf"], original_revision=revision)
    (root / CONTRACT_PATH).write_text(manifest, newline="\n")
    (root / ".sarj-standards.toml").write_text(
        Manifest(
            version="9.4.6", configs=(), python_dest=".", typescript_dest=".", terraform_guard_contracts=CONTRACT_PATH
        ).render()
    )
    _commit(root, "Adopt guard contracts")


def _retired_after_long_history(tmp_path: Path) -> None:
    _adopt(tmp_path, _VALIDATED)
    for step in range(25):
        (tmp_path / "inputs.tf").write_text(f'variable "filler_{step}" {{\n  type = string\n}}\n')
        _commit(tmp_path, f"Add older inputs revision {step}")
    (tmp_path / "inputs.tf").write_text((tmp_path / "inputs.tf").read_text() + "\n" + _VALIDATED)
    (tmp_path / "main.tf").unlink()
    _commit(tmp_path, "Move guarded variable into inputs.tf")
    (tmp_path / "inputs.tf").write_text('variable "filler_24" {\n  type = string\n}\n' + _INPUT)
    _commit(tmp_path, "Retire moved guard from inputs.tf")


def test_retired_after_move_stops_at_newest_matching_history_and_reuses_relocations(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _retired_after_long_history(tmp_path)
    fetched_blobs: list[tuple[str, ...]] = []
    evidence_calls: list[str] = []
    original_blobs = CoreIAC._blobs  # pyright: ignore[reportPrivateUsage]  # ruff: ignore[private-member-access] -- verify history inspection stops at the newest matching version.
    original_evidence = CoreIAC._removal_evidence  # pyright: ignore[reportPrivateUsage]  # ruff: ignore[private-member-access] -- verify relocation steps are cached across follow and retirement checks.

    def counting_blobs(self: CoreIAC, names: Sequence[str]) -> tuple[str, ...]:
        fetched_blobs.append(tuple(names))
        return original_blobs(self, names)

    def counting_evidence(self: CoreIAC, entry: GuardContract) -> object:
        evidence_calls.append(f"{entry.path}:{'.'.join(entry.owner)}")
        return original_evidence(self, entry)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- count historical blob fetches during relocation proof.
        CoreIAC, "_blobs", counting_blobs
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- count removal-evidence scans across follow and retired-after-move.
        CoreIAC, "_removal_evidence", counting_evidence
    )

    assert CoreIAC(tmp_path).prepare() == GuardContracts(tmp_path, frozenset())
    assert evidence_calls == ["main.tf:variable.replicas", "inputs.tf:variable.replicas"]
    history_blob_count = sum(len(batch) for batch in fetched_blobs if all(":" not in name for name in batch))
    assert history_blob_count <= 12


def test_removal_evidence_preserves_unicode_escaped_hcl_labels(tmp_path: Path) -> None:
    escaped = (
        'variable "r\\u0065plicas" {\n'
        "  type = number\n"
        "  validation {\n"
        "    condition     = var.replicas > 0\n"
        '    error_message = "Require a positive replica count."\n'
        "  }\n"
        "}\n"
    )
    _adopt(tmp_path, _VALIDATED)
    (tmp_path / "inputs.tf").write_text(escaped)
    (tmp_path / "main.tf").unlink()
    _commit(tmp_path, "Move variable with unicode-escaped label")
    (tmp_path / "inputs.tf").write_text(_INPUT)
    _commit(tmp_path, "Retire escaped guard")

    assert CoreIAC(tmp_path).prepare() == GuardContracts(tmp_path, frozenset())


def test_guard_contracts_import_keeps_iac_rule_registry_lazy() -> None:
    probe = (
        "import sys; import sarj_iac_lint.guard_contracts; assert 'sarj_iac_lint.rules._registry' not in sys.modules"
    )
    completed = subprocess.run([sys.executable, "-c", probe], check=False, capture_output=True, text=True, timeout=15)
    assert completed.returncode == 0, completed.stderr
