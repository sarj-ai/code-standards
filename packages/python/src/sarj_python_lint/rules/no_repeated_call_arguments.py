import ast
from typing import TYPE_CHECKING, Final, NamedTuple, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._ast_index import children, walk
from sarj_python_lint.rules._ast_names import argument_names
from sarj_python_lint.rules._repeated_statements import is_reusable_module


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping

    from sarj_python_lint._file_context import PythonFileContext


_MIN_READ_VALUES: Final = 4
_MIN_LONG_VALUES: Final = 3
_MIN_LONG_VALUES_PARTS: Final = 12
_COPIED: Final = """\
class LoanDesk:
    def renew(self, loan, reader):
        return Receipt(loan.id, reader.email, loan.due_on, self.branch.name)

    def close(self, loan, reader):
        loan.close()
        return Receipt(loan.id, reader.email, loan.due_on, self.branch.name)
"""
_SHARED: Final = """\
class LoanDesk:
    def renew(self, loan, reader):
        return self._receipt(loan, reader)

    def close(self, loan, reader):
        loan.close()
        return self._receipt(loan, reader)

    def _receipt(self, loan, reader):
        return Receipt(loan.id, reader.email, loan.due_on, self.branch.name)
"""


type _Function = ast.FunctionDef | ast.AsyncFunctionDef


class _Scope(NamedTuple):
    function: _Function
    owner: ast.ClassDef | None
    receiver: str | None
    bound: frozenset[str]
    annotations: Mapping[str, str]


class _Call(NamedTuple):
    node: ast.Call
    scope: _Scope
    values: int


class _Copy(NamedTuple):
    first: _Call
    call: _Call


@final
class NoRepeatedCallArguments(Rule):
    id = "no-repeated-call-arguments"
    code = "SARJ843"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Two functions of a file make the same call with the same four values they read, or three long ones.",
        rationale=(
            "A call that reads many values to build one object, or to start one step, is a decision about which values "
            "belong together. When two functions write it out, a value added to one is easily missed in the other, and "
            "nothing fails when the new argument has a default."
        ),
        remediation=(
            "Move the call to one function that both use, or pass the object the values come from. Suppress the finding "
            "when the two calls are meant to change apart."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "The callee and every argument must be written the same way, in the same order, in two functions or "
                "methods of one file. Calls repeated inside one function, or in two files, are not reported."
            ),
            (
                "Only different arguments that read or compute something from the function's own names count towards "
                "the four, such as `loan.id`. Plain names, literals and constants do not."
            ),
            (
                "Three such arguments are enough only when they are long: 12 or more names, attribute reads, calls and "
                "other expressions together. `loan.id` has two."
            ),
            (
                "A call that uses `self`, `cls` or `super()` is compared only within its class, and a parameter "
                "whose attributes it reads must not be annotated with two different types."
            ),
            "The synchronous and asynchronous versions of one function are reported like any other two functions.",
            "Calls with `*args`, and tests, scripts, migrations and generated files, are not checked.",
        ),
        examples={
            "repeats-the-call": RuleExample(
                title="Two methods build the same receipt",
                outcome=ExampleOutcome.MATCH,
                files={"app/loans.py": _COPIED},
                focus_path="app/loans.py",
                expected_count=1,
                public=True,
            ),
            "shares-the-call": RuleExample(
                title="One method builds the receipt for both",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/loans.py": _SHARED},
                focus_path="app/loans.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.tree is None or context.generated or not is_reusable_module(context.path):
            return []
        return [
            Diagnostic(
                context.path,
                call.node.lineno,
                call.node.col_offset + 1,
                self.code,
                (
                    f"`{call.scope.function.name}` repeats the whole `{ast.unparse(call.node.func)}(...)` call that "
                    f"`{first.scope.function.name}` makes on line {first.node.lineno}, reading the same "
                    f"{call.values} values; write it once, in a function both use."
                ),
                severity=Severity.WARNING,
            )
            for first, call in _repeated(context.tree)
        ]


def _repeated(tree: ast.Module) -> Iterator[_Copy]:
    copies = _copies(tree)
    reported: set[tuple[int, int]] = set()
    pending: list[ast.AST] = [tree]
    while pending:
        node = pending.pop()
        if (copy := copies.get(id(node))) is None:
            pending.extend(reversed(children(node)))
            continue
        first, call = copy
        place = (id(call.scope.function), id(first.node))
        if first.scope.function.lineno < call.scope.function.lineno and place not in reported:
            reported.add(place)
            yield copy


def _copies(tree: ast.Module) -> dict[int, _Copy]:
    alike: dict[str, list[_Call]] = {}
    for call in _wide_calls(tree):
        alike.setdefault(_key(call), []).append(call)
    return {
        id(call.node): _Copy(first, call)
        for calls in alike.values()
        for call in calls
        if (first := next((other for other in calls if _is_copy(call, other)), None)) is not None
    }


def _wide_calls(tree: ast.Module) -> Iterator[_Call]:
    for scope in _scopes(tree):
        for statement in scope.function.body:
            for node in walk(statement):
                if isinstance(node, ast.Call) and (call := _wide_call(node, scope)) is not None:
                    yield call


def _is_copy(call: _Call, other: _Call) -> bool:
    return other.scope.function is not call.scope.function and _same_types(call, other)


def _same_types(call: _Call, other: _Call) -> bool:
    here, there = call.scope.annotations, other.scope.annotations
    read = frozenset(
        name for value in _arguments(call.node) for name in _names(value) if not isinstance(value, ast.Name)
    )
    return all(here[name] == there[name] for name in read & here.keys() & there.keys())


def _arguments(node: ast.Call) -> list[ast.expr]:
    return [*node.args, *(keyword.value for keyword in node.keywords)]


def _scopes(tree: ast.Module) -> Iterator[_Scope]:
    pending: list[tuple[ast.AST, ast.ClassDef | None]] = [(tree, None)]
    while pending:
        node, owner = pending.pop()
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            yield _scope(node, owner)
            continue
        inside = node if isinstance(node, ast.ClassDef) else owner
        pending.extend((child, inside) for child in reversed(children(node)))


def _scope(function: _Function, owner: ast.ClassDef | None) -> _Scope:
    arguments = function.args
    positional = (*arguments.posonlyargs, *arguments.args)
    static = any(isinstance(item, ast.Name) and item.id == "staticmethod" for item in function.decorator_list)
    stored = {node.id for node in walk(function) if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store)}
    return _Scope(
        function,
        owner,
        positional[0].arg if owner is not None and positional and not static else None,
        frozenset(argument_names(arguments) | stored),
        {
            argument.arg: ast.dump(argument.annotation)
            for argument in (*positional, *arguments.kwonlyargs)
            if argument.annotation is not None
        },
    )


def _wide_call(node: ast.Call, scope: _Scope) -> _Call | None:
    if len(node.args) + len(node.keywords) < _MIN_LONG_VALUES or any(
        isinstance(argument, ast.Starred) for argument in node.args
    ):
        return None
    values = {
        ast.dump(value): value
        for value in _arguments(node)
        if not isinstance(value, ast.Name | ast.Constant) and not scope.bound.isdisjoint(_names(value))
    }
    enough = len(values) >= _MIN_READ_VALUES or (
        len(values) >= _MIN_LONG_VALUES and sum(map(_parts, values.values())) >= _MIN_LONG_VALUES_PARTS
    )
    return _Call(node, scope, len(values)) if enough else None


def _parts(value: ast.expr) -> int:
    return sum(isinstance(node, ast.expr) for node in walk(value))


def _key(call: _Call) -> str:
    names = _names(call.node)
    scope = call.scope
    owner = id(scope.owner) if scope.receiver in names or "super" in names else None
    return f"{owner} {ast.dump(call.node)}"


def _names(node: ast.AST) -> frozenset[str]:
    return frozenset(inner.id for inner in walk(node) if isinstance(inner, ast.Name))
