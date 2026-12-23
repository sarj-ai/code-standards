from typing import TYPE_CHECKING, Final

from .models import Severity


if TYPE_CHECKING:
    from .models import AnalysisReport, ExecutionIssue

_CAUSE_LIMIT: Final = 200
_LISTED_ISSUES: Final = 3


def unfinished_steps_text(report: AnalysisReport) -> str:
    issues = report.issues
    if not issues:
        return ""
    causes = "; ".join(_cause(issue) for issue in issues[:_LISTED_ISSUES])
    more = f"; and {len(issues) - _LISTED_ISSUES} more listed above" if len(issues) > _LISTED_ISSUES else ""
    if any(issue.kind.startswith("baseline-") for issue in issues):
        findings = "Fix the baseline problem first: findings above may already be accepted."
    elif _has_rejecting_finding(report):
        findings = "Fix the findings above too."
    else:
        findings = "No finding above caused this failure."
    return (
        f"code-standards: no complete result from {causes}{more}. {findings} "
        "After a timeout or a killed process, repeat the command once; fix any other cause.\n"
    )


def _cause(issue: ExecutionIssue) -> str:
    text = " ".join(issue.message.split())
    if len(text) > _CAUSE_LIMIT:
        half = _CAUSE_LIMIT // 2
        text = f"{text[:half]} ... {text[-half:]}"
    return f"{issue.source} ({issue.kind}{f': {text}' if text else ''})"


def _has_rejecting_finding(report: AnalysisReport) -> bool:
    return any(
        tool.policy_failed or any(item.severity is Severity.ERROR for item in tool.diagnostics) for tool in report.tools
    )
