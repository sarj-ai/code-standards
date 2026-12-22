from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path, PurePosixPath
import re
import tomllib
from typing import Final, TypeGuard, final


_PY314_FLOOR: Final = (3, 14)
_LOWER_BOUND_CLAUSE: Final = re.compile(r"^(>=|>|==|~=|===)\s*(\d+)\.(\d+)(?:\.(\d+|\*))?(\.\*)?$")
_RUFF_TARGET: Final = re.compile(r"^py3(\d+)$")


@dataclass(frozen=True, slots=True)
class _Project:
    root: Path
    requires_py314: bool
    older_targets: tuple[str, ...]


@final
class Py314Projects:
    def __init__(self) -> None:
        self._projects: dict[Path, _Project | None] = {}

    def includes(self, path: Path) -> bool:
        resolved = path.resolve()
        directory = resolved.parent
        if directory not in self._projects:
            self._projects[directory] = _nearest_project(directory)
        project = self._projects[directory]
        return (
            project is not None
            and project.requires_py314
            and not any(_matches(resolved, pattern, project.root) for pattern in project.older_targets)
        )


def _nearest_project(directory: Path) -> _Project | None:
    for candidate in (directory, *directory.parents):
        pyproject = candidate / "pyproject.toml"
        if pyproject.is_file():
            return _read_project(pyproject)
        if (candidate / ".git").exists():
            return None
    return None


def _read_project(pyproject: Path) -> _Project | None:
    try:
        parsed: dict[str, object] = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    except OSError, UnicodeDecodeError, tomllib.TOMLDecodeError:
        return None
    match parsed:
        case {"project": {"requires-python": str() as spec}}:
            requires_py314 = _specifier_requires_py314(spec)
        case _:
            requires_py314 = False
    tool = parsed.get("tool")
    ruff = tool.get("ruff") if _is_toml_table(tool) else None
    targets = ruff.get("per-file-target-version") if _is_toml_table(ruff) else None
    older = (
        tuple(
            pattern
            for pattern, target in targets.items()
            if isinstance(pattern, str)
            and isinstance(target, str)
            and (version := _RUFF_TARGET.match(target)) is not None
            and int(version.group(1)) < _PY314_FLOOR[1]
        )
        if _is_toml_table(targets)
        else ()
    )
    return _Project(root=pyproject.parent, requires_py314=requires_py314, older_targets=older)


def _matches(path: Path, pattern: str, project_root: Path) -> bool:
    bases = [project_root, *(parent for parent in project_root.parents if (parent / ".git").exists())]
    relatives = [PurePosixPath(path.relative_to(base).as_posix()) for base in bases if path.is_relative_to(base)]
    if "/" not in pattern:
        return any(relative.name == pattern or relative.full_match(f"**/{pattern}") for relative in relatives)
    return any(relative.full_match(pattern) or fnmatchcase(relative.as_posix(), pattern) for relative in relatives)


def _specifier_requires_py314(spec: str) -> bool:
    clauses = [stripped for part in spec.split(",") if (stripped := part.strip())]
    if not clauses:
        return False
    for clause in clauses:
        if (matched := _LOWER_BOUND_CLAUSE.match(clause)) is None:
            continue
        operator, major_text, minor_text = matched.group(1), matched.group(2), matched.group(3)
        version = (int(major_text), int(minor_text))
        if (operator == ">" and version >= (3, 13)) or (
            operator in {">=", "==", "~=", "==="} and version >= _PY314_FLOOR
        ):
            return True
    return False


def _is_toml_table(value: object) -> TypeGuard[dict[object, object]]:
    return isinstance(value, dict)
