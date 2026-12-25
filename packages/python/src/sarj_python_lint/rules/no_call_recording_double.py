from __future__ import annotations

import ast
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
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules.no_recording_store import sql_store


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._project_index import ProjectIndexSet, SymbolRef


_RECORDERS = frozenset({"append", "extend"})
_COLLECTIONS = frozenset({"dict", "frozenset", "list", "set", "tuple"})
_CONTRACT = (
    "from abc import ABC, abstractmethod\n\n\nclass Notifier(ABC):\n"
    "    @abstractmethod\n    async def send(self, text: str) -> bool: ...\n"
)
_BAD = (
    "from app.notifier import Notifier\n\n\nclass RecordingNotifier(Notifier):\n"
    "    def __init__(self) -> None:\n        self.sent: list[str] = []\n\n"
    "    async def send(self, text: str) -> bool:\n        self.sent.append(text)\n        return True\n"
)
_GOOD = (
    "from unittest.mock import create_autospec\n\nfrom app.notifier import Notifier\n\n\n"
    "async def test_send(make_service) -> None:\n"
    "    notifier = create_autospec(Notifier, instance=True, spec_set=True)\n"
    "    notifier.send.return_value = True\n    await make_service(notifier).run()\n"
    "    notifier.send.assert_awaited_once_with('done')\n"
)


@final
class NoCallRecordingDouble(ProjectRule):
    id = "no-call-recording-double"
    code = "SARJ754"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Replace a test double that only records calls by a spec-checked mock.",
        rationale=(
            "A class whose methods only append their arguments to a list and return a fixed value re-implements "
            "what unittest.mock already records, without checking signatures, and has to change whenever the "
            "contract does."
        ),
        remediation=(
            "Use `create_autospec(Contract, instance=True, spec_set=True)`, set `return_value` where the test needs a "
            "result, and assert with `assert_awaited_once_with` or `call_args_list`. Delete the class."
        ),
        category=RuleCategory.TESTING,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Checks test classes with one base that resolves through the project index to a first-party class. "
                "At least one other method must record a call into an attribute __init__ assigned: append or extend a "
                "list with values that do not read self or call a function without its arguments, add 1 to an int counter, or assign a value built only from its "
                "arguments to an attribute no method reads. Every method other than __init__ may contain only a docstring, those records, pass, a "
                "raise of NotImplementedError and a return of a name, an attribute of self or a fixed value: a constant, "
                "an enum member, or a literal collection or constructor call built only from fixed values."
            ),
            (
                "Subclasses that override a private method of a concrete implementation, subclasses that call "
                "super().__init__() and inherit an implemented method, and subclasses of a Psql* or "
                "Postgres* store, keep real behavior and are skipped. `await asyncio.sleep(0)` counts as no behavior. Doubles that branch, await, compute results, keep dictionaries or delegate to another object hold "
                "behavior a mock would have to be configured with and are not reported. SARJ544 owns doubles of "
                "contracts with a PostgreSQL implementation. No autofix."
            ),
        ),
        examples={
            "call-recorder": RuleExample(
                title="A test class records calls to a contract",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/__init__.py": '"""Application."""\n',
                    "app/notifier.py": _CONTRACT,
                    "tests/__init__.py": '"""Tests."""\n',
                    "tests/recording.py": _BAD,
                },
                focus_path="tests/recording.py",
                expected_count=1,
                public=True,
            ),
            "autospec": RuleExample(
                title="The test asserts calls on a spec-checked mock",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/__init__.py": '"""Application."""\n',
                    "app/notifier.py": _CONTRACT,
                    "tests/__init__.py": '"""Tests."""\n',
                    "tests/test_notifier.py": _GOOD,
                },
                focus_path="tests/test_notifier.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        indexes = self.project_indexes
        if indexes is None or context.generated or context.tree is None or not is_test_path(context.path):
            return []
        unit = indexes.unit(context.path)
        if unit is None:
            return []
        diagnostics: list[Diagnostic] = []
        for node in context.nodes(ast.ClassDef):
            if len(node.bases) != 1 or not _records_only(node):
                continue
            contract = indexes.class_for(unit, node.bases[0])
            if (
                contract is None
                or contract.symbol.name.startswith(("Psql", "Postgres"))
                or sql_store(indexes, unit, node.bases[0]) is not None
                or _keeps_inherited_behavior(node, contract.symbol, indexes)
                or context.suppressions.is_suppressed(node.lineno, self.code)
            ):
                continue
            diagnostics.append(
                Diagnostic(
                    path=context.path,
                    line=node.lineno,
                    col=node.col_offset + 1,
                    code=self.code,
                    severity=Severity.ERROR,
                    message=(
                        f"`{node.name}` only records calls to `{contract.symbol.name}`; use "
                        f"create_autospec({contract.symbol.name}, instance=True, spec_set=True) and assert on its calls."
                    ),
                )
            )
        return diagnostics


@dataclass(frozen=True, slots=True)
class _Fields:
    lists: frozenset[str]
    counters: frozenset[str]
    slots: frozenset[str]


def _records_only(node: ast.ClassDef) -> bool:
    methods = [item for item in node.body if isinstance(item, ast.FunctionDef | ast.AsyncFunctionDef)]
    init = next((method for method in methods if method.name == "__init__"), None)
    others = [method for method in methods if method is not init]
    if init is None or not others:
        return False
    fields = _fields(init, others)
    return all(_recorder_method(method, fields) for method in others) and any(
        _records(statement, fields, _parameters(method)) for method in others for statement in _body(method)
    )


def _fields(
    init: ast.FunctionDef | ast.AsyncFunctionDef, others: list[ast.FunctionDef | ast.AsyncFunctionDef]
) -> _Fields:
    values = {
        name: statement.value
        for statement in init.body
        if isinstance(statement, ast.Assign | ast.AnnAssign)
        and statement.value is not None
        and (name := _self_name(statement)) is not None
    }
    read = {
        node.attr
        for method in others
        for node in walk_ast(method)
        if isinstance(node, ast.Attribute)
        and isinstance(node.ctx, ast.Load)
        and isinstance(node.value, ast.Name)
        and node.value.id == "self"
    }
    return _Fields(
        lists=frozenset(name for name, value in values.items() if _list_value(value)),
        counters=frozenset(
            name for name, value in values.items() if isinstance(value, ast.Constant) and type(value.value) is int
        ),
        slots=frozenset(values.keys() - read),
    )


def _recorder_method(method: ast.FunctionDef | ast.AsyncFunctionDef, fields: _Fields) -> bool:
    private = method.name.startswith("_") and not method.name.startswith("__")
    parameters = _parameters(method)
    return (
        not private
        and _override_only(method)
        and all(_inert(statement, fields, parameters) for statement in _body(method))
    )


def _parameters(method: ast.FunctionDef | ast.AsyncFunctionDef) -> frozenset[str]:
    arguments = method.args
    named = (*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs, arguments.vararg, arguments.kwarg)
    return frozenset(argument.arg for argument in named if argument is not None) - {"self"}


def _override_only(method: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    return all(
        isinstance(decorator, ast.Name | ast.Attribute)
        and (decorator.id if isinstance(decorator, ast.Name) else decorator.attr) == "override"
        for decorator in method.decorator_list
    )


def _body(method: ast.FunctionDef | ast.AsyncFunctionDef) -> list[ast.stmt]:
    match method.body:
        case [ast.Expr(value=ast.Constant(value=str())), *rest]:
            body = rest
        case body:
            pass
    return [statement for statement in body if not _yields_to_event_loop(statement)]


def _yields_to_event_loop(statement: ast.stmt) -> bool:
    match statement:
        case ast.Expr(
            value=ast.Await(
                value=ast.Call(
                    func=ast.Attribute(value=ast.Name(id="asyncio"), attr="sleep"),
                    args=[ast.Constant(value=0)],
                    keywords=[],
                )
            )
        ):
            return True
        case _:
            return False


def _keeps_inherited_behavior(node: ast.ClassDef, contract: SymbolRef, indexes: ProjectIndexSet) -> bool:
    calls_super_init = any(
        isinstance(call, ast.Attribute)
        and call.attr == "__init__"
        and isinstance(call.value, ast.Call)
        and isinstance(call.value.func, ast.Name)
        and call.value.func.id == "super"
        for call in walk_ast(node)
    )
    overridden = {item.name for item in node.body if isinstance(item, ast.FunctionDef | ast.AsyncFunctionDef)}
    return calls_super_init and any(
        method.name not in overridden and _implemented(method)
        for symbol in (contract, *indexes.ancestors(contract))
        for method in _methods(symbol, indexes)
    )


def _methods(symbol: SymbolRef, indexes: ProjectIndexSet) -> list[ast.FunctionDef | ast.AsyncFunctionDef]:
    unit = indexes.source_unit(symbol.module)
    return [
        item
        for node in (unit.tree.body if unit is not None and unit.tree is not None else ())
        if isinstance(node, ast.ClassDef) and node.name == symbol.name
        for item in node.body
        if isinstance(item, ast.FunctionDef | ast.AsyncFunctionDef)
    ]


def _implemented(method: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    abstract = any(
        isinstance(name, ast.Name | ast.Attribute)
        and (name.id if isinstance(name, ast.Name) else name.attr) == "abstractmethod"
        for name in method.decorator_list
    )
    return not abstract and not all(
        isinstance(statement, ast.Pass)
        or (isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Constant))
        for statement in method.body
    )


def _self_name(statement: ast.Assign | ast.AnnAssign) -> str | None:
    match statement:
        case (
            ast.Assign(targets=[ast.Attribute(value=ast.Name(id="self"), attr=name)])
            | ast.AnnAssign(target=ast.Attribute(value=ast.Name(id="self"), attr=name))
        ):
            return name
        case _:
            return None


def _list_value(value: ast.expr) -> bool:
    return isinstance(value, ast.List) or (
        isinstance(value, ast.Call) and isinstance(value.func, ast.Name) and value.func.id == "list"
    )


def _records(statement: ast.stmt, fields: _Fields, parameters: frozenset[str]) -> bool:
    match statement:
        case ast.Expr(
            value=ast.Call(
                func=ast.Attribute(value=ast.Attribute(value=ast.Name(id="self"), attr=name), attr=method), args=args
            )
        ):
            return (
                name in fields.lists
                and method in _RECORDERS
                and not any(_reads_self(arg) or _reads_ambient_state(arg, parameters) for arg in args)
            )
        case ast.AugAssign(
            target=ast.Attribute(value=ast.Name(id="self"), attr=name), op=ast.Add(), value=ast.Constant(value=1)
        ):
            return name in fields.counters
        case ast.Assign(targets=[ast.Attribute(value=ast.Name(id="self"), attr=name)], value=value):
            return (
                name in fields.slots
                and _arguments_only(value, parameters)
                and not _reads_ambient_state(value, parameters)
            )
        case _:
            return False


def _reads_self(value: ast.expr) -> bool:
    return any(isinstance(node, ast.Name) and node.id == "self" for node in walk_ast(value))


def _reads_ambient_state(value: ast.expr, parameters: frozenset[str]) -> bool:
    names = [node for node in walk_ast(value) if isinstance(node, ast.Name)]
    known = parameters | {name.id for name in names if isinstance(name.ctx, ast.Store)}
    return any(
        isinstance(call, ast.Call)
        and not _builds_value(call.func)
        and not any(isinstance(node, ast.Name) and node.id in known for node in walk_ast(call))
        for call in walk_ast(value)
    )


def _builds_value(callee: ast.expr) -> bool:
    match callee:
        case ast.Name(id=name) | ast.Attribute(attr=name):
            return _class_name(name) or name in _COLLECTIONS
        case _:
            return False


def _arguments_only(value: ast.expr, parameters: frozenset[str]) -> bool:
    callees = {node.func for node in walk_ast(value) if isinstance(node, ast.Call)}
    names = [node.id for node in walk_ast(value) if isinstance(node, ast.Name) and node not in callees]
    return bool(names) and all(name in parameters for name in names)


def _inert(statement: ast.stmt, fields: _Fields, parameters: frozenset[str]) -> bool:
    match statement:
        case (
            ast.Pass()
            | ast.Return(value=None | ast.Name() | ast.Attribute(value=ast.Name(id="self")))
            | ast.Raise(exc=ast.Name(id="NotImplementedError") | ast.Call(func=ast.Name(id="NotImplementedError")))
        ):
            return True
        case ast.Return(value=ast.expr() as value):
            return _fixed(value, fields, parameters)
        case _:
            return _records(statement, fields, parameters)


def _fixed(value: ast.expr, fields: _Fields, parameters: frozenset[str]) -> bool:
    match value:
        case ast.Constant():
            return True
        case ast.Name(id=name):
            return name != "self" and name not in parameters
        case ast.Attribute(value=ast.Name(id="self"), attr=name):
            return name not in fields.lists | fields.counters
        case ast.Attribute(value=ast.Name(id=name)):
            return _class_name(name)
        case ast.List(elts=items) | ast.Tuple(elts=items) | ast.Set(elts=items):
            parts = items
        case ast.Dict(keys=keys, values=values):
            parts = [*(key for key in keys if key is not None), *values]
        case (
            ast.Call(func=ast.Name(id=name) as owner, args=args, keywords=keywords)
            | ast.Call(func=ast.Attribute(value=ast.Name() as owner, attr=name), args=args, keywords=keywords)
        ):
            if not _class_name(name) or owner.id in parameters | {"self"}:
                return False
            parts = [*args, *(keyword.value for keyword in keywords)]
        case _:
            return False
    return all(_fixed(part, fields, parameters) for part in parts)


def _class_name(name: str) -> bool:
    return name.lstrip("_")[:1].isupper()
