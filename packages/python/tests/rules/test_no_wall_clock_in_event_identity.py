from pathlib import Path

import pytest
from sarj_rule_contracts import EvaluationCase, ExpectedOutcome, Language
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_wall_clock_in_event_identity import NoWallClockInEventIdentity


_PATH = Path("app/events.py")
_SERIALIZER = """\
from datetime import UTC, datetime


class CallEvent:
    def to_dict(self) -> dict[str, str]:
        return {"at": datetime.now(UTC).isoformat()}
"""
_FACTORY = """\
from datetime import UTC, datetime

from pydantic import BaseModel, Field


class CallEvent(BaseModel):
    at: datetime = Field(default_factory=lambda: datetime.now(UTC))
"""
_DEDUP = """\
from datetime import UTC, datetime


def emit(client, call):
    client.capture("done", dedup_key=f"{call.id}:{datetime.now(UTC).isoformat()}")
"""

CASES = (
    EvaluationCase("serializer-now", Language.PYTHON, _SERIALIZER, ExpectedOutcome.MATCH),
    EvaluationCase(
        "serializer-utcnow", Language.PYTHON, _SERIALIZER.replace("now(UTC)", "utcnow()"), ExpectedOutcome.MATCH
    ),
    EvaluationCase(
        "serializer-time-time",
        Language.PYTHON,
        _SERIALIZER.replace("datetime.now(UTC).isoformat()", "str(time.time())").replace(
            "from datetime", "import time\nfrom datetime"
        ),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "serializer-from-time-import",
        Language.PYTHON,
        _SERIALIZER.replace("datetime.now(UTC).isoformat()", "str(time())").replace(
            "from datetime", "from time import time\nfrom datetime"
        ),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "serializer-module-import",
        Language.PYTHON,
        _SERIALIZER.replace("from datetime import UTC, datetime", "import datetime").replace(
            "datetime.now(UTC)", "datetime.datetime.now(datetime.UTC)"
        ),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "serializer-class-alias",
        Language.PYTHON,
        _SERIALIZER.replace("import UTC, datetime", "import UTC, datetime as dt").replace("datetime.now", "dt.now"),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "field-serializer",
        Language.PYTHON,
        _SERIALIZER.replace("    def to_dict", "    @field_serializer('at')\n    def render").replace(
            "from datetime", "from pydantic import field_serializer\nfrom datetime"
        ),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase("event-default-factory-is-creation-time", Language.PYTHON, _FACTORY),
    EvaluationCase("dedup-keyword", Language.PYTHON, _DEDUP, ExpectedOutcome.MATCH),
    EvaluationCase(
        "dedup-assignment",
        Language.PYTHON,
        _DEDUP.replace(
            '    client.capture("done", dedup_key=f"{call.id}:{datetime.now(UTC).isoformat()}")',
            '    dedup_key = f"{call.id}:{datetime.now(UTC).isoformat()}"',
        ),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "serializer-reads-stored-time", Language.PYTHON, _SERIALIZER.replace("datetime.now(UTC)", "self.occurred_at")
    ),
    EvaluationCase("clock-in-ordinary-method", Language.PYTHON, _SERIALIZER.replace("def to_dict", "def age")),
    EvaluationCase(
        "stable-dedup-key",
        Language.PYTHON,
        _DEDUP.replace("{datetime.now(UTC).isoformat()}", "{call.ended_at.isoformat()}"),
    ),
    EvaluationCase(
        "shadowed-datetime",
        Language.PYTHON,
        _SERIALIZER.replace("from datetime import UTC, datetime", "from clock import UTC, datetime"),
    ),
    EvaluationCase(
        "walrus-clock-read",
        Language.PYTHON,
        _SERIALIZER.replace("return {", "if (now := datetime.now(UTC)):\n            return {").replace(
            "datetime.now(UTC).isoformat()}", "now.isoformat()}"
        ),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "exact-suppression",
        Language.PYTHON,
        _SERIALIZER.replace(
            "isoformat()}", "isoformat()}  # sarj-noqa: SARJ672 -- exported file name, not event identity"
        ),
    ),
    EvaluationCase("generated", Language.PYTHON, "# @generated\n" + _SERIALIZER),
    EvaluationCase("malformed", Language.PYTHON, _SERIALIZER.replace("def to_dict(", "def to_dict:(")),
)


@pytest.mark.parametrize("case", CASES, ids=tuple(case.case_id for case in CASES))
def test_labeled_cases(case: EvaluationCase) -> None:
    findings = NoWallClockInEventIdentity().check(_PATH, case.source)
    assert len(findings) == (1 if case.expected is ExpectedOutcome.MATCH else 0)
    assert all(finding.severity is Severity.WARNING and not finding.fixes for finding in findings)


def test_each_clock_read_is_reported() -> None:
    source = _SERIALIZER.replace("return {", 'return {"seen": time.time(), ').replace(
        "from datetime", "import time\nfrom datetime"
    )
    assert len(NoWallClockInEventIdentity().check(_PATH, source)) == 2


def test_diagnostic_points_to_clock_read() -> None:
    [finding] = NoWallClockInEventIdentity().check(_PATH, _SERIALIZER)
    assert _SERIALIZER.splitlines()[finding.line - 1][finding.col - 1 :].startswith("datetime.now(")


def test_test_sources_are_excluded() -> None:
    assert NoWallClockInEventIdentity().check(Path("app/test_events.py"), _SERIALIZER) == []


def test_documented_examples() -> None:
    verify_native_rule(NoWallClockInEventIdentity, analyze)
