from typing import TYPE_CHECKING, Final

from .models import Severity


if TYPE_CHECKING:
    from collections.abc import Container, Sequence
    from pathlib import Path

    from sarj_standards.libs.linting.python_environments import PythonEnvironment

    from .models import AnalysisReport, Diagnostic, ExecutionIssue

_CAUSE_LIMIT: Final = 200
_LISTED_ISSUES: Final = 3
_GUARD_RULE: Final = "no-terraform-guard-blocks"
_GIT_READERS: Final = ("repo-standards", "sarj-iac-lint")
_UNRESOLVED_IMPORT: Final = "reportMissingImports"


def has_findings_to_fix(report: AnalysisReport) -> bool:
    if not report.issues:
        return any(tool.diagnostics for tool in report.tools)
    if _has_unproven_guard_finding(report) or _has_baseline_issue(report):
        return False
    return _has_rejecting_finding(report)


def unfinished_steps_text(report: AnalysisReport) -> str:
    issues = report.issues
    if not issues:
        return ""
    causes = "; ".join(_cause(issue) for issue in issues[:_LISTED_ISSUES])
    more = f"; and {len(issues) - _LISTED_ISSUES} more listed above" if len(issues) > _LISTED_ISSUES else ""
    if _has_baseline_issue(report):
        findings = "Fix the baseline problem first: findings above may already be accepted."
    elif _has_unproven_guard_finding(report):
        findings = "Fix the guard problem first: SARJ222 findings above may include guards that are already accepted."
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
        f"{_outdated_git_text(report)}"
    )


def unresolved_imports_text(report: AnalysisReport) -> str:
    type_errors = [
        item
        for tool in report.tools
        for item in tool.diagnostics
        if item.source == "basedpyright" and item.severity is Severity.ERROR
    ]
    if all(item.rule_id != _UNRESOLVED_IMPORT for item in type_errors):
        return ""
    from sarj_standards.libs.linting import external  # ruff: ignore[import-outside-top-level] -- only unresolved imports need the Python projects.

    root = report.root.resolve()
    files = {str(root / item.location.path): item.location.path for item in type_errors}
    projects = external.group_python_projects(tuple(files), root)
    return "".join(
        _project_imports_text(project, root, {files[source] for source in sources}, type_errors)
        for project, sources in projects
    )


def _project_imports_text(project: Path, root: Path, paths: Container[str], type_errors: Sequence[Diagnostic]) -> str:
    from sarj_standards.libs.linting import python_environments  # ruff: ignore[import-outside-top-level] -- only unresolved imports need the Python projects.

    errors = [item for item in type_errors if item.location.path in paths]
    modules = tuple(
        dict.fromkeys(name for item in errors if (name := python_environments.unresolved_module(item)) is not None)
    )
    if not modules:
        return ""
    try:
        environment = python_environments.environment_of(project)
    except OSError, ValueError:
        return ""
    return _doubtful_types_text(
        environment, root, modules=modules, errors=len(errors), command=python_environments.sync_command(environment)
    )


def _doubtful_types_text(
    environment: PythonEnvironment, root: Path, *, modules: Sequence[str], errors: int, command: str | None
) -> str:
    folder = environment.folder.relative_to(root) if environment.folder.is_relative_to(root) else environment.folder
    names = ", ".join(modules[:_LISTED_ISSUES])
    more = f" and {len(modules) - _LISTED_ISSUES} more" if len(modules) > _LISTED_ISSUES else ""
    reason = (
        f"If the import is right, {folder} is out of date" if environment.is_installed else f"{folder} is not installed"
    )
    repair = "install the project's packages there" if command is None else f"run `{command}`"
    return (
        f"code-standards: {errors} type error(s) above may be false, because these imports were not found: "
        f"{names}{more}. {reason}: {repair}, then repeat the check before you change code for them.\n"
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


def _outdated_git_text(report: AnalysisReport) -> str:
    if not any(issue.source.startswith(_GIT_READERS) for issue in report.issues):
        return ""
    from sarj_standards.libs.linting.outdated_git import find_outdated_git  # ruff: ignore[import-outside-top-level] -- only a failed Git reader asks which Git ran.

    if (outdated := find_outdated_git(report.root)) is None:
        return ""
    if outdated.only_without_path:
        from sarj_standards.libs.linting.repo_standards import is_index_unreadable  # ruff: ignore[import-outside-top-level] -- only a wrapped old Git needs this proof.

        if not is_index_unreadable(report.root):
            return ""
    return f"code-standards: {outdated.explanation}.\n"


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
