from pathlib import Path
from textwrap import dedent

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rules.failed_close_skips_next import FailedCloseSkipsNext


_SESSION = """\
async def serve(stream, client, rooms):
    try:
        await client.run()
    finally:
        await stream.aclose()
        await client.aclose()
"""
_FIRST = "        await stream.aclose()\n"
_LAST = "        await client.aclose()\n"
_GATHER = """\
async def close_rooms(rooms, stream):
    await asyncio.gather(*(room.aclose() for room in rooms))
"""
_HELPER = """\
class Session:
    async def aclose(self):
        await self._close_room()
        await self.client.aclose()

    async def _close_room(self):
        try:
            await self.room.disconnect()
        except Exception:
            logger.exception("room did not close")
"""


def _lines(source: str, path: str = "app/session.py") -> list[int]:
    return [finding.line for finding in FailedCloseSkipsNext().check(Path(path), dedent(source))]


def test_documented_examples() -> None:
    verify_native_rule(FailedCloseSkipsNext, analyze)


def test_message_names_both_closes_and_the_fix() -> None:
    (finding,) = FailedCloseSkipsNext().check(Path("app/session.py"), _SESSION)
    assert (finding.line, finding.col) == (5, 9)
    assert finding.message == (
        "If `stream.aclose()` fails or is cancelled, `client.aclose()` never runs. Put the later close in `finally`, "
        "or register the closes in reverse order with `contextlib.AsyncExitStack`, which runs them all."
    )


def test_gather_message_names_the_close_and_the_fix() -> None:
    (finding,) = FailedCloseSkipsNext().check(Path("app/session.py"), _GATHER)
    assert (finding.line, finding.col) == (2, 5)
    assert finding.message == (
        "If one `room.aclose()` fails, `gather` raises at once: the other closes are no longer awaited and their "
        "errors are lost. Pass `return_exceptions=True` and raise the failures together."
    )


_REPORTED = {
    "synchronous-last-close": _SESSION.replace(_LAST, "        client.close()\n"),
    "only-when-open": _SESSION.replace(_LAST, f"        if client is not None:\n    {_LAST}"),
    "other-work-between": _SESSION.replace(_LAST, f"        client.flush()\n{_LAST}"),
    "loop-first": _SESSION.replace(_FIRST, "        for room in rooms: await room.disconnect()\n"),
    "loop-last": _SESSION.replace(_LAST, "        for room in rooms: await room.disconnect()\n"),
    "bounded": _SESSION.replace("stream.aclose()", "asyncio.wait_for(stream.aclose(), 2)"),
    "in-a-thread": _SESSION.replace("stream.aclose()", "asyncio.to_thread(stream.close)"),
    "helper": _SESSION.replace("stream.aclose()", "_close_stream(stream)"),
    "parts-of-one-object": _SESSION.replace("stream.aclose()", "client.stream.aclose()").replace(
        "client.aclose()", "client.pool.close()"
    ),
    "in-a-lock": _SESSION.replace(_LAST, f"        async with rooms.lock:\n    {_LAST}"),
    "in-a-span": _SESSION.replace(_LAST, f"        with tracer.span():\n    {_LAST}"),
    "last-close-returned": _SESSION.replace("await client.aclose()", "return await client.aclose()"),
    "third-object": _SESSION.replace(_LAST, f"        stream.close()\n{_LAST}"),
}


def test_reports_a_close_that_a_failed_close_skips(subtests: pytest.Subtests) -> None:
    for case, source in _REPORTED.items():
        with subtests.test(case):
            assert _lines(source) == [5]


def test_reports_closes_in_a_row_in_a_function_named_as_a_close(subtests: pytest.Subtests) -> None:
    for name in ("aclose", "close", "__aexit__", "shutdown", "_close_all"):
        source = f"""\
            class Session(Base):
                async def {name}(self, *_):
                    await self.client.aclose()
                    await super().aclose()
        """
        with subtests.test(name):
            assert _lines(source) == [3]


@pytest.mark.parametrize(
    "call",
    [
        "asyncio.gather(*[room.aclose() for room in rooms])",
        "asyncio.gather(*(_close_room(room) for room in rooms), stream.aclose())",
        "asyncio.gather(rooms.aclose(), stream.aclose())",
    ],
)
def test_reports_gathered_closes(call: str) -> None:
    assert _lines(_GATHER.replace("asyncio.gather(*(room.aclose() for room in rooms))", call)) == [2]


def test_reports_gathered_closes_with_a_time_limit() -> None:
    assert _lines(_GATHER.replace("gather(", "wait_for(asyncio.gather(").replace("rooms))", "rooms)), 5)")) == [2]


def test_reports_closes_that_also_clear_their_field() -> None:
    source = """\
        class Session:
            async def aclose(self):
                if self.stream is not None:
                    await self.stream.aclose()
                    self.stream = None
                if self.client is not None:
                    await self.client.aclose()
                    self.client = None
    """
    assert _lines(source) == [4]


def test_reports_closes_that_share_one_handler() -> None:
    source = """\
        async def close_session(stream, client):
            try:
                await stream.aclose()
                await client.aclose()
            except Exception:
                logger.exception("session did not close")
    """
    assert _lines(source) == [3]


def test_reports_a_helper_that_can_fail_before_its_handler() -> None:
    assert _lines(_HELPER.replace("        try:\n", "        await self.room.flush()\n        try:\n")) == [3]


def test_reports_a_helper_that_raises_again() -> None:
    assert _lines(_HELPER.replace('logger.exception("room did not close")', "raise")) == [3]


def test_reports_a_helper_whose_close_has_no_handler() -> None:
    source = _HELPER.partition("        try:")[0] + "        self.room.disconnect()\n"
    assert _lines(source) == [3]


_ACCEPTED = {
    "one-close": _SESSION.replace(_LAST, ""),
    "last-close-in-finally": _SESSION.replace(
        _FIRST + _LAST, f"        try:\n    {_FIRST}        finally:\n    {_LAST}"
    ),
    "own-handler": _SESSION.replace(_FIRST, f"        try:\n    {_FIRST}        except OSError:\n            pass\n"),
    "suppressed": _SESSION.replace(_FIRST, f"        with suppress(Exception):\n    {_FIRST}"),
    "synchronous-first-close": _SESSION.replace(_FIRST, "        stream.close()\n"),
    "same-object": _SESSION.replace("stream.aclose()", "client.close()"),
    "object-and-its-part": _SESSION.replace("stream.aclose()", "client.stream.aclose()"),
    "not-a-close": _SESSION.replace("stream.aclose()", "stream.report()"),
    "close-in-the-name-only": _SESSION.replace("stream.aclose()", "stream.closest()"),
    "base-class-first": _SESSION.replace("stream.aclose()", "super().aclose()"),
    "pool-or-connection": """\
async def aclose(self):
    if self.pooled:
        return await self.pool.close()
    await self.connection.close()
""",
    "early-exit": _SESSION.replace(_FIRST, f"        if rooms:\n    {_FIRST}            return\n"),
    "domain-action": _SESSION.replace("stream.aclose()", "stream.close_order(rooms)"),
    "either-branch": _SESSION.replace(_FIRST + _LAST, f"        if rooms:\n    {_FIRST}        else:\n    {_LAST}"),
    "not-cleanup": "async def restart(stream, client):\n    await stream.stop()\n    await client.stop()\n",
    "helper-that-handles-its-errors": _HELPER,
    "helper-that-also-handles-cancellation": _HELPER.replace("except Exception", "except (Exception, CancelledError)")
    + "        finally:\n            self.room = None\n",
    "helper-that-suppresses-its-errors": """\
class Session:
    async def aclose(self):
        await self._close_room()
        await self.client.aclose()

    async def _close_room(self):
        with contextlib.suppress(Exception):
            await self.room.disconnect()
        self.room = None
""",
    "gathered-with-failures-kept": _GATHER.replace("in rooms)", "in rooms), return_exceptions=True"),
    "one-gathered-close": _GATHER.replace("*(room.aclose() for room in rooms)", "stream.aclose()"),
    "gathered-with-other-work": _GATHER.replace("in rooms)", "in rooms), stream.report()"),
    "invalid-syntax": _SESSION + "    )",
    "noqa": _SESSION.replace(_FIRST, _FIRST.replace("\n", "  # sarj-noqa: SARJ886 -- never raises\n")),
}


def test_accepts_cleanup_that_reaches_every_close(subtests: pytest.Subtests) -> None:
    for case, source in _ACCEPTED.items():
        with subtests.test(case):
            assert _lines(source) == []


def test_ignores_tests() -> None:
    assert _lines(_SESSION, "tests/test_session.py") == []
