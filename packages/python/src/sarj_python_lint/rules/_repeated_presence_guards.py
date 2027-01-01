import ast
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from sarj_python_lint.rules._ast_index import nodes, walk as walk_ast
from sarj_python_lint.rules._ast_names import is_none
from sarj_python_lint.rules._binding_inventory import scope_binding_names
from sarj_python_lint.rules._declared_contracts import SETTINGS_BASES
from sarj_python_lint.rules._docstrings import without_docstring
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence

    from sarj_python_lint.rules._declared_contracts import DeclaredContracts
    from sarj_python_lint.rules._project_index import SourceUnit, SymbolRef


type _Function = ast.FunctionDef | ast.AsyncFunctionDef

_CALLER_ERRORS: Final = frozenset({"AssertionError", "LookupError", "RuntimeError", "TypeError", "ValueError"})
_MAX_REEXPORTS: Final = 8
_PROPERTIES: Final = frozenset({"cached_property", "property"})


@dataclass(frozen=True, slots=True)
class PresenceGuard:
    node: ast.expr
    field: str
    record: str
    accessor: str | None


@dataclass(frozen=True, slots=True)
class _Rejection:
    node: ast.expr
    parameter: ast.arg
    field: str


@dataclass(frozen=True, slots=True)
class _Owner:
    symbol: SymbolRef
    accessor: str | None


def repeated_presence_guards(function: _Function, contracts: DeclaredContracts) -> Iterator[PresenceGuard]:
    if (unit := contracts.unit) is None:
        return
    for rejection in _rejections(function, contracts, unit):
        owner = _nullable_owner(rejection, contracts, unit)
        if owner is not None and (
            owner.accessor is not None or _rejected_elsewhere(function, rejection.field, owner.symbol, contracts)
        ):
            yield PresenceGuard(rejection.node, rejection.field, owner.symbol.name, owner.accessor)


def _rejections(function: _Function, contracts: DeclaredContracts, unit: SourceUnit) -> Iterator[_Rejection]:
    arguments = function.args
    parameters = {
        item.arg: item
        for item in (*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs)
        if item.annotation is not None
    }
    body = without_docstring(function.body)
    rejected = [_rejecting_terms(statement, contracts, unit) for statement in body]
    while rejected and not rejected[-1]:
        rejected.pop()
    for statement, terms in zip(body, rejected, strict=False):
        yield from _parameter_rejections(terms, parameters)
        if _may_return(statement):
            return
        for name in scope_binding_names(statement):
            parameters.pop(name, None)


def _parameter_rejections(terms: Sequence[ast.expr], parameters: Mapping[str, ast.arg]) -> Iterator[_Rejection]:
    for term in terms:
        match term:
            case ast.Compare(left=ast.Attribute(value=ast.Name(id=name), attr=field)) if name in parameters:
                yield _Rejection(term, parameters[name], field)
            case _:
                pass


def _may_return(statement: ast.stmt) -> bool:
    return any(isinstance(node, ast.Return) for node in walk_ast(statement))


def _rejecting_terms(statement: ast.stmt, contracts: DeclaredContracts, unit: SourceUnit) -> list[ast.expr]:
    match statement:
        case ast.If(test=test, body=[*_, ast.Raise(exc=ast.expr() as error)]) if _caller_error(error, contracts, unit):
            return _none_terms(test, ast.Or, ast.Is)
        case ast.Assert(test=test):
            return _none_terms(test, ast.And, ast.IsNot)
        case _:
            return []


def _caller_error(error: ast.expr, contracts: DeclaredContracts, unit: SourceUnit) -> bool:
    match error.func if isinstance(error, ast.Call) else error:
        case ast.Name(id=name) if name in _CALLER_ERRORS:
            return contracts.imports_for(unit).builtin_is_unshadowed(name)
        case _:
            return False


def _none_terms(test: ast.expr, joined_by: type[ast.boolop], operator: type[ast.cmpop]) -> list[ast.expr]:
    terms = test.values if isinstance(test, ast.BoolOp) and isinstance(test.op, joined_by) else [test]
    return [
        term
        for term in terms
        if isinstance(term, ast.Compare)
        and len(term.ops) == 1
        and isinstance(term.ops[0], operator)
        and is_none(term.comparators[0])
    ]


def _nullable_owner(rejection: _Rejection, contracts: DeclaredContracts, unit: SourceUnit) -> _Owner | None:
    symbol = _annotated_class(rejection.parameter, contracts, unit)
    provider = contracts.project.source_unit(symbol.module) if symbol is not None else None
    if symbol is None or provider is None or provider.tree is None:
        return None
    declarations = [item for item in provider.tree.body if isinstance(item, ast.ClassDef) and item.name == symbol.name]
    if len(declarations) != 1 or contracts.project.class_inherits_from(provider, symbol.name, SETTINGS_BASES):
        return None
    semantics = contracts.semantics_for(provider)
    nullable = any(
        is_none(member)
        for statement in declarations[0].body
        if isinstance(statement, ast.AnnAssign)
        and isinstance(statement.target, ast.Name)
        and statement.target.id == rejection.field
        for member in semantics.transparent_members(statement.annotation)
    )
    if not nullable:
        return None
    return _Owner(symbol, _accessor(declarations[0], rejection.field, contracts, provider))


def _accessor(record: ast.ClassDef, field: str, contracts: DeclaredContracts, unit: SourceUnit) -> str | None:
    return next(
        (
            method.name
            for method in record.body
            if isinstance(method, ast.FunctionDef)
            and all(isinstance(item, ast.Name) and item.id in _PROPERTIES for item in method.decorator_list)
            and _only_requires(method, field, contracts, unit)
        ),
        None,
    )


def _only_requires(method: ast.FunctionDef, field: str, contracts: DeclaredContracts, unit: SourceUnit) -> bool:
    match method.args, without_docstring(method.body):
        case (
            ast.arguments(posonlyargs=[], args=[ast.arg(arg=receiver)], vararg=None, kwonlyargs=[], kwarg=None),
            [
                ast.If(test=ast.Compare(left=tested) as test, orelse=[])
                | ast.Assert(test=ast.Compare(left=tested) as test) as guard,
                ast.Return(value=ast.expr() as value),
            ],
        ):
            return (
                _reads(tested, receiver, field)
                and _reads(value, receiver, field)
                and _rejecting_terms(guard, contracts, unit) == [test]
            )
        case _:
            return False


def _reads(expression: ast.expr, receiver: str, field: str) -> bool:
    match expression:
        case ast.Attribute(value=ast.Name(id=name), attr=attribute):
            return name == receiver and attribute == field
        case _:
            return False


def _annotated_class(parameter: ast.arg, contracts: DeclaredContracts, unit: SourceUnit) -> SymbolRef | None:
    members = [
        member
        for member in contracts.semantics_for(unit).transparent_members(parameter.annotation)
        if not is_none(member)
    ]
    symbol = contracts.project.resolve(unit, members[0]) if len(members) == 1 else None
    for _ in range(_MAX_REEXPORTS):
        provider = contracts.project.source_unit(symbol.module) if symbol is not None else None
        if symbol is None or provider is None or (origin := provider.imports.get(symbol.name)) is None:
            break
        symbol = origin
    return symbol


def _rejected_elsewhere(function: _Function, field: str, record: SymbolRef, contracts: DeclaredContracts) -> bool:
    return any(
        other is not function and _rejects(other, field, record, contracts, unit)
        for unit in contracts.project.source_units
        if not (is_test_path(unit.path) or is_test_support_path(unit.path))
        and contracts.project.unit_may_contain_all(unit, (record.name, field))
        and unit.tree is not None
        and not contracts.project.is_generated_unit(unit)
        for other in nodes(unit.tree, ast.FunctionDef, ast.AsyncFunctionDef)
    )


def _rejects(
    function: _Function, field: str, record: SymbolRef, contracts: DeclaredContracts, unit: SourceUnit
) -> bool:
    return any(
        rejection.field == field and _annotated_class(rejection.parameter, contracts, unit) == record
        for rejection in _rejections(function, contracts, unit)
    )
