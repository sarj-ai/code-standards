from __future__ import annotations

from datetime import timedelta
import re
import time
from typing import TYPE_CHECKING, Final, NamedTuple

from sarj_standards.libs.release.process import ProcessFailureError, ProcessRunner, run_process
from sarj_standards.libs.release.registry import (
    PublicationChecker,
    publication_exists,
    publication_results,
    target_requirements,
)
from sarj_standards.libs.release.tags import (
    RELEASE_ARTIFACT_FILES,
    RELEASE_ARTIFACT_PREFIXES,
    RELEASE_TARGETS,
    ReleaseTargetId,
    current_release_tag,
    release_manifests,
    verify_remote_release_tags,
)


if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence
    from pathlib import Path

    type ReleaseTagVerifier = Callable[..., tuple[str, ...]]


_ADDED_JSON_VERSION = re.compile(r'(?m)^\+\s*"version"\s*:')
_ADDED_TOML_VERSION = re.compile(r"(?m)^\+version\s*=")
_TAG_CHECKS_AFTER_PUBLICATION: Final = 15
_TAG_CHECK_DELAY: Final = timedelta(seconds=20)


class RecentPublication(NamedTuple):
    target: str
    commit: str


def changed_release_targets(
    root: Path,
    *,
    before: str,
    after: str,
    runner: ProcessRunner = run_process,
) -> Mapping[str, bool]:
    changed: dict[str, bool] = {}
    for name, target in RELEASE_TARGETS.items():
        changed[name] = any(
            (_ADDED_JSON_VERSION if manifest_format == "json" else _ADDED_TOML_VERSION).search(
                runner(
                    ("git", "diff", "--no-color", before, after, "--", manifest.as_posix()),
                    cwd=root,
                    capture_output=True,
                ).stdout
            )
            is not None
            for manifest, manifest_format in release_manifests(target)
        )
    return changed


def pending_release_targets(
    root: Path,
    *,
    before: str,  # ruff: ignore[unused-function-parameter] -- retained CLI compatibility; pending state uses current manifests.
    after: str,
    runner: ProcessRunner = run_process,
    checker: PublicationChecker = publication_exists,
    tag_verifier: ReleaseTagVerifier = verify_remote_release_tags,
    sleeper: Callable[[float], None] = time.sleep,
    recent: Sequence[RecentPublication] = (),
) -> Mapping[str, bool]:
    missing_tags = set(tag_verifier(root, commit=after, runner=runner))
    published_tags = _published_tags(root, checker=checker) | {
        current_release_tag(ReleaseTargetId(target), root)
        for target, commit in recent
        if not changed_release_targets(root, before=commit, after=after, runner=runner)[target]
    }
    for _ in range(_TAG_CHECKS_AFTER_PUBLICATION):
        if missing_tags.isdisjoint(published_tags):
            break
        sleeper(_TAG_CHECK_DELAY.total_seconds())
        missing_tags = set(tag_verifier(root, commit=after, runner=runner))
        published_tags |= _published_tags(root, checker=checker)
    return {
        name: (tag := current_release_tag(ReleaseTargetId(name), root)) in missing_tags
        or (tag not in published_tags and not _changed_since_tag(root, name, tag=tag, after=after, runner=runner))
        for name in RELEASE_TARGETS
    }


def _changed_since_tag(root: Path, target: str, *, tag: str, after: str, runner: ProcessRunner) -> bool:
    reference = f"refs/tags/{tag}"
    runner(("git", "fetch", "--quiet", "origin", f"{reference}:{reference}"), cwd=root)
    paths = (*RELEASE_ARTIFACT_FILES[target], *RELEASE_ARTIFACT_PREFIXES[target])
    try:
        runner(("git", "diff", "--quiet", reference, after, "--", *paths), cwd=root)
    except ProcessFailureError as exc:
        if exc.returncode == 1:
            return True
        raise
    return False


def _published_tags(root: Path, *, checker: PublicationChecker) -> set[str]:
    requirements = {name: target_requirements(root, name) for name in RELEASE_TARGETS}
    publications = publication_results(
        tuple(item for values in requirements.values() for item in values), checker=checker
    )
    for result in publications.values():
        if isinstance(result, OSError):
            raise result
    return {
        current_release_tag(ReleaseTargetId(name), root)
        for name in RELEASE_TARGETS
        if all(publications[item] for item in requirements[name])
    }
