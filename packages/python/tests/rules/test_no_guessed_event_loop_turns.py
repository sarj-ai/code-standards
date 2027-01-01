from pathlib import Path
import textwrap

import pytest

from sarj_python_lint.rules.no_guessed_event_loop_turns import NoGuessedEventLoopTurns


_TEST_FILE = "tests/test_mailer.py"
_YIELD = "await asyncio.sleep(0)"
_FIVE_TURNS = f"for _ in range(5):\n    {_YIELD}"

_KNOWN_COUNTS = (
    ("range(2)", ""),
    ("range(TURNS)", "TURNS = 10"),
    ("range(_TURNS)", "from typing import Final\n_TURNS: Final = 2"),
)

_OTHER_COUNTS = (
    ("range(0)", ""),
    ("range(1)", ""),
    ("range(2.5)", ""),
    ("range(5, 6)", ""),
    ("range(5, step=2)", ""),
    ("range(TURNS)", ""),
    ("range(TURNS + 1)", "TURNS = 5"),
    ("range(TURNS)", "TURNS = 1"),
    ("range(TURNS)", "TURNS = TURNS"),
    ("range(TURNS)", "TURNS = count_turns()"),
    ("range(TURNS)", "TURNS = 2\nTURNS = 1"),
    ("range(TURNS)", "TURNS = 2\nTURNS -= 1"),
    ("range(TURNS)", "TURNS = 2\ndef change():\n    global TURNS\n    TURNS = 1"),
    ("range(TURNS)", "from settings import TURNS"),
    ("range(TURNS)", "from settings import *\nTURNS = 5"),
    ("range(5)", "from numbers_of_turns import range"),
    ("shuffled(5)", ""),
    ("items", ""),
)

_ONE_TURN = (
    ("asyncio.sleep(0.0)", ""),
    ("asyncio.sleep(delay=0)", ""),
    ("asyncio.sleep(0, None)", ""),
    ("pause(0)", "from asyncio import sleep as pause"),
    ("aio.sleep(0)", "import asyncio as aio"),
    ("anyio.sleep(0)", "import anyio"),
    ("anyio.sleep(delay=0)", "import anyio"),
    ("trio.sleep(0)", "import trio"),
    ("trio.sleep(seconds=0)", "import trio"),
    ("anyio.lowlevel.checkpoint()", "import anyio.lowlevel"),
    ("checkpoint()", "from anyio.lowlevel import checkpoint"),
    ("trio.lowlevel.checkpoint()", "import trio"),
    ("lowlevel.checkpoint()", "from trio import lowlevel"),
)

_OTHER_WAITS = (
    ("asyncio.sleep(0.001)", ""),
    ("asyncio.sleep(1)", ""),
    ("asyncio.sleep(delay=1)", ""),
    ("asyncio.sleep(delay=1)", "# Wait for the checkpoint."),
    ("asyncio.sleep(delay)", "delay = 0"),
    ("asyncio.sleep()", ""),
    ("asyncio.sleep(result=0)", ""),
    ("asyncio.wait_for(work(), 0)", ""),
    ("clock.sleep(0)", "from fakes import clock"),
    ("sleep(0)", "from clock import sleep"),
    ("asyncio.sleep(0)", "import clock as asyncio"),
    ("sleep(0)", "from asyncio import sleep\ndef sleep(delay): ..."),
    ("checkpoint()", "from database import checkpoint"),
    ("checkpoint(connection)", "from anyio.lowlevel import checkpoint"),
    ("anyio.wait_all_tasks_blocked()", "import anyio  # not a checkpoint"),
)

_GUESSES = (
    f"for part in parts:\n    send(part)\n    {_YIELD}\n    {_YIELD}",
    f"async for part in parts:\n    {_YIELD}\n    {_YIELD}",
    f"for _ in range(1):\n    {_YIELD}\n    {_YIELD}",
    f"for _ in range(3):\n    {_YIELD}\n    {_YIELD}",
    f"{_YIELD}\n# Run its callback.\n{_YIELD}\n{_YIELD}",
    f"{_YIELD}\ncheck()\n{_YIELD}\n{_YIELD}",
    f"if late:\n    {_YIELD}\n    {_YIELD}",
    f"for case in cases:\n    if case:\n        {_YIELD}\n        {_YIELD}",
    f"for case in cases:\n    {_FIVE_TURNS.replace(chr(10), chr(10) + '    ')}\n    check(case)",
    f"try:\n    work()\nfinally:\n    {_YIELD}\n    {_YIELD}",
    f"async with mailer:\n    {_YIELD}\n    {_YIELD}",
    f"match mailer:\n    case None:\n        {_YIELD}\n        {_YIELD}",
    f"await asyncio.sleep(0)\n{_FIVE_TURNS}",
)

_OTHER_USES = (
    _YIELD,
    f"{_YIELD}\ncheck()\n{_YIELD}",
    f"if late:\n    {_YIELD}\nelse:\n    {_YIELD}",
    f"{_YIELD}\nif late:\n    {_YIELD}",
    "asyncio.sleep(0)\nasyncio.sleep(0)",
    f"while not mailer.sent:\n    {_YIELD}\n    {_YIELD}",
    f"for _ in range(3):\n    task.cancel()\n    {_YIELD}",
    f"for _ in range(200):\n    if mailer.sent:\n        return\n    {_YIELD}",
    f"for _ in range(200):\n    {_YIELD}\n    if not vars(loop)['_ready']:\n        return",
    "for _ in range(5):\n    sent = await asyncio.sleep(0)",
    f"async for _ in range(5):\n    {_YIELD}",
    f"for _ in range(5):\n    check()\nelse:\n    {_YIELD}",
    f"while mailer.busy:\n    {_YIELD}",
    "await asyncio.gather(*[asyncio.sleep(0) for _ in range(5)])",
)

_VARYING_COUNTS = (
    "async def settle(count):\n    for _ in range(count):\n        await asyncio.sleep(0)\n",
    "async def settle(count=5):\n    for _ in range(count):\n        await asyncio.sleep(0)\n",
    (
        "@pytest.mark.parametrize('turns', [0, 1, 4])\nasync def test_cancel(turns):\n"
        "    for _ in range(turns):\n        await asyncio.sleep(0)\n"
    ),
    "async def test_all():\n    for turns in (2, 3):\n        for _ in range(turns):\n            await asyncio.sleep(0)\n",
)


def _lines(source: str, path: str = _TEST_FILE) -> list[int]:
    return [finding.line for finding in NoGuessedEventLoopTurns().check(Path(path), source)]


def _reports(body: str, *, before: str = "") -> int:
    source = f"import asyncio\n{before}\nasync def test_mailer():\n{textwrap.indent(body, '    ')}\n"
    return len(_lines(source))


def _loop(iterable: str) -> str:
    return f"for _ in {iterable}:\n    {_YIELD}"


def test_reports_a_loop_with_a_known_count(subtests: pytest.Subtests) -> None:
    for iterable, before in _KNOWN_COUNTS:
        with subtests.test(iterable=iterable, before=before):
            assert _reports(_loop(iterable), before=before) == 1


def test_accepts_one_turn_and_unknown_counts(subtests: pytest.Subtests) -> None:
    for iterable, before in _OTHER_COUNTS:
        with subtests.test(iterable=iterable, before=before):
            assert _reports(_loop(iterable), before=before) == 0


def test_reports_every_spelling_of_one_turn(subtests: pytest.Subtests) -> None:
    for call, before in _ONE_TURN:
        with subtests.test(call=call, before=before):
            assert _reports(f"for _ in range(3):\n    await {call}", before=before) == 1
            assert _reports(f"await {call}\nawait {call}", before=before) == 1


def test_accepts_other_waits(subtests: pytest.Subtests) -> None:
    for call, before in _OTHER_WAITS:
        with subtests.test(call=call, before=before):
            assert _reports(f"for _ in range(3):\n    await {call}", before=before) == 0
            assert _reports(f"await {call}\nawait {call}", before=before) == 0


def test_reports_guessed_turns_once(subtests: pytest.Subtests) -> None:
    for body in _GUESSES:
        with subtests.test(body=body):
            assert _reports(body) == 1


def test_accepts_other_uses_of_a_turn(subtests: pytest.Subtests) -> None:
    for body in _OTHER_USES:
        with subtests.test(body=body):
            assert _reports(body) == 0


def test_accepts_a_count_that_varies(subtests: pytest.Subtests) -> None:
    for source in _VARYING_COUNTS:
        with subtests.test(source=source):
            assert _lines(f"import asyncio\nimport pytest\n\n{source}") == []


@pytest.mark.parametrize("path", [_TEST_FILE, "mailer/conftest.py", "mailer/test_send.py", "mailer/testing/fakes.py"])
def test_reports_helpers_methods_and_nested_functions(path: str) -> None:
    source = (
        "import asyncio\n\n\n"
        "async def settle():\n    for _ in range(5):\n        await asyncio.sleep(0)\n\n\n"
        "class Harness:\n    async def drain(self):\n        await asyncio.sleep(0)\n        await asyncio.sleep(0)\n\n\n"
        "@pytest.fixture\ndef turns():\n    async def wait():\n        await asyncio.sleep(0)\n        await asyncio.sleep(0)\n\n"
        "    async def again():\n        for _ in range(5):\n            await asyncio.sleep(0)\n"
    )

    assert _lines(source, path) == [5, 11, 18, 22]


def test_accepts_production_code() -> None:
    assert _lines(f"import asyncio\nasync def send():\n    {_YIELD}\n    {_YIELD}\n", "mailer/send.py") == []


def test_accepts_generated_tests() -> None:
    source = (
        f"# Code generated by a tool. DO NOT EDIT.\nimport asyncio\nasync def send():\n    {_YIELD}\n    {_YIELD}\n"
    )

    assert _lines(source) == []


def test_accepts_a_file_that_does_not_parse() -> None:
    assert _lines(f"import asyncio\nasync def send(:\n    {_YIELD}\n    {_YIELD}\n") == []


def test_names_the_replacement() -> None:
    source = f"import asyncio\nasync def test_mailer():\n    {_YIELD}\n    {_YIELD}\n"

    [finding] = NoGuessedEventLoopTurns().check(Path(_TEST_FILE), source)

    assert finding.format().startswith(f"{_TEST_FILE}:3:5: SARJ851 warning: This waits a guessed number of event-loop")
    assert "under a timeout" in finding.message
    assert "until the loop has no queued work" in finding.message
