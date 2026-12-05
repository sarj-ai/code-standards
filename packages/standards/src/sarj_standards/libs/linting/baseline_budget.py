from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from sarj_standards.libs.diagnostics import Completion, ToolReport, baseline as diagnostic_baseline

from .analysis import report_from_tools
from .complexity_baseline import ComplexityBaselineResolver


if TYPE_CHECKING:
    from sarj_standards.libs.diagnostics import AnalysisReport, Diagnostic


def without_baselined_diagnostics(
    report: AnalysisReport,
    counts: dict[str, int],
    *,
    changed_scope: diagnostic_baseline.ChangedLineScope | None = None,
    provenance: diagnostic_baseline.Provenance | None = None,
) -> AnalysisReport:
    if not counts:
        return report
    remaining = counts.copy()
    compatibility = ComplexityBaselineResolver(report.root, provenance) if provenance is not None else None

    def active(diagnostic: Diagnostic) -> bool:
        if not diagnostic_baseline.is_baselineable(diagnostic):
            return True
        if diagnostic_baseline.touches_changed_lines(diagnostic, changed_scope):
            return True
        fingerprint = diagnostic.fingerprint
        budget = 0 if fingerprint is None else remaining.get(fingerprint, 0)
        if budget < 1 and compatibility is not None:
            fingerprint = compatibility.resolve(diagnostic)
            budget = 0 if fingerprint is None else remaining.get(fingerprint, 0)
        if budget < 1 or fingerprint is None:
            return True
        remaining[fingerprint] = budget - 1
        return False

    def filter_tool(item: ToolReport) -> ToolReport:
        if item.policy_failed:
            return item
        diagnostics = tuple(diagnostic for diagnostic in item.diagnostics if active(diagnostic))
        return replace(
            item,
            diagnostics=diagnostics,
            baselined_count=item.baselined_count + len(item.diagnostics) - len(diagnostics),
        )

    tools = tuple(filter_tool(item) for item in report.tools)
    if compatibility is not None and compatibility.issues:
        tools = (*tools, ToolReport("sarj-standards", Completion.FAILED, issues=tuple(compatibility.issues)))
    return report_from_tools(report.root, tools, coverage=report.coverage)
