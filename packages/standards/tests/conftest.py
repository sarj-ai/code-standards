from __future__ import annotations

import hashlib
import os
from typing import TYPE_CHECKING

import pytest

from sarj_standards.libs.linting import devops_tools, iac_module_outputs
from sarj_standards.libs.repository import hooks as repository_hooks


if TYPE_CHECKING:
    from collections.abc import Callable


@pytest.fixture(autouse=True)
def isolate_enclosing_git_hook(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep an enclosing Git hook from routing fixture commands to the real repo."""
    for name in tuple(os.environ):  # ruff: ignore[banned-api] -- tests must sanitize inherited hook routing.
        if name.startswith("GIT_"):
            monkeypatch.delenv(name)


@pytest.fixture(autouse=True)
def forget_local_attestations(monkeypatch: pytest.MonkeyPatch) -> Callable[[], None]:
    """Start every test, or a test's later phase, without process-cached native attestations."""

    def forget() -> None:
        monkeypatch.setattr(  # sarj-noqa: SARJ445 -- isolate the process-lifetime attestation memo per test.
            devops_tools, "_LOCAL_ATTESTATIONS", {}
        )
        monkeypatch.setattr(devops_tools, "_DISK_CACHE_ENABLED", False)
        monkeypatch.setattr(iac_module_outputs, "_DISK_CACHE_ENABLED", False)
        monkeypatch.setattr(repository_hooks, "_DIGEST_DISK_CACHE_ENABLED", False)

    forget()
    return forget


def _failure_preview(report: pytest.TestReport) -> str:
    header = f"First failure preview ({report.when}): {report.nodeid}"
    prefix = header.replace("\r", "\\r").replace("\n", "\\n").encode("utf-8", errors="replace")
    full = report.longreprtext
    tail = "\n".join(full.splitlines()[-36:])
    payload = tail.encode("utf-8", errors="replace")
    clipped = len(prefix) > 768 or tail != full or len(payload) > 7168
    marker = "\n[preview truncated]" if clipped else ""
    return (
        f"\n{prefix[:768].decode('utf-8', errors='ignore')}{marker}\n"
        f"{payload[-7168:].decode('utf-8', errors='ignore')}\n"
        "[complete details remain in the final report]"
    )


class _FirstFailurePreview:
    def __init__(self, terminal: pytest.TerminalReporter) -> None:
        self.terminal = terminal
        self.shown = False

    @pytest.hookimpl(trylast=True)
    def pytest_runtest_logreport(self, report: pytest.TestReport) -> None:
        if self.shown or not report.failed:
            return
        self.shown = True
        self.terminal.write_line(_failure_preview(report))
        self.terminal.flush()


def pytest_sessionstart(session: pytest.Session) -> None:
    config = session.config
    terminal = config.pluginmanager.get_plugin("terminalreporter")
    if (
        not isinstance(terminal, pytest.TerminalReporter)
        or hasattr(  # sarj-noqa: SARJ557 -- pytest-xdist adds workerinput only to worker configurations; preserve summary ownership.
            config, "workerinput"
        )
    ):
        return
    if (
        config.getoption("tbstyle", default="auto") == "no"
        or config.getoption("no_summary", default=False)
        or config.get_verbosity() < -1
        or config.get_verbosity(pytest.Config.VERBOSITY_TEST_CASES) < -1
    ):
        return
    config.pluginmanager.register(_FirstFailurePreview(terminal), "sarj-first-failure-preview")


_WHEEL_SHARD = os.environ.get("STANDARDS_WHEEL_SHARD", "1/1")  # ruff: ignore[banned-api] -- CI selects the runner shard.


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    index, count = map(int, _WHEEL_SHARD.split("/"))
    kept: list[pytest.Item] = []
    dropped: list[pytest.Item] = []
    for item in items:
        bucket = int(hashlib.sha256(item.nodeid.encode()).hexdigest(), 16) % count
        (kept if bucket == index - 1 else dropped).append(item)
    if dropped:
        config.hook.pytest_deselected(items=dropped)
        items[:] = kept


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    if exitstatus == pytest.ExitCode.NO_TESTS_COLLECTED and _WHEEL_SHARD != "1/1":
        session.exitstatus = pytest.ExitCode.OK
