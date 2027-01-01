from __future__ import annotations

import csv
from importlib import metadata
from pathlib import Path
import re
import tomllib
from typing import TypeGuard, final

from packaging.requirements import InvalidRequirement, Requirement
from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.version import InvalidVersion, Version


_VERSION_COMPONENTS = 3


_MAX_ANCESTORS = 24
_PROJECT_BOUNDARIES = ("pyproject.toml", "setup.py", "setup.cfg")
_INSTALLED_ROOTS = frozenset({"site-packages", "dist-packages"})
_PYTHON_MAJORS = frozenset({2, 3})


@final
class PythonTargetFacts:
    def __init__(self) -> None:
        self._declarations: dict[Path, str | None] = {}
        self._projects: dict[Path, str | None] = {}
        self._installed: dict[Path, dict[Path, str | None]] = {}
        self._witnesses: dict[tuple[str, tuple[int, int]], bool] = {}
        self._minimums: dict[tuple[str, tuple[int, int]], bool] = {}
        self._requirements: dict[Path, tuple[Requirement, ...]] = {}
        self._locks: dict[Path, str] = {}

    def has_declared_support_before(self, path: Path, minimum: tuple[int, int]) -> bool:
        return self._supports_before(self._declared_target(path), *minimum)

    def has_script_support_before(self, path: Path, script_requirement: str | None, *, python_minor: int) -> bool:
        return self._supports_before(script_requirement, 3, python_minor) or self.has_declared_support_before(
            path, (3, python_minor)
        )

    def _supports_before(self, declaration: str | None, major: int, minor: int) -> bool:
        if not declaration:
            return False
        minimum = major, minor
        key = declaration, minimum
        if key not in self._witnesses:
            self._witnesses[key] = _has_legacy_witness(declaration, minimum)
        return self._witnesses[key]

    def has_declared_minimum(self, path: Path, minimum: tuple[int, int]) -> bool:
        declaration = self._declared_target(path)
        if not declaration:
            return False
        key = declaration, minimum
        if key not in self._minimums:
            self._minimums[key] = _proves_minimum(declaration, minimum)
        return self._minimums[key]

    def requires_minimum(self, path: Path, package: str, minimum: tuple[int, int]) -> bool:
        return any(
            _proves_minimum(str(requirement.specifier), minimum)
            for requirement in self._nearest_requirements(path, package)
        )

    def installs_minimum(self, path: Path, package: str, minimum: tuple[int, int]) -> bool:
        if requirements := self._nearest_requirements(path, package):
            return all(_proves_minimum(str(requirement.specifier), minimum) for requirement in requirements)
        if (lock := _nearest_file(path, "uv.lock")) is None:
            return False
        if lock not in self._locks:
            self._locks[lock] = _read_text(lock)
        versions: list[str] = re.findall(
            rf'^name = "{re.escape(package)}"\nversion = "([^"]+)"$', self._locks[lock], re.MULTILINE
        )
        return bool(versions) and all(_proves_minimum(f"=={version}", minimum) for version in versions)

    def _nearest_requirements(self, path: Path, package: str) -> tuple[Requirement, ...]:
        if (project := _nearest_file(path, "pyproject.toml")) is None:
            return ()
        if project not in self._requirements:
            self._requirements[project] = _project_requirements(project)
        return tuple(requirement for requirement in self._requirements[project] if requirement.name == package)

    def _declared_target(self, path: Path) -> str | None:
        try:
            absolute = path.absolute()
            resolved = path.resolve()
        except OSError, RuntimeError:
            return None
        if absolute not in self._declarations:
            try:
                self._declarations[absolute] = self._declaration(absolute, resolved)
            except OSError, RuntimeError:
                self._declarations[absolute] = None
        return self._declarations[absolute]

    def _declaration(self, absolute: Path, resolved: Path) -> str | None:
        ancestors = [*list(absolute.parents)[:_MAX_ANCESTORS], *list(resolved.parents)[:_MAX_ANCESTORS]]
        for ancestor in ancestors:
            if ancestor.name in _INSTALLED_ROOTS:
                root = ancestor.resolve()
                if not resolved.is_relative_to(root):
                    return None
                if root not in self._installed:
                    self._installed[root] = _installed_declarations(root)
                return self._installed[root].get(resolved)
        return self._project_target(resolved)

    def _project_target(self, resolved: Path) -> str | None:
        for ancestor in list(resolved.parents)[:_MAX_ANCESTORS]:
            try:
                if any((ancestor / marker).exists() for marker in _PROJECT_BOUNDARIES):
                    if ancestor not in self._projects:
                        self._projects[ancestor] = _project_declaration(ancestor / "pyproject.toml")
                    return self._projects[ancestor]
                if (ancestor / ".git").exists():
                    return None
            except OSError:
                return None
        return None


def _nearest_file(path: Path, name: str) -> Path | None:
    for parent in list(path.absolute().parents)[:_MAX_ANCESTORS]:
        if (parent / name).is_file():
            return parent / name
    return None


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except OSError, UnicodeError:
        return ""


def _project_declaration(path: Path) -> str | None:
    try:
        document = tomllib.loads(path.read_text(encoding="utf-8"))
    except OSError, UnicodeError, tomllib.TOMLDecodeError:
        return None
    project = document.get("project")
    if not _is_toml_table(project):
        return None
    dynamic = project.get("dynamic", [])
    if not _is_toml_array(dynamic) or any(not isinstance(field, str) for field in dynamic):
        return None
    if "requires-python" in dynamic:
        return None
    declaration = project.get("requires-python")
    return declaration if isinstance(declaration, str) else None


def _project_requirements(path: Path) -> tuple[Requirement, ...]:
    try:
        document = tomllib.loads(path.read_text(encoding="utf-8"))
    except OSError, UnicodeError, tomllib.TOMLDecodeError:
        return ()
    project = document.get("project")
    project = project if _is_toml_table(project) else {}
    groups = [project.get("dependencies")]
    for table in (project.get("optional-dependencies"), document.get("dependency-groups")):
        if _is_toml_table(table):
            groups.extend(table.values())
    entries = [entry for group in groups if _is_toml_array(group) for entry in group]
    return tuple(
        requirement for entry in entries if isinstance(entry, str) and (requirement := _requirement(entry)) is not None
    )


def _requirement(entry: str) -> Requirement | None:
    try:
        return Requirement(entry)
    except InvalidRequirement:
        return None


def _is_toml_table(value: object) -> TypeGuard[dict[object, object]]:
    return isinstance(value, dict)


def _is_toml_array(value: object) -> TypeGuard[list[object]]:
    return isinstance(value, list)


def _installed_declarations(root: Path) -> dict[Path, str | None]:
    try:
        return _collect_installed_declarations(root)
    except OSError, UnicodeError, ValueError, RuntimeError, TypeError, csv.Error:
        return {}


def _collect_installed_declarations(root: Path) -> dict[Path, str | None]:
    owners: dict[Path, str | None] = {}
    for distribution in metadata.distributions(path=[str(root)]):
        declarations = distribution.metadata.get_all("Requires-Python") or []
        declaration = declarations[0] if len(declarations) == 1 else None
        seen: set[Path] = set()
        for file in distribution.files or ():
            located = Path(str(distribution.locate_file(file))).resolve()
            if not located.is_relative_to(root) or located in seen:
                continue
            seen.add(located)
            owners[located] = None if located in owners else declaration
    return owners


def _has_legacy_witness(declaration: str, minimum: tuple[int, int]) -> bool:
    try:
        specifiers = SpecifierSet(declaration)
    except InvalidSpecifier:
        return False
    if not specifiers or any(specifier.operator == "===" for specifier in specifiers):
        return False
    threshold = Version(".".join(map(str, minimum)))
    candidates = {Version(f"3.{minor}.{patch}") for minor in range(minimum[1]) for patch in (0, 1)}
    candidates.add(Version("2.7"))
    for specifier in specifiers:
        try:
            boundary = Version(specifier.version.removesuffix(".*"))
        except InvalidVersion:
            continue
        if boundary.epoch:
            continue
        release = (*boundary.release, 0, 0)[:_VERSION_COMPONENTS]
        candidates.add(Version(".".join(map(str, release))))
        candidates.add(Version(f"{release[0]}.{release[1]}.{release[2] + 1}"))
    return any(
        candidate.major in _PYTHON_MAJORS
        and candidate < threshold
        and specifiers.contains(candidate, prereleases=False)
        for candidate in candidates
    )


def _proves_minimum(declaration: str, minimum: tuple[int, int]) -> bool:
    try:
        specifiers = SpecifierSet(declaration)
    except InvalidSpecifier:
        return False
    threshold = Version(".".join(map(str, minimum)))
    for specifier in specifiers:
        if specifier.operator not in {">=", ">", "==", "~="}:
            continue
        try:
            boundary = Version(specifier.version.removesuffix(".*"))
        except InvalidVersion:
            continue
        if not boundary.epoch and boundary >= threshold:
            return True
    return False
