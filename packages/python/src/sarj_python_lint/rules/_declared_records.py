import ast
from typing import TYPE_CHECKING, Final, NamedTuple

from sarj_python_lint.rules._declared_contracts import MODEL_BASES, DeclaredContracts


if TYPE_CHECKING:
    from sarj_python_lint.rules._imports import ImportIndex
    from sarj_python_lint.rules._project_index import SourceUnit


NAMED_TUPLES: Final = frozenset({"typing.NamedTuple", "typing_extensions.NamedTuple"})
_MAXIMUM_REEXPORTS: Final = 8


class DeclaredRecord(NamedTuple):
    declaration: ast.ClassDef
    owner: SourceUnit
    imports: ImportIndex


def declared_class(name: ast.expr, unit: SourceUnit, contracts: DeclaredContracts) -> DeclaredRecord | None:
    symbol = contracts.project.resolve(unit, name)
    for _ in range(_MAXIMUM_REEXPORTS):
        if symbol is None or (owner := contracts.project.source_unit(symbol.module)) is None or owner.tree is None:
            return None
        declared = [node for node in owner.tree.body if isinstance(node, ast.ClassDef) and node.name == symbol.name]
        if declared:
            return DeclaredRecord(declared[0], owner, contracts.imports_for(owner)) if len(declared) == 1 else None
        symbol = owner.imports.get(symbol.name)
    return None


def is_record(record: DeclaredRecord, contracts: DeclaredContracts) -> bool:
    return any(
        is_dataclass(decorator, record.imports) for decorator in record.declaration.decorator_list
    ) or contracts.project.class_inherits_from(record.owner, record.declaration.name, MODEL_BASES | NAMED_TUPLES)


def is_dataclass(decorator: ast.expr, imports: ImportIndex) -> bool:
    target = decorator.func if isinstance(decorator, ast.Call) else decorator
    return imports.resolved_qualified_name(target) in {"dataclasses.dataclass", "pydantic.dataclasses.dataclass"}
