from contextlib import contextmanager
from datetime import timedelta
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from types import MappingProxyType
from typing import TYPE_CHECKING, Final

from sarj_standards.libs.linting.bounded_query import run_bounded_query
from sarj_standards.libs.staged_git import isolated_environment

from . import baseline


if TYPE_CHECKING:
    from collections.abc import Generator, Mapping


_LIMIT: Final = timedelta(minutes=1)
_WALL_LIMIT: Final = timedelta(minutes=5)


_SOURCES: Final = (":(top)*.py", ":(top)*.pyi", ":(top)*.sql", ":(top)*.tf", ":(top)*pyproject.toml")


@contextmanager
def base_tree(root: Path) -> Generator[Path]:
    with TemporaryDirectory(prefix="sarj-standards-base-", ignore_cleanup_errors=True) as folder:
        yield _checked_out(root, Path(folder).resolve())


def _checked_out(root: Path, folder: Path) -> Path:
    if (git := shutil.which("git")) is None or (revision := baseline.base_revision(root, git, staged=False)) is None:
        message = "no base commit to compare with"
        raise ValueError(message)
    environment = isolated_environment() | {"GIT_LFS_SKIP_SMUDGE": "1"}
    index = {"GIT_INDEX_FILE": str(folder / ".git" / "index")}

    def query(*arguments: str, extra: Mapping[str, str] = MappingProxyType(index)) -> str:
        completed = run_bounded_query(
            (
                *(git, "--no-replace-objects", "--no-lazy-fetch"),
                *("-c", f"core.hooksPath={os.devnull}", "-c", "core.fsmonitor=false"),
                *arguments,
            ),
            cwd=root,
            environment=environment | dict(extra),
            stdin=None,
            limit=_LIMIT,
            wall_limit=_WALL_LIMIT,
        )
        completed.check_returncode()
        return os.fsdecode(completed.stdout).removesuffix("\n")

    if query("status", "--porcelain", "--untracked-files=all", "--", *_SOURCES, extra={}):
        message = "source files have changes that are not committed"
        raise ValueError(message)
    objects = (root / query("rev-parse", "--git-path", "objects")).resolve()
    inside = query("rev-parse", "--show-prefix")
    query("init", "--quiet", "--template=", str(folder))
    (folder / ".git" / "objects" / "info").mkdir(parents=True, exist_ok=True)
    (folder / ".git" / "objects" / "info" / "alternates").write_text(f"{objects}\n", encoding="utf-8")
    query("read-tree", revision)
    query("checkout-index", "--all", "--quiet", "--index", f"--prefix={folder}/")
    return folder / inside
