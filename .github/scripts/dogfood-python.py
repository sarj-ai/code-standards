#!/usr/bin/env python3
from __future__ import annotations

from pathlib import Path
import sys
from typing import Annotated

from sarj_standards import __version__
from sarj_standards.api import _without_baselined_diagnostics  # pyright: ignore[reportPrivateUsage]  # sarj-noqa: SARJ048 -- dogfood must apply the exact count-aware filter `code-standards check` uses without changing the released package.
from sarj_standards.libs.diagnostics import Severity, baseline
from sarj_standards.libs.linting.analysis import analyze
from sarj_standards.libs.linting.runner import GroupedPaths
from sarj_standards.libs.rules import RuleEngine, RuleId, RuleSelection, RuleSelector
import typer


def main(
    jobs: Annotated[int, typer.Option(min=1)],
    rule: Annotated[list[str], typer.Option()],
    files: Annotated[list[str], typer.Argument()],
) -> None:
    root = Path.cwd().resolve()
    budget = baseline.load_budget(
        root / "diagnostic-baseline.json",
        require_v2=True,
        expected_bundle_version=__version__,
        expected_catalog_digest=baseline.bundled_catalog_digest(),
    )
    report = _without_baselined_diagnostics(
        analyze(
            files,
            root=root,
            grouped=GroupedPaths(python=[str(root / item) for item in files]),
            rule_selection=RuleSelection(frozenset(RuleSelector(RuleEngine.PYTHON, RuleId(name)) for name in rule)),
            python_jobs=jobs,
            use_guard_contracts=False,
        ),
        budget.counts,
        provenance=budget.provenance,
    )
    for item in report.diagnostics:
        start = item.location.region.start if item.location.region is not None else item.location.position
        label = "warning: " if item.severity is Severity.WARNING else ""
        line, column = (start.line, start.character) if start is not None else (0, 0)
        sys.stdout.write(f"{item.location.path}:{line}:{column}: {item.code} {label}{item.message}\n")
    for issue in report.issues:
        sys.stdout.write(f"error: {issue.source}: {issue.message}\n")
    accepted = sum(tool.baselined_count for tool in report.tools)
    errors = sum(item.severity is Severity.ERROR for item in report.diagnostics)
    sys.stdout.write(f"dogfood: {errors} errors, {len(report.diagnostics) - errors} warnings, {accepted} accepted\n")
    raise typer.Exit(report.exit_code)


if __name__ == "__main__":
    typer.run(main)
