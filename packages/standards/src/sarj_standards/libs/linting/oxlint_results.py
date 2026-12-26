from dataclasses import dataclass, field
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat
from time import monotonic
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
    from collections.abc import Callable, Iterator, Mapping, Sequence

    from pydantic import JsonValue

    from sarj_standards.libs.adoption.lifecycle import Command
    from sarj_standards.libs.diagnostics import ToolReport

    from .oxlint import OxlintRequest
    from .process import ProcessExecutor


_KEEP: Final = 64
_CODE_SUFFIXES: Final = frozenset({".cjs", ".cts", ".js", ".jsx", ".mjs", ".mts", ".ts", ".tsx"})
_READ_ABOVE_THE_REPOSITORY: Final = frozenset({*_CODE_SUFFIXES, ".css", ".json", ".jsonc", ".yaml", ".yml"})
_WORKSPACE_FILES: Final = frozenset(
    {
        "components.json",
        "lerna.json",
        "nx.json",
        "package.json",
        "pnpm-workspace.yaml",
        "pnpm-workspace.yml",
        "rush.json",
        "turbo.json",
    }
)
_IMPORTED_PATH: Final = re.compile(
    r"""(?:\bfrom\s*|\bimport\s*\(?\s*|\brequire\s*\(\s*|\bpath\s*=\s*)["'`](?P<path>\.\.?/[^"'`\n]*|/[^"'`\n]*|\.\.)["'`]"""
)
_CONFIGURED_PATH: Final = re.compile(r'"(?P<path>(?:\./)*\.\.(?:/[^"\n]*)?|\./[^"\n]*\.\./[^"\n]*|/[^*"\n][^"\n]*)"')
_PACKAGES: Final = "node_modules"
_TEMPORARY_FOLDER_VARIABLES: Final = frozenset({"TEMP", "TMP", "TMPDIR"})
_UNREAD_FOLDERS: Final = frozenset(
    {".git", ".hg", ".mypy_cache", ".pytest_cache", ".ruff_cache", ".uv-cache", ".venv", "__pycache__"}
)
_UNREAD_SUFFIXES: Final = frozenset({".md", ".py", ".pyc", ".pyi", ".sh", ".sql", ".tf", ".tfvars"})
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
    exclude_from_limit: Callable[[float], None],
) -> ToolReport:
    if (
        os.name == "nt"
        or ResultCache.from_environment() is None
        or _packages_are_new_in_every_run()
        or executor_capabilities(runner).tool_resolution is not ToolResolution.LOCAL
    ):
        return run()
    repository = root.resolve()
    project = command.cwd.resolve()
    before: list[_Snapshot] = []

    def snapshot() -> _Snapshot:
        started = monotonic()
        try:
            return _snapshot(repository, project)
        finally:
            exclude_from_limit(monotonic() - started)

    def inputs() -> Iterator[str]:
        before.append(snapshot())
        yield f"repository={repository}"
        yield f"files={before[0].content}"
        yield f"node={_node_version(runner, command.cwd, environment)}"
        yield f"request={_request_text(request)}"
        yield f"project={project}"
        yield from (f"argument={item}" for item in command.argv)
        yield from environment_parts(
            {key: value for key, value in environment.items() if key not in _TEMPORARY_FOLDER_VARIABLES}
        )

    def encode(report: ToolReport) -> JsonValue:
        if report.completion is not Completion.COMPLETE or report.issues:
            return None
        try:
            return encode_result(CachedResult((report,))) if snapshot() == before[0] else None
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


@dataclass(frozen=True, slots=True)
class _Snapshot:
    content: str
    changes: str


def _snapshot(root: Path, project: Path) -> _Snapshot:
    files = _Files(root, project)
    files.add_repository()
    return _Snapshot(_digest(files.lines), _digest(files.changes))


def _digest(lines: Sequence[str]) -> str:
    digest = sha256()
    for line in sorted(lines):
        digest.update(line.encode("utf-8", "surrogateescape") + b"\0")
    return digest.hexdigest()


@dataclass(slots=True)
class _Files:
    root: Path
    project: Path
    lines: list[str] = field(default_factory=list)
    changes: list[str] = field(default_factory=list)
    pending: list[Path] = field(default_factory=list)
    visited: set[Path] = field(default_factory=set)

    def add_repository(self) -> None:
        self._add_files_above()
        self._add_packages_around(self.root)
        for current, directories, names in os.walk(self.root, onerror=_raise):
            folder = Path(current)
            in_project = folder.is_relative_to(self.project)
            if folder != self.project:
                self.changes.append(f"{folder}={_status(folder)}")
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
                    self._add_file(path)
        while self.pending:
            self._add_package_folder(self.pending.pop())

    def _add_file(self, path: Path) -> None:
        if path.exists():
            self.changes.append(f"{path}={_status(path)}")
            _require_regular_file(path)
        self.lines.append(f"{path}={file_identity(path)}")
        if path.suffix in {*_CODE_SUFFIXES, ".json", ".jsonc"} and path.is_file():
            self._refuse_paths_outside(path)

    def _refuse_paths_outside(self, source: Path) -> None:
        text = source.read_text(encoding="utf-8", errors="replace")
        if source.suffix in _CODE_SUFFIXES:
            named = _IMPORTED_PATH.finditer(text)
        elif '"compilerOptions"' in text or '"extends"' in text or '"references"' in text:
            named = _CONFIGURED_PATH.finditer(text)
        else:
            return
        for match in named:
            path = match["path"]
            target = Path(os.path.normpath(source.resolve().parent / path))
            if not target.is_relative_to(self.root) and (not path.startswith("/") or _is_in_an_existing_folder(target)):
                msg = f"{source.name} names a file outside the repository"
                raise UnknownInputsError(msg)

    def _add_files_above(self) -> None:
        for parent in self.root.parents:
            for entry in os.scandir(parent):
                if entry.name in _WORKSPACE_FILES:
                    msg = f"{entry.path} makes the repository part of a larger workspace"
                    raise UnknownInputsError(msg)
                if Path(entry.name).suffix in _READ_ABOVE_THE_REPOSITORY and not entry.name.startswith("."):
                    self.lines.append(f"{entry.path}={file_identity(Path(entry.path)) if entry.is_file() else 'other'}")

    def _add_link(self, link: Path) -> None:
        target = link.resolve()
        self.lines.append(f"{link}->{target}")
        self._refuse_unread_target(link, target)
        if link.name == _PACKAGES or _PACKAGES in target.parts:
            self.pending.append(target)
        elif not target.is_relative_to(self.root):
            msg = f"{link.name} links to a folder outside the repository"
            raise UnknownInputsError(msg)

    def _refuse_unread_target(self, link: Path, target: Path) -> None:
        if target.is_relative_to(self.root) and not _UNREAD_FOLDERS.isdisjoint(target.relative_to(self.root).parts):
            msg = f"{link.name} links into a folder that is not compared"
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
                self.lines.append(f"{path}={_status(path)}")

    def _add_package_link(self, link: Path) -> None:
        target = link.resolve()
        self.lines.append(f"{link}->{target}")
        self._refuse_unread_target(link, target)
        if target.is_dir() and (_PACKAGES in target.parts or not target.is_relative_to(self.root)):
            self.pending.append(target)
        elif target.is_file():
            self.lines.append(f"{target}={_status(target)}")

    def _add_packages_around(self, folder: Path) -> None:
        for parent in folder.parents:
            if parent.name == _PACKAGES:
                self.pending.append(parent)
                return
            if (parent / _PACKAGES).is_dir():
                self.pending.append((parent / _PACKAGES).resolve())


def _is_in_an_existing_folder(target: Path) -> bool:
    return target.parent != Path(target.anchor) and target.parent.is_dir()


def _require_regular_file(path: Path) -> None:
    if not stat.S_ISREG(path.stat().st_mode) and not path.is_dir():
        msg = f"{path.name} is not a regular file"
        raise UnknownInputsError(msg)


def _status(path: Path) -> str:
    status = path.stat()
    return f"{status.st_size}:{status.st_mtime_ns}:{status.st_ctime_ns}:{status.st_ino}"


def _raise(error: OSError) -> None:
    raise error
