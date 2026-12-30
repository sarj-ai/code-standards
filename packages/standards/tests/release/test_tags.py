from __future__ import annotations

from datetime import timedelta
from pathlib import Path
import subprocess
import time
from typing import TYPE_CHECKING

import pytest

from sarj_standards.libs.release import (
    RELEASE_TARGETS,
    ProcessFailureError,
    ProcessResult,
    ReleaseTarget,
    ReleaseTargetId,
    create_release_tags,
    has_verified_release_tag,
    missing_remote_release_tags,
    validate_release_tag,
    verify_remote_release_tags,
)
from tests.release.fakes import process_runner


if TYPE_CHECKING:
    from collections.abc import Callable

    from pydantic import PositiveInt

    from sarj_standards.libs.release.process import ProcessRunner
    from sarj_standards.libs.release.registry import RegistryRequirement
    from sarj_standards.libs.release.tags import TagSyncResult


def test_release_target_ids_are_the_authoritative_manifest_keys() -> None:
    assert tuple(RELEASE_TARGETS) == tuple(ReleaseTargetId)
    assert RELEASE_TARGETS[ReleaseTargetId.PYTHON] == RELEASE_TARGETS["python"]


def test_release_target_id_rejects_unknown_packages() -> None:
    with pytest.raises(ValueError, match="is not a valid ReleaseTargetId"):
        ReleaseTargetId("unknown")


@pytest.mark.parametrize(
    ("target", "version", "manifest", "contents"),
    [
        ("typescript", "1.2.3", ReleaseTarget(Path("package.json"), "json"), '{"version":"1.2.3"}'),
        ("python", "2.0.0", ReleaseTarget(Path("pyproject.toml"), "toml"), '[project]\nversion = "2.0.0"\n'),
    ],
)
def test_validate_release_tag_reads_manifests(
    tmp_path: Path, target: str, version: str, manifest: ReleaseTarget, contents: str
) -> None:
    (tmp_path / manifest.manifest).write_text(contents, encoding="utf-8")
    result = validate_release_tag(f"{target}-v{version}", tmp_path, targets={target: manifest})
    assert (result.target, result.version, result.manifest) == (target, version, manifest.manifest)


@pytest.mark.parametrize("tag", ["", "unknown-v1.0.0", "python-1.0.0", "python-v1.0.0/evil"])
def test_validate_release_tag_rejects_unknown_or_unsafe_tags(tmp_path: Path, tag: str) -> None:
    with pytest.raises(ValueError, match="unrecognized release tag"):
        validate_release_tag(tag, tmp_path, targets={"python": ReleaseTarget(Path("pyproject.toml"), "toml")})


def test_validate_release_tag_rejects_version_drift(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text('version = "2.0.0"\n', encoding="utf-8")

    with pytest.raises(ValueError, match=r"does not match .* version 2\.0\.0"):
        validate_release_tag(
            "python-v1.0.0",
            tmp_path,
            targets={"python": ReleaseTarget(Path("pyproject.toml"), "toml")},
        )


def _write_release_manifests(root: Path) -> None:
    for target in RELEASE_TARGETS.values():
        manifest = root / target.manifest
        manifest.parent.mkdir(parents=True, exist_ok=True)
        contents = '{"version":"1.2.3"}' if target.format == "json" else '[project]\nversion = "1.2.3"\n'
        manifest.write_text(contents, encoding="utf-8")
    compatibility = root / "packages/standards-compat/pyproject.toml"
    compatibility.parent.mkdir(parents=True, exist_ok=True)
    compatibility.write_text('[project]\nversion = "1.2.3"\n', encoding="utf-8")


def _git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args],
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def _commit(root: Path, message: str) -> None:
    identity = ("-c", "user.email=release-test@example.com", "-c", "user.name=Release Test")
    _git(root, *identity, "commit", "-m", message)


def test_missing_remote_release_tags_derives_names_from_manifests(tmp_path: Path) -> None:
    _write_release_manifests(tmp_path)

    @process_runner
    def runner(argv: tuple[str, ...]) -> ProcessResult:
        if argv[-1] == "refs/tags/python-v1.2.3":
            return ProcessResult(0)
        raise ProcessFailureError(argv, 2)

    missing = missing_remote_release_tags(tmp_path, runner=runner)

    assert "python-v1.2.3" not in missing
    assert "typescript-v1.2.3" in missing
    assert "contracts-v1.2.3" in missing
    assert len(missing) == len(RELEASE_TARGETS) - 1


def _remote_tags(
    tag_commit: str, *, changed: bool = False, python_only: bool = False, peeled_only: bool = False
) -> ProcessRunner:
    published = "published-commit"

    @process_runner
    def runner(argv: tuple[str, ...]) -> ProcessResult:
        if argv[:3] == ("git", "rev-parse", "--verify"):
            if argv[-1] == "publish-sha^{commit}":
                return ProcessResult(0, published)
            if argv[-1] == "tree^{commit}":
                raise ProcessFailureError(argv, 128)
            assert argv[-1] in {f"{tag_commit}^{{commit}}", f"{published}^{{commit}}"}
            return ProcessResult(0, argv[-1].removesuffix("^{commit}"))
        if argv[:5] == ("git", "ls-remote", "--exit-code", "--tags", "origin"):
            if len(argv) == 6:
                return ProcessResult(0)
            ref, peeled = argv[5:]
            assert peeled == f"{ref}^{{}}"
            commit = published if python_only and ref != "refs/tags/python-v1.2.3" else tag_commit
            raw = "" if peeled_only else f"tag-object\t{ref}\n"
            return ProcessResult(0, f"{raw}{commit}\t{peeled}\n")
        if argv == ("git", "merge-base", "--is-ancestor", tag_commit, published):
            if tag_commit == "future-commit":
                raise ProcessFailureError(argv, 1)
            return ProcessResult(0)
        if argv[:3] == ("git", "diff", "--quiet"):
            assert tag_commit != "future-commit"
            if changed:
                raise ProcessFailureError(argv, 1)
            assert argv[3:] == (
                tag_commit,
                published,
                "--",
                "packages/python/pyproject.toml",
                "packages/python/LICENSE",
                "packages/python/src/",
            )
            return ProcessResult(0)
        raise AssertionError(argv)

    return runner


@pytest.mark.parametrize("changed", [False, True], ids=("exact-and-unchanged", "changed-ancestor-awaiting-stamp"))
def test_verify_remote_release_tags_accepts_existing_ancestor_tags(tmp_path: Path, *, changed: bool) -> None:
    _write_release_manifests(tmp_path)
    runner = _remote_tags("older-commit", changed=changed, python_only=not changed, peeled_only=changed)
    assert verify_remote_release_tags(tmp_path, commit="publish-sha", runner=runner) == ()


def test_verify_remote_release_tags_rejects_tag_that_does_not_peel_to_a_commit(tmp_path: Path) -> None:
    _write_release_manifests(tmp_path)
    with pytest.raises(ValueError, match="does not resolve to a commit"):
        verify_remote_release_tags(tmp_path, commit="publish-sha", runner=_remote_tags("tree", peeled_only=True))


def _create(
    root: Path,
    runner: ProcessRunner,
    *targets: str,
    publication_checker: Callable[[RegistryRequirement], bool] = lambda _requirement: True,
    attempts: PositiveInt = 1,
    delay: timedelta = timedelta(0),
    sleeper: Callable[[float], None] = time.sleep,
) -> TagSyncResult:
    return create_release_tags(
        root,
        targets,
        commit="publish-sha",
        runner=runner,
        publication_checker=publication_checker,
        attempts=attempts,
        delay=delay,
        sleeper=sleeper,
    )


def test_create_release_tags_is_idempotent_and_pushes_exact_ref(tmp_path: Path) -> None:
    _write_release_manifests(tmp_path)
    calls: list[tuple[str, ...]] = []

    @process_runner
    def runner(argv: tuple[str, ...]) -> ProcessResult:
        calls.append(argv)
        if argv[:2] == ("git", "ls-remote"):
            raise ProcessFailureError(argv, 2)
        if argv[:3] == ("git", "rev-parse", "--verify") and argv[-1].startswith("refs/tags/"):
            raise ProcessFailureError(argv, 1)
        return ProcessResult(0)

    result = _create(tmp_path, runner, "python", "python")

    assert result.created == ("python-v1.2.3",)
    assert (
        "git",
        "-c",
        "user.name=sarj-ai release automation",
        "-c",
        "user.email=release-automation@sarj.ai",
        "tag",
        "-a",
        "python-v1.2.3",
        "publish-sha",
        "-m",
        "python 1.2.3",
    ) in calls
    assert calls[-1] == ("git", "push", "origin", "refs/tags/python-v1.2.3")


def test_create_release_tags_handles_real_git_missing_tag_exit_code(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    local_environment = subprocess.run(
        ["git", "rev-parse", "--local-env-vars"], check=True, capture_output=True, text=True
    ).stdout.splitlines()
    for key in local_environment:
        if key.startswith("GIT_"):
            monkeypatch.delenv(key, raising=False)
    repository = tmp_path / "repository"
    remote = tmp_path / "remote.git"
    repository.mkdir()
    _write_release_manifests(repository)
    _git(repository, "init")
    _git(repository, "add", ".")
    _commit(repository, "release")
    _git(tmp_path, "init", "--bare", str(remote))
    _git(repository, "remote", "add", "origin", str(remote))
    commit = _git(repository, "rev-parse", "HEAD")

    result = create_release_tags(
        repository,
        ("python",),
        commit=commit,
        publication_checker=lambda _requirement: True,
    )

    assert result.created == ("python-v1.2.3",)
    assert _git(remote, "rev-list", "-n", "1", "refs/tags/python-v1.2.3") == commit

    (repository / "README.md").write_text("unrelated change\n", encoding="utf-8")
    _git(repository, "add", "README.md")
    _commit(repository, "unrelated")
    newer_commit = _git(repository, "rev-parse", "HEAD")

    retry = create_release_tags(
        repository,
        ("python",),
        commit=newer_commit,
        publication_checker=lambda _requirement: True,
    )

    assert retry.created == ()
    assert retry.existing == ("python-v1.2.3",)


@pytest.mark.parametrize(
    ("target", "available", "missing"),
    [
        ("python", None, "sarj-python-lint"),
        ("standards", "code-standards", "sarj-standards"),
        ("standards", "sarj-standards", "code-standards"),
    ],
)
def test_create_release_tags_requires_every_registry_project(
    tmp_path: Path, target: str, available: str | None, missing: str
) -> None:
    _write_release_manifests(tmp_path)
    calls: list[tuple[str, ...]] = []

    @process_runner
    def runner(argv: tuple[str, ...]) -> ProcessResult:
        calls.append(argv)
        if argv[:3] == ("git", "rev-parse", "--verify"):
            return ProcessResult(0)
        raise ProcessFailureError(argv, 2)

    with pytest.raises(ValueError, match=rf"pypi publication is unavailable: {missing}@1\.2\.3"):
        _create(tmp_path, runner, target, publication_checker=lambda requirement: requirement.name == available)

    assert calls == [
        ("git", "rev-parse", "--verify", "publish-sha^{commit}"),
        ("git", "ls-remote", "--exit-code", "--tags", "origin", f"refs/tags/{target}-v1.2.3"),
    ]


def test_create_release_tags_retries_registry_propagation(tmp_path: Path) -> None:
    _write_release_manifests(tmp_path)
    calls: list[tuple[str, ...]] = []
    checks = iter((False, False, True))
    sleeps: list[float] = []

    @process_runner
    def runner(argv: tuple[str, ...]) -> ProcessResult:
        calls.append(argv)
        if argv[:3] == ("git", "rev-parse", "--verify") and argv[-1] == "publish-sha^{commit}":
            return ProcessResult(0, "published-commit\n")
        if argv[:3] == ("git", "rev-parse", "--verify") and argv[-1].startswith("refs/tags/"):
            raise ProcessFailureError(argv, 1)
        if argv[:2] == ("git", "ls-remote"):
            raise ProcessFailureError(argv, 2)
        return ProcessResult(0, "")

    result = _create(
        tmp_path,
        runner,
        "python",
        publication_checker=lambda _requirement: next(checks),
        attempts=3,
        delay=timedelta(seconds=2),
        sleeper=sleeps.append,
    )

    assert result.created == ("python-v1.2.3",)
    assert sleeps == [2.0, 2.0]


@pytest.mark.parametrize("changed", [True, False], ids=("changed-ancestor", "unchanged-older-commit"))
def test_create_release_tags_keeps_existing_ancestor_tags(tmp_path: Path, *, changed: bool) -> None:
    _write_release_manifests(tmp_path)
    result = _create(tmp_path, _remote_tags("older-commit", changed=changed), "python")
    assert result.created == ()
    assert result.existing == ("python-v1.2.3",)


def test_create_release_tags_rejects_non_ancestor_with_unchanged_target_tree(tmp_path: Path) -> None:
    _write_release_manifests(tmp_path)
    with pytest.raises(ValueError, match="not an ancestor of publishing commit"):
        _create(tmp_path, _remote_tags("future-commit", peeled_only=True), "python")


@process_runner
def _never_run(argv: tuple[str, ...]) -> ProcessResult:
    raise AssertionError(argv)


@pytest.mark.parametrize("commit", ["", "-flag", "--verify"])
def test_tag_operations_reject_missing_or_option_like_commits_before_git(tmp_path: Path, commit: str) -> None:
    with pytest.raises(ValueError, match="explicit publishing commit"):
        verify_remote_release_tags(tmp_path, commit=commit, runner=_never_run)
    with pytest.raises(ValueError, match="explicit publishing commit"):
        has_verified_release_tag(tmp_path, ReleaseTargetId.PYTHON, version="1.2.3", commit=commit, runner=_never_run)
    with pytest.raises(ValueError, match="explicit publishing commit"):
        create_release_tags(tmp_path, ("python",), commit=commit, runner=_never_run)


@pytest.mark.parametrize("version", ["", "1.2 3", "1.2/3"])
def test_invalid_tag_version_never_reaches_git(tmp_path: Path, version: str) -> None:
    with pytest.raises(ValueError, match="invalid release version"):
        has_verified_release_tag(tmp_path, ReleaseTargetId.PYTHON, version=version, commit="HEAD", runner=_never_run)


@pytest.mark.parametrize(
    ("attempts", "delay", "expected"),
    [
        (0, 0, "attempts must be at least one"),
        (-1, 0, "attempts must be at least one"),
        (1, -1, "finite and non-negative"),
    ],
)
def test_create_release_tags_rejects_invalid_retry_limits_before_git(
    tmp_path: Path, attempts: int, delay: int, expected: str
) -> None:
    with pytest.raises(ValueError, match=expected):
        create_release_tags(
            tmp_path, ("python",), commit="HEAD", runner=_never_run, attempts=attempts, delay=timedelta(seconds=delay)
        )


def test_has_verified_release_tag_checks_remote_presence_and_ancestry(tmp_path: Path) -> None:
    @process_runner
    def missing_runner(argv: tuple[str, ...]) -> ProcessResult:
        assert argv == ("git", "ls-remote", "--exit-code", "--tags", "origin", "refs/tags/python-v1.2.3")
        raise ProcessFailureError(argv, 2)

    target = ReleaseTargetId.PYTHON
    assert not has_verified_release_tag(tmp_path, target, version="1.2.3", commit="publish-sha", runner=missing_runner)
    assert has_verified_release_tag(
        tmp_path, target, version="1.2.3", commit="publish-sha", runner=_remote_tags("published-commit")
    )
    with pytest.raises(ValueError, match="not an ancestor of publishing commit"):
        has_verified_release_tag(
            tmp_path,
            target,
            version="1.2.3",
            commit="publish-sha",
            runner=_remote_tags("future-commit", peeled_only=True),
        )


def test_create_release_tags_rejects_a_local_tag_on_another_commit(tmp_path: Path) -> None:
    _write_release_manifests(tmp_path)

    @process_runner
    def runner(argv: tuple[str, ...]) -> ProcessResult:
        if argv[-1] == "publish-sha^{commit}":
            return ProcessResult(0, "published-commit\n")
        if argv[:2] == ("git", "ls-remote"):
            raise ProcessFailureError(argv, 2)
        if argv[-1] == "refs/tags/python-v1.2.3^{commit}":
            return ProcessResult(0, "different-commit\n")
        raise AssertionError(argv)

    with pytest.raises(ValueError, match=r"existing local tag .* not publishing commit published-commit"):
        _create(tmp_path, runner, "python")


def test_remote_tag_network_failure_is_not_misreported_as_missing(tmp_path: Path) -> None:
    _write_release_manifests(tmp_path)

    @process_runner
    def runner(argv: tuple[str, ...]) -> ProcessResult:
        raise ProcessFailureError(argv, 128)

    with pytest.raises(ProcessFailureError):
        missing_remote_release_tags(tmp_path, runner=runner)
