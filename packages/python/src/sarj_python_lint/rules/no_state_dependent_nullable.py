from __future__ import annotations

import ast
from typing import TYPE_CHECKING, NamedTuple, final, override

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
from sarj_python_lint.rules._declared_contracts import DeclaredContracts
from sarj_python_lint.rules._enum_declarations import class_enum_members, stdlib_enum_base
from sarj_python_lint.rules._paths import is_test_path


if TYPE_CHECKING:
    from collections.abc import Iterator

    from sarj_python_lint._file_context import PythonFileContext


_PYDANTIC = frozenset({"pydantic", "pydantic.functional_validators", "pydantic.class_validators", "pydantic.v1"})
_ENUM_BASES = frozenset({"Enum", "StrEnum", "IntEnum"})
_SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)
_ENUM = "from enum import StrEnum\n\nclass Status(StrEnum):\n    PENDING = 'pending'\n    READY = 'ready'\n\n"
_ROW = "from dataclasses import dataclass\n\n@dataclass(frozen=True)\nclass Report:\n    status: Status\n    url: str | None\n\n"
_MATCH = (
    _ENUM + _ROW + "def link(report: Report) -> str:\n    if report.status is not Status.READY or report.url is None:\n"
    "        raise ValueError('not ready')\n    return report.url\n"
)
_NO_MATCH = (
    _ENUM + "from dataclasses import dataclass\n\n@dataclass(frozen=True)\nclass Pending:\n    pass\n\n"
    "@dataclass(frozen=True)\nclass Ready:\n    url: str\n\n"
    "def link(report: Pending | Ready) -> str:\n    match report:\n        case Ready(url=url):\n            return url\n"
    "        case Pending():\n            raise ValueError('not ready')\n"
)


class _State(NamedTuple):
    receiver: str
    field: str
    members: str


class _Read(NamedTuple):
    receiver: str
    field: str


class _Guard(NamedTuple):
    node: ast.expr
    receiver: str
    field: str
    state: str
    members: str


@final
class NoStateDependentNullable(ProjectRule):
    id = "no-state-dependent-nullable"
    code = "SARJ796"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Give a field that exists only in some states its own state type.",
        rationale="Code that branches on a status enum and then raises when a sibling field is None shows that the field is required in that state. The nullable annotation hides that rule from the type checker, so every reader repeats the check or forgets it.",
        remediation="Model one type per state and put the field, non-nullable, only on the states that have it: frozen dataclasses joined by a union for in-process state, Pydantic models joined by `Field(discriminator=...)` for validated rows, built once where the row is read. A write input that must be in one state gets its own input type.",
        category=RuleCategory.ARCHITECTURE,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "The guard compares `receiver.state` with `is`, `is not`, `==`, `!=`, `in` or `not in` against members of one first-party enum with a direct standard enum base, resolved through imports. The receiver is a name or an attribute chain on a name, compared by its spelling, and must not be rebound inside the guarded block.",
            "Four shapes are reported: one `if` whose `or` chain combines a negative state test with `receiver.field is None` and whose body ends in `raise`; one `if` whose `and` chain combines a positive state test with that None test; and, inside a positive `if` or a `match` case on the state, an `if receiver.field is None` that ends in `raise` or an `assert receiver.field is not None`.",
            "A None check that returns, continues or falls back to a default is not reported, because a filter cannot be told apart from a broken invariant. Guards in another function, Pydantic validator methods, tests and generated files are skipped.",
        ),
        examples={
            "status-guarded-none-check": RuleExample(
                scenario="state-dependent-field",
                title="A reader raises when the ready report has no URL",
                outcome=ExampleOutcome.MATCH,
                files={"app/reports.py": _MATCH},
                focus_path="app/reports.py",
                expected_count=1,
                public=True,
            ),
            "state-variants": RuleExample(
                scenario="state-dependent-field",
                title="Only the ready variant has a URL",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/reports.py": _NO_MATCH},
                focus_path="app/reports.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.tree is None or context.generated or is_test_path(context.path):
            return []
        contracts = DeclaredContracts(context)
        found: dict[ast.expr, _Guard] = {}
        for function in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef):
            if not any(
                context.imports.resolved_symbol(_callee(item), sources=_PYDANTIC) for item in function.decorator_list
            ):
                for guard in _checks(function.body, contracts):
                    found.setdefault(guard.node, guard)
        return [
            Diagnostic(
                context.path,
                guard.node.lineno,
                guard.node.col_offset + 1,
                self.code,
                f"`{guard.receiver}.{guard.field}` is required when `{guard.receiver}.{guard.state}` is "
                f"{guard.members}, but its type allows None. Give each state its own type with `{guard.field}` "
                "required where it exists: frozen dataclasses for in-process state, Pydantic variants with "
                "`Field(discriminator=...)` for rows, or a dedicated input type for a write.",
                severity=Severity.WARNING,
            )
            for guard in sorted(found.values(), key=lambda item: (item.node.lineno, item.node.col_offset))
            if not context.suppressions.is_suppressed(guard.node.lineno, self.code)
        ]


def _callee(decorator: ast.expr) -> ast.expr:
    match decorator:
        case ast.Call(func=func):
            return func
        case _:
            return decorator


def _checks(body: list[ast.stmt], contracts: DeclaredContracts) -> Iterator[_Guard]:
    for statement in _statements(body):
        match statement:
            case ast.If(test=test, body=inner):
                yield from _chain(statement, contracts)
                for term in _terms(test, ast.And):
                    if (state := _state_test(term, contracts, positive=True)) and not _rebinds(inner, state.receiver):
                        yield from _presence(inner, state)
            case ast.Match(subject=ast.Attribute(value=receiver, attr=field), cases=cases) if _receiver(receiver):
                yield from _match_checks(ast.unparse(receiver), field, cases, contracts)
            case _:
                pass


def _match_checks(
    receiver: str, field: str, cases: list[ast.match_case], contracts: DeclaredContracts
) -> Iterator[_Guard]:
    for case in cases:
        members = _enum_patterns(case.pattern, contracts)
        if members and not _rebinds(case.body, receiver):
            yield from _presence(case.body, _State(receiver, field, members))


def _chain(statement: ast.If, contracts: DeclaredContracts) -> Iterator[_Guard]:
    if not _raises(statement.body):
        return
    for operator, positive in ((ast.Or, False), (ast.And, True)):
        terms = _terms(statement.test, operator)
        states = [state for term in terms if (state := _state_test(term, contracts, positive=positive))]
        for state in states if len(terms) > 1 else ():
            yield from _sibling_checks(terms, state, is_none=True)


def _presence(body: list[ast.stmt], state: _State) -> Iterator[_Guard]:
    for statement in _statements(body):
        match statement:
            case ast.If(test=test, body=inner) if _raises(inner):
                yield from _sibling_checks(_terms(test, ast.Or), state, is_none=True)
            case ast.Assert(test=test):
                yield from _sibling_checks(_terms(test, ast.And), state, is_none=False)
            case _:
                pass


def _sibling_checks(tests: list[ast.expr], state: _State, *, is_none: bool) -> Iterator[_Guard]:
    for test in tests:
        read = _none_test(test, is_none=is_none)
        if read is not None and read.receiver == state.receiver and read.field != state.field:
            yield _Guard(test, state.receiver, read.field, state.field, state.members)


def _statements(body: list[ast.stmt]) -> Iterator[ast.stmt]:
    for statement in body:
        if isinstance(statement, _SCOPES):
            continue
        yield statement
        yield from _statements(_children(statement))


def _children(statement: ast.stmt) -> list[ast.stmt]:
    match statement:
        case (
            ast.If(body=body, orelse=orelse)
            | ast.For(body=body, orelse=orelse)
            | ast.AsyncFor(body=body, orelse=orelse)
            | ast.While(body=body, orelse=orelse)
        ):
            return body + orelse
        case ast.With(body=body) | ast.AsyncWith(body=body):
            return body
        case (
            ast.Try(body=body, handlers=handlers, orelse=orelse, finalbody=final)
            | ast.TryStar(body=body, handlers=handlers, orelse=orelse, finalbody=final)
        ):
            return body + [item for handler in handlers for item in handler.body] + orelse + final
        case ast.Match(cases=cases):
            return [item for case in cases for item in case.body]
        case _:
            return []


def _terms(test: ast.expr, operator: type[ast.boolop]) -> list[ast.expr]:
    match test:
        case ast.BoolOp(op=op, values=values) if isinstance(op, operator):
            return list(values)
        case _:
            return [test]


def _raises(body: list[ast.stmt]) -> bool:
    return bool(body) and isinstance(body[-1], ast.Raise)


def _receiver(node: ast.expr) -> bool:
    while isinstance(node, ast.Attribute):
        node = node.value
    return isinstance(node, ast.Name)


def _rebinds(body: list[ast.stmt], receiver: str) -> bool:
    root = receiver.split(".", 1)[0]
    return any(
        isinstance(node, ast.Name) and node.id == root and isinstance(node.ctx, ast.Store)
        for statement in body
        for node in ast.walk(statement)
    )


def _state_test(node: ast.expr, contracts: DeclaredContracts, *, positive: bool) -> _State | None:
    match node:
        case ast.Compare(left=ast.Attribute(value=receiver, attr=field), ops=[operator], comparators=[right]) if (
            _receiver(receiver)
        ):
            pass
        case _:
            return None
    match operator, right:
        case (ast.In(), ast.Set(elts=members) | ast.Tuple(elts=members)) if positive and members:
            pass
        case (ast.NotIn(), ast.Set(elts=members) | ast.Tuple(elts=members)) if not positive and members:
            pass
        case (ast.Is() | ast.Eq(), _) if positive:
            members = [right]
        case (ast.IsNot() | ast.NotEq(), _) if not positive:
            members = [right]
        case _:
            return None
    if not all(_enum_member(member, contracts) for member in members):
        return None
    return _State(ast.unparse(receiver), field, _spelled(members))


def _none_test(node: ast.expr, *, is_none: bool) -> _Read | None:
    match node:
        case ast.Compare(left=left, ops=[ast.Is() | ast.IsNot() as operator], comparators=[ast.Constant(value=None)]):
            pass
        case _:
            return None
    if isinstance(operator, ast.Is) is not is_none:
        return None
    match left:
        case (
            ast.NamedExpr(value=ast.Attribute(value=receiver, attr=field)) | ast.Attribute(value=receiver, attr=field)
        ) if _receiver(receiver):
            return _Read(ast.unparse(receiver), field)
        case _:
            return None


def _enum_patterns(pattern: ast.pattern, contracts: DeclaredContracts) -> str | None:
    match pattern:
        case ast.MatchOr(patterns=patterns):
            pass
        case _:
            patterns = [pattern]
    values = [item.value for item in patterns if isinstance(item, ast.MatchValue)]
    if len(values) != len(patterns) or not all(_enum_member(value, contracts) for value in values):
        return None
    return _spelled(values)


def _spelled(members: list[ast.expr]) -> str:
    return " or ".join(f"`{ast.unparse(member)}`" for member in members)


def _enum_member(node: ast.expr, contracts: DeclaredContracts) -> bool:
    match node:
        case ast.Attribute(value=ast.Name() | ast.Attribute() as owner, attr=member):
            pass
        case _:
            return False
    declared = contracts.class_type(owner)
    if declared is None or len(declared.declaration.bases) != 1:
        return False
    base = stdlib_enum_base(declared.declaration.bases[0], contracts.imports_for(declared.unit))
    return base in _ENUM_BASES and member in class_enum_members(declared.declaration)
