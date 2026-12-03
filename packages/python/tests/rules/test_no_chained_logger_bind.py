from pathlib import Path

import pytest
from sarj_rule_contracts import EvaluationCase, ExpectedOutcome, Language
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_chained_logger_bind import NoChainedLoggerBind


_HEAD = "from loguru import logger\n\n\ndef run(call_id: str, items: list[int]) -> None:\n"
_CASE_PATH = Path("jobs/run.py")


def _case(
    body: str, name: str, expected: ExpectedOutcome = ExpectedOutcome.NO_MATCH, head: str = _HEAD
) -> EvaluationCase:
    return EvaluationCase(name, Language.PYTHON, head + body, expected)


CASES = (
    _case("    logger.bind(call_id=call_id).info('started')\n", "single-key", ExpectedOutcome.MATCH),
    _case(
        "    logger.bind(call_id=call_id, count=len(items)).warning('skipped')\n", "several-keys", ExpectedOutcome.MATCH
    ),
    _case("    logger.bind(call_id=call_id).error('failed', reason='x')\n", "extra-log-keyword", ExpectedOutcome.MATCH),
    _case(
        "    log.bind(call_id=call_id).info('started')\n",
        "aliased-import",
        ExpectedOutcome.MATCH,
        "from loguru import logger as log\n\n\ndef run(call_id: str) -> None:\n",
    ),
    _case("    logger.bind(call_id=call_id).info('started: {}', call_id)\n", "message-has-placeholder"),
    _case("    bound = logger.bind(call_id=call_id)\n    bound.info('a')\n    bound.info('b')\n", "reused-variable"),
    _case("    logger.bind(items=items).info('started')\n", "name-value-is-scalar-name", ExpectedOutcome.MATCH),
    _case("    logger.bind(items=[1, 2]).info('started')\n", "list-value"),
    _case("    logger.bind(**{'a': call_id}).info('started')\n", "star-star"),
    _case("    logger.bind().info('started')\n", "empty-bind"),
    _case("    logger.bind(call_id=call_id).info(call_id)\n", "dynamic-message"),
    _case("    logger.bind(call_id=call_id).opt(exception=True).info('started')\n", "opt-between"),
    _case("    logger.info('started: {}', call_id)\n", "plain-call"),
    _case(
        "    logger.bind(call_id=call_id).info('started')\n",
        "other-logger",
        head="import logging\n\nlogger = logging.getLogger('x')\n\n\ndef run(call_id: str) -> None:\n",
    ),
    _case(
        "    logger.bind(call_id=call_id).info('started')  # sarj-noqa: SARJ662 -- structured sink\n",
        "exact-suppression",
    ),
    _case(
        "    logger.bind(call_id=call_id).info('started')  # sarj-noqa: SARJ574 -- other\n",
        "unrelated-suppression",
        ExpectedOutcome.MATCH,
    ),
    _case(
        "    loguru.logger.bind(call_id=call_id).info('started')\n",
        "module-attribute",
        ExpectedOutcome.MATCH,
        "import loguru\n\n\ndef run(call_id: str) -> None:\n",
    ),
    _case("    logger.bind(call_id=call_id).info(f'started {call_id}')\n", "f-string-message-not-literal"),
    _case("    logger.bind(call_id=call_id).info('started {call_id}')\n", "literal-with-braces"),
    _case("    logger.bind(call_id=call_id).log('INFO', 'started')\n", "generic-log-method-not-modeled"),
    EvaluationCase(
        "generated", Language.PYTHON, "# @generated\n" + _HEAD + "    logger.bind(call_id=call_id).info('started')\n"
    ),
    EvaluationCase("malformed", Language.PYTHON, _HEAD.replace("def run(", "def run:(")),
)


@pytest.mark.parametrize("case", CASES, ids=tuple(case.case_id for case in CASES))
def test_labeled_cases(case: EvaluationCase) -> None:
    findings = NoChainedLoggerBind().check(_CASE_PATH, case.source)
    assert len(findings) == (1 if case.expected is ExpectedOutcome.MATCH else 0)
    assert all(finding.severity is Severity.WARNING and not finding.fixes for finding in findings)


@pytest.mark.parametrize("path", [Path("jobs/test_run.py"), Path("jobs/conftest.py")])
def test_test_sources_are_excluded(path: Path) -> None:
    assert NoChainedLoggerBind().check(path, _HEAD + "    logger.bind(call_id=call_id).info('started')\n") == []


def test_documented_examples() -> None:
    verify_native_rule(NoChainedLoggerBind, analyze)
