from dataclasses import dataclass, field
from hashlib import sha256
import json
import os
from pathlib import Path
from typing import TYPE_CHECKING, Final

from sarj_standards.libs.diagnostics import Completion

from .oxlint_overlay import is_generated_config
from .process import ProcessRequest, ToolResolution, executor_capabilities
from .result_cache import (
    CachedResult,
    ResultCache,
    UnknownInputsError,
    cached_value,
    decode_result,
    encode_result,
    environment_parts,
    file_identity,
)


if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping

    from pydantic import JsonValue

    from sarj_standards.libs.adoption.lifecycle import Command
    from sarj_standards.libs.diagnostics import ToolReport

    from .oxlint import OxlintRequest
    from .process import ProcessExecutor


_KEEP: Final = 64
_LARGEST_HASHED_FILE_BYTES: Final = 8 << 20
_PACKAGES: Final = "node_modules"
_TEMPORARY_FOLDER_VARIABLES: Final = frozenset({"TEMP", "TMP", "TMPDIR"})
_UNREAD_FOLDERS: Final = frozenset(
    {".git", ".hg", ".mypy_cache", ".pytest_cache", ".ruff_cache", ".uv-cache", ".venv", "__pycache__"}
)
_UNREAD_SUFFIXES: Final = frozenset({".md", ".py", ".pyc", ".pyi", ".sh", ".sql", ".tf", ".tfvars"})
_WRITTEN_BY_EVERY_INSTALL: Final = frozenset({".bin", ".pnpm"})
_PACKAGE_MANAGER_STATE: Final = frozenset(
    {".cache", ".modules.yaml", ".pnpm-workspace-state-v1.json", ".tmp", ".vite", ".vite-temp", ".vitest-cache"}
)


def reused_or_run(
    command: Command,
    *,
    root: Path,
    runner: ProcessExecutor,
    request: OxlintRequest,
    environment: Mapping[str, str],
    run: Callable[[], ToolReport],
) -> ToolReport:
    if (
        ResultCache.from_environment() is None
        or _packages_are_new_in_every_run()
        or executor_capabilities(runner).tool_resolution is not ToolResolution.LOCAL
    ):
        return run()
    repository = root.resolve()
    project = command.cwd.resolve()
    before: list[str] = []

    def inputs() -> Iterator[str]:
        before.append(files_digest(repository, project))
        yield f"files={before[0]}"
        yield f"node={_node_version(runner, command.cwd, environment)}"
        yield f"request={_request_text(request)}"
        yield f"project={project.relative_to(repository).as_posix()}"
        yield from (f"argument={item.replace(str(repository), '<root>')}" for item in command.argv)
        yield from environment_parts(
            {key: value for key, value in environment.items() if key not in _TEMPORARY_FOLDER_VARIABLES}
        )

    def encode(report: ToolReport) -> JsonValue:
        if report.completion is not Completion.COMPLETE or report.issues:
            return None
        payload = encode_result(CachedResult((report,)))
        if str(repository) in json.dumps(payload, ensure_ascii=False):
            return None
        try:
            return payload if files_digest(repository, project) == before[0] else None
        except UnknownInputsError:
            return None

    def decode(payload: JsonValue) -> ToolReport:
        [report] = decode_result(payload).reports
        return report

    return cached_value("oxlint", inputs=inputs, compute=run, encode=encode, decode=decode, keep=_KEEP, outcomes=None)


def _packages_are_new_in_every_run() -> bool:
    return os.environ.get("CI", "").lower() in {"1", "true"}  # ruff: ignore[banned-api] -- a CI runner installs packages itself, so no stored result could match.


def _node_version(runner: ProcessExecutor, cwd: Path, environment: Mapping[str, str]) -> str:
    output = runner.run(ProcessRequest(("node", "--version"), cwd, environment))
    if output.returncode != 0 or not output.stdout.strip():
        msg = "node did not name its version"
        raise UnknownInputsError(msg)
    return output.stdout.strip()


def _request_text(request: OxlintRequest) -> str:
    return json.dumps(
        {
            "rules": None if request.rules is None else sorted(request.rules),
            "forced": dict(request.forced),
            "disabled": [[list(files), sorted(rules)] for files, rules in request.disabled],
        },
        sort_keys=True,
    )


def files_digest(root: Path, project: Path) -> str:
    files = _Files(root, project)
    files.add_repository()
    digest = sha256()
    for line in sorted(files.lines):
        digest.update(line.encode("utf-8", "surrogateescape") + b"\0")
    return digest.hexdigest()


@dataclass(slots=True)
class _Files:
    root: Path
    project: Path
    lines: list[str] = field(default_factory=list)
    pending: list[Path] = field(default_factory=list)
    visited: set[Path] = field(default_factory=set)

    def add_repository(self) -> None:
        self._add_packages_around(self.root)
        for current, directories, names in os.walk(self.root, onerror=_raise):
            folder = Path(current)
            in_project = folder.is_relative_to(self.project)
            for name in tuple(directories):
                path = folder / name
                if name in _UNREAD_FOLDERS:
                    directories.remove(name)
                elif path.is_symlink():
                    self._add_link(path)
                elif name == _PACKAGES:
                    directories.remove(name)
                    self.pending.append(path)
            for name in names:
                path = folder / name
                if (in_project or path.suffix not in _UNREAD_SUFFIXES) and not is_generated_config(path):
                    self.lines.append(f"{path.relative_to(self.root).as_posix()}={_content(path)}")
        while self.pending:
            self._add_package_folder(self.pending.pop())

    def _add_link(self, link: Path) -> None:
        target = link.resolve()
        self.lines.append(f"{link.relative_to(self.root).as_posix()}->{self._name(target)}")
        if link.name == _PACKAGES or _PACKAGES in target.parts:
            self.pending.append(target)
        elif not target.is_relative_to(self.root):
            msg = f"{link.name} links to a folder outside the repository"
            raise UnknownInputsError(msg)

    def _add_package_folder(self, folder: Path) -> None:
        if folder in self.visited:
            return
        self.visited.add(folder)
        if folder.parent not in self.visited and not folder.is_relative_to(self.root):
            self._add_packages_around(folder)
        for entry in os.scandir(folder):
            if folder.name == _PACKAGES and entry.name in _PACKAGE_MANAGER_STATE:
                continue
            path = Path(entry.path)
            if entry.is_symlink():
                self._add_package_link(path)
            elif entry.is_dir():
                self.pending.append(path)
            else:
                self.lines.append(f"{self._name(path)}={_package_file(path)}")

    def _add_package_link(self, link: Path) -> None:
        target = link.resolve()
        self.lines.append(f"{self._name(link)}->{self._name(target)}")
        if target.is_dir() and (_PACKAGES in target.parts or not target.is_relative_to(self.root)):
            self.pending.append(target)
        elif target.is_file():
            self.lines.append(f"{self._name(target)}={_package_file(target)}")

    def _add_packages_around(self, folder: Path) -> None:
        for parent in folder.parents:
            if parent.name == _PACKAGES:
                self.pending.append(parent)
                return
            if (parent / _PACKAGES).is_dir():
                self.pending.append((parent / _PACKAGES).resolve())

    def _name(self, path: Path) -> str:
        return path.relative_to(self.root).as_posix() if path.is_relative_to(self.root) else path.as_posix()


def _package_file(path: Path) -> str:
    return _content(path) if path.parent.name in _WRITTEN_BY_EVERY_INSTALL else _status(path)


def _content(path: Path) -> str:
    if path.exists() and path.stat().st_size > _LARGEST_HASHED_FILE_BYTES:
        return _status(path)
    return file_identity(path)


def _status(path: Path) -> str:
    status = path.stat()
    return f"{status.st_size}:{status.st_mtime_ns}:{status.st_ino}"


def _raise(error: OSError) -> None:
    raise error
