from datetime import date
from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import AutofixPolicy, Severity
from sarj_python_lint.rules.no_expired_entry_point import NoExpiredEntryPoint
from sarj_python_lint.suppression_policy import PROTECTED_SUPPRESSION_CODES


_SOURCE = (
    '\n__retire_by__ = "2026-12-08"\n'
    '__remove_when__ = "Delete after the archive backfill finishes."\n\n\n'
    'if __name__ == "__main__":\n'
    "    backfill()\n"
)


def test_documented_examples() -> None:
    verify_native_rule(NoExpiredEntryPoint, analyze)


def test_retirement_day_is_inclusive() -> None:
    path = Path("backfill.py")
    assert NoExpiredEntryPoint(today=date(2026, 12, 8)).check(path, _SOURCE) == []
    [finding] = NoExpiredEntryPoint(today=date(2026, 12, 9)).check(path, _SOURCE)
    assert (finding.line, finding.code, finding.severity) == (2, "SARJ721", Severity.WARNING)
    assert "expired after 2026-12-08 UTC" in finding.message
    documentation = NoExpiredEntryPoint.documentation
    assert documentation is not None
    assert documentation.autofix is AutofixPolicy.NONE
    assert not finding.fixes


@pytest.mark.parametrize("deadline", ["tomorrow", "2026-02-30", "20261208", "2099-12-31"])
def test_abstains_on_malformed_or_future_dates(deadline: str) -> None:
    source = _SOURCE.replace("2026-12-08", deadline)
    assert NoExpiredEntryPoint(today=date(2026, 12, 9)).check(Path("backfill.py"), source) == []


def test_reports_expiry_even_with_an_incomplete_declaration() -> None:
    source = '\n__retire_by__ = "2026-12-08"\nif __name__ == "__main__":\n    backfill()\n'
    [finding] = NoExpiredEntryPoint(today=date(2026, 12, 9)).check(Path("backfill.py"), source)
    assert finding.line == 2


def test_test_and_non_entry_point_dates_are_ignored() -> None:
    rule = NoExpiredEntryPoint(today=date(2026, 12, 9))
    assert not rule.check(Path("tests/probe.py"), _SOURCE)
    assert not rule.check(Path("constants.py"), _SOURCE.split("if __name__", 1)[0])


def test_native_expiry_cannot_be_suppressed(tmp_path: Path) -> None:
    path = tmp_path / "backfill.py"
    path.write_text(
        _SOURCE.replace('"2026-12-08"', '"2000-01-01"  # sarj-noqa: SARJ721 -- old fixture.'), encoding="utf-8"
    )
    assert NoExpiredEntryPoint.code in PROTECTED_SUPPRESSION_CODES
    [finding] = analyze([NoExpiredEntryPoint.id], [path])
    assert finding.code == NoExpiredEntryPoint.code
