from dataclasses import replace
from pathlib import Path

import pytest
from sarj_rule_contracts import EvaluationCase, ExpectedOutcome, Language
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint._fixes import apply_fixes
from sarj_python_lint.autofix import fix_source
from sarj_python_lint.rule_base import AutofixPolicy, Severity
from sarj_python_lint.rules.no_chained_logger_bind import NoChainedLoggerBind


_HEAD = "from loguru import logger\n\n\ndef run(job_id: str, items: list[int]) -> None:\n"
_CASE_PATH = Path("jobs/run.py")


def _case(
    body: str, name: str, expected: ExpectedOutcome = ExpectedOutcome.NO_MATCH, head: str = _HEAD
) -> EvaluationCase:
    return EvaluationCase(name, Language.PYTHON, head + body, expected)


CASES = (
    _case("    logger.bind(job_id=job_id).info('started')\n", "single-key", ExpectedOutcome.MATCH),
    _case(
        "    logger.bind(job_id=job_id, count=len(items)).warning('skipped')\n", "several-keys", ExpectedOutcome.MATCH
    ),
    _case("    logger.bind(job_id=job_id).error('failed', reason='x')\n", "extra-log-keyword", ExpectedOutcome.MATCH),
    _case(
        "    log.bind(job_id=job_id).info('started')\n",
        "aliased-import",
        ExpectedOutcome.MATCH,
        "from loguru import logger as log\n\n\ndef run(job_id: str) -> None:\n",
    ),
    _case("    logger.bind(job_id=job_id).info('started: {}', job_id)\n", "message-has-placeholder"),
    _case("    bound = logger.bind(job_id=job_id)\n    bound.info('a')\n    bound.info('b')\n", "reused-variable"),
    _case("    logger.bind(items=items).info('started')\n", "name-value-is-scalar-name", ExpectedOutcome.MATCH),
    _case("    logger.bind(audit=True).info('started')\n", "constant-sink-routing"),
    _case("    logger.bind(sink='payments').info('started')\n", "constant-string-routing"),
    _case(
        "    logger.bind(audit=True, job_id=job_id).info('started')\n", "constant-plus-variable", ExpectedOutcome.MATCH
    ),
    _case("    logger.bind(items=[1, 2]).info('started')\n", "list-value"),
    _case("    logger.bind(**{'a': job_id}).info('started')\n", "star-star"),
    _case("    logger.bind().info('started')\n", "empty-bind"),
    _case("    logger.bind(job_id=job_id).info(job_id)\n", "dynamic-message"),
    _case("    logger.bind(job_id=job_id).opt(exception=True).info('started')\n", "opt-between"),
    _case("    logger.info('started: {}', job_id)\n", "plain-call"),
    _case(
        "    logger.bind(job_id=job_id).info('started')\n",
        "other-logger",
        head="import logging\n\nlogger = logging.getLogger('x')\n\n\ndef run(job_id: str) -> None:\n",
    ),
    _case(
        "    logger.bind(job_id=job_id).info('started')  # sarj-noqa: SARJ662 -- structured sink\n",
        "exact-suppression",
    ),
    _case(
        "    logger.bind(job_id=job_id).info('started')  # sarj-noqa: SARJ574 -- other\n",
        "unrelated-suppression",
        ExpectedOutcome.MATCH,
    ),
    _case(
        "    loguru.logger.bind(job_id=job_id).info('started')\n",
        "module-attribute",
        ExpectedOutcome.MATCH,
        "import loguru\n\n\ndef run(job_id: str) -> None:\n",
    ),
    _case("    logger.bind(job_id=job_id).info(f'started {job_id}')\n", "f-string-message-not-literal"),
    _case("    logger.bind(job_id=job_id).info('started {job_id}')\n", "literal-with-braces"),
    _case("    logger.bind(job_id=job_id).log('INFO', 'started')\n", "generic-log-method-not-modeled"),
    EvaluationCase(
        "generated", Language.PYTHON, "# @generated\n" + _HEAD + "    logger.bind(job_id=job_id).info('started')\n"
    ),
    EvaluationCase("malformed", Language.PYTHON, _HEAD.replace("def run(", "def run:(")),
)


@pytest.mark.parametrize("case", CASES, ids=tuple(case.case_id for case in CASES))
def test_labeled_cases(case: EvaluationCase) -> None:
    findings = NoChainedLoggerBind().check(_CASE_PATH, case.source)
    assert len(findings) == (1 if case.expected is ExpectedOutcome.MATCH else 0)
    assert all(finding.severity is Severity.ERROR for finding in findings)


@pytest.mark.parametrize("path", [Path("jobs/test_run.py"), Path("jobs/conftest.py")])
def test_test_sources_are_excluded(path: Path) -> None:
    assert NoChainedLoggerBind().check(path, _HEAD + "    logger.bind(job_id=job_id).info('started')\n") == []


def test_documented_examples() -> None:
    verify_native_rule(NoChainedLoggerBind, analyze)


@pytest.mark.parametrize(
    ("before", "after"),
    [
        pytest.param(
            "logger.bind(job_id=job_id).info('started')",
            "logger.info('started: job_id={job_id}', job_id=job_id)",
            id="one-value",
        ),
        pytest.param(
            'logger.bind(\n        job_id=job_id,\n        count=len(items),\n    ).warning(\n        "skipped",\n    )',
            'logger.warning("skipped: job_id={job_id}, count={count}", job_id=job_id, count=len(items))',
            id="several-lines",
        ),
        pytest.param(
            "logger.bind(audit=True, job_id=(job_id)).error(('failed.'), reason='x')",
            "logger.error('failed. job_id={job_id}', audit=True, job_id=(job_id), reason='x')",
            id="routing-constant-and-log-keyword",
        ),
        pytest.param(
            "logger.bind(الوظيفة=job_id).info('بدأ \\'الآن\\'')",
            "logger.info('بدأ \\'الآن\\' الوظيفة={الوظيفة}', الوظيفة=job_id)",
            id="non-ascii-and-escaped-quote",
        ),
    ],
)
def test_suggests_the_values_in_the_message(before: str, after: str) -> None:
    source = f"{_HEAD}    {before}\n"
    (finding,) = NoChainedLoggerBind().check(_CASE_PATH, source)
    (fix,) = finding.fixes
    assert fix.safety is AutofixPolicy.SUGGESTION
    fixed = apply_fixes(source, [replace(fix, safety=AutofixPolicy.SAFE)])
    assert fixed == f"{_HEAD}    {after}\n"
    assert NoChainedLoggerBind().check(_CASE_PATH, fixed) == []
    assert fix_source(_CASE_PATH, source, rule_ids=["no-chained-logger-bind"]) == source


def test_reports_without_a_suggestion(subtests: pytest.Subtests) -> None:
    for case, call in [
        ("repeated-name", "logger.bind(job_id=job_id).info('started', job_id=1)"),
        ("log-unpacking", "logger.bind(job_id=job_id).info('started', **{'a': 1})"),
        ("extra-positional", "logger.bind(job_id=job_id).info('started', job_id)"),
        ("closing-brace", "logger.bind(job_id=job_id).info('started}')"),
        ("joined-literals", "logger.bind(job_id=job_id).info('star' 'ted')"),
        ("prefixed-literal", "logger.bind(job_id=job_id).info(r'started')"),
        ("triple-quoted", "logger.bind(job_id=job_id).info('''started''')"),
        ("comment", "logger.bind(\n        job_id=job_id,  # the run\n    ).info('started')"),
    ]:
        with subtests.test(case):
            (finding,) = NoChainedLoggerBind().check(_CASE_PATH, f"{_HEAD}    {call}\n")
            assert finding.fixes == ()
