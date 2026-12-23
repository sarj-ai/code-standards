from __future__ import annotations

import ast
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
import re
from typing import TYPE_CHECKING
from weakref import WeakKeyDictionary

from sarj_python_lint.rules._annotation_semantics import module_rebindings
from sarj_python_lint.rules._imports import TYPING_SOURCES, ImportIndex
from sarj_python_lint.rules._paths import is_test_path


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping

    from sarj_python_lint.rules._project_index import ProjectIndexSet, SourceUnit


_CANONICAL_PREFIXES = (
    ("pydantic.fields.", "pydantic."),
    ("pydantic.types.", "pydantic."),
    ("pydantic.functional_validators.", "pydantic."),
    ("typing_extensions.", "typing."),
)
_ALIAS_WRAPPERS = frozenset({"Annotated", "Optional", "Union"})
_MODULE_ALIAS_BYTES_RE = re.compile(
    rb"(?:^|;[ \t]*)(?:type[ \t]+[A-Za-z_]\w*[ \t]*=|[A-Za-z_]\w*[ \t]*:(?:[^\n=]*=|[ \t]*\()|[A-Za-z_]\w*[ \t]*=[ \t]*(?:[^#\r\n]*\[|\\|\())",
    re.MULTILINE,
)
_MODULE_ALIAS_RE = re.compile(
    r"(?:^|;[ \t]*)(?:type[ \t]+\w+[ \t]*=|\w+[ \t]*:(?:[^\n=]*=|[ \t]*\()|\w+[ \t]*=[ \t]*(?:[^#\r\n]*\[|\\|\())",
    re.MULTILINE,
)


@dataclass(frozen=True, slots=True)
class AliasDefinition:
    path: Path
    module: str
    name: str
    node: ast.stmt
    structure: str


_PROJECT_ALIASES: WeakKeyDictionary[ProjectIndexSet, dict[str, tuple[AliasDefinition, ...]]] = WeakKeyDictionary()


def module_aliases(tree: ast.Module, imports: ImportIndex) -> Iterator[tuple[str, ast.expr, ast.stmt]]:
    rebound = module_rebindings(tree)
    for statement in tree.body:
        match statement:
            case ast.TypeAlias(name=ast.Name(id=name), value=value, type_params=[]):
                pass
            case ast.AnnAssign(target=ast.Name(id=name), annotation=annotation, value=ast.expr() as value) if (
                imports.resolves(annotation, sources=TYPING_SOURCES, symbol="TypeAlias")
            ):
                pass
            case ast.Assign(targets=[ast.Name(id=name)], value=ast.Subscript() as value) if (
                imports.resolved_symbol(value.value, sources=TYPING_SOURCES) in _ALIAS_WRAPPERS
            ):
                pass
            case _:
                continue
        if name not in rebound:
            yield name, value, statement


def structure(value: ast.expr, imports: ImportIndex) -> str:
    return _render(value, imports)


def project_aliases(project: ProjectIndexSet) -> Mapping[str, tuple[AliasDefinition, ...]]:
    if (cached := _PROJECT_ALIASES.get(project)) is not None:
        return cached
    grouped: dict[str, list[AliasDefinition]] = defaultdict(list)
    for unit in project.source_units:
        if not _is_alias_source_candidate(project, unit) or unit.module is None or unit.tree is None:
            continue
        imports = ImportIndex.from_tree(unit.tree, module_scope_only=True)
        for name, value, statement in module_aliases(unit.tree, imports):
            key = structure(value, imports)
            grouped[key].append(AliasDefinition(unit.path, unit.module, name, statement, key))
    built = {key: tuple(sorted(items, key=lambda item: item.module)) for key, items in grouped.items()}
    _PROJECT_ALIASES[project] = built
    return built


def _is_alias_source_candidate(project: ProjectIndexSet, unit: SourceUnit) -> bool:
    return (
        unit.module is not None
        and not is_test_path(unit.path)
        and project.unit_may_contain_all(unit, ("Annotated",))
        and project.unit_may_match_regex(unit, _MODULE_ALIAS_BYTES_RE, _MODULE_ALIAS_RE)
        and not project.is_generated_unit(unit)
    )


def project_aliases_for_names(
    project: ProjectIndexSet, names: frozenset[str]
) -> Mapping[str, tuple[AliasDefinition, ...]]:
    if (cached := _PROJECT_ALIASES.get(project)) is not None:
        return cached
    if not names:
        return {}
    name_tokens = tuple(sorted(names))
    grouped: dict[str, list[AliasDefinition]] = defaultdict(list)
    for unit in project.source_units:
        if unit.module is None or is_test_path(unit.path):
            continue
        if (
            not project.unit_may_contain_all(unit, ("Annotated",))
            or not project.unit_may_contain_any(unit, name_tokens)
            or project.is_generated_unit(unit)
            or unit.tree is None
        ):
            continue
        imports = ImportIndex.from_tree(unit.tree, module_scope_only=True)
        for name, value, statement in module_aliases(unit.tree, imports):
            if name not in names:
                continue
            key = structure(value, imports)
            grouped[key].append(AliasDefinition(unit.path, unit.module, name, statement, key))
    return {key: tuple(sorted(items, key=lambda item: item.module)) for key, items in grouped.items()}


def _render(node: ast.expr, imports: ImportIndex) -> str:
    if (qualified := _qualified(node, imports)) is not None:
        return qualified
    match node:
        case ast.Attribute(value=owner, attr=attribute):
            return f"{_render(owner, imports)}.{attribute}"
        case ast.Subscript(value=owner, slice=item):
            return f"{_render(owner, imports)}[{_render(item, imports)}]"
        case ast.Tuple(elts=items):
            return "(" + ", ".join(_render(item, imports) for item in items) + ")"
        case ast.BinOp(left=left, op=operator, right=right):
            return f"({_render(left, imports)} {type(operator).__name__} {_render(right, imports)})"
        case ast.Call(func=function, args=arguments, keywords=keywords):
            rendered = [_render(argument, imports) for argument in arguments]
            rendered.extend(sorted(f"{keyword.arg or '**'}={_render(keyword.value, imports)}" for keyword in keywords))
            return f"{_render(function, imports)}({', '.join(rendered)})"
        case _:
            return ast.dump(node, annotate_fields=False)


def _qualified(node: ast.expr, imports: ImportIndex) -> str | None:
    qualified = imports.resolved_qualified_name(node)
    return None if qualified is None else canonical_name(qualified)


def canonical_name(qualified: str) -> str:
    for prefix, replacement in _CANONICAL_PREFIXES:
        if qualified.startswith(prefix):
            return replacement + qualified.removeprefix(prefix)
    return qualified
