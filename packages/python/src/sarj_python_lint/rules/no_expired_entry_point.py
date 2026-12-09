from __future__ import annotations

from datetime import UTC, date, datetime
from typing import TYPE_CHECKING, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._entry_point_lifecycle import entry_point, retirement_date


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


_SCRIPT = (
    '__retire_by__ = "{deadline}"\n'
    '__remove_when__ = "Delete this script once the archive is backfilled."\n\n\n'
    'if __name__ == "__main__":\n'
    "    backfill_archive()\n"
)


@final
class NoExpiredEntryPoint(Rule):
    id = "no-expired-entry-point"
    code = "SARJ721"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Python entry points are removed when their declared retirement date passes.",
        rationale="A retirement date stops being effective if an expired temporary command can be left in the repository.",
        remediation="Delete the entry point, or review the recorded removal condition and set a new retirement date.",
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Checks the same Python entry points as require-entry-point-lifecycle, with one literal YYYY-MM-DD retirement date.",
            "The date is inclusive in UTC, and an analysis must run after it passes to report expiry.",
            "The expiry finding is protected from inline suppression and diagnostic baselines.",
        ),
        examples={
            "expired-backfill": RuleExample(
                title="A backfill's retirement date passed",
                outcome=ExampleOutcome.MATCH,
                files={"scripts/backfill.py": _SCRIPT.format(deadline="2000-01-01")},
                focus_path="scripts/backfill.py",
                expected_count=1,
                public=True,
            ),
            "unexpired-backfill": RuleExample(
                title="A backfill still has time before retirement",
                outcome=ExampleOutcome.NO_MATCH,
                files={"scripts/backfill.py": _SCRIPT.format(deadline="2099-12-31")},
                focus_path="scripts/backfill.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    def __init__(self, *, today: date | None = None) -> None:
        self._today = today

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        entry = entry_point(context)
        if entry is None or len(declarations := entry.declarations.get("__retire_by__", [])) != 1:
            return []
        [declaration] = declarations
        deadline = retirement_date(declaration.value) if declaration.value is not None else None
        today = self._today if self._today is not None else datetime.now(UTC).date()
        if deadline is None or today <= deadline:
            return []
        return [
            Diagnostic(
                context.path,
                declaration.line,
                1,
                self.code,
                f"Entry point expired after {deadline.isoformat()} UTC. Delete it, or review the recorded condition and set a new date.",
                Severity.WARNING,
            ),
        ]
