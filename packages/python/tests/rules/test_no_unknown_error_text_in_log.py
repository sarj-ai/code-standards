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
    _handler("logger.warning('failed', exception=str(error))", "loguru-field-named-exception", _BAD),
    _handler("logger.warning('failed', stack_info=str(error))", "loguru-field-named-stack-info", _BAD),
    _handler("text = str(error)\nif not text:\n    text = 'none'\nlogger.info(text)", "default-for-empty-text", _BAD),
    _handler(
        "text = str(error)\nif len(text) > 200:\n    text = text[:200] + '...'\nlogger.info(text)",
        "cut-when-long",
        _BAD,
    ),
    _handler(
        "text = str(error)\nif room_id:\n    text = 'a'\nelse:\n    text = 'b'\nlogger.info(text)",
        "replaced-on-every-branch",
        _GOOD,
    ),
    _handler(
        "text = 'none'\nif room_id:\n    text = str(error)\n    raise\nlogger.info(text)", "branch-that-leaves", _GOOD
    ),
    _handler("kind, text = type(error).__name__, str(error)\nlogger.info(text)", "second-of-two-values", _BAD),
    _handler("kind, text = type(error).__name__, str(error)\nlogger.info(kind)", "first-of-two-values", _GOOD),
    _handler("first = text = str(error)\nlogger.info(first)", "chained-assignment", _BAD),
    _handler("logger.info('x', error=str(error).replace('a', 'b'))", "replaced-letters", _BAD),
    _handler("logger.info(' '.join(error.args))", "joined-args", _BAD),
    _handler("logger.info('x', extra=dict(error=format(error)))", "dict-call", _BAD),
    _handler(
        "fields = {'room': room_id}\nfields['error'] = str(error)\nlogger.info('x', **fields)", "filled-dict", _BAD
    ),
    _handler("fields = {}\nfields.update(error=str(error))\nlogger.info('x', extra=fields)", "updated-dict", _BAD),
    _handler("fields = {'type': 'x', 'text': str(error)}\nlogger.info(fields['type'])", "one-key-of-a-dict", _GOOD),
    _handler("log = logger.bind(error=str(error))\nlog.info('failed')", "kept-bound-logger", _BAD),
    _handler("with logger.contextualize(error=str(error)):\n    clean()", "context-field", _BAD),
    _handler("logger.exception('failed', error=str(error))", "field-beside-a-traceback", _BAD),
    _handler(
        "match error:\n    case _ if isinstance(error, RoomGoneError):\n        logger.info(str(error))",
        "narrowed-by-guard",
        _GOOD,
    ),
    _handler(
        "if isinstance(error, RoomGoneError):\n    pass\nelse:\n    raise error\nlogger.info(str(error))",
        "other-classes-left-in-else",
        _GOOD,
    ),
    _handler(
        "match error:\n    case RoomGoneError():\n        pass\n    case _:\n        raise\nlogger.info(str(error))",
        "other-classes-left-in-case",
        _GOOD,
    ),
    _handler(
        "if isinstance(error, RoomGoneError):\n    kind = 1\nelif isinstance(error, OSError):\n    kind = 2\n"
        "else:\n    raise\nlogger.info(str(error), kind)",
        "other-classes-left-after-elif",
        _GOOD,
    ),
    _handler(
        "if isinstance(error, RoomGoneError):\n    kind = 1\nelif room_id:\n    kind = 2\n"
        "else:\n    raise\nlogger.info(str(error), kind)",
        "one-branch-does-not-narrow",
        _BAD,
    ),
    _handler(
        "text = str(error)\nif isinstance(error, RoomGoneError):\n    logger.info(text)",
        "text-taken-before-narrowing",
        _GOOD,
    ),
    _handler(
        "if isinstance(error, Exception):\n    logger.info(str(error))",
        "named-class-is-not-widened",
        _GOOD,
        caught="RoomGoneError",
    ),
    _handler("if type(error) in (RoomGoneError, OSError):\n    logger.info(str(error))", "type-in", _GOOD),
    _handler(
        "text = str(error)\nfor error in items:\n    if isinstance(error, RoomGoneError):\n        logger.info(text)",
        "check-of-another-loop-variable",
        _BAD,
    ),
    _handler(
        "text = str(error)\nerror = other()\nassert isinstance(error, RoomGoneError)\nlogger.info(text)",
        "check-after-rebinding",
        _BAD,
    ),
    _handler(
        "if not isinstance(error, RoomGoneError):\n    error = RoomGoneError('fixed')\nlogger.info(str(error))",
        "other-classes-replaced",
        _GOOD,
    ),
    _handler(
        "if isinstance(error, RoomGoneError):\n    error = task.exception()\nelse:\n    raise error\nlogger.info(str(error))",
        "replaced-after-the-check",
        _BAD,
    ),
    _handler(
        "if any(error for error in items):\n    logger.info(str(error))", "comprehension-variable-in-condition", _BAD
    ),
    _handler("assert all(error for error in items)\nlogger.info(str(error))", "comprehension-variable-in-assert", _BAD),
    _handler(
        "text = str(error)\nwith suppress(KeyError):\n    text = items['a']\nlogger.info(text)",
        "suppressed-assignment",
        _BAD,
    ),
    _handler("if type(error) is not RoomGoneError:\n    raise\nlogger.info(str(error))", "type-is-not-leaves", _GOOD),
    _handler("if type(error) is not RoomGoneError:\n    logger.info(str(error))", "type-is-not", _BAD),
    _handler("isinstance(error, RoomGoneError) and logger.info(str(error))", "short-circuit", _GOOD),
    _handler("if not isinstance(error, RoomGoneError):\n    sys.exit(1)\nlogger.info(str(error))", "sys-exit", _GOOD),
    _handler("[logger.info(error) for error in ('a', 'b')]", "comprehension-variable", _GOOD),
    _handler("import json as error\nlogger.info('x', value=str(error))", "import-rebinds", _GOOD),
    _module(
        "async def run(job):\n    detail = None\n    try:\n        await job\n    except Exception as error:\n"
        "        detail = str(error)\n    finally:\n        logger.info('x', detail=detail)\n",
        "logged-in-finally",
        _BAD,
    ),
    _module(
        "async def run(jobs):\n    last = None\n    for job in jobs:\n        try:\n            await job\n"
        "        except Exception as error:\n            last = str(error)\n    else:\n        logger.info('x', last=last)\n",
        "logged-in-loop-else",
        _BAD,
    ),
    _module(
        "async def run(jobs):\n    last = None\n    for job in jobs:\n        logger.info('x', last=last)\n"
        "        try:\n            await job\n        except Exception as error:\n            last = str(error)\n",
        "logged-in-the-next-round",
        _BAD,
    ),
    _module(
        "async def run(jobs):\n    results = await asyncio.gather(*jobs, return_exceptions=True)\n"
        "    logger.info('x', errors=[str(item) for item in results if isinstance(item, Exception)])\n",
        "gathered-comprehension",
        _BAD,
    ),
    _module(
        "def report(error: RoomGoneError | None) -> None:\n    if isinstance(error, Exception):\n"
        "        logger.info(str(error))\n",
        "named-parameter-is-not-widened",
        _GOOD,
    ),
    _module("def report(error: 'Exception | None') -> None:\n    logger.info(str(error))\n", "quoted-annotation", _BAD),
    _module(
        "def report(future):\n    logger.error('failed', error=future.exception(timeout=5))\n",
        "task-result-timeout",
        _BAD,
    ),
    _module(
        "def rows(lines):\n    try:\n        for line in lines:\n            yield int(line)\n"
        "    except Exception as error:\n        logger.warning('failed', error=str(error))\n",
        "generator-of-local-rows",
        _GOOD,
    ),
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
        "@contextmanager\ndef session(pool):\n    try:\n        yield pool\n"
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


def test_long_expressions_and_assignment_chains_do_not_stop_the_scan() -> None:
    joined = " + ".join(["'x'"] * 900)
    chain = "".join(f"        text = text + '{index}'\n" for index in range(1500))
    source = (
        f"{_TRY}    except Exception as error:\n        text = str(error)\n{chain}        logger.info(text, {joined})\n"
    )
    assert len(NoUnknownErrorTextInLog().check(_CASE_PATH, source)) == 1


def test_a_long_chain_of_conditions_does_not_stop_the_scan() -> None:
    branches = "".join(f"        elif room_id == {index}:\n            text = 'x'\n" for index in range(2000))
    source = (
        f"{_TRY}    except Exception as error:\n        text = str(error)\n        if not room_id:\n            pass\n"
        f"{branches}        logger.info(text)\n"
    )
    assert len(NoUnknownErrorTextInLog().check(_CASE_PATH, source)) == 1


def test_a_check_in_one_round_does_not_name_the_error_of_another() -> None:
    source = (
        "async def run(job):\n    last = ''\n    while True:\n        try:\n            return await job()\n"
        "        except Exception as error:\n            if isinstance(error, RoomGoneError):\n"
        "                logger.info('gone', last=last)\n                raise\n            last = str(error)\n"
    )
    assert len(NoUnknownErrorTextInLog().check(_CASE_PATH, source)) == 1


def test_many_checks_of_different_names_do_not_slow_the_scan() -> None:
    blocks = "".join(f"    if isinstance(a{index}, int):\n        text += str(a{index})\n" for index in range(60))
    source = f"def report(error: Exception, text: str) -> None:\n{blocks}    logger.info(text)\n"
    assert not NoUnknownErrorTextInLog().check(_CASE_PATH, source)


def test_an_error_behind_many_checks_is_still_found() -> None:
    source = (
        "def report(error: Exception, a0, a1, a2) -> None:\n    text = 'q'\n    for _ in a0:\n"
        "        if isinstance(a0, int):\n            text += str(a0)\n"
        "        if isinstance(a1, int):\n            text += str(error)\n"
        "        if isinstance(a2, int) and isinstance(error, RoomGoneError):\n            text += str(a2)\n"
        "        if isinstance(error, RoomGoneError):\n            text += 'x'\n    logger.info(text)\n"
    )
    assert len(NoUnknownErrorTextInLog().check(_CASE_PATH, source)) == 1


def test_tests_are_not_checked() -> None:
    source = f"{_TRY}    except Exception as error:\n        logger.warning(str(error))\n"
    assert not NoUnknownErrorTextInLog().check(Path("tests/test_closing.py"), source)
