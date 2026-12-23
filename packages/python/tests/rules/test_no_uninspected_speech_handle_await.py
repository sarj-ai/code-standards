from pathlib import Path

import pytest
from sarj_rule_contracts import EvaluationCase, ExpectedOutcome, Language
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_uninspected_speech_handle_await import NoUninspectedSpeechHandleAwait


_BAD = """\
import livekit


async def confirm(session) -> None:
    handle = session.say("ready")
    await handle
    mark_confirmed()
"""
_HELPER = """\
import livekit


async def play_farewell(session, message) -> None:
    await session.say(message)


async def say_farewell(session, message) -> None:
    try:
        await play_farewell(session, message)
    except RuntimeError:
        return
    await pause()


async def end_call(session) -> None:
    await say_farewell(session, "goodbye")
    await remove_caller()
"""
_CASE_PATH = Path("jobs/speech.py")


CASES = (
    EvaluationCase("awaited-handle", Language.PYTHON, _BAD, ExpectedOutcome.MATCH),
    EvaluationCase(
        "direct-await",
        Language.PYTHON,
        _BAD.replace('    handle = session.say("ready")\n    await handle', '    await session.say("ready")'),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "direct-await-playout",
        Language.PYTHON,
        _BAD.replace(
            '    handle = session.say("ready")\n    await handle', '    await session.say("ready").wait_for_playout()'
        ),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "direct-await-result-used",
        Language.PYTHON,
        _BAD.replace(
            '    handle = session.say("ready")\n    await handle',
            '    if (await session.say("ready")).interrupted:\n        return',
        ),
    ),
    EvaluationCase(
        "direct-await-result-passed",
        Language.PYTHON,
        _BAD.replace('    handle = session.say("ready")\n    await handle', '    check(await session.say("ready"))'),
    ),
    EvaluationCase(
        "annotated-assignment",
        Language.PYTHON,
        _BAD.replace("handle =", "handle: object ="),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "walrus-assignment",
        Language.PYTHON,
        _BAD.replace(
            '    handle = session.say("ready")\n    await handle', '    await (handle := session.say("ready"))'
        ),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "self-session-receiver",
        Language.PYTHON,
        _BAD.replace("session.say(", "self.session.say(").replace("(session)", "(self)"),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "inspected-next-iteration",
        Language.PYTHON,
        "import livekit\n\n\nasync def run(session, lines):\n    handle = None\n    for line in lines:\n        if handle is not None and handle.exception():\n            return\n        handle = session.say(line)\n        await handle\n",
    ),
    EvaluationCase(
        "inspected-in-later-closure",
        Language.PYTHON,
        _BAD.replace("    mark_confirmed()", "    return lambda: handle.exception()"),
    ),
    EvaluationCase(
        "loop-without-inspection",
        Language.PYTHON,
        "import livekit\n\n\nasync def run(session, lines):\n    for line in lines:\n        handle = session.say(line)\n        await handle\n    save_lines()\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "comment-only-livekit",
        Language.PYTHON,
        _BAD.replace("import livekit\n", "# livekit notes\n"),
    ),
    EvaluationCase(
        "from-import",
        Language.PYTHON,
        _BAD.replace("import livekit\n", "from livekit.agents import Agent\n"),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "generate-reply",
        Language.PYTHON,
        _BAD.replace("session.say(", "session.generate_reply(instructions="),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "wait-for-playout",
        Language.PYTHON,
        _BAD.replace("await handle", "await handle.wait_for_playout()"),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "read-before-await-does-not-count",
        Language.PYTHON,
        _BAD.replace("    await handle", "    log(handle)\n    await handle"),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "exception-read",
        Language.PYTHON,
        _BAD.replace("    mark_confirmed()", "    if handle.exception() is not None:\n        return"),
    ),
    EvaluationCase(
        "say-exception-only",
        Language.PYTHON,
        _BAD.replace("    mark_confirmed()", "    if handle.exception():\n        return\n    mark_confirmed()"),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "say-exception-and-chat-items",
        Language.PYTHON,
        _BAD.replace(
            "    mark_confirmed()",
            "    if handle.exception() or not handle.chat_items:\n        return\n    mark_confirmed()",
        ),
    ),
    EvaluationCase(
        "reply-exception-only",
        Language.PYTHON,
        _BAD.replace("session.say(", "session.generate_reply(instructions=").replace(
            "    mark_confirmed()", "    if handle.exception():\n        return\n    mark_confirmed()"
        ),
    ),
    EvaluationCase(
        "helper-inspects", Language.PYTHON, _BAD.replace("mark_confirmed()", "return heard_in_full(handle)")
    ),
    EvaluationCase("returned", Language.PYTHON, _BAD.replace("mark_confirmed()", "return handle")),
    EvaluationCase("not-a-speech-call", Language.PYTHON, _BAD.replace("session.say(", "session.fetch(")),
    EvaluationCase("no-livekit", Language.PYTHON, _BAD.replace("import livekit\n", "import other\n")),
    EvaluationCase(
        "nested-function-not-attributed",
        Language.PYTHON,
        "import livekit\n\n\nasync def outer(session):\n    handle = session.say('x')\n\n    async def inner():\n        await handle\n\n    return inner\n",
    ),
    EvaluationCase(
        "exact-suppression",
        Language.PYTHON,
        _BAD.replace("await handle\n", "await handle  # sarj-noqa: SARJ651 -- fire and forget filler speech\n"),
    ),
    EvaluationCase("last-line-of-turn", Language.PYTHON, _BAD.replace("    mark_confirmed()\n", "")),
    EvaluationCase("hint-assigned", Language.PYTHON, _BAD.replace("mark_confirmed()", "self.asked = 'amount'")),
    EvaluationCase("hint-built", Language.PYTHON, _BAD.replace("mark_confirmed()", "self.asked = amount_note(name)")),
    EvaluationCase("local-record", Language.PYTHON, _BAD.replace("mark_confirmed()", "quote = Quote(fee=1)")),
    EvaluationCase("record-reset", Language.PYTHON, _BAD.replace("mark_confirmed()", "self.quote = Quote()")),
    EvaluationCase(
        "record-validated",
        Language.PYTHON,
        _BAD.replace("mark_confirmed()", "self.quote = Quote.model_validate(data)"),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "record-stored",
        Language.PYTHON,
        _BAD.replace("mark_confirmed()", "self.quote = Quote(fee=1)"),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "record-dumped-into-item",
        Language.PYTHON,
        _BAD.replace("mark_confirmed()", 'state["quote"]: object = models.Quote(fee=1).model_dump()'),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "record-stored-after-check",
        Language.PYTHON,
        _BAD.replace(
            "    mark_confirmed()", "    if not handle.chat_items:\n        return\n    self.quote = Quote(fee=1)"
        ),
    ),
    EvaluationCase("action-named-value", Language.PYTHON, _BAD.replace("mark_confirmed()", "note = mark_note()")),
    EvaluationCase("other-verb", Language.PYTHON, _BAD.replace("mark_confirmed()", "note_asked()")),
    EvaluationCase(
        "returns-before-action",
        Language.PYTHON,
        _BAD.replace("    await handle\n", "    if ready:\n        await handle\n        return\n"),
    ),
    EvaluationCase(
        "action-after-branch",
        Language.PYTHON,
        _BAD.replace("    await handle\n", "    if ready:\n        await handle\n"),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "awaited-hang-up",
        Language.PYTHON,
        _BAD.replace("mark_confirmed()", "await self.hangup()"),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase("helper-speech-then-caller-acts", Language.PYTHON, _HELPER, ExpectedOutcome.MATCH),
    EvaluationCase(
        "helper-speech-then-caller-returns", Language.PYTHON, _HELPER.replace("    await remove_caller()\n", "")
    ),
    EvaluationCase("generated", Language.PYTHON, "# @generated\n" + _BAD),
    EvaluationCase("malformed", Language.PYTHON, _BAD.replace("async def confirm(", "async def confirm:(")),
)


@pytest.mark.parametrize("case", CASES, ids=tuple(case.case_id for case in CASES))
def test_labeled_cases(case: EvaluationCase) -> None:
    findings = NoUninspectedSpeechHandleAwait().check(_CASE_PATH, case.source)
    assert len(findings) == (1 if case.expected is ExpectedOutcome.MATCH else 0)
    assert all(finding.severity is Severity.ERROR and not finding.fixes for finding in findings)


def test_diagnostic_points_to_await() -> None:
    [finding] = NoUninspectedSpeechHandleAwait().check(_CASE_PATH, _BAD)
    assert _BAD.splitlines()[finding.line - 1][finding.col - 1 :].startswith("await handle")
    assert "then `mark_confirmed` acts" in finding.message


def test_stored_record_is_named_by_its_target() -> None:
    source = _BAD.replace("mark_confirmed()", "self.quote = Quote(fee=1)")
    [finding] = NoUninspectedSpeechHandleAwait().check(_CASE_PATH, source)
    assert "then `self.quote = ...` acts" in finding.message


def test_helper_speech_is_reported_at_the_speech() -> None:
    [finding] = NoUninspectedSpeechHandleAwait().check(_CASE_PATH, _HELPER)
    assert _HELPER.splitlines()[finding.line - 1].strip() == "await session.say(message)"
    assert "then `remove_caller` acts" in finding.message


@pytest.mark.parametrize(
    "path",
    [pytest.param(Path("jobs/test_speech.py"), id="unit-test"), pytest.param(Path("jobs/conftest.py"), id="conftest")],
)
def test_test_sources_are_excluded(path: Path) -> None:
    assert NoUninspectedSpeechHandleAwait().check(path, _BAD) == []


def test_documented_examples() -> None:
    verify_native_rule(NoUninspectedSpeechHandleAwait, analyze)
