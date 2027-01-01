from __future__ import annotations

import ast
from collections import defaultdict
from dataclasses import dataclass
from typing import TYPE_CHECKING, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    ProjectRule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._ast_index import import_statements
from sarj_python_lint.rules._paths import GeneratedPathFacts, is_test_path, is_test_support_path


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Set as AbstractSet
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._project_index import ProjectIndexSet, SourceUnit


_MINIMUM_MEMBERS = 3
_MINIMUM_LONGER_NAMES = 2
_MINIMUM_PREFIX_TOKENS = 2
_MINIMUM_CONNECTED_NUMERATOR = 2
_MINIMUM_CONNECTED_DENOMINATOR = 3
_EXCLUDED_STEMS = frozenset({"__init__", "__main__", "conftest"})
_MODELS = "class Simulation:\n    name: str\n"
_PLAYER = "from .simulated_test_models import Simulation\n"
_WORKER = "from .simulated_test_player import Simulation\n"


@dataclass(frozen=True, slots=True)
class _Family:
    prefix: str
    stems: tuple[str, ...]


@final
class PreferPackageForModuleFamily(ProjectRule):
    id = "prefer-package-for-module-family"
    code = "SARJ722"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Sibling modules that share a name prefix and import each other belong in a package.",
        rationale="Related modules that stay flat in a shared directory have no package boundary for readers and import rules.",
        remediation="Create a package named after the prefix, move the modules into it, drop the prefix and update their imports together.",
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Requires three indexed production siblings with a prefix of two or more underscore-separated tokens, including at least two names longer than the prefix.",
            "Tests, test support, stubs and generated files are excluded.",
            "At least two thirds of the members, and at least three, must be connected by resolved imports.",
            "Coverage is limited by the Python project index, which may omit unnamed modules, flat script directories and sources beyond its scan limits.",
            "An existing directory named after the prefix or its plural exempts that group.",
            "Every member is reported once at line 1, for its longest qualifying prefix. The suggested package name may require adjustment.",
        ),
        examples={
            "flat-simulation-family": RuleExample(
                title="Three related simulation modules share a flat directory",
                outcome=ExampleOutcome.MATCH,
                files={
                    "pyproject.toml": '[project]\nname = "example"\nversion = "0"\n',
                    "app/services/simulated_test_models.py": _MODELS,
                    "app/services/simulated_test_player.py": _PLAYER,
                    "app/services/simulated_test_worker.py": _WORKER,
                },
                focus_path="app/services/simulated_test_worker.py",
                expected_count=1,
                public=True,
            ),
            "packaged-simulation-family": RuleExample(
                title="Simulation modules live in their own package",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "pyproject.toml": '[project]\nname = "example"\nversion = "0"\n',
                    "app/services/simulated_tests/models.py": _MODELS,
                    "app/services/simulated_tests/player.py": _PLAYER.replace("simulated_test_models", "models"),
                    "app/services/simulated_tests/worker.py": _WORKER.replace("simulated_test_player", "player"),
                },
                focus_path="app/services/simulated_tests/worker.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    def __init__(self) -> None:
        self._indexed_project: ProjectIndexSet | None = None
        self._families_by_dir: dict[Path, dict[Path, _Family]] = {}

    @override
    def prepare(self, indexes: ProjectIndexSet) -> None:
        super().prepare(indexes)
        self._indexed_project = None
        self._families_by_dir = {}

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        project = context.session.project
        if (
            project is None
            or (unit := project.unit(context.path)) is None
            or context.suppressions.is_suppressed(1, self.code)
        ):
            return []
        if self._indexed_project is not project:
            self._families_by_dir = {}
            self._indexed_project = project
        directory = unit.path.parent
        if (families := self._families_by_dir.get(directory)) is None:
            families = _index_directory_families(project, directory, context.session.generated_paths)
            self._families_by_dir[directory] = families
        if (family := families.get(unit.path)) is None:
            return []
        return [Diagnostic(context.path, 1, 1, self.code, _message(unit.path, family), Severity.ERROR)]


def _index_directory_families(
    project: ProjectIndexSet, directory: Path, generated: GeneratedPathFacts
) -> dict[Path, _Family]:
    candidates = {
        unit.path.stem: unit for unit in project.source_units if _is_family_candidate_unit(project, directory, unit)
    }
    possible = _possible_members(project, directory, candidates)
    units = {
        stem: unit
        for stem, unit in candidates.items()
        if stem in possible and not generated.is_generated(unit.path, unit.source) and unit.tree is not None
    }
    families: dict[Path, _Family] = {}
    for family in _directory_families(project, directory, units):
        for stem in family.stems:
            families.setdefault(units[stem].path, family)
    return families


def _is_family_candidate_unit(project: ProjectIndexSet, directory: Path, unit: SourceUnit) -> bool:
    path = unit.path
    return (
        path.parent == directory
        and path.suffix == ".py"
        and path.stem not in _EXCLUDED_STEMS
        and unit.module is not None
        and project.source_unit(unit.module) is unit
        and not is_test_path(path)
        and not is_test_support_path(path)
    )


def _possible_members(
    project: ProjectIndexSet, directory: Path, candidates: Mapping[str, SourceUnit]
) -> AbstractSet[str]:
    possible: set[str] = set()
    for prefix, longer in _prefix_groups(candidates).items():
        members = longer | ({prefix} & candidates.keys())
        if (
            len(longer) >= _MINIMUM_LONGER_NAMES
            and len(members) >= _MINIMUM_MEMBERS
            and not (directory / prefix).is_dir()
            and not (directory / f"{prefix}s").is_dir()
            and _may_be_connected(project, {stem: candidates[stem] for stem in members})
        ):
            possible |= members
    return possible


def _may_be_connected(project: ProjectIndexSet, members: Mapping[str, SourceUnit]) -> bool:
    edges: dict[str, set[str]] = {stem: set() for stem in members}
    for stem, unit in members.items():
        for other, imported in members.items():
            if other != stem and _may_import(project, unit, imported):
                edges[stem].add(other)
                edges[other].add(stem)
    return _largest_component(members.keys(), edges) >= _MINIMUM_MEMBERS


def _may_import(project: ProjectIndexSet, unit: SourceUnit, imported: SourceUnit) -> bool:
    name = (imported.module or "").rpartition(".")[2]
    return not name.isascii() or project.unit_may_contain_any(unit, (name,))


def _directory_families(
    project: ProjectIndexSet, directory: Path, units: Mapping[str, SourceUnit]
) -> Iterator[_Family]:
    groups = _prefix_groups(units)
    edges: dict[str, set[str]] | None = None
    for prefix in sorted(groups, key=lambda name: (-name.count("_"), name)):
        members = groups[prefix]
        if len(members) < _MINIMUM_LONGER_NAMES:
            continue
        if prefix in units:
            members.add(prefix)
        if len(members) < _MINIMUM_MEMBERS or (directory / prefix).is_dir() or (directory / f"{prefix}s").is_dir():
            continue
        if edges is None:
            edges = _directory_edges(project, units)
        connected = _largest_component(members, edges)
        if (
            connected >= _MINIMUM_MEMBERS
            and _MINIMUM_CONNECTED_DENOMINATOR * connected >= _MINIMUM_CONNECTED_NUMERATOR * len(members)
        ):
            yield _Family(prefix, tuple(sorted(members)))


def _prefix_groups(units: Mapping[str, SourceUnit]) -> dict[str, set[str]]:
    groups: defaultdict[str, set[str]] = defaultdict(set)
    for stem in units:
        parts = stem.rstrip("_").split("_")
        tokens = 0
        for width, part in enumerate(parts[:-1], 1):
            if not part:
                continue
            tokens += 1
            if tokens >= _MINIMUM_PREFIX_TOKENS:
                groups["_".join(parts[:width])].add(stem)
    return dict(groups)


def _directory_edges(project: ProjectIndexSet, units: Mapping[str, SourceUnit]) -> dict[str, set[str]]:
    edges: dict[str, set[str]] = {stem: set() for stem in units}
    for stem, unit in units.items():
        for name in _imported_modules(unit):
            target = project.source_unit(name)
            if target is not None and units.get(target.path.stem) is target:
                edges[stem].add(target.path.stem)
                edges[target.path.stem].add(stem)
    return edges


def _imported_modules(unit: SourceUnit) -> Iterator[str]:
    if unit.tree is None or unit.module is None:
        return
    parents = unit.module.split(".")
    for node in import_statements(unit.tree):
        if isinstance(node, ast.Import):
            yield from (alias.name for alias in node.names)
            continue
        source = ".".join([*(parents[: -node.level] if node.level else ()), *filter(None, [node.module])])
        yield source
        yield from (f"{source}.{alias.name}" for alias in node.names)


def _largest_component(members: AbstractSet[str], edges: Mapping[str, set[str]]) -> int:
    remaining = set(members)
    largest = 0
    while remaining:
        pending = [remaining.pop()]
        size = 0
        while pending:
            stem = pending.pop()
            size += 1
            unseen = remaining & edges[stem]
            remaining -= unseen
            pending.extend(unseen)
        largest = max(largest, size)
    return largest


def _message(path: Path, family: _Family) -> str:
    names = ", ".join(f"`{stem}.py`" for stem in family.stems)
    prefix = family.prefix
    message = (
        f"`{path.name}` is one of {len(family.stems)} `{prefix}_*` modules here linked by imports ({names}). "
        f"Move them into `{prefix}s/` and drop the prefix from each file name."
    )
    if prefix in family.stems:
        message += f" `{prefix}.py` becomes the package's main module."
    return message
