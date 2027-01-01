from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from itertools import islice
import sys
import tomllib
from typing import TYPE_CHECKING, final

from packaging.utils import canonicalize_name

from sarj_python_lint.json_boundary import is_object_mapping


if TYPE_CHECKING:
    from pathlib import Path


_GIT_MARKER = ".git"
_PROJECT_MARKER = "pyproject.toml"

_DISTRIBUTION_MARKERS = ("pyproject.toml", "setup.py", "setup.cfg")

_SKIP_DIR_NAMES = frozenset(
    {
        ".git",
        ".mypy_cache",
        ".next",
        ".pytest_cache",
        ".ruff_cache",
        ".tox",
        ".turbo",
        ".venv",
        "__pycache__",
        "build",
        "coverage",
        "dist",
        "node_modules",
        "site-packages",
        "venv",
    }
)

_MAX_SCAN_DEPTH = 5

_MAX_DIRS_SCANNED = 3000

_MAX_ANCESTORS = 24


@dataclass(frozen=True, slots=True)
class _NamespacePortion:
    distribution: str
    package: Path


@final
class FirstPartyFacts:
    def __init__(self) -> None:
        self._project_roots: dict[Path, Path | None] = {}
        self._roots: dict[Path, frozenset[str]] = {}
        self._packages: dict[Path, tuple[tuple[str, Path], ...]] = {}
        self._namespace_declarations: dict[Path, _NamespacePortion | None] = {}
        self._namespace_siblings: dict[Path, tuple[_NamespacePortion, ...]] = {}

    def project_root(self, path: Path) -> Path | None:
        if path in self._project_roots:
            return self._project_roots[path]
        resolved = _resolved(path)
        if resolved is None:
            self._project_roots[path] = None
            return None
        ancestors = list(resolved.parents)[:_MAX_ANCESTORS]
        for ancestor in ancestors:
            if (ancestor / _GIT_MARKER).exists():
                self._project_roots[path] = ancestor
                return ancestor
        outermost: Path | None = None
        for ancestor in ancestors:
            if not (ancestor / _PROJECT_MARKER).exists():
                if outermost is not None:
                    break
                continue
            outermost = ancestor
        self._project_roots[path] = outermost
        return outermost

    def first_party_roots(self, root: Path) -> frozenset[str]:
        if (cached := self._roots.get(root)) is not None:
            return cached
        roots = frozenset(name for name, _ in self.first_party_packages(root))
        self._roots[root] = roots
        return roots

    def first_party_packages(self, root: Path) -> tuple[tuple[str, Path], ...]:
        if (cached := self._packages.get(root)) is not None:
            return cached
        packages = _scan_first_party_packages(root)
        self._packages[root] = packages
        return packages

    def crosses_namespace_distribution(self, module: str, path: Path) -> bool:
        top, _, rest = module.partition(".")
        segments = rest.split(".")
        if top in sys.stdlib_module_names or not all(segment.isidentifier() for segment in segments):
            return False
        owner = distribution_root(path, facts=self)
        if owner is None or owner == self.project_root(path):
            return False
        ours = self._namespace_portion(owner)
        if ours is None or ours.package.name != top:
            return False
        providers = [
            portion
            for portion in self._sibling_namespace_portions(owner.parent)
            if portion.package.name == top and _has_namespace_module(portion.package, segments)
        ]
        return len(providers) == 1 and providers[0].distribution != ours.distribution

    def _namespace_portion(self, owner: Path) -> _NamespacePortion | None:
        if owner not in self._namespace_declarations:
            self._namespace_declarations[owner] = _declared_namespace_portion(owner)
        return self._namespace_declarations[owner]

    def _sibling_namespace_portions(self, parent: Path) -> tuple[_NamespacePortion, ...]:
        if (cached := self._namespace_siblings.get(parent)) is not None:
            return cached
        try:
            siblings = tuple(islice(parent.iterdir(), _MAX_DIRS_SCANNED + 1))
        except OSError:
            siblings = ()
        if len(siblings) > _MAX_DIRS_SCANNED:
            siblings = ()
        portions: list[_NamespacePortion] = []
        for sibling in siblings:
            if (
                sibling.name.startswith(".")
                or sibling.name in _SKIP_DIR_NAMES
                or sibling.is_symlink()
                or (sibling / _GIT_MARKER).exists()
            ):
                continue
            if (portion := self._namespace_portion(sibling)) is not None:
                portions.append(portion)
        result = tuple(portions)
        self._namespace_siblings[parent] = result
        return result


def _declared_namespace_portion(owner: Path) -> _NamespacePortion | None:
    try:
        document: object = tomllib.loads((owner / _PROJECT_MARKER).read_text(encoding="utf-8"))
    except OSError, UnicodeError, tomllib.TOMLDecodeError:
        document = None
    if _manifest_value(document, "build-system", "build-backend") != "uv_build":
        return None
    name = _manifest_value(document, "project", "name")
    backend = _manifest_value(document, "tool", "uv", "build-backend")
    if not isinstance(name, str) or not name or _manifest_value(backend, "namespace") is not True:
        return None
    module = _manifest_value(backend, "module-name")
    module_root = _manifest_value(backend, "module-root", default="src")
    if not isinstance(module, str) or not module.isidentifier() or not isinstance(module_root, str):
        return None
    package = _resolved(owner / module_root / module)
    if (
        package is None
        or package.name != module
        or not package.is_relative_to(owner)
        or not package.is_dir()
        or (package / "__init__.py").exists()
    ):
        return None
    return _NamespacePortion(canonicalize_name(name), package)


def _manifest_value(table: object, *keys: str, default: object = None) -> object:
    for key in keys:
        if not is_object_mapping(table):
            return default
        table = table.get(key, default)
    return table


def _has_namespace_module(portion: Path, segments: Sequence[str]) -> bool:
    target = portion.joinpath(*segments)
    try:
        return any(
            source.is_file() and source.resolve().is_relative_to(portion)
            for source in (target.with_suffix(".py"), target / "__init__.py")
        )
    except OSError:
        return False


def _fresh_facts(facts: FirstPartyFacts | None) -> FirstPartyFacts:
    return facts if facts is not None else FirstPartyFacts()


def is_first_party_module(module: str, path: Path, *, facts: FirstPartyFacts | None = None) -> bool:
    facts = _fresh_facts(facts)
    top = module.partition(".")[0]
    if not top or top in sys.stdlib_module_names:
        return False
    root = facts.project_root(path)
    if root is None:
        return False
    return top in facts.first_party_roots(root)


def own_top_package(path: Path, *, facts: FirstPartyFacts | None = None) -> str | None:
    facts = _fresh_facts(facts)
    resolved = _resolved(path)
    if resolved is None:
        return None
    root = facts.project_root(resolved)
    top: str | None = None
    for ancestor in list(resolved.parents)[:_MAX_ANCESTORS]:
        if (ancestor / "__init__.py").exists():
            top = ancestor.name
        if ancestor == root:
            break
    if top is None and root is not None:
        roots = facts.first_party_roots(root)
        if len(roots) == 1:
            return next(iter(roots))
    return top


def same_distribution(module: str, path: Path, *, facts: FirstPartyFacts | None = None) -> bool:
    facts = _fresh_facts(facts)
    ours = distribution_root(path, facts=facts)
    if ours is None:
        return False
    root = facts.project_root(path)
    if root is None:
        return False
    top = module.partition(".")[0]
    return any(
        name == top and distribution_root(package_dir, facts=facts) == ours
        for name, package_dir in facts.first_party_packages(root)
    )


def distribution_root(path: Path, *, facts: FirstPartyFacts | None = None) -> Path | None:
    facts = _fresh_facts(facts)
    resolved = _resolved(path)
    if resolved is None:
        return None
    root = facts.project_root(resolved)
    for ancestor in list(resolved.parents)[:_MAX_ANCESTORS]:
        if has_distribution_marker(ancestor):
            return ancestor
        if ancestor == root:
            break
    return None


def has_distribution_marker(directory: Path) -> bool:
    return any((directory / marker).exists() for marker in _DISTRIBUTION_MARKERS)


def has_first_party_source(module: str, path: Path, *, facts: FirstPartyFacts | None = None) -> bool:
    facts = _fresh_facts(facts)
    top, _, rest = module.partition(".")
    root = facts.project_root(path)
    if root is None:
        return False
    segments = rest.split(".") if rest else []
    return any(
        name == top and _declares_module(package_dir, segments)
        for name, package_dir in facts.first_party_packages(root)
    )


def project_root(path: Path, *, facts: FirstPartyFacts | None = None) -> Path | None:
    return _fresh_facts(facts).project_root(path)


def _declares_module(package_dir: Path, segments: Sequence[str]) -> bool:
    target = package_dir.joinpath(*segments)
    try:
        return target.is_dir() or (target.parent / f"{target.name}.py").exists()
    except OSError:
        return False


def _resolved(path: Path) -> Path | None:
    try:
        return path.resolve()
    except OSError:
        return None


def _scan_first_party_packages(root: Path) -> tuple[tuple[str, Path], ...]:
    found: list[tuple[str, Path]] = []
    queue: list[tuple[Path, int]] = [(root, 0)]
    scanned = 0
    while queue:
        directory, depth = queue.pop()
        scanned += 1
        if scanned > _MAX_DIRS_SCANNED:
            break
        try:
            entries = sorted(directory.iterdir())
        except OSError:
            continue
        for entry in entries:
            if entry.name.startswith(".") or entry.name in _SKIP_DIR_NAMES:
                continue
            is_package = _package_directory(entry)
            if is_package is None:
                continue
            if is_package:
                found.append((entry.name, entry))
            elif depth + 1 < _MAX_SCAN_DEPTH:
                queue.append((entry, depth + 1))
    return tuple(found)


def _package_directory(entry: Path) -> bool | None:
    try:
        if not entry.is_dir():
            return None
        return (entry / "__init__.py").exists()
    except OSError:
        return None
