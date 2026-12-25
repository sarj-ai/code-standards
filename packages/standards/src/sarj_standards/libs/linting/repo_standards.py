from __future__ import annotations

from datetime import UTC, datetime
import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess  # ruff: ignore[suspicious-subprocess-import] -- fixed read-only Git query.
from typing import TYPE_CHECKING

from repo_standards.core.models import (
    CurrentRatchetEntry,
    Diagnostic as RepositoryDiagnostic,
    InputProvenance,
    Mode,
    RatchetClassification,
    RatchetComparison,
    SourceLocation as RepositoryLocation,
)
from repo_standards.repository import (
    RepositoryAnalysisRequest,
    analyze_repository,
    git_index_identity,
    parse_baseline_bytes,
    parse_manifest_bytes,
    read_tracked_blob_contents,
    select_analysis,
)

from sarj_standards._meta import distribution_version
from sarj_standards.libs.diagnostics import (
    Completion,
    Diagnostic,
    ExecutionIssue,
    Location,
    Position,
    Region,
    RelatedLocation,
    Severity,
    ToolReport,
)
from sarj_standards.libs.json_boundary import parse_unique_json
from sarj_standards.libs.staged_git import (
    has_committed_tree,
    is_git_worktree,
    isolated_environment,
    staged_environment,
)


if TYPE_CHECKING:
    from collections.abc import Mapping

    from repo_standards.repository import AnalysisReport as RepositoryAnalysisReport


_MANIFEST = Path(".repo-standards/repository.toml")
_ADOPTED = Path(".sarj-standards.toml")
_BASELINE = Path(".repo-standards/baseline.json")
_MAKEFILE_GROWTH_RULE = "repository/artifacts/makefile-growth"
_COMPARISON_RULES = frozenset(
    {
        _MAKEFILE_GROWTH_RULE,
        "repository/artifacts/migration-consolidation",
        "repository/documentation/generated-sources",
        "repository/documentation/local-links",
        "repository/documentation/markdown-word-growth",
    }
)
_MAX_EVENT_BYTES = 1024 * 1024
_GIT_READ_OPTIONS = ("--no-replace-objects", "--no-lazy-fetch", "--no-optional-locks")


def is_adopted(root: Path) -> bool:
    environment = isolated_environment()
    try:
        return has_committed_tree(root, environment=environment) and bool(
            _selected_paths_present(root, (_MANIFEST, _ADOPTED), staged=False, environment=environment)
        )
    except OSError, ValueError, subprocess.SubprocessError:
        return True


def analyze(root: Path, *, staged: bool) -> ToolReport | None:
    try:
        environment = staged_environment(root) if staged else isolated_environment()
    except (OSError, ValueError) as exc:
        issue = ExecutionIssue("repo-standards", "invalid-input", str(exc))
        return ToolReport("repo-standards", Completion.FAILED, issues=(issue,))
    if (staged and not is_git_worktree(root, environment=environment)) or (
        not staged and not has_committed_tree(root, environment=environment)
    ):
        return None
    present = _selected_paths_present(root, (_MANIFEST, _ADOPTED, _BASELINE), staged=staged, environment=environment)
    if _MANIFEST not in present and _ADOPTED not in present:
        return None
    has_baseline = _BASELINE in present
    include_warnings = (
        _baseline_includes_warnings(root, staged=staged, environment=environment) if has_baseline else False
    )
    report = analyze_repository(
        RepositoryAnalysisRequest(
            root=root,
            selection=select_analysis(
                Mode.RATCHET if has_baseline else Mode.STRICT,
                _BASELINE.as_posix() if has_baseline else None,
                include_warnings=include_warnings,
            ),
            staged=staged,
            base_revision=_comparison_base(root) if not staged else None,
            as_of=datetime.now(UTC).date(),
        )
    )
    return _tool_report(report)


def _tool_report(report: RepositoryAnalysisReport) -> ToolReport:
    issues = tuple(
        ExecutionIssue(
            "repo-standards",
            issue.code,
            f"{issue.phase}: {issue.message}",
            exit_code=2,
        )
        for issue in report.execution_issues
    )
    known: frozenset[str] = (
        frozenset(report.ratchet.fingerprints(RatchetClassification.KNOWN))
        if report.ratchet is not None
        else frozenset[str]()
    )
    known -= frozenset(item.fingerprint for item in report.diagnostics if not _is_baselineable(item))
    new_warnings = _rejected_warning_fingerprints(report.ratchet)
    diagnostics = tuple(
        _diagnostic(
            item,
            baselined=item.fingerprint in known,
            ratchet_warning=item.fingerprint in new_warnings,
            comparison_notes=_comparison_notes(report.input_provenance)
            if str(item.rule_id) in _COMPARISON_RULES
            else (),
        )
        for item in report.diagnostics
    )
    return ToolReport(
        "repo-standards",
        Completion.FAILED if issues else Completion.COMPLETE,
        diagnostics=diagnostics,
        issues=issues,
        version=distribution_version("repo-standards"),
        baselined_count=len(known),
        policy_failed=bool(new_warnings),
    )


def _is_baselineable(item: RepositoryDiagnostic) -> bool:
    return item.baselineable and str(item.rule_id) != _MAKEFILE_GROWTH_RULE


def _rejected_warning_fingerprints(ratchet: RatchetComparison | None) -> frozenset[str]:
    if ratchet is None or not ratchet.include_warnings:
        return frozenset()
    return frozenset(
        entry.fingerprint
        for entry in ratchet.entries
        if isinstance(entry, CurrentRatchetEntry)
        and entry.classification is RatchetClassification.NEW
        and entry.diagnostic.severity == "warning"
        and entry.diagnostic.disposition != "excepted"
    )


def _baseline_includes_warnings(root: Path, *, staged: bool, environment: Mapping[str, str] | None) -> bool:
    git = shutil.which("git")
    if git is not None:
        variables = isolated_environment() if environment is None else environment
        content = _checked_out_baseline(root, git, variables) if staged else None
        if content is None:
            spec = f":{_BASELINE.as_posix()}" if staged else f"HEAD:{_BASELINE.as_posix()}"
            completed = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] -- fixed read-only Git blob query.
                (git, *_GIT_READ_OPTIONS, "show", spec),
                cwd=root,
                env=variables,
                check=False,
                capture_output=True,
                timeout=30,
            )
            content = completed.stdout if completed.returncode == 0 else None
        if content is not None:
            try:
                return parse_baseline_bytes(content).include_warnings
            except TypeError, ValueError:
                return False
    selected = read_tracked_blob_contents(
        root,
        (_BASELINE.as_posix(),),
        identity=git_index_identity(root) if staged else None,
    )
    try:
        return parse_baseline_bytes(selected[0].content).include_warnings
    except TypeError, ValueError:
        return False


def _checked_out_baseline(root: Path, git: str, environment: Mapping[str, str]) -> bytes | None:
    listed = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] -- fixed read-only Git index query.
        (git, *_GIT_READ_OPTIONS, "ls-files", "--stage", "-z", "--", _BASELINE.as_posix()),
        cwd=root,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    try:
        _, blob, stage = listed.stdout.partition("\t")[0].split()
        content = (root / _BASELINE).read_bytes()
    except OSError, ValueError:
        return None
    digest = hashlib.sha1(b"blob %d\0" % len(content), usedforsecurity=False)
    digest.update(content)
    return content if stage == "0" and digest.hexdigest() == blob else None


def _comparison_notes(provenance: InputProvenance | None) -> tuple[str, ...]:
    if provenance is None or provenance.comparison_basis is None:
        return ()
    return (
        (
            f"Git comparison: {provenance.comparison_basis}; "
            f"base {provenance.comparison_base_revision}/{provenance.comparison_base_tree_digest}; "
            f"head {provenance.mode} {provenance.source_revision}/{provenance.tree_digest}"
        ),
    )


def _diagnostic(
    item: object,
    *,
    baselined: bool,
    comparison_notes: tuple[str, ...] = (),
    ratchet_warning: bool = False,
) -> Diagnostic:
    if not isinstance(item, RepositoryDiagnostic):
        msg = "Repo Standards returned an invalid diagnostic type"
        raise TypeError(msg)
    baselineable = _is_baselineable(item)
    baselined = baselined and baselineable
    severity = (
        Severity.INFO
        if baselined or item.disposition == "excepted"
        else Severity.ERROR
        if item.severity == "error"
        else Severity.WARNING
    )
    location = _location(item.location, fallback=item.path or _MANIFEST.as_posix())
    help_text = " ".join(
        (
            item.remediation.summary,
            *item.remediation.steps,
            *item.remediation.validation,
        )
    )
    notes = (
        f"rule version: {item.rule_version}",
        f"evidence: {item.evidence_level}",
        f"component: {item.component_id}",
        f"observed: {item.observed}",
        f"expected: {item.expected}",
        *comparison_notes,
        *(("ratchet: known",) if baselined else ()),
        *(("ratchet: new warning rejected by explicit include_warnings baseline",) if ratchet_warning else ()),
        *(f"manifest pointer: {item.location.pointer}" for _ in (0,) if item.location and item.location.pointer),
    )
    return Diagnostic(
        str(item.rule_id),
        item.message,
        severity,
        "repo-standards",
        location,
        rule_id=str(item.rule_id),
        help=help_text,
        notes=notes,
        tags=() if baselineable else ("non-baselineable",),
        related=tuple(
            RelatedLocation(
                f"{related.relationship}: {related.message}",
                _location(related.location, fallback=location.path),
            )
            for related in item.related_locations
        ),
        fingerprint=item.fingerprint,
    )


def _location(item: RepositoryLocation | None, *, fallback: str) -> Location:
    if item is None:
        return Location(fallback)
    start = _position(item.line, item.column)
    end = _position(item.end_line, item.end_column)
    if start is not None and end is not None:
        return Location(item.path, region=Region(start, end))
    return Location(item.path, position=start)


def _position(line: int | None, column: int | None) -> Position | None:
    if line is None:
        return None
    return Position(line - 1, (column or 1) - 1, 0)


def _comparison_base(root: Path) -> str | None:
    try:
        selected = read_tracked_blob_contents(root, (_MANIFEST.as_posix(),))
        configured = parse_manifest_bytes(selected[0].content)
    except OSError, TypeError, ValueError:
        return None
    if _COMPARISON_RULES.isdisjoint(configured.enabled_rules):
        return None
    explicit = os.environ.get("SARJ_STANDARDS_BASE", "").strip()  # ruff: ignore[banned-api] -- explicit CI boundary.
    if explicit:
        return _validated_revision(explicit)
    event = os.environ.get("GITHUB_EVENT_NAME", "").strip()  # ruff: ignore[banned-api] -- GitHub event boundary.
    keys = {
        "pull_request": ("pull_request", "base", "sha"),
        "pull_request_target": ("pull_request", "base", "sha"),
        "merge_group": ("merge_group", "base_sha"),
        "push": ("before",),
    }.get(event)
    if keys is None:
        return None
    event_path = os.environ.get("GITHUB_EVENT_PATH", "").strip()  # ruff: ignore[banned-api] -- GitHub event boundary.
    if not event_path:
        msg = f"{event} repository analysis requires GITHUB_EVENT_PATH or SARJ_STANDARDS_BASE"
        raise ValueError(msg)
    with Path(event_path).open("rb") as event_file:
        data = event_file.read(_MAX_EVENT_BYTES + 1)
    if len(data) > _MAX_EVENT_BYTES:
        msg = "GitHub event exceeds the 1 MiB repository comparison limit"
        raise ValueError(msg)
    value = parse_unique_json(data.decode("utf-8"))
    for key in keys:
        if not isinstance(value, dict) or key not in value:
            msg = f"GitHub {event} event has no exact comparison base"
            raise ValueError(msg)
        value = value[key]
    if not isinstance(value, str):
        msg = f"GitHub {event} comparison base must be a full commit ID"
        raise TypeError(msg)
    return _validated_revision(value)


def _validated_revision(value: str) -> str:
    if re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", value) is None:
        msg = "repository comparison base must be a full lowercase Git commit ID"
        raise ValueError(msg)
    return value


def _selected_paths_present(
    root: Path,
    paths: tuple[Path, ...],
    *,
    staged: bool,
    environment: Mapping[str, str] | None,
) -> frozenset[Path]:
    git = shutil.which("git")
    if git is None or not paths:
        return frozenset()
    names = tuple(path.as_posix() for path in paths)
    command = (
        (git, *_GIT_READ_OPTIONS, "ls-files", "--cached", "--", *names)
        if staged
        else (git, *_GIT_READ_OPTIONS, "ls-tree", "--name-only", "HEAD", "--", *names)
    )
    selected = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] -- pass the fixed executable as an argv sequence with shell execution disabled.
        command,
        cwd=root,
        env=isolated_environment() if environment is None else environment,
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )
    found = frozenset(selected.stdout.splitlines())
    return frozenset(path for path in paths if path.as_posix() in found)
