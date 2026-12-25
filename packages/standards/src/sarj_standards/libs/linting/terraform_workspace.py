from contextlib import contextmanager
from dataclasses import replace
from datetime import timedelta
import os
from pathlib import Path
import shutil
import tempfile
from typing import TYPE_CHECKING, Final

from .devops_tools import NativeToolError, invoke_isolated
from .external import analysis_environment
from .terraform_inputs import LOCK_FILE, governing_lock, locked_providers


if TYPE_CHECKING:
    from collections.abc import Generator

    from .devops_tools import NativeTool
    from .external import ProcessExecutor


_STATE: Final = ".terraform"
_INIT_TIMEOUT: Final = timedelta(seconds=60)
_CLOSED_PORT: Final = "http://127.0.0.1:9"


@contextmanager
def initialized_copy(root: Path, project: Path, *, tool: NativeTool, runner: ProcessExecutor) -> Generator[Path]:
    lock = governing_lock(root, project)
    sources = () if lock is None else _installed_providers(project, lock.parent)
    if lock is None or not sources:
        msg = "no lock file or no installed providers"
        raise NativeToolError(msg)
    with tempfile.TemporaryDirectory(prefix="sarj-terraform-") as temporary:
        base = Path(temporary).resolve()
        if base.is_relative_to(root):
            msg = "the temporary folder is inside the repository, so the copy would contain itself"
            raise NativeToolError(msg)
        copy = _link_project(project, base)
        shutil.copyfile(lock, copy / LOCK_FILE)
        directories = (f"-plugin-dir={source}" for source in sources)
        invoke_isolated(
            replace(tool, finding_exits=frozenset()),
            ("init", "-backend=false", "-input=false", "-no-color", *directories),
            root=copy,
            runner=runner,
            environment=_offline_environment(),
            timeout=_INIT_TIMEOUT,
        )
        if not locked_providers(copy / LOCK_FILE) <= locked_providers(lock):
            msg = "the lock file does not pin every provider"
            raise NativeToolError(msg)
        yield copy


def _installed_providers(*projects: Path) -> tuple[Path, ...]:
    candidates = (_shared_plugin_cache(), *(project / _STATE / "providers" for project in projects))
    return tuple(dict.fromkeys(path.resolve() for path in candidates if path is not None and path.is_dir()))


def _shared_plugin_cache() -> Path | None:
    configured = os.environ.get("TF_PLUGIN_CACHE_DIR")  # ruff: ignore[banned-api] -- Terraform reads its provider cache from here.
    try:
        return Path(configured or "~/.terraform.d/plugin-cache").expanduser()
    except RuntimeError:
        return None


def _link_project(project: Path, copy: Path) -> Path:
    source = Path(project.anchor)
    for name in project.relative_to(source).parts:
        _link_entries(source, copy, skipped=frozenset({name}))
        source /= name
        copy /= name
        copy.mkdir()
    _link_entries(source, copy, skipped=frozenset({_STATE, LOCK_FILE}))
    return copy


def _link_entries(source: Path, copy: Path, *, skipped: frozenset[str]) -> None:
    for entry in source.iterdir():
        if entry.name not in skipped:
            (copy / entry.name).symlink_to(entry)


def _offline_environment() -> dict[str, str]:
    return analysis_environment() | {
        "HTTPS_PROXY": _CLOSED_PORT,
        "HTTP_PROXY": _CLOSED_PORT,
        "PATH": os.devnull,
        "TF_CLI_CONFIG_FILE": os.devnull,
        "TF_REGISTRY_DISCOVERY_RETRY": "0",
    }
