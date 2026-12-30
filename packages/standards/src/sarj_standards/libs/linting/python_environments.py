import ast
from collections.abc import Mapping
from dataclasses import dataclass
import os
from pathlib import Path
import re
import shlex
import subprocess  # ruff: ignore[suspicious-subprocess-import] -- only its exception types are used.
import tomllib
from types import MappingProxyType
from typing import TYPE_CHECKING, Final

from pydantic import BaseModel, ConfigDict

from sarj_standards.libs.adoption import manifest
from sarj_standards.libs.diagnostics.models import Severity
from sarj_standards.libs.json_boundary import parse_jsonc

from . import external


if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from sarj_standards.libs.diagnostics.models import Diagnostic

    from .process import ProcessExecutor

UNRESOLVED_IMPORT: Final = "reportMissingImports"
_LOCK: Final = "uv.lock"
_VENV: Final = ".venv"
_CONFIG: Final = "pyrightconfig.json"
_PYPROJECT: Final = "pyproject.toml"
_INHERITED_CONFIGS: Final = 10
_CONFIRMED_FILES: Final = 3
_CONFIRM_SECONDS: Final = 60
_IMPORT: Final = re.compile(r"^[ \t]*(?:import|from)[ \t]+(?P<module>\w+)", re.MULTILINE)
_UNRESOLVED_MODULE: Final = re.compile(r'Import "(?P<module>[^"]+)" could not be resolved')


class _LockedPackage(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")

    name: str
    source: Mapping[str, str] = MappingProxyType({})


class _LockFile(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")

    package: tuple[_LockedPackage, ...] = ()


@dataclass(frozen=True, slots=True)
class PythonEnvironment:
    project: Path
    folder: Path

    @property
    def is_installed(self) -> bool:
        return self.folder.exists()

    def locked_modules(self) -> frozenset[str]:
        lock = _LockFile.model_validate(tomllib.loads(self.lock.read_text(encoding="utf-8")))
        return frozenset(item.name.replace("-", "_") for item in lock.package if "registry" in item.source)

    @property
    def lock(self) -> Path:
        return self.folder.parent / _LOCK


@dataclass(frozen=True, slots=True)
class UnresolvedImports:
    environment: PythonEnvironment
    diagnostics: tuple[Diagnostic, ...]


@dataclass(frozen=True, slots=True)
class _Config:
    folder: Path
    values: Mapping[str, object]


def environment_of(project: Path) -> PythonEnvironment:
    configs = _configs(project)
    parents = (config.folder / value for config in configs if isinstance(value := config.values.get("venvPath"), str))
    names = (value for config in configs if isinstance(value := config.values.get("venv"), str))
    parent, name = next(parents, None), next(names, None)
    if parent is None or name is None:
        return PythonEnvironment(project, project / _VENV)
    return PythonEnvironment(project, (parent / name).resolve())


def sync_command(environment: PythonEnvironment) -> str | None:
    is_moved = "UV_PROJECT_ENVIRONMENT" in os.environ  # ruff: ignore[banned-api] -- uv reads this variable itself, so its command would fill another folder.
    if is_moved or environment.folder.name != _VENV or not environment.lock.is_file():
        return None
    return shlex.join(
        ("uv", "sync", "--locked", "--inexact", "--all-packages", "--project", str(environment.folder.parent))
    )


def unresolved_module(diagnostic: Diagnostic) -> str | None:
    if diagnostic.rule_id != UNRESOLVED_IMPORT or diagnostic.severity is not Severity.ERROR:
        return None
    named = _UNRESOLVED_MODULE.match(diagnostic.message)
    return None if named is None else named["module"]


def confirmed_unresolved_imports(
    root: Path,
    files: Sequence[str],
    *,
    project_mode: bool,
    removes_unused: bool = False,
    runner: ProcessExecutor = external.DEFAULT_EXECUTOR,
) -> Iterator[UnresolvedImports]:
    for project, sources in external.group_python_projects(files, root):
        try:
            environment = environment_of(project)
            found = _confirmed(environment, sources, root, project_mode=project_mode, runner=runner)
            if removes_unused:
                found = tuple(item for item in found if _is_used(root / item.location.path, item))
        except MemoryError, OSError, RecursionError, SyntaxError, ValueError, subprocess.SubprocessError:
            continue
        if found:
            yield UnresolvedImports(environment, found)


def _confirmed(
    environment: PythonEnvironment, sources: Sequence[str], root: Path, *, project_mode: bool, runner: ProcessExecutor
) -> tuple[Diagnostic, ...]:
    if (
        environment.is_installed
        or not environment.folder.is_relative_to(root)
        or sync_command(environment) is None
        or (project_mode and not (sources := _included(environment.project, sources)))
    ):
        return ()
    locked = environment.locked_modules()
    importing = (path for path in sources if not locked.isdisjoint(_imported_modules(Path(path))))
    if not (candidates := [path for path, _count in zip(importing, range(_CONFIRMED_FILES), strict=False)]):
        return ()
    request = external.process_request(
        external.basedpyright_argv(environment.project, candidates, project_mode=False),
        cwd=environment.project,
        timeout_seconds=_CONFIRM_SECONDS,
    )
    output = runner.run(request)
    return tuple(
        item
        for item in external.parse_basedpyright(output.stdout, root=root)
        if (module := unresolved_module(item)) is not None and module.partition(".")[0] in locked
    )


def _imported_modules(path: Path) -> Iterator[str]:
    return (found["module"] for found in _IMPORT.finditer(path.read_text(encoding="utf-8")))


def _is_used(path: Path, diagnostic: Diagnostic) -> bool:
    tree = ast.parse(path.read_bytes())
    module = unresolved_module(diagnostic)
    read = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)}
    other_names = {*_names_bound_without_import(tree), *_names_of_other_packages(tree, module)}
    return not ((read - other_names) | {"*"}).isdisjoint(_names_imported_from(tree, module))


def _names_bound_without_import(tree: ast.Module) -> Iterator[str]:
    for node in ast.walk(tree):
        match node:
            case (
                ast.arg(arg=str(name))
                | ast.Name(id=str(name), ctx=ast.Store())
                | ast.FunctionDef(name=str(name))
                | ast.AsyncFunctionDef(name=str(name))
                | ast.ClassDef(name=str(name))
                | ast.ExceptHandler(name=str(name))
                | ast.MatchAs(name=str(name))
                | ast.MatchStar(name=str(name))
                | ast.MatchMapping(rest=str(name))
                | ast.TypeVar(name=str(name))
                | ast.ParamSpec(name=str(name))
                | ast.TypeVarTuple(name=str(name))
            ):
                yield name
            case _:
                pass


def _names_of_other_packages(tree: ast.Module, module: str | None) -> Iterator[str]:
    package = _package(module)
    for node in ast.walk(tree):
        match node:
            case ast.ImportFrom() if node.level or _package(node.module) != package:
                yield from map(_bound_name, node.names)
            case ast.Import():
                yield from (_bound_name(alias) for alias in node.names if _package(alias.name) != package)
            case _:
                pass


def _names_imported_from(tree: ast.Module, module: str | None) -> Iterator[str]:
    for node in ast.walk(tree):
        match node:
            case ast.ImportFrom(level=0) if node.module == module:
                yield from map(_bound_name, node.names)
            case ast.Import():
                yield from (_bound_name(alias) for alias in node.names if alias.name == module)
            case _:
                pass


def _bound_name(alias: ast.alias) -> str:
    return alias.asname or _package(alias.name)


def _package(module: str | None) -> str:
    return (module or "").partition(".")[0]


def _included(project: Path, sources: Sequence[str]) -> tuple[str, ...]:
    configs = _configs(project)
    config = next((config for config in configs if "include" in config.values), None)
    if config is None:
        folders = [configs[0].folder if configs else project]
    else:
        folders = [
            (config.folder / name).resolve()
            for name in manifest.list_field(config.values, "include")
            if isinstance(name, str)
        ]
    return tuple(path for path in sources if any(Path(path).is_relative_to(folder) for folder in folders))


def _configs(project: Path) -> tuple[_Config, ...]:
    found: list[_Config] = []
    path = _config_file(project)
    while path is not None and path.is_file() and len(found) < _INHERITED_CONFIGS:
        config = _Config(path.parent, _read_config(path))
        found.append(config)
        parent = config.values.get("extends")
        path = path.parent / parent if isinstance(parent, str) else None
    return tuple(found)


def _config_file(project: Path) -> Path | None:
    folders = (project, *project.parents)
    if (config := next((path for folder in folders if (path := folder / _CONFIG).is_file()), None)) is not None:
        return config
    tables = (folder / _PYPROJECT for folder in folders if (folder / _PYPROJECT).is_file())
    return next((path for path in tables if _read_config(path)), None)


def _read_config(path: Path) -> Mapping[str, object]:
    text = path.read_text(encoding="utf-8")
    if path.suffix != ".toml":
        return manifest.as_table(parse_jsonc(text))
    tool = manifest.as_table(manifest.as_table(tomllib.loads(text)).get("tool"))
    return manifest.as_table(tool.get("basedpyright", tool.get("pyright")))
