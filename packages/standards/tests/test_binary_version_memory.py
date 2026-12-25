from __future__ import annotations

from dataclasses import dataclass, field
import os
from pathlib import Path
import subprocess
import sys
from typing import TYPE_CHECKING

import pytest

from sarj_standards.libs.linting import devops_tools
from sarj_standards.libs.linting.devops_tools import TOOLS, NativeToolError, checked_tool
from sarj_standards.libs.linting.external import LocalProcessExecutor, ProcessOutput


if TYPE_CHECKING:
    from sarj_standards.libs.linting.process import ProcessRequest


_NATIVE = b"\x7fELF"
_WORKTREES_THAT_OVERFLOW_THE_FOLDER_CACHE = 140

pytestmark = [
    pytest.mark.skipif(sys.platform == "win32", reason="POSIX executable mode semantics"),
    pytest.mark.usefixtures("cache_folder"),
]


@dataclass(slots=True)
class _Terraform:
    binary: Path
    answer: str = f"Terraform v{TOOLS['terraform'].version}\non linux_amd64\n"
    hangs: bool = False
    asked: list[Path] = field(default_factory=list[Path])

    def run(self, request: ProcessRequest) -> ProcessOutput:
        assert request.argv == (str(self.binary), "version")
        self.asked.append(request.cwd)
        if self.hangs:
            raise subprocess.TimeoutExpired(request.argv, request.timeout_seconds)
        return ProcessOutput(0, self.answer, "")


def _worktree(tmp_path: Path, name: str) -> Path:
    root = tmp_path / "worktrees" / name
    root.mkdir(parents=True)
    return root


def _install(binary: Path, content: bytes = _NATIVE) -> None:
    binary.parent.mkdir(parents=True, exist_ok=True)
    staged = binary.with_name("staged")
    staged.write_bytes(content)
    staged.chmod(0o755)
    staged.replace(binary)


def _terraform_at(folder: Path, monkeypatch: pytest.MonkeyPatch, content: bytes = _NATIVE) -> _Terraform:
    binary = folder.resolve() / "terraform"
    _install(binary, content)
    fake = _Terraform(binary)

    def run(_executor: LocalProcessExecutor, request: ProcessRequest) -> ProcessOutput:
        return fake.run(request)

    monkeypatch.setenv("PATH", str(folder))
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- observe version queries across cold and warm calls.
        LocalProcessExecutor, "run", run
    )
    return fake


@pytest.fixture
def cache_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "cache"
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- re-enable the persistent cache that conftest turns off.
        devops_tools, "_DISK_CACHE_ENABLED", True
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- keep the persistent cache inside the test folder.
        devops_tools, "_DISK_CACHE_PATH", folder / "tool-attestations-v1.json"
    )
    return folder


@pytest.fixture
def pinned(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> _Terraform:
    return _terraform_at(tmp_path / "installs" / "terraform" / TOOLS["terraform"].version, monkeypatch)


def test_a_new_worktree_passes_while_the_version_query_would_hang(tmp_path: Path, pinned: _Terraform) -> None:
    checked_tool("terraform", root=_worktree(tmp_path, "first"))
    pinned.hangs = True

    second = checked_tool("terraform", root=_worktree(tmp_path, "second"))

    assert second.executable == pinned.binary
    assert len(pinned.asked) == 1


def test_many_worktrees_do_not_push_the_answer_out(tmp_path: Path, pinned: _Terraform) -> None:
    for number in range(_WORKTREES_THAT_OVERFLOW_THE_FOLDER_CACHE):
        checked_tool("terraform", root=_worktree(tmp_path, str(number)))

    checked_tool("terraform", root=tmp_path / "worktrees" / "0")

    assert len(pinned.asked) == 1


def test_a_replaced_binary_is_asked_and_refused(tmp_path: Path, pinned: _Terraform) -> None:
    checked_tool("terraform", root=_worktree(tmp_path, "first"))
    _install(pinned.binary, _NATIVE + b"another build")
    pinned.answer = "Terraform v1.0.0\n"

    for name in ("second", "third"):
        with pytest.raises(NativeToolError, match=r"terraform 1\.0\.0 is installed"):
            checked_tool("terraform", root=_worktree(tmp_path, name))

    assert len(pinned.asked) == 3


def test_a_binary_overwritten_with_the_same_size_and_time_is_asked_again(tmp_path: Path, pinned: _Terraform) -> None:
    checked_tool("terraform", root=_worktree(tmp_path, "first"))
    before = pinned.binary.stat()
    pinned.binary.write_bytes(_NATIVE)
    os.utime(pinned.binary, ns=(before.st_atime_ns, before.st_mtime_ns))
    assert pinned.binary.stat().st_mtime_ns == before.st_mtime_ns
    pinned.answer = "Terraform v1.0.0\n"

    with pytest.raises(NativeToolError, match=r"terraform 1\.0\.0 is installed"):
        checked_tool("terraform", root=_worktree(tmp_path, "second"))


def test_a_binary_beside_python_is_asked_in_every_worktree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = tmp_path / "venv" / "bin"
    terraform = _terraform_at(folder, monkeypatch)
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- the lookup beside the running Python is the behavior under test.
        sys, "executable", str(folder / "python")
    )

    checked_tool("terraform", root=_worktree(tmp_path, "first"))
    checked_tool("terraform", root=_worktree(tmp_path, "second"))

    assert len(terraform.asked) == 2


def test_a_query_that_never_answered_is_not_remembered(tmp_path: Path, pinned: _Terraform) -> None:
    pinned.hangs = True

    for name in ("first", "second"):
        with pytest.raises(NativeToolError, match="terraform query timed out"):
            checked_tool("terraform", root=_worktree(tmp_path, name))

    assert len(pinned.asked) == 2


@pytest.mark.parametrize(
    ("folder", "content"),
    [
        pytest.param("bin", _NATIVE, id="a folder that names no version"),
        pytest.param("installs/terraform/1.0.0", _NATIVE, id="another version's folder"),
        pytest.param(f"installs/terraform/{TOOLS['terraform'].version}", b"#!/bin/sh\n", id="a wrapper script"),
    ],
)
def test_a_binary_that_can_change_its_answer_is_asked_in_every_worktree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, folder: str, content: bytes
) -> None:
    terraform = _terraform_at(tmp_path / folder, monkeypatch, content)

    for name in ("first", "second"):
        checked_tool("terraform", root=_worktree(tmp_path, name))

    assert len(terraform.asked) == 2


@pytest.mark.parametrize("damage", ["{broken", "[]", '{"schemaVersion": 1, "entries": {"x": 1}}'])
def test_a_damaged_memory_asks_again(tmp_path: Path, pinned: _Terraform, cache_folder: Path, damage: str) -> None:
    checked_tool("terraform", root=_worktree(tmp_path, "first"))
    (cache_folder / "tool-binary-versions-v1.json").write_text(damage, encoding="utf-8")

    checked_tool("terraform", root=_worktree(tmp_path, "second"))

    assert len(pinned.asked) == 2
