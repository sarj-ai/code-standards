from pathlib import Path

import pytest

from sarj_python_lint.__main__ import analyze


_RULE = "no-impossible-retry-end"
_HEADER = """\
import asyncio
from contextlib import suppress
import time
import tenacity
import tenacity as retries
from tenacity import AsyncRetrying, Retrying as Again, stop_after_attempt

WAITS = (1, 5, 20)
ATTEMPTS = 4
"""


def _module(body: str, *, signature: str = "async def send(write, limit)") -> str:
    lines = "\n".join(f"    {line}" if line else "" for line in body.strip("\n").splitlines())
    return f"{_HEADER}\n\n{signature}:\n{lines}\n"


def _counted(end: str, *, check: str = "attempt == limit - 1", iterable: str = "range(limit)") -> str:
    return _module(f"""
for attempt in {iterable}:
    try:
        return await write()
    except OSError:
        if {check}:
            raise
        await asyncio.sleep(attempt)
{end}
""")


def _tenacity(
    end: str = "raise AssertionError",
    *,
    retryer: str = "AsyncRetrying(reraise=True)",
    body: str = "return await write()",
) -> str:
    return _module(f"""
async for attempt in {retryer}:
    with attempt:
        {body}
{end}
""")


_REPORTED = {
    "assertion": _counted("raise AssertionError"),
    "assertion-message": _counted('raise AssertionError("unreachable")'),
    "named-message": _counted('msg = "unreachable"\nraise AssertionError(msg)'),
    "assert-false": _counted('assert False, "unreachable"'),
    "one-based": _counted("raise AssertionError", check="attempt + 1 >= limit"),
    "waiting-times": _counted("raise AssertionError", check="attempt == WAITS[-1]", iterable="(0, *WAITS)"),
    "no-more-waits": _module("""
for pause in (*WAITS, None):
    answer = await write()
    if answer.free:
        return answer
    if pause is None or answer.refused:
        raise RuntimeError(answer)
    await asyncio.sleep(pause)
raise AssertionError
"""),
    "continue": _module("""
for attempt in range(limit):
    answer = await write()
    if answer.ok:
        return answer
    if attempt < limit - 1:
        await asyncio.sleep(1)
        continue
    raise RuntimeError(answer)
raise AssertionError
"""),
    "enumerated": _module(
        """
for attempt, wait in enumerate(WAITS):
    try:
        return write()
    except OSError:
        if attempt == len(WAITS) - 1:
            raise
        time.sleep(wait)
raise AssertionError
""",
        signature="def send(write)",
    ),
    "inner-break": _module("""
for attempt in range(limit):
    try:
        for part in write():
            if part:
                break
        return part
    except OSError:
        if attempt == limit - 1:
            raise
raise AssertionError
"""),
    "inside-with": _module("""
async with limit:
    for attempt in range(3):
        try:
            return await write()
        except OSError:
            if attempt == 2:
                raise
    raise AssertionError
"""),
    "tenacity-assertion": _tenacity(),
    "tenacity-none": _tenacity("return None"),
    "tenacity-module": _tenacity(retryer="tenacity.AsyncRetrying(stop=stop_after_attempt(3))"),
    "tenacity-renamed-module": _tenacity(retryer="retries.AsyncRetrying()"),
    "tenacity-sync": _module(
        """
for attempt in Again(reraise=True):
    with attempt:
        answer = write()
        return answer.text
return ""
""",
        signature="def send(write)",
    ),
    "constant-range-runtime-error": _module(
        """
for attempt in range(4):
    try:
        return write()
    except OSError as err:
        if err.errno == 11 and attempt < 3:
            time.sleep(1)
            continue
        raise RuntimeError("request failed") from err
raise RuntimeError("exhausted")
""",
        signature="def send(write)",
    ),
    "constant-range-custom-error": _module(
        """
for attempt in range(4):
    try:
        resp = write()
    except OSError as exc:
        if attempt < 3:
            time.sleep(1)
            continue
        raise ValueError("transport") from exc
    if resp.retry and attempt < 3:
        time.sleep(1)
        continue
    if not resp.ok:
        raise ValueError("status")
    return resp
raise ValueError("unreachable")
""",
        signature="def send(write)",
    ),
    "module-constant-range": _module(
        """
for attempt in range(ATTEMPTS):
    try:
        return write()
    except OSError:
        if attempt == ATTEMPTS - 1:
            raise
        time.sleep(attempt)
raise RuntimeError("exhausted")
""",
        signature="def send(write)",
    ),
    "one-based-constant-range": _module(
        """
for attempt in range(1, 4):
    try:
        return write()
    except OSError:
        if attempt == 3:
            raise
        time.sleep(attempt)
return None
""",
        signature="def send(write)",
    ),
    "enumerated-no-space": _module(
        """
for(attempt, wait) in enumerate(WAITS):
    try:
        return write()
    except OSError:
        if attempt == len(WAITS) - 1:
            raise
        time.sleep(wait)
raise AssertionError("unreachable")
""",
        signature="def send(write)",
    ),
    "sentinel-none-tuple-custom-error": _module("""
for pause in (*WAITS, None):
    answer = await write()
    if answer.free:
        return answer
    if pause is None or answer.refused:
        raise RuntimeError(answer)
    await asyncio.sleep(pause)
raise RuntimeError("unreachable")
"""),
}
_SILENT = {
    "last-attempt-after": _module("""
for attempt in range(limit - 1):
    try:
        return await write()
    except OSError:
        await asyncio.sleep(attempt)
return await write()
"""),
    "real-exhaustion": _counted('raise TimeoutError("still failing")'),
    "fallback-value": _counted("return None"),
    "poll": _module("""
for attempt in range(limit):
    if await write():
        return attempt
    if attempt == 5:
        print("slow")
    await asyncio.sleep(1)
raise AssertionError("never ready")
"""),
    "search": _module("""
for item in limit:
    if item == write:
        return item
    if item.broken:
        raise ValueError(item)
raise AssertionError("no such item")
"""),
    "compares-a-field": _module("""
for item in limit:
    try:
        return await write(item)
    except OSError:
        if item.required == 1:
            raise
raise AssertionError("no item worked")
"""),
    "break": _module("""
for attempt in range(limit):
    try:
        return await write()
    except OSError:
        if attempt == 2:
            break
        if attempt == 9:
            raise
raise AssertionError("gave up")
"""),
    "break-in-inner-else": _module("""
for attempt in range(limit):
    try:
        for part in await write():
            if part:
                return part
        else:
            break
    except OSError:
        if attempt == 2:
            raise
raise AssertionError("empty")
"""),
    "loop-else": _module("""
for attempt in range(limit):
    try:
        return await write()
    except OSError:
        if attempt == 2:
            raise
else:
    print("gave up")
raise AssertionError("gave up")
"""),
    "return-in-callback": _module("""
for attempt in range(limit):
    def read():
        return attempt
    try:
        await write(read)
    except OSError:
        if attempt == 2:
            raise
raise AssertionError("written too often")
"""),
    "other-message": _counted("msg = write.name\nraise AssertionError(limit)"),
    "stream": _module("""
async for event in limit:
    if event.final:
        return event.text
raise AssertionError("stream ended without a final transcript")
"""),
    "tenacity-call": _module("return await AsyncRetrying(reraise=True)(write)"),
    "tenacity-nothing-after": _tenacity(""),
    "tenacity-callback": _tenacity(retryer="AsyncRetrying(retry_error_callback=limit)"),
    "tenacity-options": _tenacity(retryer="AsyncRetrying(**limit)"),
    "tenacity-result-after": _tenacity("return answer", body="answer = await write()"),
    "tenacity-maybe-returns": _tenacity("return None", body="if limit: return await write()"),
    "other-retrying": _module("""
for attempt in limit.Retrying():
    with attempt:
        return write()
return None
"""),
    "other-context": _module("""
async for attempt in AsyncRetrying():
    with limit:
        return await write()
return None
"""),
    "constant-range-unconditional-continue": _module(
        """
for attempt in range(4):
    try:
        return write()
    except OSError:
        if attempt == 0:
            time.sleep(1)
        continue
raise RuntimeError("exhausted")
""",
        signature="def send(write)",
    ),
    "constant-range-off-by-one-guard": _module(
        """
for attempt in range(4):
    try:
        return write()
    except OSError:
        if attempt < 4:
            time.sleep(1)
            continue
        raise
raise RuntimeError("exhausted")
""",
        signature="def send(write)",
    ),
    "constant-range-rebound-target": _module(
        """
for attempt in range(4):
    attempt = 0
    try:
        return write()
    except OSError:
        if attempt < 3:
            time.sleep(1)
            continue
        raise
raise RuntimeError("exhausted")
""",
        signature="def send(write)",
    ),
    "constant-range-shadowed-constant": _module(
        """
for attempt in range(ATTEMPTS):
    try:
        return write()
    except OSError:
        if attempt == ATTEMPTS - 1:
            raise
        time.sleep(attempt)
raise RuntimeError("exhausted")
""",
        signature="def send(write, ATTEMPTS)",
    ),
    "constant-range-empty": _module(
        """
for attempt in range(0):
    try:
        return write()
    except OSError:
        if attempt == -1:
            raise
        time.sleep(attempt)
raise RuntimeError("exhausted")
""",
        signature="def send(write)",
    ),
    "constant-range-finally-continue": _module(
        """
for attempt in range(4):
    try:
        return write()
    except OSError:
        if attempt == 3:
            raise
    finally:
        continue
raise RuntimeError("exhausted")
""",
        signature="def send(write)",
    ),
    "constant-range-with-suppress": _module(
        """
for attempt in range(4):
    with suppress(OSError):
        if attempt == 3:
            raise RuntimeError("boom")
        return write()
    time.sleep(1)
raise RuntimeError("exhausted")
""",
        signature="def send(write)",
    ),
    "constant-range-poll-sleep": _module(
        """
for attempt in range(4):
    try:
        if write():
            return attempt
    except ValueError:
        raise
    if attempt + 1 < 4:
        time.sleep(1)
raise ValueError("unhealthy")
""",
        signature="def send(write)",
    ),
    "constant-range-inner-loop-else-continue": _module(
        """
for attempt in range(4):
    for item in []:
        if item:
            return item
    else:
        continue
    if attempt == 3:
        raise ValueError("never")
    time.sleep(1)
raise RuntimeError("exhausted")
""",
        signature="def send(write)",
    ),
    "constant-range-def-rebinds-target": _module(
        """
for attempt in range(4):
    def attempt():
        pass
    try:
        return write()
    except OSError:
        if attempt == 3:
            raise
        time.sleep(1)
raise RuntimeError("exhausted")
""",
        signature="def send(write)",
    ),
    "constant-range-default-walrus-rebinds-target": _module(
        """
for attempt in range(4):
    def helper(x=(attempt := 0)):
        return x
    try:
        return write()
    except OSError:
        if attempt == 3:
            raise
        time.sleep(1)
raise RuntimeError("exhausted")
""",
        signature="def send(write)",
    ),
    "constant-range-nonlocal-mutates-target": _module(
        """
def reset():
    nonlocal attempt
    attempt = 0
for attempt in range(4):
    reset()
    try:
        return write()
    except OSError:
        if attempt == 3:
            raise
        time.sleep(1)
raise RuntimeError("exhausted")
""",
        signature="def send(write)",
    ),
    "constant-range-wildcard-import": (
        _HEADER
        + """
from config import *

def send(write):
    for attempt in range(ATTEMPTS):
        try:
            return write()
        except OSError:
            if attempt == 3:
                raise
            time.sleep(1)
    raise RuntimeError("exhausted")
"""
    ),
    "constant-range-pep695-typevar-shadows-constant": _module(
        """
for attempt in range(4):
    try:
        return write()
    except OSError:
        if attempt == ATTEMPTS:
            raise
        time.sleep(1)
raise RuntimeError("exhausted")
""",
        signature="def send[ATTEMPTS](write)",
    ),
}


def _lines(path: Path) -> list[int]:
    return [finding.line for finding in analyze([_RULE], [path])]


@pytest.mark.parametrize("source", _REPORTED.values(), ids=_REPORTED.keys())
def test_reports_code_after_the_last_attempt(tmp_path: Path, source: str) -> None:
    path = tmp_path / "orders.py"
    path.write_text(source, encoding="utf-8")
    assert len(_lines(path)) == 1


@pytest.mark.parametrize("source", _SILENT.values(), ids=_SILENT.keys())
def test_accepts_loops_that_can_end(tmp_path: Path, source: str) -> None:
    path = tmp_path / "orders.py"
    path.write_text(source, encoding="utf-8")
    assert _lines(path) == []


def test_reports_the_first_statement_after_the_loop(tmp_path: Path) -> None:
    path = tmp_path / "orders.py"
    source = _counted('msg = "unreachable"\nraise AssertionError(msg)')
    path.write_text(source, encoding="utf-8")
    assert _lines(path) == [source.splitlines().index('    msg = "unreachable"') + 1]


def test_ignores_test_files(tmp_path: Path) -> None:
    path = tmp_path / "test_orders.py"
    path.write_text(_tenacity(), encoding="utf-8")
    assert _lines(path) == []
