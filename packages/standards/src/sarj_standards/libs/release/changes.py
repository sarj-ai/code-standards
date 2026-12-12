from __future__ import annotations

import re
from typing import TYPE_CHECKING

from sarj_standards.libs.release.process import ProcessRunner, run_process
from sarj_standards.libs.release.registry import (
    PublicationChecker,
    publication_exists,
    publication_results,
    target_requirements,
)
from sarj_standards.libs.release.tags import (
    RELEASE_TARGETS,
    ReleaseTargetId,
    current_release_tag,
    release_manifests,
    verify_remote_release_tags,
)


if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from pathlib import Path

    type ReleaseTagVerifier = Callable[..., tuple[str, ...]]


_ADDED_JSON_VERSION = re.compile(r'(?m)^\+\s*"version"\s*:')
_ADDED_TOML_VERSION = re.compile(r"(?m)^\+version\s*=")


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
) -> Mapping[str, bool]:
    missing_tags = set(tag_verifier(root, commit=after, runner=runner))
    requirements = {name: target_requirements(root, name) for name in RELEASE_TARGETS}
    publications = publication_results(
        tuple(item for values in requirements.values() for item in values), checker=checker
    )
    for result in publications.values():
        if isinstance(result, OSError):
            raise result
    return {
        name: current_release_tag(ReleaseTargetId(name), root) in missing_tags
        or not all(publications[item] for item in requirements[name])
        for name in RELEASE_TARGETS
    }
