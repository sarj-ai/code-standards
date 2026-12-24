from __future__ import annotations

from typing import TYPE_CHECKING, Unpack

import pytest

from sarj_standards.libs.release.changes import RecentPublication, changed_release_targets, pending_release_targets
from sarj_standards.libs.release.process import ProcessFailureError, ProcessResult
from sarj_standards.libs.release.tags import RELEASE_TARGETS


if TYPE_CHECKING:
    from pathlib import Path

    from sarj_standards.libs.release.registry import RegistryRequirement
    from tests.call_contracts import TagVerifierOptions


def _manifests(root: Path) -> None:
    for target in RELEASE_TARGETS.values():
        manifest = root / target.manifest
        manifest.parent.mkdir(parents=True, exist_ok=True)
        contents = '{"version":"1.0.0"}\n' if target.format == "json" else 'version = "1.0.0"\n'
        manifest.write_text(contents, encoding="utf-8")
    compatibility = root / "packages/standards-compat/pyproject.toml"
    compatibility.parent.mkdir(parents=True, exist_ok=True)
    compatibility.write_text('version = "1.0.0"\n', encoding="utf-8")


def _unchanged(
    argv: tuple[str, ...],  # ruff: ignore[unused-function-parameter] -- ProcessRunner fixes this keyword.
    *,
    cwd: Path,  # ruff: ignore[unused-function-parameter] -- ProcessRunner fixes this keyword.
    capture_output: bool = False,  # ruff: ignore[unused-function-parameter] -- ProcessRunner fixes this keyword.
) -> ProcessResult:
    return ProcessResult(0, "")


def test_changed_release_targets_detects_only_manifest_version_lines(tmp_path: Path) -> None:
    def runner(
        argv: tuple[str, ...],
        *,
        cwd: Path,  # ruff: ignore[unused-function-parameter] -- ProcessRunner fixes this keyword.
        capture_output: bool = False,  # ruff: ignore[unused-function-parameter] -- ProcessRunner fixes this keyword.
    ) -> ProcessResult:
        manifest = argv[-1]
        match manifest:
            case "packages/typescript/package.json":
                return ProcessResult(0, '+  "version": "9.12.0"\n')
            case "packages/bootstrap/pyproject.toml":
                return ProcessResult(0, '+version = "1.0.0"\n')
            case "packages/python/pyproject.toml":
                return ProcessResult(0, '+description = "version unchanged"\n')
            case _:
                return ProcessResult(0, "")

    changed = changed_release_targets(tmp_path, before="before", after="after", runner=runner)

    assert changed["typescript"] is True
    assert changed["bootstrap"] is True
    assert changed["python"] is False


def test_changed_release_targets_fails_closed_when_git_diff_fails(tmp_path: Path) -> None:
    def runner(
        argv: tuple[str, ...],
        *,
        cwd: Path,  # ruff: ignore[unused-function-parameter] -- ProcessRunner fixes this keyword.
        capture_output: bool = False,  # ruff: ignore[unused-function-parameter] -- ProcessRunner fixes this keyword.
    ) -> ProcessResult:
        raise ProcessFailureError(argv, 128)

    with pytest.raises(ProcessFailureError) as raised:
        changed_release_targets(tmp_path, before="missing", after="after", runner=runner)

    assert raised.value.returncode == 128


def test_pending_release_targets_publish_only_current_versions_missing_from_registry(tmp_path: Path) -> None:
    _manifests(tmp_path)
    checked: list[str] = []

    def runner(
        argv: tuple[str, ...],
        *,
        cwd: Path,  # ruff: ignore[unused-function-parameter] -- ProcessRunner fixes this keyword.
        capture_output: bool = False,  # ruff: ignore[unused-function-parameter] -- ProcessRunner fixes this keyword.
    ) -> ProcessResult:
        output = '+version = "2.0.0"\n' if argv[-1] == "packages/standards/pyproject.toml" else ""
        return ProcessResult(0, output)

    def published(requirement: RegistryRequirement) -> bool:
        name = requirement.name
        checked.append(name)
        return name != "sarj-python-lint"

    pending = pending_release_targets(
        tmp_path,
        before="before",
        after="after",
        runner=runner,
        checker=published,
        tag_verifier=lambda *_args, **_kwargs: (),
    )

    assert pending["standards"] is False
    assert pending["python"] is True
    assert pending["sql"] is False
    assert "code-standards" in checked


def test_pending_standards_release_recovers_when_only_compatibility_project_is_missing(tmp_path: Path) -> None:
    _manifests(tmp_path)

    def unchanged(
        argv: tuple[str, ...],  # ruff: ignore[unused-function-parameter] -- ProcessRunner fixes this keyword.
        *,
        cwd: Path,  # ruff: ignore[unused-function-parameter] -- ProcessRunner fixes this keyword.
        capture_output: bool = False,  # ruff: ignore[unused-function-parameter] -- ProcessRunner fixes this keyword.
    ) -> ProcessResult:
        return ProcessResult(0, "")

    pending = pending_release_targets(
        tmp_path,
        before="before",
        after="after",
        runner=unchanged,
        checker=lambda requirement: requirement.name != "sarj-standards",
        tag_verifier=lambda *_args, **_kwargs: (),
    )

    assert pending["standards"] is True


def test_pending_release_target_changed_but_already_public_is_a_noop(tmp_path: Path) -> None:
    _manifests(tmp_path)

    def runner(
        argv: tuple[str, ...],
        *,
        cwd: Path,  # ruff: ignore[unused-function-parameter] -- ProcessRunner fixes this keyword.
        capture_output: bool = False,  # ruff: ignore[unused-function-parameter] -- ProcessRunner fixes this keyword.
    ) -> ProcessResult:
        output = '+version = "2.0.0"\n' if argv[-1] == "packages/python/pyproject.toml" else ""
        return ProcessResult(0, output)

    pending = pending_release_targets(
        tmp_path,
        before="before",
        after="after",
        runner=runner,
        checker=lambda _requirement: True,
        tag_verifier=lambda *_args, **_kwargs: (),
    )

    assert not any(pending.values())


def test_pending_release_targets_fails_closed_when_registry_lookup_fails(tmp_path: Path) -> None:
    _manifests(tmp_path)

    def runner(
        argv: tuple[str, ...],  # ruff: ignore[unused-function-parameter] -- ProcessRunner fixes this keyword.
        *,
        cwd: Path,  # ruff: ignore[unused-function-parameter] -- ProcessRunner fixes this keyword.
        capture_output: bool = False,  # ruff: ignore[unused-function-parameter] -- ProcessRunner fixes this keyword.
    ) -> ProcessResult:
        return ProcessResult(0, "")

    def unavailable(_requirement: RegistryRequirement) -> bool:
        message = "registry unavailable"
        raise OSError(message)

    with pytest.raises(OSError, match="registry unavailable"):
        pending_release_targets(
            tmp_path,
            before="before",
            after="after",
            runner=runner,
            checker=unavailable,
            tag_verifier=lambda *_args, **_kwargs: (),
        )


def test_registry_visible_target_without_verification_tag_remains_pending(tmp_path: Path) -> None:
    _manifests(tmp_path)

    pending = pending_release_targets(
        tmp_path,
        before="before",
        after="after",
        runner=_unchanged,
        checker=lambda _requirement: True,
        tag_verifier=lambda *_args, **_kwargs: ("typescript-v1.0.0",),
        sleeper=lambda _seconds: None,
    )

    assert pending["typescript"] is True
    assert all(not value for name, value in pending.items() if name != "typescript")


def test_published_version_is_not_published_again_while_its_tag_is_being_created(tmp_path: Path) -> None:
    _manifests(tmp_path)
    missing_tags = iter([("python-v1.0.0",), ("python-v1.0.0",), ()])
    waits: list[float] = []

    pending = pending_release_targets(
        tmp_path,
        before="before",
        after="after",
        runner=_unchanged,
        checker=lambda _requirement: True,
        tag_verifier=lambda *_args, **_kwargs: next(missing_tags),
        sleeper=waits.append,
    )

    assert not any(pending.values())
    assert len(waits) == 2


def test_version_that_the_index_lists_late_is_not_published_again(tmp_path: Path) -> None:
    _manifests(tmp_path)
    missing_tags = iter([("python-v1.0.0", "standards-v1.0.0"), ()])
    waits: list[float] = []

    pending = pending_release_targets(
        tmp_path,
        before="before",
        after="after",
        runner=_unchanged,
        checker=lambda requirement: requirement.name != "code-standards" or bool(waits),
        tag_verifier=lambda *_args, **_kwargs: next(missing_tags),
        sleeper=waits.append,
    )

    assert not any(pending.values())


@pytest.mark.parametrize(("stamped_since", "waited"), [(False, 2), (True, 0)], ids=("same-version", "newer-version"))
def test_version_that_the_last_release_published_is_not_built_again_while_the_index_omits_it(
    tmp_path: Path, *, stamped_since: bool, waited: int
) -> None:
    _manifests(tmp_path)
    waits: list[float] = []

    def runner(
        argv: tuple[str, ...],
        *,
        cwd: Path,  # ruff: ignore[unused-function-parameter] -- ProcessRunner fixes this keyword.
        capture_output: bool = False,  # ruff: ignore[unused-function-parameter] -- ProcessRunner fixes this keyword.
    ) -> ProcessResult:
        stamped = stamped_since and "published" in argv and argv[-1] == "packages/standards/pyproject.toml"
        return ProcessResult(0, '+version = "1.0.0"\n' if stamped else "")

    pending = pending_release_targets(
        tmp_path,
        before="before",
        after="after",
        runner=runner,
        checker=lambda requirement: requirement.name != "code-standards",
        tag_verifier=lambda *_args, **_kwargs: () if len(waits) == 2 else ("standards-v1.0.0",),
        sleeper=waits.append,
        recent=(RecentPublication("standards", "published"),),
    )

    assert pending["standards"] is stamped_since
    assert len(waits) == waited


def test_unpublished_version_is_released_without_waiting_for_its_tag(tmp_path: Path) -> None:
    _manifests(tmp_path)
    waits: list[float] = []

    pending = pending_release_targets(
        tmp_path,
        before="before",
        after="after",
        runner=_unchanged,
        checker=lambda requirement: requirement.name != "sarj-python-lint",
        tag_verifier=lambda *_args, **_kwargs: ("python-v1.0.0",),
        sleeper=waits.append,
    )

    assert pending["python"] is True
    assert waits == []


def test_registry_visible_target_with_verified_tag_is_complete(tmp_path: Path) -> None:
    _manifests(tmp_path)

    pending = pending_release_targets(
        tmp_path,
        before="before",
        after="after",
        runner=_unchanged,
        checker=lambda _requirement: True,
        tag_verifier=lambda *_args, **_kwargs: (),
    )

    assert not any(pending.values())


def test_wrong_commit_verification_tag_fails_closed(tmp_path: Path) -> None:
    _manifests(tmp_path)

    def reject_wrong_commit(_root: Path, **_kwargs: Unpack[TagVerifierOptions]) -> tuple[str, ...]:
        message = "existing remote tag typescript-v1.0.0 points to wrong-commit"
        raise ValueError(message)

    with pytest.raises(ValueError, match="points to wrong-commit"):
        pending_release_targets(
            tmp_path,
            before="before",
            after="after",
            runner=_unchanged,
            checker=lambda _requirement: True,
            tag_verifier=reject_wrong_commit,
        )


@pytest.mark.parametrize("changed", [True, False])
def test_tagged_version_that_the_index_lists_late_is_not_rebuilt_from_changed_files(
    tmp_path: Path, *, changed: bool
) -> None:
    _manifests(tmp_path)
    calls: list[tuple[str, ...]] = []

    def runner(
        argv: tuple[str, ...],
        *,
        cwd: Path,  # ruff: ignore[unused-function-parameter] -- ProcessRunner fixes this keyword.
        capture_output: bool = False,  # ruff: ignore[unused-function-parameter] -- ProcessRunner fixes this keyword.
    ) -> ProcessResult:
        calls.append(argv)
        if argv[1] == "diff" and changed:
            raise ProcessFailureError(argv, 1)
        return ProcessResult(0, "")

    pending = pending_release_targets(
        tmp_path,
        before="before",
        after="after",
        runner=runner,
        checker=lambda requirement: requirement.name != "code-standards",
        tag_verifier=lambda *_args, **_kwargs: (),
    )

    reference = "refs/tags/standards-v1.0.0"
    assert pending["standards"] is not changed
    assert [call[:5] for call in calls] == [
        ("git", "fetch", "--quiet", "origin", f"{reference}:{reference}"),
        ("git", "diff", "--quiet", reference, "after"),
    ]
    assert "packages/standards/pyproject.toml" in calls[-1]


def test_unreadable_tag_comparison_fails_closed(tmp_path: Path) -> None:
    _manifests(tmp_path)

    def runner(
        argv: tuple[str, ...],
        *,
        cwd: Path,  # ruff: ignore[unused-function-parameter] -- ProcessRunner fixes this keyword.
        capture_output: bool = False,  # ruff: ignore[unused-function-parameter] -- ProcessRunner fixes this keyword.
    ) -> ProcessResult:
        raise ProcessFailureError(argv, 128)

    with pytest.raises(ProcessFailureError):
        pending_release_targets(
            tmp_path,
            before="before",
            after="after",
            runner=runner,
            checker=lambda _requirement: False,
            tag_verifier=lambda *_args, **_kwargs: (),
        )
