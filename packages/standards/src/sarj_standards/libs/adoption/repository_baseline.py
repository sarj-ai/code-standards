from __future__ import annotations

from dataclasses import dataclass, replace
import hashlib
import re
from typing import TYPE_CHECKING

from repo_standards.core.canonical import scope_digest, semantic_fingerprint
from repo_standards.core.engine import ratchet_findings
from repo_standards.repository import (
    RepositoryAnalysisRequest,
    analyze_repository,
    parse_baseline_bytes,
    parse_manifest_bytes,
)

from sarj_standards.libs.filesystem import is_link_like
from sarj_standards.libs.json_boundary import parse_unique_json


if TYPE_CHECKING:
    from collections.abc import Collection, Iterator, Mapping
    from pathlib import Path

    from repo_standards.core.models import Baseline, Manifest
    from repo_standards.repository import AnalysisReport


PATH = ".repo-standards/baseline.json"
NEXT_PATH = ".repo-standards/next-baseline.json"
_COMPATIBLE_TRANSITIONS = frozenset(
    {
        (18, 19),
        (18, 20),
        (19, 20),
        (25, 26),
        (25, 27),
        (26, 27),
        (28, 29),
        (28, 30),
        (30, 31),
        (30, 32),
        (32, 33),
        (40, 41),
        (41, 42),
        (42, 49),
    }
)
_TRANSITIONS_REQUIRING_FINGERPRINT_PROOF = frozenset({(49, 53), (53, 58), (58, 60)})
_VERIFIER_RULE = "repository/artifacts/bespoke-iac-verifiers"
_PREVIOUS_VERIFIER_RULE_VERSION = 7
_POLICY_VERSION = re.compile(rb'("policy_version"\s*:\s*)[0-9]+(?=\s*[,}])')
_SCOPE_DIGEST = re.compile(rb'("scope_digest"\s*:\s*")[0-9a-f]{64}(?=")')
_FINGERPRINTS = re.compile(rb'("fingerprints"\s*:\s*\[)([^\]]*)(\])')
_IMAGE_POLICY_BASE = 30
_IMAGE_ERROR_POLICY = 32
_MIGRATION_COUNTS_POLICY = 33
_PR_TEMPLATE_POLICY = 34
_MERGE_RISK_POLICY = 35
_TYPED_TOOLING_POLICY = 36


def read_optional(root: Path) -> bytes | None:
    return _read_regular(root / PATH)


def read_next(root: Path) -> bytes | None:
    return _read_regular(root / NEXT_PATH)


def upgrade_source(recorded: bytes | None, reviewed: bytes | None, *, target_policy_version: int) -> bytes | None:
    if reviewed is None:
        return recorded
    upcoming = parse_baseline_bytes(reviewed)
    if upcoming.policy_version > target_policy_version:
        return recorded
    if recorded is None:
        return reviewed
    current = parse_baseline_bytes(recorded)
    newer = upcoming.policy_version > current.policy_version
    return reviewed if newer and upcoming.include_warnings is current.include_warnings else recorded


def _read_regular(path: Path) -> bytes | None:
    if not path.exists() and not path.is_symlink():
        return None
    if is_link_like(path) or not path.is_file():
        msg = "repository baseline must be a regular file"
        raise OSError(msg)
    return path.read_bytes()


def compatible_policy_change(root: Path, before: bytes | None, after: bytes, *, reviewed: bytes | None = None) -> bool:
    try:
        configured = (root / ".repo-standards/repository.toml").read_bytes()
        target = parse_baseline_bytes(after).policy_version
        source = upgrade_source(before, reviewed, target_policy_version=target)
        return source is not None and after == migrate(source, configured, target_policy_version=target, root=root)
    except OSError, TypeError, ValueError:
        return False


def retired_fingerprints(root: Path, deleted: Collection[str]) -> frozenset[str]:
    if not deleted or not (root / PATH).is_file():
        return frozenset()
    report = analyze_repository(RepositoryAnalysisRequest(root=root))
    if report.completion != "complete":
        return frozenset()
    return frozenset(item.fingerprint for item in report.diagnostics if item.path in deleted)


def rescope(contents: bytes, previous: bytes, manifest: bytes, retired: Collection[str] = frozenset()) -> bytes:
    contents = _without_fingerprints(contents, frozenset(retired) & set(parse_baseline_bytes(contents).fingerprints))
    baseline = parse_baseline_bytes(contents)
    before = parse_manifest_bytes(previous)
    after = parse_manifest_bytes(manifest)
    digest = scope_digest(after)
    if baseline.scope_digest == digest:
        return contents
    dropped_only = set(after.javascript_artifacts) < set(before.javascript_artifacts) and digest == scope_digest(
        replace(before, javascript_artifacts=after.javascript_artifacts)
    )
    if baseline.scope_digest != scope_digest(before) or not dropped_only:
        msg = "repository baseline scope does not match the planned manifest"
        raise ValueError(msg)
    return with_scope(contents, digest)


@dataclass(frozen=True, slots=True)
class Comparison:
    scope_changed: bool
    resolved: tuple[str, ...]
    repaired: bytes

    @property
    def outdated(self) -> bool:
        return self.scope_changed or bool(self.resolved)


def compare(recorded: bytes, current: AnalysisReport, *, undecided: Collection[str] = frozenset()) -> Comparison | None:
    baseline = parse_baseline_bytes(recorded)
    if (
        current.completion != "complete"
        or baseline.repository_id != current.repository_id
        or baseline.policy_id != current.policy_id
        or baseline.policy_version != current.policy_version
    ):
        return None
    found = {item.fingerprint for item in ratchet_findings(current, include_warnings=baseline.include_warnings)}
    resolved = frozenset(baseline.fingerprints) - found
    return Comparison(
        scope_changed=baseline.scope_digest != current.scope_digest,
        resolved=tuple(sorted(resolved)),
        repaired=with_scope(_without_fingerprints(recorded, resolved - frozenset(undecided)), current.scope_digest),
    )


def with_scope(contents: bytes, digest: str) -> bytes:
    matches = tuple(_SCOPE_DIGEST.finditer(contents))
    if len(matches) != 1:
        msg = "cannot safely locate the canonical repository baseline scope_digest field"
        raise ValueError(msg)
    selected = matches[0]
    return contents[: selected.start()] + selected[1] + digest.encode("ascii") + contents[selected.end() :]


def _without_fingerprints(contents: bytes, removed: frozenset[str]) -> bytes:
    if not removed:
        return contents
    matches = tuple(_FINGERPRINTS.finditer(contents))
    if len(matches) != 1:
        msg = "cannot safely locate the canonical repository baseline fingerprints field"
        raise ValueError(msg)
    selected = matches[0]
    items = selected[2].split(b",")
    closing = items[-1][len(items[-1].rstrip()) :]
    kept = [item.rstrip() for item in items if item.strip().strip(b'"').decode("ascii") not in removed]
    body = b",".join(kept) + closing if kept else b""
    return contents[: selected.start()] + selected[1] + body + selected[3] + contents[selected.end() :]


def migrate(contents: bytes, manifest: bytes, *, target_policy_version: int, root: Path | None = None) -> bytes:
    baseline = parse_baseline_bytes(contents)
    configured = parse_manifest_bytes(manifest)
    parse_unique_json(contents.decode("utf-8"))
    if baseline.repository_id != configured.repository_id:
        msg = "repository baseline repository_id does not match the planned manifest"
        raise ValueError(msg)
    if baseline.policy_id != "sarj":
        msg = "repository baseline policy must be sarj"
        raise ValueError(msg)
    if baseline.scope_digest != scope_digest(configured):
        msg = "repository baseline scope does not match the planned manifest"
        raise ValueError(msg)
    if baseline.policy_version == target_policy_version:
        return contents
    current_fingerprints: Mapping[str, str] | None = None
    previous = baseline.policy_version
    for upcoming in _policy_targets(before=previous, target=target_policy_version):
        transition = (previous, upcoming)
        previous = upcoming
        if _compatible_transition(transition, baseline, configured):
            continue
        if root is not None and transition in _TRANSITIONS_REQUIRING_FINGERPRINT_PROOF:
            if current_fingerprints is None:
                current_fingerprints = _current_baseline_fingerprints(
                    root,
                    manifest,
                    target_policy_version=target_policy_version,
                    include_warnings=baseline.include_warnings,
                )
            if current_fingerprints.keys() >= set(baseline.fingerprints):
                continue
        msg = (
            f"repository baseline migration {transition[0]} -> {transition[1]} "
            "requires a separately reviewed compatibility decision"
        )
        raise ValueError(msg)
    matches = tuple(_POLICY_VERSION.finditer(contents))
    if len(matches) != 1:
        msg = "cannot safely locate the canonical repository baseline policy_version field"
        raise ValueError(msg)
    selected = matches[0]
    migrated = (
        contents[: selected.start()]
        + selected[1]
        + str(target_policy_version).encode("ascii")
        + contents[selected.end() :]
    )
    for recorded in baseline.fingerprints:
        current = recorded if current_fingerprints is None else current_fingerprints[recorded]
        migrated = migrated.replace(recorded.encode("ascii"), current.encode("ascii"))
    return migrated


def _policy_targets(*, before: int, target: int) -> Iterator[int]:
    predecessor = {
        60: 58,
        58: 53,
        53: 49,
        49: 42,
        42: 41,
        41: 40,
        40: 39,
        39: 38,
        38: 37,
        37: _TYPED_TOOLING_POLICY,
        _TYPED_TOOLING_POLICY: _MERGE_RISK_POLICY,
        _MERGE_RISK_POLICY: _PR_TEMPLATE_POLICY,
        _PR_TEMPLATE_POLICY: _MIGRATION_COUNTS_POLICY,
        _MIGRATION_COUNTS_POLICY: _IMAGE_ERROR_POLICY,
    }.get(target)
    if predecessor is not None and before < predecessor:
        yield from _policy_targets(before=before, target=predecessor)
    elif before < _IMAGE_POLICY_BASE and target in {31, 32}:
        yield from _policy_targets(before=before, target=_IMAGE_POLICY_BASE)
    yield target


def _compatible_transition(transition: tuple[int, ...], baseline: Baseline, configured: Manifest) -> bool:
    empty_compatible = not baseline.fingerprints and (
        transition in _TRANSITIONS_REQUIRING_FINGERPRINT_PROOF
        or transition
        in {
            (27, 28),
            (27, 29),
            (27, 30),
            (29, 30),
            (31, 32),
            (_MERGE_RISK_POLICY, _TYPED_TOOLING_POLICY),
            (36, 37),
            (37, 38),
            (38, 39),
            (39, 40),
        }
    )
    error_only_compatible = transition in {(29, 30), (31, 32)} and not baseline.include_warnings
    review_policy_absent = configured.pull_request is None or configured.pull_request.review_policy is None
    template_compatible = transition in {(33, 34), (34, 35)} and (not baseline.fingerprints or review_policy_absent)
    return transition in _COMPATIBLE_TRANSITIONS or empty_compatible or error_only_compatible or template_compatible


def _current_baseline_fingerprints(
    root: Path, manifest: bytes, *, target_policy_version: int, include_warnings: bool
) -> Mapping[str, str]:
    report = analyze_repository(RepositoryAnalysisRequest(root=root))
    if (
        report.completion != "complete"
        or report.policy_version != target_policy_version
        or report.input_provenance is None
        or report.input_provenance.manifest_digest != hashlib.sha256(manifest).hexdigest()
    ):
        return {}
    findings = tuple(item for item in ratchet_findings(report, include_warnings=include_warnings) if item.baselineable)
    current = {item.fingerprint: item.fingerprint for item in findings}
    current.update(
        (semantic_fingerprint(replace(item, rule_version=_PREVIOUS_VERIFIER_RULE_VERSION)), item.fingerprint)
        for item in findings
        if item.rule_id == _VERIFIER_RULE
    )
    return current
