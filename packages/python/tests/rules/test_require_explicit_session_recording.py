from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rules.require_explicit_session_recording import RequireExplicitSessionRecording


_FILE = """\
from livekit import agents
from livekit.agents import Agent, AgentSession, JobContext


async def entrypoint(ctx: JobContext, agent: Agent) -> None:
    session = AgentSession()
    {call}
"""


def _messages(source: str, path: str = "app/agent.py") -> list[str]:
    return [item.message for item in RequireExplicitSessionRecording().check(Path(path), source)]


def test_documented_examples() -> None:
    verify_native_rule(RequireExplicitSessionRecording, analyze)


def test_reports_a_start_that_does_not_say_what_is_recorded(subtests: pytest.Subtests) -> None:
    for call in (
        "await session.start(agent=agent, room=ctx.room)",
        "await session.start(agent, room=ctx.room)",
        "await AgentSession().start(agent, room=ctx.room)",
        "await ctx.proc.userdata['session'].start(agent=agent, room=ctx.room)",
        "run = session.start(agent=agent, room=ctx.room, capture_run=True)",
    ):
        with subtests.test(call):
            [message] = _messages(_FILE.format(call=call))
            assert "without `record=`" in message


def test_reads_the_annotation_of_a_parameter(subtests: pytest.Subtests) -> None:
    for annotation in ("AgentSession", "AgentSession[int]", "agents.AgentSession", "agents.voice.AgentSession"):
        source = (
            "from livekit import agents\nfrom livekit.agents import AgentSession\n\n\n"
            f"async def begin(session: {annotation}, agent, room):\n    await session.start(agent, room=room)\n"
        )
        with subtests.test(annotation):
            assert len(_messages(source)) == 1


def test_names_the_options_that_stay_on(subtests: pytest.Subtests) -> None:
    for options, missing in (
        ('{"audio": False}', "`transcript`, `traces`, `logs`"),
        ('{"redaction": True}', "`audio`, `transcript`, `traces`, `logs`"),
        ('{"audio": False, "transcript": False, "traces": False}', "`logs`"),
        ("{}", "`audio`, `transcript`, `traces`, `logs`"),
    ):
        with subtests.test(options):
            call = f"await session.start(agent=agent, room=ctx.room, record={options})"
            [message] = _messages(_FILE.format(call=call))
            assert f"leaves out: {missing}." in message


def test_accepts_a_decision(subtests: pytest.Subtests) -> None:
    for option in (
        "record=False",
        "record=True",
        "record=MAY_UPLOAD",
        "record={**BASE, 'audio': False}",
        "record={AUDIO: False}",
        "record={'audio': True, 'transcript': False, 'traces': True, 'logs': False}",
        "**options",
    ):
        with subtests.test(option):
            assert _messages(_FILE.format(call=f"await session.start(agent=agent, room=ctx.room, {option})")) == []


def test_ignores_other_starts(subtests: pytest.Subtests) -> None:
    for call in (
        "await session.start(agent)",
        "await avatar.start(session, room=ctx.room)",
        "await player.start(room=ctx.room, agent_session=session)",
    ):
        with subtests.test(call):
            assert _messages(_FILE.format(call=call)) == []


def test_needs_the_sdk_and_production_code() -> None:
    call = "await session.start(agent=agent, room=ctx.room)"
    assert _messages(f"# livekit\nasync def begin(session, agent, ctx):\n    {call}\n") == []
    assert _messages(_FILE.format(call=call), "tests/test_agent.py") == []


def test_a_rebound_name_is_not_a_session() -> None:
    source = _FILE.format(call="session = make()\n    await session.start(agent, room=ctx.room)")
    assert _messages(source) == []
