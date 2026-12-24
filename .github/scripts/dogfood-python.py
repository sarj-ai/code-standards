#!/usr/bin/env python3

from pathlib import Path
import sys
from typing import Annotated

from sarj_standards import __version__
from sarj_standards.api import _analysis_changed_scope, _contained_paths, _without_baselined_diagnostics  # pyright: ignore[reportPrivateUsage]  # sarj-noqa: SARJ048 -- dogfood must apply the exact input validation, changed-line scope and count-aware filter `code-standards check` uses without changing the released package.
from sarj_standards.libs.diagnostics import baseline, serialize
from sarj_standards.libs.linting.analysis import analyze
from sarj_standards.libs.linting.runner import GroupedPaths
from sarj_standards.libs.rules import RuleEngine, RuleId, RuleSelection, RuleSelector
import typer


__run_by__ = ".github/scripts/make-dogfood-python.sh"


def main(
    jobs: Annotated[int, typer.Option(min=1)],
    rule: Annotated[list[str], typer.Option()],
    files: Annotated[list[str], typer.Argument()],
) -> None:
    root = Path.cwd().resolve()
    try:
        budget = baseline.load_budget(
            root / "diagnostic-baseline.json",
            require_v2=True,
            expected_bundle_version=__version__,
        )
        selection = RuleSelection(frozenset(RuleSelector(RuleEngine.PYTHON, RuleId(name)) for name in rule))
        selected = _contained_paths(root, files)
    except (OSError, TypeError, ValueError) as exc:
        sys.stderr.write(f"error: {exc}\n")
        raise typer.Exit(2) from None
    report = analyze(
        selected,
        root=root,
        grouped=GroupedPaths(python=selected),
        rule_selection=selection,
        python_jobs=jobs,
        use_guard_contracts=False,
    )
    report = _without_baselined_diagnostics(
        report,
        budget.counts,
        changed_scope=_analysis_changed_scope(root, report, budget, staged=False),
        provenance=budget.provenance,
    )
    sys.stdout.write(serialize.to_text(report))
    if (expected := baseline.newer_catalog_digest(budget)) is not None:
        sys.stdout.flush()
        problem = baseline.STALE_DIGEST.format(expected=expected, name="diagnostic-baseline.json")
        sys.stderr.write(f"error: {problem}\n")
        raise typer.Exit(2)
    raise typer.Exit(report.exit_code)


if __name__ == "__main__":
    typer.run(main)
