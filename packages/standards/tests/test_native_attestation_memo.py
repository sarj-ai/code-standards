from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
import contextvars
from dataclasses import dataclass, field
import errno
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
from types import MappingProxyType, SimpleNamespace

import pytest

from sarj_standards.libs.linting import devops_tools, shell_ast
from sarj_standards.libs.linting.devops_tools import NativeToolError, NativeToolMissingError, checked_tool
from sarj_standards.libs.linting.external import LocalProcessExecutor, ProcessOutput
from sarj_standards.libs.linting.process import (
    ProcessCancelledError,
    ProcessRequest,
    initialize_process_cancellation,
    raise_if_cancelled,
)


pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="the tool fixtures rely on POSIX paths and symlinks")

_INSTALLATION = "installs/aqua-mvdan-sh/3.14.1"
_SHELL_TREE = '{"Type":"File","Stmts":[]}'


@dataclass(slots=True)
class _FakeTools:
    responders: dict[Path, Callable[[ProcessRequest], ProcessOutput]] = field(
        default_factory=dict[Path, Callable[[ProcessRequest], ProcessOutput]]
    )
    probes: dict[Path, int] = field(default_factory=dict[Path, int])
    probing: threading.Event = field(default_factory=threading.Event)
    lock: threading.Lock = field(default_factory=threading.Lock)

    def install(self, path: Path, respond: Callable[[ProcessRequest], ProcessOutput], *, mode: int = 0o755) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        staged = path.with_name(f"{path.name}.staged")
        staged.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
        staged.chmod(mode)
        staged.replace(path)
        resolved = path.resolve()
        self.responders[resolved] = respond
        return resolved

    def count(self, path: Path) -> int:
        return self.probes.get(path.resolve(), 0)

    def answer(self, request: ProcessRequest) -> ProcessOutput | None:
        executable = (request.cwd / request.argv[0]).resolve()
        respond = self.responders.get(executable)
        if respond is None:
            return None
        if not os.access(executable, os.X_OK):
            raise PermissionError(errno.EACCES, "Permission denied", str(executable))
        if "--to-json" in request.argv:
            return ProcessOutput(0, _SHELL_TREE, "")
        with self.lock:
            self.probes[executable] = self.probes.get(executable, 0) + 1
        self.probing.set()
        return respond(request)


@pytest.fixture
def fake_tools(monkeypatch: pytest.MonkeyPatch) -> _FakeTools:
    tools = _FakeTools()
    native_run = LocalProcessExecutor.run

    def run(executor: LocalProcessExecutor, request: ProcessRequest) -> ProcessOutput:
        output = tools.answer(request)
        return native_run(executor, request) if output is None else output

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- answer fixture executables while every other process stays real.
        LocalProcessExecutor, "run", run
    )
    return tools


def _sleep_unless_cancelled(request: ProcessRequest, seconds: float) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        raise_if_cancelled(request.cancellation)
        time.sleep(0.01)


def _replying(output: str, *, delay: float = 0) -> Callable[[ProcessRequest], ProcessOutput]:
    def respond(request: ProcessRequest) -> ProcessOutput:
        _sleep_unless_cancelled(request, delay)
        return ProcessOutput(0, f"{output}\n", "")

    return respond


def _hanging(request: ProcessRequest) -> ProcessOutput:
    _sleep_unless_cancelled(request, request.timeout_seconds)
    raise subprocess.TimeoutExpired(request.argv, request.timeout_seconds)


def _mise(path: Path, tools: _FakeTools, installation: Path, binary: Path) -> Path:
    lookups = {"where": installation, "which": binary}
    return tools.install(path, lambda request: ProcessOutput(0, f"{lookups[request.argv[4]]}\n", ""))


def _shfmt(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    tools: _FakeTools,
    respond: Callable[[ProcessRequest], ProcessOutput],
    *,
    mode: int = 0o755,
) -> Path:
    installation = tmp_path / _INSTALLATION
    shfmt = tools.install(installation / "bin/shfmt", respond, mode=mode)
    _mise(tmp_path / "tools/mise", tools, installation, shfmt)
    monkeypatch.setenv("PATH", str(tmp_path / "tools"))
    return shfmt


def _hung_shfmt(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tools: _FakeTools) -> Path:
    _bound(monkeypatch, 2)
    return _shfmt(tmp_path, monkeypatch, tools, _hanging)


def _bound(monkeypatch: pytest.MonkeyPatch, seconds: float, name: str = "shfmt") -> None:
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- shorten the owned version deadline so bounded cases stay fast.
        devops_tools, "_VERSION_QUERY_TIMEOUTS", MappingProxyType({name: seconds})
    )


def _failed_parse_seconds(match: str) -> float:
    started = time.monotonic()
    with pytest.raises(shell_ast.ShellParseError, match=match):
        shell_ast.parse_shell("make test")
    return time.monotonic() - started


def _attest_with(cancellation: threading.Event | None, root: Path) -> None:
    initialize_process_cancellation(cancellation)
    checked_tool("shfmt", root=root)


def _attest_then_signal(root: Path, done: threading.Event) -> devops_tools.NativeTool:
    try:
        return checked_tool("shfmt", root=root)
    finally:
        done.set()


def _await_first_probe(tools: _FakeTools) -> None:
    assert tools.probing.wait(10), "the owning caller never started its probe"
    time.sleep(0.3)


def test_mise_installed_shfmt_is_looked_up_and_attested_once_per_process(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_tools: _FakeTools
) -> None:
    shfmt = _shfmt(tmp_path, monkeypatch, fake_tools, _replying("v3.14.1"))
    monkeypatch.chdir(tmp_path)

    assert [shell_ast.parse_shell("make test")["Type"] for _ in range(25)] == ["File"] * 25
    assert [shell_ast.make_shell_parser()("make lint")["Type"] for _ in range(5)] == ["File"] * 5
    assert [fake_tools.count(tmp_path / "tools/mise"), fake_tools.count(shfmt)] == [2, 1]


def test_wrong_version_fails_every_parse(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_tools: _FakeTools
) -> None:
    shfmt = _shfmt(tmp_path, monkeypatch, fake_tools, _replying("v3.13.0"))
    monkeypatch.chdir(tmp_path)

    _failed_parse_seconds(r"shfmt 3\.13\.0 is installed; exact version 3\.14\.1")
    _failed_parse_seconds(r"shfmt 3\.13\.0 is installed; exact version 3\.14\.1")
    assert fake_tools.count(shfmt) == 2


def test_hanging_probe_fails_every_parse_within_its_bound(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_tools: _FakeTools
) -> None:
    shfmt = _shfmt(tmp_path, monkeypatch, fake_tools, _hanging)
    monkeypatch.chdir(tmp_path)
    _bound(monkeypatch, 2)

    assert max(_failed_parse_seconds(r"shfmt query timed out after 2\.0 seconds") for _ in range(2)) < 5
    assert fake_tools.count(shfmt) == 2


def test_attestation_is_not_reused_from_another_working_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_tools: _FakeTools
) -> None:
    root = tmp_path / "with-mise"
    shfmt = fake_tools.install(tmp_path / _INSTALLATION / "bin/shfmt", _replying("v3.14.1"))
    _mise(root / "bin/mise", fake_tools, tmp_path / _INSTALLATION, shfmt)
    (tmp_path / "without-tools").mkdir()
    monkeypatch.setenv("PATH", "bin")
    monkeypatch.chdir(root)
    assert checked_tool("shfmt", root=root).executable == shfmt

    monkeypatch.chdir(tmp_path / "without-tools")
    with pytest.raises(NativeToolMissingError, match=r"shfmt 3\.14\.1 is missing"):
        checked_tool("shfmt", root=root)
    assert fake_tools.count(shfmt) == 1


def test_mise_linked_install_is_attested_on_every_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_tools: _FakeTools
) -> None:
    shfmt = fake_tools.install(tmp_path / "linked/bin/shfmt", _replying("v3.14.1"))
    installation = tmp_path / _INSTALLATION
    installation.parent.mkdir(parents=True)
    installation.symlink_to(shfmt.parent.parent, target_is_directory=True)
    _mise(tmp_path / "tools/mise", fake_tools, installation, installation / "bin/shfmt")
    monkeypatch.setenv("PATH", str(tmp_path / "tools"))

    assert checked_tool("shfmt", root=tmp_path).executable == checked_tool("shfmt", root=tmp_path).executable == shfmt
    assert fake_tools.count(shfmt) == 2


def test_mise_installed_shfmt_that_loses_execute_permission_is_attested_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_tools: _FakeTools
) -> None:
    shfmt = _shfmt(tmp_path, monkeypatch, fake_tools, _replying("v3.14.1"))
    assert checked_tool("shfmt", root=tmp_path).executable == shfmt

    shfmt.chmod(0o644)
    with pytest.raises(PermissionError):
        checked_tool("shfmt", root=tmp_path)
    assert fake_tools.count(shfmt) == 1


@pytest.mark.parametrize("mode", [0o755, 0o111], ids=["readable", "execute-only"])
def test_mise_installed_shfmt_is_cached_whatever_its_read_permission(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_tools: _FakeTools, mode: int
) -> None:
    shfmt = _shfmt(tmp_path, monkeypatch, fake_tools, _replying("v3.14.1"), mode=mode)

    assert checked_tool("shfmt", root=tmp_path).executable == checked_tool("shfmt", root=tmp_path).executable == shfmt
    assert fake_tools.count(shfmt) == 1


def test_attestation_is_not_reused_for_another_probe_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_tools: _FakeTools
) -> None:
    current = tmp_path / "current"
    stale = tmp_path / "stale"
    versions = {current: "v3.14.1", stale: "v3.13.0"}
    shfmt = _shfmt(tmp_path, monkeypatch, fake_tools, lambda request: ProcessOutput(0, versions[request.cwd], ""))
    current.mkdir()
    stale.mkdir()

    assert checked_tool("shfmt", root=current).executable == shfmt
    with pytest.raises(NativeToolError, match=r"shfmt 3\.13\.0 is installed; exact version 3\.14\.1"):
        checked_tool("shfmt", root=stale)
    assert fake_tools.count(shfmt) == 2


def test_concurrent_first_callers_share_one_probe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_tools: _FakeTools
) -> None:
    shfmt = _shfmt(tmp_path, monkeypatch, fake_tools, _replying("v3.14.1", delay=0.5))
    start = threading.Barrier(8, timeout=30)

    def attest(_caller: int) -> Path | None:
        start.wait()
        return checked_tool("shfmt", root=tmp_path).executable

    with ThreadPoolExecutor(max_workers=8) as callers:
        executables = set(callers.map(attest, range(8)))

    assert executables == {shfmt}
    assert fake_tools.count(shfmt) == 1


def test_replaced_executable_is_attested_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_tools: _FakeTools
) -> None:
    shfmt = _shfmt(tmp_path, monkeypatch, fake_tools, _replying("v3.14.1"))
    assert checked_tool("shfmt", root=tmp_path).executable == shfmt
    assert checked_tool("shfmt", root=tmp_path).executable == shfmt

    fake_tools.install(shfmt, _replying("v3.13.0"))
    with pytest.raises(NativeToolError, match=r"shfmt 3\.13\.0 is installed; exact version 3\.14\.1"):
        checked_tool("shfmt", root=tmp_path)
    assert fake_tools.count(shfmt) == 2


def test_callers_waiting_on_a_hung_probe_share_its_single_timeout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_tools: _FakeTools
) -> None:
    shfmt = _hung_shfmt(tmp_path, monkeypatch, fake_tools)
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
    assert fake_tools.count(shfmt) == 1
    with pytest.raises(NativeToolError, match="query timed out"):
        checked_tool("shfmt", root=tmp_path)
    assert fake_tools.count(shfmt) == 2


def test_cancelled_waiter_leaves_an_in_flight_probe_promptly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_tools: _FakeTools
) -> None:
    shfmt = _hung_shfmt(tmp_path, monkeypatch, fake_tools)
    cancellation = threading.Event()

    with ThreadPoolExecutor(max_workers=2) as callers:
        owner = callers.submit(_attest_with, None, tmp_path)
        _await_first_probe(fake_tools)
        started = time.monotonic()
        waiter = callers.submit(_attest_with, cancellation, tmp_path)
        time.sleep(0.3)
        cancellation.set()
        with pytest.raises(ProcessCancelledError):
            waiter.result(timeout=10)
        assert time.monotonic() - started < 1
        with pytest.raises(NativeToolError, match="query timed out"):
            owner.result(timeout=10)

    assert fake_tools.count(shfmt) == 1


def test_owner_cancellation_is_not_shared_with_waiting_callers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_tools: _FakeTools
) -> None:
    shfmt = _hung_shfmt(tmp_path, monkeypatch, fake_tools)
    cancellation = threading.Event()

    with ThreadPoolExecutor(max_workers=2) as callers:
        owner = callers.submit(_attest_with, cancellation, tmp_path)
        _await_first_probe(fake_tools)
        waiter = callers.submit(_attest_with, None, tmp_path)
        time.sleep(0.3)
        cancellation.set()
        with pytest.raises(ProcessCancelledError):
            owner.result(timeout=10)
        with pytest.raises(NativeToolError, match="query timed out"):
            waiter.result(timeout=10)

    assert fake_tools.count(shfmt) == 2


def test_interrupted_owner_neither_strands_nor_interrupts_waiters(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_tools: _FakeTools
) -> None:
    interrupted = threading.Event()
    reply = _replying("v3.14.1")

    def interrupt_first_probe(request: ProcessRequest) -> ProcessOutput:
        if interrupted.is_set():
            return reply(request)
        interrupted.set()
        time.sleep(0.5)
        raise KeyboardInterrupt

    shfmt = _shfmt(tmp_path, monkeypatch, fake_tools, interrupt_first_probe)
    with ThreadPoolExecutor(max_workers=2) as callers:
        owner = callers.submit(checked_tool, "shfmt", root=tmp_path)
        assert interrupted.wait(10)
        waiter = callers.submit(checked_tool, "shfmt", root=tmp_path)
        with pytest.raises(KeyboardInterrupt):
            owner.result(timeout=10)
        assert waiter.result(timeout=10).executable == shfmt

    assert fake_tools.count(shfmt) == 2


def test_cancelled_caller_never_consumes_a_cached_attestation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_tools: _FakeTools
) -> None:
    shfmt = _shfmt(tmp_path, monkeypatch, fake_tools, _replying("v3.14.1"))
    assert checked_tool("shfmt", root=tmp_path).executable == shfmt
    cancellation = threading.Event()
    cancellation.set()

    with pytest.raises(ProcessCancelledError):
        contextvars.copy_context().run(_attest_with, cancellation, tmp_path)
    assert fake_tools.count(shfmt) == 1


def test_executable_replaced_during_its_probe_fails_that_probe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_tools: _FakeTools
) -> None:
    path = tmp_path / _INSTALLATION / "bin/shfmt"

    def upgrade_while_answering(_request: ProcessRequest) -> ProcessOutput:
        fake_tools.install(path, _replying("v3.13.0"))
        return ProcessOutput(0, "v3.14.1\n", "")

    shfmt = _shfmt(tmp_path, monkeypatch, fake_tools, upgrade_while_answering)
    with pytest.raises(NativeToolError, match="shfmt changed during its version query"):
        checked_tool("shfmt", root=tmp_path)
    with pytest.raises(NativeToolError, match=r"shfmt 3\.13\.0 is installed; exact version 3\.14\.1"):
        checked_tool("shfmt", root=tmp_path)
    assert fake_tools.count(shfmt) == 2


def test_executable_without_a_unique_inode_is_attested_on_every_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_tools: _FakeTools
) -> None:
    shfmt = _shfmt(tmp_path, monkeypatch, fake_tools, _replying("v3.14.1"))
    native_stat = Path.stat

    def stat_without_inode(path: Path, *, follow_symlinks: bool = True) -> os.stat_result:
        status = native_stat(path, follow_symlinks=follow_symlinks)
        return os.stat_result((status.st_mode, 0, *tuple(status)[2:]), {"st_mtime_ns": status.st_mtime_ns})

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- model Windows file systems that report no unique st_ino.
        Path, "stat", stat_without_inode
    )
    assert checked_tool("shfmt", root=tmp_path).executable == shfmt
    modified_ns = native_stat(shfmt).st_mtime_ns
    fake_tools.install(shfmt, _replying("v3.13.0"))
    os.utime(shfmt, ns=(modified_ns, modified_ns))

    with pytest.raises(NativeToolError, match=r"shfmt 3\.13\.0 is installed; exact version 3\.14\.1"):
        checked_tool("shfmt", root=tmp_path)
    assert fake_tools.count(shfmt) == 2


def _hold_until(
    release: threading.Event, reply: Callable[[ProcessRequest], ProcessOutput]
) -> Callable[[ProcessRequest], ProcessOutput]:
    def hold(request: ProcessRequest) -> ProcessOutput:
        assert release.wait(30)
        return reply(request)

    return hold


def test_waiter_behind_a_lock_that_is_never_released_fails_by_its_own_deadline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_tools: _FakeTools
) -> None:
    release = threading.Event()
    shfmt = _shfmt(tmp_path, monkeypatch, fake_tools, _hold_until(release, _replying("v3.14.1")))
    _bound(monkeypatch, 1)

    with ThreadPoolExecutor(max_workers=2) as callers:
        owner = callers.submit(checked_tool, "shfmt", root=tmp_path)
        assert fake_tools.probing.wait(10)
        started = time.monotonic()
        waiter = callers.submit(checked_tool, "shfmt", root=tmp_path)
        try:
            with pytest.raises(NativeToolError, match=r"shfmt query timed out after 1\.0 seconds"):
                waiter.result(timeout=5)
            assert time.monotonic() - started < 2.5
        finally:
            release.set()
        assert owner.result(timeout=10).executable == shfmt


def test_waiter_behind_a_failed_probe_and_a_hanging_retry_finishes_within_one_bound(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_tools: _FakeTools
) -> None:
    shfmt = fake_tools.install(tmp_path / "bin/shfmt", _replying("v3.13.0", delay=0.5))
    fake_tools.install(tmp_path / "bin/mise", _hanging)
    monkeypatch.setenv("PATH", str(shfmt.parent))
    _bound(monkeypatch, 2)

    with ThreadPoolExecutor(max_workers=2) as callers:
        owner = callers.submit(checked_tool, "shfmt", root=tmp_path)
        _await_first_probe(fake_tools)
        started = time.monotonic()
        waiter = callers.submit(checked_tool, "shfmt", root=tmp_path)
        with pytest.raises(NativeToolError, match=r"shfmt query timed out after 2\.0 seconds"):
            waiter.result(timeout=10)
        assert time.monotonic() - started < 3.5
        with pytest.raises(NativeToolError, match="mise query timed out"):
            owner.result(timeout=15)

    assert fake_tools.count(shfmt) == 1


def _pause_waiter_until(
    owner_done: threading.Event, monkeypatch: pytest.MonkeyPatch, *, on_resume: Callable[[], object], skew: float
) -> Callable[[Path], devops_tools.NativeTool]:
    native_monotonic = time.monotonic
    waiters: list[int] = []
    waiter_reads: list[float] = []

    def monotonic() -> float:
        if threading.get_ident() not in waiters:
            return native_monotonic()
        waiter_reads.append(native_monotonic())
        if len(waiter_reads) == 1:
            return waiter_reads[0]
        if len(waiter_reads) == 2:
            assert owner_done.wait(10)
            on_resume()
        return native_monotonic() + skew

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- pause the queued caller between entry and its next lock attempt.
        devops_tools, "time", SimpleNamespace(monotonic=monotonic)
    )

    def attest_as_waiter(root: Path) -> devops_tools.NativeTool:
        waiters.append(threading.get_ident())
        return checked_tool("shfmt", root=root)

    return attest_as_waiter


def test_waiter_rejects_a_binary_replaced_after_the_probe_it_waited_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_tools: _FakeTools
) -> None:
    shfmt = _shfmt(tmp_path, monkeypatch, fake_tools, _replying("v3.14.1", delay=1))
    owner_done = threading.Event()
    attest_as_waiter = _pause_waiter_until(
        owner_done, monkeypatch, on_resume=lambda: fake_tools.install(shfmt, _replying("v3.13.0")), skew=0
    )

    with ThreadPoolExecutor(max_workers=2) as callers:
        owner = callers.submit(_attest_then_signal, tmp_path, owner_done)
        _await_first_probe(fake_tools)
        waiter = callers.submit(attest_as_waiter, tmp_path)
        assert owner.result(timeout=10).executable == shfmt
        with pytest.raises(NativeToolError, match=r"shfmt 3\.13\.0 is installed; exact version 3\.14\.1"):
            waiter.result(timeout=10)

    assert fake_tools.count(shfmt) == 2


def test_waiter_past_its_deadline_never_consumes_a_later_outcome(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_tools: _FakeTools
) -> None:
    shfmt = _shfmt(tmp_path, monkeypatch, fake_tools, _replying("v3.13.0", delay=1))
    _bound(monkeypatch, 3)
    owner_done = threading.Event()
    attest_as_waiter = _pause_waiter_until(owner_done, monkeypatch, on_resume=lambda: None, skew=10)

    with ThreadPoolExecutor(max_workers=2) as callers:
        owner = callers.submit(_attest_then_signal, tmp_path, owner_done)
        _await_first_probe(fake_tools)
        waiter = callers.submit(attest_as_waiter, tmp_path)
        with pytest.raises(NativeToolError, match=r"shfmt 3\.13\.0 is installed"):
            owner.result(timeout=10)
        with pytest.raises(NativeToolError, match=r"shfmt query timed out after 3\.0 seconds"):
            waiter.result(timeout=10)

    assert fake_tools.count(shfmt) == 1


def _during_identity_stat(target: Path, monkeypatch: pytest.MonkeyPatch, action: Callable[[], None]) -> None:
    native_stat = Path.stat

    def stat(path: Path, *, follow_symlinks: bool = True) -> os.stat_result:
        if path == target:
            action()
        return native_stat(path, follow_symlinks=follow_symlinks)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- intervene while the cache hit validates the executable's identity.
        Path, "stat", stat
    )


def test_cache_hit_whose_identity_check_outlives_the_deadline_times_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_tools: _FakeTools
) -> None:
    shfmt = _shfmt(tmp_path, monkeypatch, fake_tools, _replying("v3.14.1"))
    _bound(monkeypatch, 1)
    assert checked_tool("shfmt", root=tmp_path).executable == shfmt
    _during_identity_stat(shfmt, monkeypatch, lambda: time.sleep(1.2))

    with pytest.raises(NativeToolError, match=r"shfmt query timed out after 1\.0 seconds"):
        checked_tool("shfmt", root=tmp_path)
    assert fake_tools.count(shfmt) == 1


def test_cache_hit_cancelled_during_its_identity_check_is_cancelled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_tools: _FakeTools
) -> None:
    shfmt = _shfmt(tmp_path, monkeypatch, fake_tools, _replying("v3.14.1"))
    assert checked_tool("shfmt", root=tmp_path).executable == shfmt
    cancellation = threading.Event()
    _during_identity_stat(shfmt, monkeypatch, cancellation.set)

    with pytest.raises(ProcessCancelledError):
        contextvars.copy_context().run(_attest_with, cancellation, tmp_path)
    assert fake_tools.count(shfmt) == 1


@pytest.mark.parametrize(
    ("name", "version_output"),
    [
        pytest.param("terraform", "Terraform v1.17.2", id="terraform"),
        pytest.param("knip", "6.55.0", id="knip"),
        pytest.param("docker", '{"version":"v5.8.0"}', id="docker-compose"),
    ],
)
def test_tools_outside_the_memo_allowlist_are_attested_on_every_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_tools: _FakeTools, name: str, version_output: str
) -> None:
    tool = fake_tools.install(tmp_path / "bin" / name, _replying(version_output))
    monkeypatch.setenv("PATH", str(tool.parent))

    assert checked_tool(name, root=tmp_path).executable == checked_tool(name, root=tmp_path).executable == tool
    assert fake_tools.count(tool) == 2


def test_path_stub_is_attested_on_every_call_and_follows_its_project_pin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_tools: _FakeTools
) -> None:
    pin = tmp_path / "mise.toml"
    pin.write_text("3.14.1", encoding="utf-8")
    shfmt = fake_tools.install(
        tmp_path / "bin/shfmt", lambda _request: ProcessOutput(0, f"v{pin.read_text(encoding='utf-8')}\n", "")
    )
    monkeypatch.setenv("PATH", str(shfmt.parent))
    assert checked_tool("shfmt", root=tmp_path).executable == shfmt

    pin.write_text("3.13.0", encoding="utf-8")
    with pytest.raises(NativeToolError, match=r"shfmt 3\.13\.0 is installed; exact version 3\.14\.1"):
        checked_tool("shfmt", root=tmp_path)
    assert fake_tools.count(shfmt) == 2


@pytest.mark.parametrize(
    ("name", "version_output"),
    [
        pytest.param("terraform", "Terraform v1.17.2", id="not-memoized"),
        pytest.param("shfmt", "v3.14.1", id="memoized-tool-found-on-path"),
    ],
)
def test_concurrent_callers_of_an_uncached_tool_all_succeed_within_one_bound(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fake_tools: _FakeTools,
    *,
    name: str,
    version_output: str,
) -> None:
    tool = fake_tools.install(tmp_path / "bin" / name, _replying(version_output, delay=0.4))
    monkeypatch.setenv("PATH", str(tool.parent))
    _bound(monkeypatch, 1, name)
    start = threading.Barrier(4, timeout=30)

    def attest(_caller: int) -> Path | None:
        start.wait()
        return checked_tool(name, root=tmp_path).executable

    with ThreadPoolExecutor(max_workers=4) as callers:
        executables = set(callers.map(attest, range(4)))

    assert executables == {tool}
    assert fake_tools.count(tool) == 4
