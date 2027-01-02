from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rules.require_websocket_heartbeat import RequireWebsocketHeartbeat


_READS = "        async for message in ws:\n            handle(message)\n"


def _lines(source: str, path: str = "app/prices.py") -> list[int]:
    return [finding.line for finding in RequireWebsocketHeartbeat().check(Path(path), source)]


def _connects(options: str, *, session: str = "session", reads: str = _READS) -> str:
    return (
        f"import aiohttp\nasync def follow(session):\n    async with {session}.ws_connect(url{options}) as ws:\n{reads}"
    )


def test_documented_examples() -> None:
    verify_native_rule(RequireWebsocketHeartbeat, analyze)


def test_reports_a_connection_that_sends_no_pings(subtests: pytest.Subtests) -> None:
    for options in [
        "",
        ", heartbeat=None",
        ", autoping=True",
        ", timeout=10",
        ", timeout=aiohttp.ClientWSTimeout(ws_close=10)",
        ", timeout=aiohttp.ClientWSTimeout(ws_receive=None, ws_close=10)",
    ]:
        with subtests.test(options):
            assert _lines(_connects(options)) == [3]


def test_reports_every_way_to_name_a_session(subtests: pytest.Subtests) -> None:
    for session in ["self._session", "self._websession", "self._ensure_session()", "aiohttp.ClientSession()"]:
        with subtests.test(session):
            assert _lines(_connects("", session=session)) == [3]


def test_reports_a_connection_that_another_method_reads() -> None:
    source = """\
from aiohttp import ClientSession

class Feed:
    async def connect(self, session: ClientSession):
        async with asyncio.timeout(5):
            self._ws = await session.ws_connect(self.url)
            await self._ws.receive_json()

    async def read(self):
        return await self._ws.receive()
"""
    assert _lines(source) == [6]


def test_accepts_a_connection_that_may_notice_a_dead_peer(subtests: pytest.Subtests) -> None:
    for options in [
        ", heartbeat=20",
        ", heartbeat=settings.heartbeat",
        ", autoping=False",
        ", receive_timeout=30",
        ", timeout=aiohttp.ClientWSTimeout(ws_receive=30)",
        ", timeout=aiohttp.ClientWSTimeout(**limits)",
        ", timeout=limits",
        ", **options",
    ]:
        with subtests.test(options):
            assert _lines(_connects(options)) == []


def test_accepts_reads_with_a_time_limit_and_other_reads(subtests: pytest.Subtests) -> None:
    for reads in [
        "        await ws.receive(timeout=5)\n",
        "        await ws.receive(5)\n",
        "        await asyncio.wait_for(ws.receive_json(), 5)\n",
        "        async with asyncio.timeout(5):\n            await ws.receive_str()\n",
        "        await ws.send_str('done')\n",
        "        async for row in rows:\n            await ws.send_str(row)\n",
        "        await queue.receive()\n",
        "        await asyncio.wait({asyncio.create_task(ws.receive())}, timeout=5)\n",
    ]:
        with subtests.test(reads):
            assert _lines(_connects("", reads=reads)) == []


@pytest.mark.parametrize(
    "source",
    [
        """\
import aiohttp
async def ask(session):
    async with asyncio.timeout(5):
        async with session.ws_connect(url) as ws:
            return await first_answer(ws)
async def first_answer(ws):
    return await ws.receive_json()
""",
        """\
import aiohttp
async def ask(session):
    async with asyncio.timeout(5), session.ws_connect(url) as ws:
        return await first_answer(ws)
async def first_answer(ws):
    return await ws.receive_json()
""",
    ],
)
def test_accepts_a_connection_that_is_short_as_a_whole(source: str) -> None:
    assert _lines(source) == []


_BOUNDED_CLIENT = """
async def ask(session):
    async with session.ws_connect(url) as up:
        return await up.receive(timeout=5)
"""


@pytest.mark.parametrize(
    ("name", "other_connection"),
    [
        (name, other_connection)
        for name in ["up", "ws"]
        for other_connection in [
            "ws = web.WebSocketResponse()\n    async for message in ws:\n        handle(message)\n",
            "async with session.ws_connect(url, heartbeat=5) as ws:\n        async for message in ws:\n            handle(message)\n",
        ]
    ],
)
def test_does_not_blame_a_bounded_client_for_another_connection(other_connection: str, name: str) -> None:
    client = _BOUNDED_CLIENT.replace("up", name)
    assert _lines(f"import aiohttp\nasync def other(session):\n    {other_connection}{client}") == []


def test_accepts_other_clients_and_tests() -> None:
    other_library = _connects("").replace("import aiohttp", "import curl_cffi  # unlike aiohttp")
    assert _lines(other_library) == []
    assert _lines(_connects("", session="self.http")) == []
    assert _lines(_connects(""), "tests/test_prices.py") == []
