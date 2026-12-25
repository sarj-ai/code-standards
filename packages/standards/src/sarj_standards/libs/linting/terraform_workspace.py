from contextlib import contextmanager
from dataclasses import replace
import os
from pathlib import Path
import shutil
import tempfile
from typing import TYPE_CHECKING, Final

from .devops_tools import NativeToolError, checked_tool, invoke
from .external import analysis_environment
from .terraform_inputs import LOCK_FILE, governing_lock, locked_providers


if TYPE_CHECKING:
    from collections.abc import Generator

    from .external import ProcessExecutor


_STATE: Final = ".terraform"
_CLOSED_PORT: Final = "http://127.0.0.1:9"


@contextmanager
def initialized_copy(root: Path, project: Path, *, runner: ProcessExecutor) -> Generator[Path]:
    lock = governing_lock(root, project)
    sources = () if lock is None else _installed_providers(project, lock.parent)
    if lock is None or not sources:
        msg = "no lock file or no installed providers"
        raise NativeToolError(msg)
    tool = replace(checked_tool("terraform", root=project, runner=runner), finding_exits=frozenset())
    with tempfile.TemporaryDirectory(prefix="sarj-terraform-") as temporary:
        copy = _link_project(root, project, Path(temporary).resolve())
        shutil.copyfile(lock, copy / LOCK_FILE)
        directories = (f"-plugin-dir={source}" for source in sources)
        arguments = ("init", "-backend=false", "-input=false", "-no-color", *directories)
        invoke(tool, arguments, root=copy, runner=runner, environment=_offline_environment())
        if not locked_providers(copy / LOCK_FILE) <= locked_providers(lock):
            msg = "the lock file does not pin every provider"
            raise NativeToolError(msg)
        yield copy


def _installed_providers(*projects: Path) -> tuple[Path, ...]:
    configured = os.environ.get("TF_PLUGIN_CACHE_DIR")  # ruff: ignore[banned-api] -- Terraform reads its provider cache from here.
    shared = Path(configured) if configured else Path.home() / ".terraform.d" / "plugin-cache"
    candidates = (shared, *(project / _STATE / "providers" for project in projects))
    return tuple(dict.fromkeys(path.resolve() for path in candidates if path.is_dir()))


def _link_project(root: Path, project: Path, copy: Path) -> Path:
    source = root
    for name in project.relative_to(root).parts:
        _link_entries(source, copy, skipped=frozenset({name}))
        source /= name
        copy /= name
        copy.mkdir()
    _link_entries(source, copy, skipped=frozenset({_STATE, LOCK_FILE}))
    return copy


def _link_entries(source: Path, copy: Path, *, skipped: frozenset[str]) -> None:
    for entry in source.iterdir():
        if entry.name not in skipped:
            (copy / entry.name).symlink_to(entry, target_is_directory=entry.is_dir())


def _offline_environment() -> dict[str, str]:
    return analysis_environment() | {
        "GIT_ALLOW_PROTOCOL": "none",
        "HTTPS_PROXY": _CLOSED_PORT,
        "HTTP_PROXY": _CLOSED_PORT,
        "TF_CLI_CONFIG_FILE": os.devnull,
        "TF_REGISTRY_DISCOVERY_RETRY": "0",
    }
