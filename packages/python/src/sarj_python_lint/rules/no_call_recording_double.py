from __future__ import annotations

import ast
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleFile,
    ExampleOutcome,
    ProjectRule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules.no_recording_store import sql_store


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


_RECORDERS = frozenset({"append", "extend"})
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
        default_level=Severity.WARNING,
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
                "__init__ must assign at least one list on self, at least one other method must append or extend one "
                "of those lists, and every method other than __init__ may contain only a docstring, those appends, "
                "pass, a raise of NotImplementedError and a return of a constant, a name or an attribute of self."
            ),
            (
                "Subclasses that override a private method of a concrete implementation, and subclasses of a Psql* or "
                "Postgres* store, keep real behavior and are skipped. Doubles that branch, await, compute results, keep dictionaries or delegate to another object hold "
                "behavior a mock would have to be configured with and are not reported. SARJ544 owns doubles of "
                "contracts with a PostgreSQL implementation. No autofix."
            ),
        ),
        examples=(
            RuleExample(
                example_id="call-recorder",
                title="A test class records calls to a contract",
                outcome=ExampleOutcome.MATCH,
                files=(
                    ExampleFile.python("app/__init__.py", '"""Application."""\n'),
                    ExampleFile.python("app/notifier.py", _CONTRACT),
                    ExampleFile.python("tests/__init__.py", '"""Tests."""\n'),
                    ExampleFile.python("tests/recording.py", _BAD),
                ),
                focus_path=PurePosixPath("tests/recording.py"),
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="autospec",
                title="The test asserts calls on a spec-checked mock",
                outcome=ExampleOutcome.NO_MATCH,
                files=(
                    ExampleFile.python("app/__init__.py", '"""Application."""\n'),
                    ExampleFile.python("app/notifier.py", _CONTRACT),
                    ExampleFile.python("tests/__init__.py", '"""Tests."""\n'),
                    ExampleFile.python("tests/test_notifier.py", _GOOD),
                ),
                focus_path=PurePosixPath("tests/test_notifier.py"),
                expected_count=0,
                public=True,
            ),
        ),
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
                or context.suppressions.is_suppressed(node.lineno, self.code)
            ):
                continue
            diagnostics.append(
                Diagnostic(
                    path=context.path,
                    line=node.lineno,
                    col=node.col_offset + 1,
                    code=self.code,
                    severity=Severity.WARNING,
                    message=(
                        f"`{node.name}` only records calls to `{contract.symbol.name}`; use "
                        f"create_autospec({contract.symbol.name}, instance=True, spec_set=True) and assert on its calls."
                    ),
                )
            )
        return diagnostics


def _records_only(node: ast.ClassDef) -> bool:
    methods = [item for item in node.body if isinstance(item, ast.FunctionDef | ast.AsyncFunctionDef)]
    init = next((method for method in methods if method.name == "__init__"), None)
    if init is None:
        return False
    lists = {name for statement in init.body if (name := _initialized_list(statement)) is not None}
    others = [method for method in methods if method is not init]
    return (
        bool(lists and others)
        and all(_recorder_method(method, lists) for method in others)
        and any(_appends(statement, lists) for method in others for statement in method.body)
    )


def _recorder_method(method: ast.FunctionDef | ast.AsyncFunctionDef, lists: set[str]) -> bool:
    private = method.name.startswith("_") and not method.name.startswith("__")
    return not private and _override_only(method) and all(_inert(statement, lists) for statement in _body(method))


def _override_only(method: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    return all(
        isinstance(decorator, ast.Name | ast.Attribute)
        and (decorator.id if isinstance(decorator, ast.Name) else decorator.attr) == "override"
        for decorator in method.decorator_list
    )


def _body(method: ast.FunctionDef | ast.AsyncFunctionDef) -> list[ast.stmt]:
    match method.body:
        case [ast.Expr(value=ast.Constant(value=str())), *rest]:
            return rest
        case body:
            return body


def _initialized_list(statement: ast.stmt) -> str | None:
    match statement:
        case (
            ast.Assign(targets=[ast.Attribute(value=ast.Name(id="self"), attr=name)], value=value)
            | ast.AnnAssign(target=ast.Attribute(value=ast.Name(id="self"), attr=name), value=value)
        ) if isinstance(value, ast.List) or (
            isinstance(value, ast.Call) and isinstance(value.func, ast.Name) and value.func.id == "list"
        ):
            return name
        case _:
            return None


def _appends(statement: ast.stmt, lists: set[str]) -> bool:
    match statement:
        case ast.Expr(
            value=ast.Call(func=ast.Attribute(value=ast.Attribute(value=ast.Name(id="self"), attr=name), attr=method))
        ):
            return name in lists and method in _RECORDERS
        case _:
            return False


def _inert(statement: ast.stmt, lists: set[str]) -> bool:
    match statement:
        case (
            ast.Pass()
            | ast.Return(value=None | ast.Constant() | ast.Name() | ast.Attribute(value=ast.Name(id="self")))
            | ast.Raise(exc=ast.Name(id="NotImplementedError") | ast.Call(func=ast.Name(id="NotImplementedError")))
        ):
            return True
        case _:
            return _appends(statement, lists)
