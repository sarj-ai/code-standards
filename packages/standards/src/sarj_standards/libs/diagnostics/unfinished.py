from typing import TYPE_CHECKING, Final

from .models import Severity


if TYPE_CHECKING:
    from .models import AnalysisReport, ExecutionIssue

_CAUSE_LIMIT: Final = 200
_LISTED_ISSUES: Final = 3
_GUARD_RULE: Final = "no-terraform-guard-blocks"


def has_findings_to_fix(report: AnalysisReport) -> bool:
    if not report.issues:
        return any(tool.diagnostics for tool in report.tools)
    if _has_unproven_guard_finding(report) and not _has_rejecting_finding(report, besides=_GUARD_RULE):
        return False
    return _has_rejecting_finding(report) and not _has_baseline_issue(report)


def unfinished_steps_text(report: AnalysisReport) -> str:
    issues = report.issues
    if not issues:
        return ""
    causes = "; ".join(_cause(issue) for issue in issues[:_LISTED_ISSUES])
    more = f"; and {len(issues) - _LISTED_ISSUES} more listed above" if len(issues) > _LISTED_ISSUES else ""
    if _has_baseline_issue(report):
        findings = "Fix the baseline problem first: findings above may already be accepted."
    elif _has_unproven_guard_finding(report):
        findings = "Fix the guard problem first: SARJ222 findings above may be guards that are already accepted."
        if _has_rejecting_finding(report, besides=_GUARD_RULE):
            findings += " Fix the other findings too."
    elif _has_rejecting_finding(report):
        findings = "Fix the findings above too."
    else:
        findings = "No finding above caused this failure."
    return (
        f"code-standards: no complete result from {causes}{more}. {findings} "
        "After a timeout or a killed process, repeat the command once; fix any other cause.\n"
        f"{_undownloaded_history_text(report)}"
    )


def _undownloaded_history_text(report: AnalysisReport) -> str:
    if all(issue.kind != "guard-contract-failure" for issue in report.issues):
        return ""
    from sarj_standards.libs.adoption import manifest  # ruff: ignore[import-outside-top-level] -- only a failed guard proof needs the adoption manifest.
    from sarj_standards.libs.linting.guard_history import undownloaded_history  # ruff: ignore[import-outside-top-level] -- only a failed guard proof asks what this clone lacks.

    try:
        adopted = manifest.load(report.root)
    except OSError, TypeError, ValueError:
        return ""
    if (history := undownloaded_history(report.root, adopted, staged=False)) is None:
        return ""
    return f"code-standards: {history.explanation}\n"


def _cause(issue: ExecutionIssue) -> str:
    text = " ".join(issue.message.split())
    if len(text) > _CAUSE_LIMIT:
        half = _CAUSE_LIMIT // 2
        text = f"{text[:half]} ... {text[-half:]}"
    return f"{issue.source} ({issue.kind}{f': {text}' if text else ''})"


def _has_baseline_issue(report: AnalysisReport) -> bool:
    return any(issue.kind.startswith("baseline-") for issue in report.issues)


def _has_unproven_guard_finding(report: AnalysisReport) -> bool:
    return any(issue.kind == "guard-contract-failure" for issue in report.issues) and any(
        item.rule_id == _GUARD_RULE for tool in report.tools for item in tool.diagnostics
    )


def _has_rejecting_finding(report: AnalysisReport, *, besides: str = "") -> bool:
    return any(
        tool.policy_failed
        or any(item.severity is Severity.ERROR and item.rule_id != besides for item in tool.diagnostics)
        for tool in report.tools
    )
