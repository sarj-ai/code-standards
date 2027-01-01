import ast
import asyncio
from contextlib import aclosing
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from sarj_python_lint.rules.no_unclosed_forwarded_async_generator import NoUnclosedForwardedAsyncGenerator


if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Callable


_FRAMES = """\
async def frames(voice):
    try:
        yield voice
    finally:
        await voice.close()
"""
_LOUDER = """\
async def louder(voice):
    async for frame in frames(voice):
        yield frame
"""
_SPEECH = f"{_FRAMES}\n\n{_LOUDER}"
_CLOSED = """\
async def louder(voice):
    quiet = frames(voice)
    try:
        async for frame in quiet:
            yield frame
    finally:
        await quiet.aclose()
"""
_LIVEKIT = """\
from livekit.agents import Agent


class Guide(Agent):
    async def llm_node(self, context, tools, settings):
        async for chunk in Agent.default.llm_node(self, context, tools, settings):
            yield chunk
"""


def _method(source: str) -> str:
    body = source.replace("(voice)", "(self, voice)").replace("in frames(self, voice)", "in self.frames(voice)")
    return "class Speaker:\n" + "".join(f"    {line}\n" if line else "\n" for line in body.splitlines())


def _frames(*body: str) -> str:
    lines = "".join(f"    {line}\n" for line in body)
    return f"async def frames(voice):\n{lines}\n\n{_LOUDER}"


_REPORTED = {
    "finally": _SPEECH,
    "outer-defined-first": f"{_LOUDER}\n\n{_FRAMES}",
    "method": _method(_SPEECH),
    "override": _method(_SPEECH).replace("    async def louder", "    @override\n    async def louder"),
    "async-with": _frames("async with voice.connect() as connection:", "    yield connection"),
    "sync-with": _frames("with voice.opened() as connection:", "    yield connection"),
    "entered-resource": _frames("async with voice:", "    yield voice"),
    "timeout-and-connection": _frames("async with timeout(1), voice.connect():", "    yield voice"),
    "yield-in-handler": _frames(
        "try:", "    await voice.ready()", "except OSError:", "    yield b''", "finally:", "    await voice.close()"
    ),
    "named-generator": _SPEECH.replace(
        "    async for frame in frames(voice):", "    quiet = frames(voice)\n    async for frame in quiet:"
    ),
    "annotated-generator": _SPEECH.replace(
        "    async for frame in frames(voice):",
        "    quiet: AsyncGenerator[bytes] = frames(voice)\n    async for frame in quiet:",
    ),
    "conditional-yield": _SPEECH.replace(
        "        yield frame", "        match frame:\n            case bytes():\n                yield frame"
    ),
    "inside-try": _LOUDER.replace("    async for", "    try:\n        async for").replace(
        "        yield frame", "            yield frame\n    except OSError:\n        return"
    )
    + f"\n\n{_FRAMES}",
    "livekit": _LIVEKIT,
    "livekit-voice-module": _LIVEKIT.replace("livekit.agents", "livekit.agents.voice"),
    "livekit-super": _LIVEKIT.replace("Agent.default.llm_node(self, ", "super().llm_node("),
    "nested-function": "def stream(voice):\n"
    + "".join(f"    {line}\n" if line else "\n" for line in _SPEECH.splitlines())
    + "\n    return louder(voice)\n",
}
_SILENT = {
    "closed": f"{_FRAMES}\n\n{_CLOSED}",
    "aclosing": _SPEECH.replace(
        "    async for frame in frames(voice):\n        yield frame",
        "    async with aclosing(frames(voice)) as quiet:\n        async for frame in quiet:\n            yield frame",
    ),
    "named-then-aclosing": _SPEECH.replace(
        "    async for frame in frames(voice):\n        yield frame",
        "    quiet = frames(voice)\n    async with aclosing(quiet):\n"
        "        async for frame in quiet:\n            yield frame",
    ),
    "no-cleanup": _frames("yield voice", "yield voice"),
    "cleanup-elsewhere": _frames(
        "try:", "    await voice.ready()", "finally:", "    await voice.close()", "yield voice"
    ),
    "yield-in-finally": _frames("try:", "    await voice.ready()", "finally:", "    yield voice"),
    "only-handlers": _frames("try:", "    yield voice", "except OSError:", "    return"),
    "suppress": _frames("with contextlib.suppress(OSError):", "    yield voice"),
    "timeout": _frames("async with asyncio.timeout(1):", "    yield voice"),
    "anyio-timeout": _frames("with anyio.move_on_after(1):", "    yield voice"),
    "yield-before-entering": _frames("with open((yield voice)) as recording:", "    recording.close()"),
    "name-captured-by-a-pattern": _SPEECH.replace(
        "    async for frame in frames(voice):",
        "    match voice:\n        case [frames]:\n            pass\n    async for frame in frames(voice):",
    ),
    "forwards-a-parameter": _frames("async for frame in voice:", "    yield frame"),
    "cleanup-in-nested-function": _frames(
        "def close():", "    with voice.opened():", "        return 1", "yield close()"
    ),
    "consumed-not-forwarded": _SPEECH.replace("        yield frame", "        await voice.play(frame)"),
    "yield-after-the-loop": _SPEECH.replace("        yield frame", "        last = frame\n    yield last"),
    "yield-in-else": _SPEECH.replace("        yield frame", "        last = frame\n    else:\n        yield last"),
    "coroutine": _SPEECH.replace("yield voice", "return voice"),
    "other-decorator": _SPEECH.replace("async def frames", "@retried\nasync def frames"),
    "context-manager": _SPEECH.replace("async def louder", "@asynccontextmanager\nasync def louder"),
    "parameter-shadows": _SPEECH.replace("louder(voice)", "louder(voice, frames)"),
    "two-definitions": f"{_FRAMES}\n\n{_SPEECH}",
    "other-object": _method(_SPEECH).replace("self.frames(voice)", "voice.frames(voice)"),
    "other-class": f"class Source:\n    pass\n\n\n{_method(_LOUDER)}\n\n{_FRAMES}",
    "attribute-with-the-parameter-name": _method(_SPEECH).replace(
        "        async for frame in self.frames(voice):",
        "        self.voice = self.frames(1)\n        async for frame in voice:",
    ),
    "imported-beside-a-nested-namesake": "from toolkit import frames\n\n\ndef other():\n"
    + "".join(f"    {line}\n" for line in _FRAMES.splitlines())
    + f"\n\n{_LOUDER}",
    "nested-elsewhere": "def other():\n" + "".join(f"    {line}\n" for line in _FRAMES.splitlines()) + f"\n\n{_LOUDER}",
    "global-generator": _SPEECH.replace(
        "    async for frame in frames(voice):",
        "    global quiet\n    quiet = frames(voice)\n    async for frame in quiet:",
    ),
    "super-of-a-local-class": _LIVEKIT.replace("Agent.default.llm_node(self, ", "super().llm_node(").replace(
        "Guide(Agent)", "Guide(Base)"
    )
    + "\n\nclass Base:\n    async def llm_node(self, context, tools, settings):\n        yield context\n",
    "super-beside-livekit-media": _LIVEKIT.replace("Agent.default.llm_node(self, ", "super().llm_node(").replace(
        "livekit.agents", "livekit.rtc"
    ),
    "recursive": "async def louder(voice):\n    async for frame in louder(voice):\n        yield frame\n",
    "livekit-plain-node": _LIVEKIT.replace("llm_node", "transcription_node"),
    "super-without-livekit": _LIVEKIT.replace("Agent.default.llm_node(self, ", "super().llm_node(").replace(
        "livekit.agents", "toolkit.agents"
    ),
    "other-super-method": _LIVEKIT.replace("Agent.default.llm_node(self, ", "super().reply("),
    "other-agent": _LIVEKIT.replace("livekit.agents", "toolkit.agents"),
    "suppressed": _SPEECH.replace("in frames(voice):", "in frames(voice):  # sarj-noqa: SARJ878 -- closed by the pool"),
}


def _findings(source: str, path: str = "app/speech.py") -> list[str]:
    ast.parse(source)
    lines = source.splitlines()
    return [
        lines[finding.line - 1].strip() for finding in NoUnclosedForwardedAsyncGenerator().check(Path(path), source)
    ]


@pytest.mark.parametrize("source", [pytest.param(source, id=name) for name, source in _REPORTED.items()])
def test_reports_a_forwarded_generator_that_stays_open(source: str) -> None:
    [line] = _findings(source)
    assert line.startswith("async for ")


@pytest.mark.parametrize("source", [pytest.param(source, id=name) for name, source in _SILENT.items()])
def test_leaves_closed_and_trivial_generators_alone(source: str) -> None:
    assert _findings(source) == []


def test_reports_every_generator_in_a_chain() -> None:
    chain = _LOUDER.replace("louder", "slower").replace("frames(voice)", "louder(voice)")
    assert _findings(f"{_SPEECH}\n\n{chain}") == [
        "async for frame in frames(voice):",
        "async for frame in louder(voice):",
    ]


def test_names_the_generator_to_close() -> None:
    [finding] = NoUnclosedForwardedAsyncGenerator().check(Path("app/speech.py"), _method(_SPEECH))
    assert "before `self.frames` has cleaned up" in finding.message


def test_skips_tests() -> None:
    assert _findings(_SPEECH, "tests/test_speech.py") == []


@pytest.mark.parametrize("closes", [False, True])
def test_closing_the_outer_generator_waits_only_for_an_inner_one_it_closes(*, closes: bool) -> None:
    events: list[str] = []

    async def inner() -> AsyncGenerator[int]:
        try:
            yield 1
        finally:
            await asyncio.sleep(0)
            events.append("inner closed")

    async def forwarding() -> AsyncGenerator[int]:
        async for item in inner():
            yield item

    async def closing() -> AsyncGenerator[int]:
        opened = inner()
        try:
            async for item in opened:
                yield item
        finally:
            await opened.aclose()

    async def close_after_the_first_item(outer: Callable[[], AsyncGenerator[int]]) -> None:
        async with aclosing(outer()) as items:
            await anext(items)
        events.append("outer closed")

    asyncio.run(close_after_the_first_item(closing if closes else forwarding))
    assert events[0] == ("inner closed" if closes else "outer closed")
