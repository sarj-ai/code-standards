from __future__ import annotations

from dataclasses import dataclass, field, replace
import os
from pathlib import Path
import subprocess
import sys
from typing import TYPE_CHECKING

import pytest

from sarj_standards.libs.adoption import devops, manifest
from sarj_standards.libs.adoption.doctor import Level
from sarj_standards.libs.linting import devops_tools
from sarj_standards.libs.linting.devops_tools import TOOLS, NativeToolError, checked_tool
from sarj_standards.libs.linting.external import LocalProcessExecutor, ProcessOutput


if TYPE_CHECKING:
    from sarj_standards.libs.adoption.doctor import Finding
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


@dataclass(slots=True)
class _Tflint:
    answer: str = f"TFLint version {TOOLS['tflint'].version}\n"
    hangs: bool = False
    asked: list[Path] = field(default_factory=list[Path])

    def run(self, request: ProcessRequest) -> ProcessOutput:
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


@pytest.fixture
def pinned_tflint(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> _Tflint:
    binary = (tmp_path / "installs" / "tflint" / TOOLS["tflint"].version).resolve() / "tflint"
    _install(binary)
    fake = _Tflint()

    def run(_executor: LocalProcessExecutor, request: ProcessRequest) -> ProcessOutput:
        return fake.run(request)

    monkeypatch.setenv("PATH", str(binary.parent))
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- observe version queries across cold and warm calls.
        LocalProcessExecutor, "run", run
    )
    return fake


def test_tflint_is_not_asked_again_in_a_new_worktree(tmp_path: Path, pinned_tflint: _Tflint) -> None:
    checked_tool("tflint", root=_worktree(tmp_path, "first"))
    pinned_tflint.hangs = True

    checked_tool("tflint", root=_worktree(tmp_path, "second"))

    assert len(pinned_tflint.asked) == 1


def test_tflint_is_asked_again_when_the_packaged_version_config_changes(
    tmp_path: Path, pinned_tflint: _Tflint, monkeypatch: pytest.MonkeyPatch
) -> None:
    packaged = tmp_path / "configs"
    packaged.mkdir()
    config = packaged / "tflint.version.hcl"
    monkeypatch.setattr(devops_tools, "CONFIGS_DIR", packaged)  # sarj-noqa: SARJ445 -- stand in for another release.
    tool = replace(TOOLS["tflint"], version_args=("--version", "--config", str(config)))
    monkeypatch.setattr(devops_tools, "TOOLS", {"tflint": tool})  # sarj-noqa: SARJ445 -- stand in for another release.
    for number, text in enumerate(("first", "first", "second")):
        config.write_text(text, encoding="utf-8")
        checked_tool("tflint", root=_worktree(tmp_path, str(number)))

    assert len(pinned_tflint.asked) == 2


def _tflint_finding(root: Path) -> Finding:
    source = root / "main.tf"
    source.write_text('output "example" { value = "public" }\n', encoding="utf-8")
    adopted = manifest.Manifest(manifest.adopted_version(), (), ".", ".")
    (root / manifest.MANIFEST_NAME).write_text(adopted.render(), encoding="utf-8")
    [finding] = [item for item in devops.health_findings(root, (source,)) if item.where == "tflint"]
    return finding


def test_doctor_blocks_on_a_silent_tool_without_calling_it_missing(tmp_path: Path, pinned_tflint: _Tflint) -> None:
    pinned_tflint.hangs = True

    finding = _tflint_finding(tmp_path)

    assert finding.level is Level.DRIFT
    assert (
        finding.detail
        == "tflint query timed out after 5.0 seconds, so its version is unknown and your code was not judged"
    )
    assert finding.remediation is not None
    assert "repeat the command once" in finding.remediation
    assert "setup" not in finding.remediation


def test_doctor_still_asks_for_setup_when_another_version_answers(tmp_path: Path, pinned_tflint: _Tflint) -> None:
    pinned_tflint.answer = "TFLint version 0.1.0\n"

    finding = _tflint_finding(tmp_path)

    assert finding.level is Level.DRIFT
    assert finding.detail.startswith(f"tflint 0.1.0 is installed; exact version {TOOLS['tflint'].version} is required")
    assert finding.remediation is not None
    assert "code-standards setup" in finding.remediation
