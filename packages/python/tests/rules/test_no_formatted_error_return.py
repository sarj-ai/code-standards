from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_formatted_error_return import NoFormattedErrorReturn


def test_documented_examples() -> None:
    verify_native_rule(NoFormattedErrorReturn, analyze)


@pytest.mark.parametrize(
    "source",
    [
        """def scan(rows: list[int]) -> list[str]:
    violations: list[str] = []
    for row in rows:
        rendered = f"negative row {row}"
        violations.append(rendered)
    return violations
""",
        """from collections.abc import Iterator

def _reasons(dropped: list[str]) -> Iterator[str]:
    yield from (f"input {name} was dropped" for name in dropped)
""",
        """from typing import Optional
type Problem = Optional[str]

def mismatch_reason(left: int, right: int) -> Problem:
    return '{} does not match {}'.format(left, right) if left != right else None
""",
        """def check(code: int) -> str | None:
    return None if code == 200 else "verify endpoint returned %d" % code

def validate(code: int) -> None:
    if (detail := check(code)) is not None:
        raise ValueError(detail)
""",
        """def find_recording_fault(seconds: float, longest: float) -> str | None:
    if seconds > longest:
        return f"too long: {seconds:.1f} s, at most {longest:.1f} s expected"
    return None
""",
    ],
    ids=["returned-accumulator", "yield-from", "optional-alias", "caller-rejects-present", "fault-name"],
)
def test_runtime_values_reach_failure_results(source: str) -> None:
    (finding,) = NoFormattedErrorReturn().check(Path("app/service.py"), source)
    assert finding.severity is Severity.ERROR
    assert finding.fixes == ()


@pytest.mark.parametrize(
    "source",
    [
        """LEAD = 5
def schedule_error(late: bool) -> str | None:
    return f"must be at least {LEAD} minutes from now" if late else None
""",
        """def issues(host: str) -> str | None:
    return f"https://{host}" if host else None

def validate(host: str) -> None:
    address = issues(host)
    if address is None:
        raise ValueError("missing host")
""",
        """class Result:
    @property
    def errors(self) -> tuple[str, ...]:
        return tuple(f"cleanup: {cause}" for cause in self.causes)
""",
        """def user_report(labels: list[str]) -> list[str]:
    return [f"label: {label}" for label in labels]
""",
        """def errors(rows: list[str]) -> list[str]:
    failures: list[str] = []
    for row in rows:
        failures.append(f"bad row: {row}")
    return ["no results"]
""",
        """def errors(detail: str) -> list[str]:
    return ["Invalid {constant}".format(constant="name", ignored=detail)]
""",
        """from typing import Final
from rules import Coverage
AREAS: Final = frozenset({Coverage.FAILURE, Coverage.RECOVERY})
def issues(required: bool) -> list[str]:
    return [f"Expected one of {' and '.join(sorted(AREAS))}"] if required else []
""",
    ],
    ids=[
        "constant",
        "absence-fails",
        "property",
        "report-product",
        "unreturned-collection",
        "unused-format-input",
        "constant-formatting",
    ],
)
def test_data_and_display_contracts_remain_valid(source: str) -> None:
    assert NoFormattedErrorReturn().check(Path("app/service.py"), source) == []
