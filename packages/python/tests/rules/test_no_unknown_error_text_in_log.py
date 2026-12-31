from pathlib import Path

import pytest
from sarj_rule_contracts import EvaluationCase, ExpectedOutcome, Language
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_unknown_error_text_in_log import NoUnknownErrorTextInLog


_CASE_PATH = Path("rooms/closing.py")
_HEAD = """\
import asyncio
import logging
from loguru import logger


class RoomGoneError(Exception):
    pass


"""
_TRY = _HEAD + "async def close(rooms, room_id):\n    try:\n        await rooms.delete(room_id)\n"


def _handler(body: str, name: str, expected: ExpectedOutcome, *, caught: str = "Exception") -> EvaluationCase:
    lines = "".join(f"        {line}\n" for line in body.splitlines())
    return EvaluationCase(name, Language.PYTHON, f"{_TRY}    except {caught} as error:\n{lines}", expected)


def _module(body: str, name: str, expected: ExpectedOutcome) -> EvaluationCase:
    return EvaluationCase(name, Language.PYTHON, _HEAD + body, expected)


_BAD = ExpectedOutcome.MATCH
_GOOD = ExpectedOutcome.NO_MATCH

CASES = (
    _handler("logger.warning('failed', error=str(error))", "str-field", _BAD),
    _handler("logger.warning('failed', error=error)", "bare-field", _BAD),
    _handler("logger.warning('failed', error=repr(error))", "repr-field", _BAD),
    _handler("logger.warning(f'failed: {type(error).__name__}: {error!r}')", "f-string", _BAD),
    _handler("logging.warning('failed: %s', error)", "standard-logging", _BAD),
    _handler("logger.warning('failed: %s' % error)", "percent", _BAD),
    _handler("logger.warning('failed: ' + str(error))", "concatenation", _BAD),
    _handler("logger.warning('failed: {}'.format(error))", "format-method", _BAD),
    _handler("logger.warning('failed', error=str(error)[:200])", "truncated", _BAD),
    _handler("logger.warning('failed', error=str(error).strip().splitlines()[0])", "first-line", _BAD),
    _handler("logger.warning('failed', error=str(error) or type(error).__name__)", "or-type", _BAD),
    _handler("logger.warning('failed', error=error.args[0])", "args", _BAD),
    _handler("logger.warning('failed', extra={'error': str(error)})", "extra", _BAD),
    _handler("logger.warning('failed', **{'error': str(error)})", "expanded-dict", _BAD),
    _handler("logger.bind(error=str(error)).warning('failed')", "bound-field", _BAD),
    _handler("detail = f'{error}'\nlogger.warning('failed', detail=detail)", "local-variable", _BAD),
    _handler("detail = 'x: '\ndetail += str(error)\nlogger.warning(detail)", "augmented", _BAD),
    _handler("detail = str(error)\ndetail += '.'\nlogger.warning(detail)", "augmented-later", _BAD),
    _handler("if (detail := str(error)):\n    logger.warning(detail)", "walrus", _BAD),
    _handler(
        "if room_id:\n    detail = str(error)\nelse:\n    detail = 'none'\nlogger.warning(detail)", "one-branch", _BAD
    ),
    _handler("logger.warning('failed', error=str(error))", "base-exception", _BAD, caught="BaseException"),
    _handler("logger.warning('failed', error=str(error))", "tuple-with-broad", _BAD, caught="(OSError, Exception)"),
    _handler("logger.warning('failed', error_type=type(error).__name__)", "type-only", _GOOD),
    _handler("logger.warning('failed', status=error.status_code)", "attribute", _GOOD),
    _handler("logger.warning('failed', status=getattr(error, 'status_code', None))", "getattr", _GOOD),
    _handler("logger.warning('failed', error=describe(error))", "own-helper", _GOOD),
    _handler("logger.exception('failed')", "traceback-only", _GOOD),
    _handler("logger.opt(exception=error).warning('failed')", "opt-only", _GOOD),
    _handler("logger.warning('failed', exc_info=error)", "exc-info-only", _GOOD),
    _handler("logger.warning('failed', error=str(error))", "named-class", _GOOD, caught="RoomGoneError"),
    _handler("raise RuntimeError(str(error)) from error", "raised-again", _GOOD),
    _handler("detail = str(error)\ndetail = 'fixed'\nlogger.warning(detail)", "cleared", _GOOD),
    _handler("error = RoomGoneError('fixed')\nlogger.warning('failed', error=str(error))", "rebound", _GOOD),
    _handler("logger.warning('failed', error=str(room_id))", "other-name", _GOOD),
    _handler(
        "try:\n    clean()\nexcept OSError as error:\n    logger.warning('failed', error=str(error))",
        "nested-named-handler",
        _GOOD,
    ),
    _handler(
        "if isinstance(error, RoomGoneError):\n    logger.info('gone', reason=str(error))", "narrowed-by-if", _GOOD
    ),
    _handler(
        "if isinstance(error, RoomGoneError):\n    pass\nelse:\n    logger.info('gone', reason=str(error))",
        "other-side-of-narrowing",
        _BAD,
    ),
    _handler(
        "if not isinstance(error, (RoomGoneError, OSError)):\n    raise\nlogger.info('gone', reason=str(error))",
        "narrowed-by-exit",
        _GOOD,
    ),
    _handler(
        "if isinstance(error, RoomGoneError):\n    return\nlogger.info('failed', reason=str(error))",
        "known-class-left-early",
        _BAD,
    ),
    _handler(
        "if room_id and isinstance(error, RoomGoneError):\n    logger.info('gone', reason=str(error))",
        "narrowed-by-and",
        _GOOD,
    ),
    _handler(
        "if room_id or isinstance(error, RoomGoneError):\n    logger.info('gone', reason=str(error))",
        "or-does-not-narrow",
        _BAD,
    ),
    _handler("assert isinstance(error, RoomGoneError)\nlogger.info('gone', reason=str(error))", "assert", _GOOD),
    _handler("if type(error) is RoomGoneError:\n    logger.info('gone', reason=str(error))", "type-is", _GOOD),
    _handler(
        "logger.info('gone', reason=str(error) if isinstance(error, RoomGoneError) else None)",
        "narrowed-by-conditional",
        _GOOD,
    ),
    _handler(
        "match error:\n    case RoomGoneError() | OSError():\n        logger.info('gone', reason=str(error))",
        "narrowed-by-case",
        _GOOD,
    ),
    _handler(
        "match error:\n    case RoomGoneError():\n        pass\n    case _:\n        logger.info('x', reason=str(error))",
        "wildcard-case",
        _BAD,
    ),
    _handler(
        "match error:\n    case RoomGoneError():\n        reason = str(error)\n    case _:\n        reason = None\n"
        "logger.info('gone', reason=reason)",
        "text-of-known-class-only",
        _GOOD,
    ),
    _handler("logger.warning('failed', error=str(error))  # sarj-noqa: SARJ854 -- shown", "suppressed", _GOOD),
    _module(
        "async def run(tasks):\n    try:\n        await tasks\n    except* Exception as error:\n"
        "        logger.warning('failed', error=str(error))\n",
        "exception-group",
        _GOOD,
    ),
    _module(
        "def report(error: Exception) -> None:\n    logger.warning('failed', error=str(error))\n", "parameter", _BAD
    ),
    _module(
        "def report(*, error: BaseException | None = None) -> None:\n    logger.warning('failed', error=error)\n",
        "optional-parameter",
        _BAD,
    ),
    _module(
        "def report(error: RoomGoneError) -> None:\n    logger.warning('failed', error=str(error))\n",
        "named-parameter",
        _GOOD,
    ),
    _module(
        "def report(error: Exception) -> None:\n    def show(error: str) -> None:\n        logger.warning(error)\n",
        "inner-parameter",
        _GOOD,
    ),
    _module("def report(task):\n    logger.error('failed', error=task.exception())\n", "task-result", _BAD),
    _module(
        "def render(template, values):\n    try:\n        return template.format(**values)\n"
        "    except Exception as error:\n        logger.warning('failed', error=str(error))\n",
        "local-code-only",
        _GOOD,
    ),
    _module(
        "def report(task):\n    try:\n        task.result()\n"
        "    except Exception as error:\n        logger.warning('failed', error=str(error))\n",
        "finished-task-result",
        _BAD,
    ),
    _module(
        "def session(pool):\n    try:\n        yield pool\n"
        "    except Exception as error:\n        logger.warning('failed', error=str(error))\n",
        "body-of-a-with-block",
        _BAD,
    ),
    _module(
        "def report(task):\n    if (error := task.exception()) is not None:\n        logger.error('x', error=str(error))\n",
        "task-result-walrus",
        _BAD,
    ),
    _module(
        "def report(task):\n    match task.exception():\n        case None:\n            pass\n"
        "        case error:\n            logger.error('x', error=str(error))\n",
        "task-result-capture",
        _BAD,
    ),
    _module(
        "def report(task):\n    match task.exception():\n        case RoomGoneError() as error:\n"
        "            logger.error('x', error=str(error))\n",
        "task-result-named-capture",
        _GOOD,
    ),
    _module(
        "async def run(jobs):\n    for result in await asyncio.gather(*jobs, return_exceptions=True):\n"
        "        if isinstance(result, BaseException):\n            logger.error('x', error=str(result))\n",
        "gathered-result",
        _BAD,
    ),
    _module(
        "async def run(jobs):\n    for result in await asyncio.gather(*jobs, return_exceptions=True):\n"
        "        match result:\n            case Exception() as failed:\n                logger.error('x', error=str(failed))\n",
        "gathered-case",
        _BAD,
    ),
    _module(
        "class Exception:\n    pass\n\ndef report(error: Exception) -> None:\n    logger.info('x', value=str(error))\n",
        "shadowed-exception",
        _GOOD,
    ),
    EvaluationCase(
        "generated", Language.PYTHON, f"# @generated\n{_TRY}    except Exception as e:\n        logger.info(e)\n"
    ),
    EvaluationCase("malformed", Language.PYTHON, _TRY.replace("def close(", "def close:(")),
)


def test_documented_examples() -> None:
    verify_native_rule(NoUnknownErrorTextInLog, analyze)


@pytest.mark.parametrize("case", CASES, ids=tuple(case.case_id for case in CASES))
def test_labeled_cases(case: EvaluationCase) -> None:
    findings = NoUnknownErrorTextInLog().check(_CASE_PATH, case.source)
    assert len(findings) == (1 if case.expected is ExpectedOutcome.MATCH else 0)
    assert all(finding.severity is Severity.WARNING and not finding.fixes for finding in findings)


def test_message_says_when_the_traceback_repeats_the_text(subtests: pytest.Subtests) -> None:
    for call, names_the_traceback in (
        ("logger.warning('failed', error=str(error))", False),
        ("logger.exception('failed', error=str(error))", True),
        ("logger.opt(exception=error).error('failed: {}', error)", True),
        ("logger.opt(exception=False).error('failed: {}', error)", False),
        ("logging.error('failed: %s', error, exc_info=True)", True),
    ):
        with subtests.test(call):
            [finding] = NoUnknownErrorTextInLog().check(
                _CASE_PATH, f"{_TRY}    except Exception as error:\n        {call}\n"
            )
            assert ("traceback" in finding.message) is names_the_traceback


def test_long_expressions_and_assignment_chains_do_not_stop_the_scan() -> None:
    joined = " + ".join(["'x'"] * 900)
    chain = "".join(f"        text = text + '{index}'\n" for index in range(1500))
    source = (
        f"{_TRY}    except Exception as error:\n        text = str(error)\n{chain}        logger.info(text, {joined})\n"
    )
    assert len(NoUnknownErrorTextInLog().check(_CASE_PATH, source)) == 1


def test_tests_are_not_checked() -> None:
    source = f"{_TRY}    except Exception as error:\n        logger.warning(str(error))\n"
    assert not NoUnknownErrorTextInLog().check(Path("tests/test_closing.py"), source)
