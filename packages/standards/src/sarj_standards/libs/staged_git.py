from __future__ import annotations

from contextlib import contextmanager
from datetime import timedelta
import os
from pathlib import Path
import shutil
import subprocess  # ruff: ignore[suspicious-subprocess-import] -- bounded read-only Git context queries validate a hook index before source tools run.
import tempfile
import time
from typing import TYPE_CHECKING, Final

from .filesystem import is_link_like
from .linting.bounded_query import run_bounded_query


if TYPE_CHECKING:
    from collections.abc import Generator, Iterable, Mapping


_INDEX_COPY_PREFIX: Final = "index-after-fixes-"
_ABANDONED_COPY_SECONDS: Final = 86_400
_CONTEXT_LIMIT: Final = timedelta(seconds=5)
_CONTEXT_WALL_LIMIT: Final = timedelta(minutes=1)
_GIT_READ_OPTIONS = ("--no-replace-objects", "--no-lazy-fetch", "--no-optional-locks")
_SAFE_ENVIRONMENT: Final = frozenset(
    {"HOME", "LANG", "LC_ALL", "LC_CTYPE", "PATH", "SYSTEMDRIVE", "SYSTEMROOT", "TMPDIR", "XDG_CONFIG_HOME"}
)
_UNSUPPORTED_OBJECT_CONTEXT: Final = frozenset(
    {"GIT_OBJECT_DIRECTORY", "GIT_NAMESPACE", "GIT_SHALLOW", "GIT_QUARANTINE_PATH"}
)


def isolated_environment() -> dict[str, str]:
    environment = {
        name: value
        for name, value in os.environ.items()  # ruff: ignore[banned-api] -- retain only the existing inert Git-query environment, never hook repository routing.
        if name in _SAFE_ENVIRONMENT
    }
    environment["GIT_OPTIONAL_LOCKS"] = "0"
    return environment


def staged_environment(root: Path) -> dict[str, str]:
    environment = isolated_environment()
    supplied = os.environ.get("GIT_INDEX_FILE")  # ruff: ignore[banned-api] -- the native pre-commit protocol selects Git's prepared commit index.
    if supplied is None:
        return environment
    if not supplied:
        message = "active Git index cannot be empty"
        raise ValueError(message)
    try:
        index = _validated_index(root.resolve(), supplied, environment)
        environment["GIT_INDEX_FILE"] = str(index)
        _validate_index(root, environment)
    except (
        OSError,
        subprocess.SubprocessError,
    ) as exc:  # sarj-noqa: SARJ585 -- Reject unvalidated Git indexes through ValueError before any staged mutation.
        message = "cannot validate the active Git index; no staged source was changed"
        raise ValueError(message) from exc
    return environment


@contextmanager
def index_after_staging(
    root: Path, paths: Iterable[Path], *, abandoned_after_seconds: int = _ABANDONED_COPY_SECONDS
) -> Generator[None]:
    environment = staged_environment(root)
    gitdir = _git_path(root, "--absolute-git-dir", environment)
    active = Path(environment.get("GIT_INDEX_FILE", gitdir / "index"))
    supplied = os.environ.get("GIT_INDEX_FILE")  # ruff: ignore[banned-api] -- restore the hook's own index selection afterwards.
    _remove_abandoned_copies(gitdir, older_than=time.time() - abandoned_after_seconds)
    with tempfile.NamedTemporaryFile(dir=gitdir, prefix=_INDEX_COPY_PREFIX) as copy:
        shutil.copy2(active, copy.name)
        _stage_into(root, {**environment, "GIT_INDEX_FILE": copy.name}, paths)
        os.environ["GIT_INDEX_FILE"] = copy.name  # ruff: ignore[banned-api] -- every staged reader selects its index through Git's own variable.
        try:
            staged_environment(root)
            yield
        finally:
            os.environ.pop("GIT_INDEX_FILE", None)  # ruff: ignore[banned-api] -- the copied index is gone after the check.
            if supplied is not None:
                os.environ["GIT_INDEX_FILE"] = supplied  # ruff: ignore[banned-api] -- the hook's index stays selected.


def _remove_abandoned_copies(gitdir: Path, *, older_than: float) -> None:
    for copy in gitdir.glob(f"{_INDEX_COPY_PREFIX}*"):
        if copy.lstat().st_ctime < older_than:
            copy.unlink(missing_ok=True)


def _stage_into(root: Path, environment: Mapping[str, str], paths: Iterable[Path]) -> None:
    if (executable := shutil.which("git")) is None:
        message = "Git is required to stage into a copied index"
        raise OSError(message)
    subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] -- fixed Git argv; it changes only the copied index and adds unreferenced blobs.
        (executable, "update-index", "-z", "--stdin"),
        cwd=root,
        env=environment,
        input=b"".join(os.fsencode(path.relative_to(root.resolve())) + b"\0" for path in paths),
        check=True,
        capture_output=True,
        timeout=60,
    )


def _validated_index(root: Path, supplied: str, environment: dict[str, str]) -> Path:
    common = os.environ.get("GIT_COMMON_DIR", "")  # ruff: ignore[banned-api] -- a sibling worktree's common directory is not proof of index ownership.
    options = ("--absolute-git-dir", "--show-toplevel", *(("--git-common-dir",) if common else ()))
    paths = _git_paths(root, options, environment)
    gitdir, worktree = paths[0], paths[1]
    if worktree != root:
        message = "active Git index requires the selected worktree root"
        raise ValueError(message)
    for name, expected in (("GIT_DIR", gitdir), ("GIT_WORK_TREE", worktree)):
        inherited = os.environ.get(name, "")  # ruff: ignore[banned-api] -- reject conflicting hook bindings without forwarding them to any query.
        if inherited and Path(inherited).resolve() != expected:
            message = f"active Git index has a foreign {name} context"
            raise ValueError(message)
    if common and Path(common).resolve() != paths[2]:
        message = "active Git index has a foreign GIT_COMMON_DIR context"
        raise ValueError(message)
    if any(os.environ.get(name) for name in _UNSUPPORTED_OBJECT_CONTEXT):  # ruff: ignore[banned-api] -- object-store routing cannot establish the selected worktree's pending-index provenance.
        message = "active Git index has an unsupported object-store context"
        raise ValueError(message)
    candidate = Path(supplied)
    if not candidate.is_absolute():
        candidate = root / candidate
    if is_link_like(candidate) or not candidate.is_file() or candidate.parent.resolve() != gitdir:
        message = (
            "active Git index must be a regular non-symlink file directly inside the selected worktree Git directory"
        )
        raise ValueError(message)
    alternate_objects = os.environ.get("GIT_ALTERNATE_OBJECT_DIRECTORIES")  # ruff: ignore[banned-api] -- only an independently validated initial import may borrow its immutable source history.
    if alternate_objects:
        from .diagnostics import initial_import  # ruff: ignore[import-outside-top-level] -- load diagnostics only when alternate Git object stores are active.

        if initial_import.load(root, staged=True) is None:
            message = "active Git index has an unsupported object-store context"
            raise ValueError(message)
        environment["GIT_ALTERNATE_OBJECT_DIRECTORIES"] = alternate_objects
    return candidate.resolve(strict=True)


def _git_paths(root: Path, options: tuple[str, ...], environment: Mapping[str, str]) -> tuple[Path, ...]:
    if (executable := shutil.which("git")) is None:
        message = "Git is required to validate the active index"
        raise OSError(message)
    lines = os.fsdecode(_index_context(executable, root, environment, "rev-parse", *options).removesuffix(b"\n")).split(
        "\n"
    )
    if len(lines) != len(options):
        return tuple(_git_path(root, option, environment) for option in options)
    resolved: list[Path] = []
    for value in lines:
        if not value:
            message = "Git returned no worktree index context"
            raise ValueError(message)
        path = Path(value)
        resolved.append((path if path.is_absolute() else root / path).resolve(strict=True))
    return tuple(resolved)


def _git_path(root: Path, option: str, environment: Mapping[str, str]) -> Path:
    executable = shutil.which("git")
    if executable is None:
        message = "Git is required to validate the active index"
        raise OSError(message)
    value = os.fsdecode(_index_context(executable, root, environment, "rev-parse", option).removesuffix(b"\n"))
    if not value:
        message = "Git returned no worktree index context"
        raise ValueError(message)
    path = Path(value)
    return (path if path.is_absolute() else root / path).resolve(strict=True)


def _validate_index(root: Path, environment: Mapping[str, str]) -> None:
    executable = shutil.which("git")
    if executable is None:
        message = "Git is required to validate the active index"
        raise OSError(message)
    if _index_context(executable, root, environment, "ls-files", "--unmerged", "-z"):
        message = "active Git index contains unresolved merge entries"
        raise ValueError(message)


def _index_context(executable: str, root: Path, environment: Mapping[str, str], *arguments: str) -> bytes:
    result = run_bounded_query(
        (executable, "--no-optional-locks", *arguments),
        cwd=root,
        environment=environment,
        stdin=None,
        limit=_CONTEXT_LIMIT,
        wall_limit=_CONTEXT_WALL_LIMIT,
    )
    result.check_returncode()
    return result.stdout


def is_git_worktree(root: Path, *, environment: Mapping[str, str] | None = None) -> bool:
    git = shutil.which("git")
    if git is None:
        return False
    worktree = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] -- pass the fixed executable as an argv sequence with shell execution disabled.
        (git, *_GIT_READ_OPTIONS, "rev-parse", "--is-inside-work-tree"),
        cwd=root,
        env=isolated_environment() if environment is None else environment,
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    return worktree.returncode == 0 and worktree.stdout.strip() == "true"


def has_committed_tree(root: Path, *, environment: Mapping[str, str] | None = None) -> bool:
    git = shutil.which("git")
    if git is None or not is_git_worktree(root, environment=environment):
        return False
    head = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] -- pass the fixed executable as an argv sequence with shell execution disabled.
        (git, *_GIT_READ_OPTIONS, "rev-parse", "--verify", "--end-of-options", "HEAD^{commit}"),
        cwd=root,
        env=isolated_environment() if environment is None else environment,
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    if head.returncode == 0:
        return True
    symbolic_head = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] -- pass the fixed executable as an argv sequence with shell execution disabled.
        (git, *_GIT_READ_OPTIONS, "symbolic-ref", "--quiet", "HEAD"),
        cwd=root,
        env=isolated_environment() if environment is None else environment,
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    if symbolic_head.returncode != 0:
        return True
    referenced = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] -- pass the fixed executable as an argv sequence with shell execution disabled.
        (git, *_GIT_READ_OPTIONS, "show-ref", "--verify", "--quiet", symbolic_head.stdout.strip()),
        cwd=root,
        env=isolated_environment() if environment is None else environment,
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    return referenced.returncode != 1
