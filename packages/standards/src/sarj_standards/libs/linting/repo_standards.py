from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, datetime
import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess  # ruff: ignore[suspicious-subprocess-import] -- fixed read-only Git query.
from typing import TYPE_CHECKING, Final

from repo_standards.core.canonical import scope_digest
from repo_standards.core.engine import classify_baseline
from repo_standards.core.models import (
    CurrentRatchetEntry,
    Diagnostic as RepositoryDiagnostic,
    InputProvenance,
    Mode,
    RatchetClassification,
    RatchetComparison,
    SourceLocation as RepositoryLocation,
)
from repo_standards.policy_sarj import SarjPolicy
from repo_standards.repository import (
    RepositoryAnalysisRequest,
    UnratchetedAnalysis,
    analyze_repository,
    git_index_identity,
    parse_baseline_bytes,
    parse_manifest_bytes,
    read_tracked_blob_contents,
    select_analysis,
)

from sarj_standards._meta import distribution_version
from sarj_standards.libs.adoption import repository_baseline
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

from .outdated_git import find_outdated_git


if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from repo_standards.repository import AnalysisReport as RepositoryAnalysisReport


_MANIFEST = Path(".repo-standards/repository.toml")
_ADOPTED = Path(".sarj-standards.toml")
_BASELINE = Path(".repo-standards/baseline.json")
_NEXT_BASELINE = Path(repository_baseline.NEXT_PATH)
REPAIR_COMMAND: Final = "code-standards baseline repository"
_REPAIR_STEPS: Final = (
    f"Stage your change, run `{REPAIR_COMMAND}` in the repository root, then `git add {_BASELINE.parent.as_posix()}`"
)
_SCOPE_CHANGE: Final = (
    f"{_MANIFEST.as_posix()} declares other documentation, JavaScript, image or Terraform test entries "
    "than this baseline was recorded with"
)
STAGED_SCOPE_OUTDATED: Final = (
    f"Not checked: {_BASELINE.as_posix()} is out of date, so this commit cannot pass and your code was not "
    f"judged: {_SCOPE_CHANGE}.\n{_REPAIR_STEPS} and run the same command again.\n"
)
_LISTED_FINDINGS: Final = 5
_MAKEFILE_GROWTH_RULE = "repository/artifacts/makefile-growth"
_MARKDOWN_GROWTH_RULE = "repository/documentation/markdown-word-growth"
_MIGRATION_CONSOLIDATION_RULE = "repository/artifacts/migration-consolidation"
_COMPARISON_RULES = frozenset(
    {
        _MAKEFILE_GROWTH_RULE,
        _MIGRATION_CONSOLIDATION_RULE,
        "repository/documentation/generated-sources",
        "repository/documentation/local-links",
        _MARKDOWN_GROWTH_RULE,
    }
)
_LOCAL_LINKS_RULE: Final = "repository/documentation/local-links"
_REMOVED_PATH_ANCHOR: Final = ".code"
_BASE_DEPENDENT_RULES: Final = (_COMPARISON_RULES - {_LOCAL_LINKS_RULE}) | {
    "repository/documentation/added-markdown",
    "repository/documentation/markdown-only-change",
}
_NEW_MIGRATIONS = "new-migration-revisions"
_MERGE_TIMEOUT_SECONDS = 60
_COMMIT_ID = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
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
        return _unread_repository(root, staged=staged)
    present = _selected_paths_present(root, (_MANIFEST, _ADOPTED, _BASELINE), staged=staged, environment=environment)
    if _MANIFEST not in present and _ADOPTED not in present:
        return None
    has_baseline = _BASELINE in present
    include_warnings = (
        _baseline_includes_warnings(root, staged=staged, environment=environment) if has_baseline else False
    )
    request = RepositoryAnalysisRequest(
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
    report = analyze_repository(request)
    issues: tuple[ExecutionIssue, ...] = ()
    if (
        has_baseline
        and report.execution_issues
        and (outdated := _outdated_baseline(request, include_warnings=include_warnings)) is not None
    ):
        report = outdated.report
        issues = (outdated.issue,)
    merged = _findings_of_the_merged_branch(root, environment, report.diagnostics) if staged else frozenset[str]()
    return _tool_report(report, from_merged_branch=merged, issues=issues)


def _unread_repository(root: Path, *, staged: bool) -> ToolReport | None:
    if (outdated := find_outdated_git(root)) is None or not cannot_read_repository(root, staged=staged):
        return None
    issue = ExecutionIssue("repo-standards", "outdated-git", outdated.explanation)
    return ToolReport("repo-standards", Completion.FAILED, issues=(issue,))


@dataclass(frozen=True, slots=True)
class _OutdatedBaseline:
    report: RepositoryAnalysisReport
    issue: ExecutionIssue


def _outdated_baseline(request: RepositoryAnalysisRequest, *, include_warnings: bool) -> _OutdatedBaseline | None:
    current = analyze_repository(replace(request, selection=UnratchetedAnalysis()))
    try:
        recorded = _tracked_contents(request.root, (_BASELINE,), staged=request.staged)[_BASELINE]
        comparison = repository_baseline.compare(recorded, current)
        if comparison is None or not comparison.outdated:
            return None
        before = _findings_before(request) if comparison.resolved else {}
        ratchet = classify_baseline(
            current, parse_baseline_bytes(comparison.repaired), include_warnings=include_warnings
        )
    except OSError, TypeError, ValueError, subprocess.SubprocessError:
        return None
    issue = ExecutionIssue(
        "repo-standards",
        "outdated-repository-baseline",
        _outdated_message(comparison, before, _undecided(comparison.resolved, before)),
        exit_code=2,
    )
    return _OutdatedBaseline(replace(current, ratchet=ratchet), issue)


def _outdated_message(
    comparison: repository_baseline.Comparison, before: Mapping[str, RepositoryDiagnostic], undecided: frozenset[str]
) -> str:
    resolved = [item for item in comparison.resolved if item not in undecided]
    parts = [f"{_BASELINE.as_posix()} is out of date"]
    if comparison.scope_changed:
        parts.append(_SCOPE_CHANGE)
    if resolved:
        parts.append(f"{len(resolved)} accepted finding(s) no longer occur: {_listed_findings(resolved, before)}")
    if comparison.scope_changed or resolved:
        parts.append(f"{_REPAIR_STEPS} and commit again without naming paths")
    if undecided:
        parts.append(
            f"{len(undecided)} more row(s) match nothing here, but may still be needed for the whole pull request: "
            f"{_listed_findings(sorted(undecided), before)}. Delete such a row by hand only if a check against the "
            "base branch no longer reports it"
        )
    return ". ".join(parts)


def _listed_findings(fingerprints: Sequence[str], before: Mapping[str, RepositoryDiagnostic]) -> str:
    names = [
        f"{before[item].rule_id} in {before[item].path} ({item})" if item in before else item
        for item in fingerprints[:_LISTED_FINDINGS]
    ]
    more = len(fingerprints) - len(names)
    return ", ".join(names) + (f" and {more} more" if more else "")


def _findings_before(request: RepositoryAnalysisRequest) -> dict[str, RepositoryDiagnostic]:
    if not request.staged:
        return {}
    committed = analyze_repository(replace(request, selection=UnratchetedAnalysis(), staged=False))
    return {item.fingerprint: item for item in committed.diagnostics}


def _undecided(resolved: Sequence[str], before: Mapping[str, RepositoryDiagnostic]) -> frozenset[str]:
    return frozenset(item for item in resolved if item not in before or _depends_on_the_base(before[item]))


def _depends_on_the_base(item: RepositoryDiagnostic) -> bool:
    rule = str(item.rule_id)
    return rule in _BASE_DEPENDENT_RULES or (
        rule == _LOCAL_LINKS_RULE and item.manifest_anchor.endswith(_REMOVED_PATH_ANCHOR)
    )


def _tracked_contents(root: Path, paths: Sequence[Path], *, staged: bool) -> dict[Path, bytes]:
    selected = read_tracked_blob_contents(
        root,
        tuple(path.as_posix() for path in paths),
        identity=git_index_identity(root) if staged else None,
    )
    return {path: blob.content for path, blob in zip(paths, selected, strict=True)}


def cannot_read_repository(root: Path, *, staged: bool) -> bool:
    try:
        environment = staged_environment(root) if staged else isolated_environment()
        return _is_adopted_for_any_git(root, staged=staged, environment=environment) and is_index_unreadable(root)
    except OSError, ValueError, subprocess.SubprocessError:
        return False


def is_index_unreadable(root: Path) -> bool:
    try:
        git_index_identity(root)
    except ValueError:
        return True
    return False


def _is_adopted_for_any_git(root: Path, *, staged: bool, environment: Mapping[str, str]) -> bool:
    if (git := shutil.which("git")) is None:
        return False
    listing = ("ls-files", "--cached") if staged else ("ls-tree", "--name-only", "HEAD")
    listed = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] -- fixed read-only Git argv without options that an old Git refuses.
        (git, *listing, "--", _MANIFEST.as_posix(), _ADOPTED.as_posix()),
        cwd=root,
        env=environment,
        check=True,
        capture_output=True,
        timeout=30,
    )
    return bool(listed.stdout)


def is_staged_scope_outdated(root: Path) -> bool:
    required = (_MANIFEST, _BASELINE)
    try:
        present = _selected_paths_present(root, required, staged=True, environment=staged_environment(root))
        if not present.issuperset(required):
            return False
        contents = _tracked_contents(root, required, staged=True)
        recorded = parse_baseline_bytes(contents[_BASELINE])
        configured = parse_manifest_bytes(contents[_MANIFEST])
    except OSError, TypeError, ValueError, subprocess.SubprocessError:
        return False
    return (
        recorded.scope_digest != scope_digest(configured)
        and recorded.repository_id == configured.repository_id
        and recorded.policy_id == SarjPolicy.policy_id
        and recorded.policy_version == SarjPolicy.policy_version
    )


@dataclass(frozen=True, slots=True)
class BaselineRepair:
    changed: tuple[Path, ...]
    kept_rows: int


def repair_staged_baseline(root: Path) -> BaselineRepair:
    unstaged = _unstaged_names(root)
    contents = _staged_repair_inputs(root, unstaged)
    request = RepositoryAnalysisRequest(root=root, staged=True, as_of=datetime.now(UTC).date())
    current = analyze_repository(request)
    if current.execution_issues:
        raise ValueError("; ".join(issue.message for issue in current.execution_issues))
    comparison = _repairable_comparison(request, contents[_BASELINE], current)
    repaired = {_BASELINE: comparison.repaired}
    if (upcoming := _rescoped_next_baseline(contents, current.scope_digest)) is not None:
        repaired[_NEXT_BASELINE] = upcoming
    changed = tuple(path for path, content in repaired.items() if content != contents[path])
    if not changed and unstaged:
        message = "nothing to repair for the staged files; if your fix is not staged yet, stage it and run this again"
        raise ValueError(message)
    for path in changed:
        (root / path).write_bytes(repaired[path])
    kept = frozenset(comparison.resolved) & frozenset(parse_baseline_bytes(comparison.repaired).fingerprints)
    return BaselineRepair(changed, len(kept))


def _unstaged_names(root: Path) -> frozenset[str]:
    listed = _git(root, staged_environment(root), "diff", "--name-only", "--no-ext-diff", "--relative", "-z")
    listed.check_returncode()
    return frozenset(os.fsdecode(name) for name in listed.stdout.split(b"\0") if name)


def _staged_repair_inputs(root: Path, unstaged: frozenset[str]) -> dict[Path, bytes]:
    tracked = (_MANIFEST, _BASELINE, _NEXT_BASELINE)
    present = _selected_paths_present(root, tracked, staged=True, environment=staged_environment(root))
    if not {_MANIFEST, _BASELINE} <= present:
        message = (
            f"{_MANIFEST.as_posix()} and {_BASELINE.as_posix()} must both be tracked by Git; "
            "run this in the repository root"
        )
        raise ValueError(message)
    if edited := sorted(unstaged & {path.as_posix() for path in present}):
        message = f"{', '.join(edited)} has changes that are not staged; stage or restore them first"
        raise ValueError(message)
    return _tracked_contents(root, [path for path in tracked if path in present], staged=True)


def _repairable_comparison(
    request: RepositoryAnalysisRequest, recorded: bytes, current: RepositoryAnalysisReport
) -> repository_baseline.Comparison:
    comparison = repository_baseline.compare(recorded, current)
    if comparison is not None and comparison.resolved:
        undecided = _undecided(comparison.resolved, _findings_before(request))
        comparison = repository_baseline.compare(recorded, current, undecided=undecided)
    if comparison is None:
        message = "the baseline belongs to another repository or policy version; `code-standards update` migrates it"
        raise ValueError(message)
    return comparison


def _rescoped_next_baseline(contents: Mapping[Path, bytes], digest: str) -> bytes | None:
    if (reviewed := contents.get(_NEXT_BASELINE)) is None:
        return None
    try:
        upcoming = parse_baseline_bytes(reviewed)
    except (TypeError, ValueError) as exc:
        message = f"{_NEXT_BASELINE.as_posix()}: {exc}"
        raise ValueError(message) from exc
    if upcoming.scope_digest != parse_baseline_bytes(contents[_BASELINE]).scope_digest:
        return None
    return repository_baseline.with_scope(reviewed, digest)


@dataclass(frozen=True, slots=True)
class _AutomaticMerge:
    tree: str
    conflicts: tuple[bytes, ...]


def _findings_of_the_merged_branch(
    root: Path, environment: Mapping[str, str], diagnostics: Sequence[RepositoryDiagnostic]
) -> frozenset[str]:
    growth = frozenset(item.fingerprint for item in diagnostics if str(item.rule_id) == _MARKDOWN_GROWTH_RULE)
    migrations = frozenset(
        item.fingerprint
        for item in diagnostics
        if str(item.rule_id) == _MIGRATION_CONSOLIDATION_RULE and item.subject_kind == _NEW_MIGRATIONS
    )
    if not growth | migrations:
        return frozenset()
    try:
        if (automatic := _automatic_merge(root, environment)) is None:
            return frozenset()
        return frozenset(
            fingerprint
            for findings, suffixes in ((growth, (".md", ".mdx")), (migrations, (".sql",)))
            if findings and _is_staged_as_merged(root, environment, automatic, suffixes)
            for fingerprint in findings
        )
    except OSError, ValueError, subprocess.SubprocessError:
        return frozenset()


def _automatic_merge(root: Path, environment: Mapping[str, str]) -> _AutomaticMerge | None:
    merge_head = _git(root, environment, "rev-parse", "--path-format=absolute", "--git-path", "MERGE_HEAD")
    merge_head.check_returncode()
    merged = Path(os.fsdecode(merge_head.stdout.removesuffix(b"\n"))).read_text(encoding="ascii").splitlines()
    if len(merged) != 1 or _COMMIT_ID.fullmatch(merged[0]) is None:
        return None
    automatic = _git(
        root, environment, "merge-tree", "--write-tree", "--name-only", "--no-messages", "-z", "HEAD", merged[0]
    )
    if automatic.returncode not in {0, 1}:
        return None
    tree, *conflicts = automatic.stdout.split(b"\0")
    return _AutomaticMerge(tree.decode("ascii"), tuple(conflicts))


def _is_staged_as_merged(
    root: Path, environment: Mapping[str, str], automatic: _AutomaticMerge, suffixes: tuple[str, ...]
) -> bool:
    if any(os.fsdecode(path).lower().endswith(suffixes) for path in automatic.conflicts):
        return False
    paths = (f":(top,icase)*{suffix}" for suffix in suffixes)
    written_by_hand = _git(root, environment, "diff-index", "--cached", "--quiet", automatic.tree, "--", *paths)
    return written_by_hand.returncode == 0


def _git(root: Path, environment: Mapping[str, str], *arguments: str) -> subprocess.CompletedProcess[bytes]:
    if (git := shutil.which("git")) is None:
        message = "Git is required to read a merge"
        raise OSError(message)
    return subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] -- fixed Git argv; it writes at most unreferenced objects, never the index or the worktree.
        (git, *_GIT_READ_OPTIONS, *arguments),
        cwd=root,
        env=environment,
        check=False,
        capture_output=True,
        timeout=_MERGE_TIMEOUT_SECONDS,
    )


def _tool_report(
    report: RepositoryAnalysisReport,
    *,
    from_merged_branch: frozenset[str],
    issues: tuple[ExecutionIssue, ...],
) -> ToolReport:
    issues += tuple(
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
    new_warnings = _rejected_warning_fingerprints(report.ratchet) - from_merged_branch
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
        if item.fingerprint not in from_merged_branch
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
    if _COMMIT_ID.fullmatch(value) is None:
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
