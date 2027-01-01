from __future__ import annotations

import ast
from typing import TYPE_CHECKING, final, override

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
from sarj_python_lint.rules._imports import ABC_SOURCES, TYPING_SOURCES
from sarj_python_lint.rules._paths import is_test_path


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._imports import ImportIndex


_MIN_STUBS = 2
_PATH = "tests/test_dispatch.py"
_BAD = (
    "from app.dispatch import CallStore, dispatch\n\n\nclass FakeCallStore(CallStore):\n"
    "    async def get(self, name: str) -> str:\n        return name\n\n"
    "    async def upsert(self, call: str) -> None:\n        raise NotImplementedError\n\n"
    "    async def delete(self, name: str) -> None:\n        raise NotImplementedError\n\n\n"
    "async def test_dispatch() -> None:\n    assert await dispatch('call', FakeCallStore()) == 'call'\n"
)
_GOOD_ROLE = (
    "from typing import Protocol\n\n\nclass CallReader(Protocol):\n"
    "    async def get(self, name: str) -> str: ...\n\n\n"
    "async def dispatch(name: str, calls: CallReader) -> str:\n    return await calls.get(name)\n"
)
_GOOD_ROLE_TEST = (
    "from app.dispatch import CallReader, dispatch\n\n\nclass FakeCallReader(CallReader):\n"
    "    async def get(self, name: str) -> str:\n        return name\n\n\n"
    "async def test_dispatch() -> None:\n    assert await dispatch('call', FakeCallReader()) == 'call'\n"
)
_GOOD = (
    "from unittest.mock import create_autospec\n\nfrom app.dispatch import CallStore, dispatch\n\n\n"
    "async def test_dispatch() -> None:\n    store = create_autospec(CallStore, instance=True, spec_set=True)\n"
    "    store.get.return_value = 'call'\n\n    assert await dispatch('call', store) == 'call'\n\n"
    "    store.upsert.assert_not_awaited()\n    store.delete.assert_not_awaited()\n"
)


@final
class NoUnimplementedTestDouble(Rule):
    id = "no-unimplemented-test-double"
    code = "SARJ753"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Give a test double that stubs contract methods with NotImplementedError a narrower contract.",
        rationale=(
            "A handwritten double that raises NotImplementedError from most of its methods exists because the test "
            "needs a few methods of a wide contract. The stubs are maintained code that drifts with the contract, and "
            "when many tests stub the same contract the contract is too wide for its consumers."
        ),
        remediation=(
            "First choice: type the code under test against a small role Protocol with only the methods it calls, and "
            "let the double implement all of it, so there is nothing to stub (SARJ635). Otherwise use "
            "`create_autospec(Contract, instance=True, spec_set=True)`, configure the methods the test uses, and keep "
            "the refusal: an unconfigured mock accepts every correctly written call, so assert that each method that "
            "must not run was not called (`assert_not_awaited()` or `assert_not_called()`), or give it a "
            "`side_effect` that raises."
        ),
        category=RuleCategory.TESTING,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Checks classes in test paths with at least one base other than abc.ABC, typing.Protocol or Generic. "
                "A method counts as a stub when its body, after an optional docstring, is one raise of the unshadowed "
                "builtin NotImplementedError, bare or called. Two or more stubs report."
            ),
            (
                "A body that first assigns the message to a variable and then raises NotImplementedError with it is not "
                "counted: half of the doubles written that way in calibration were justified, mostly in-memory fakes that "
                "refuse a few methods."
            ),
            (
                "Stubs inherited from a strict test base are counted on that base, not on its subclasses. Methods that "
                "raise NotImplementedError only on some branches are not stubs."
            ),
            "No autofix: the replacement mock is configured by the test that uses it.",
        ),
        examples={
            "stubbed-test-double": RuleExample(
                title="A fake stubs two contract methods",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _BAD},
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "autospec": RuleExample(
                title="A spec-checked mock, with the methods that must not run asserted",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _GOOD},
                focus_path=_PATH,
                expected_count=0,
                public=True,
            ),
            "stubbed-wide-contract": RuleExample(
                title="A fake implements one method of a wide contract and stubs the rest",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _BAD},
                focus_path=_PATH,
                expected_count=1,
                public=True,
                scenario="narrow-role",
            ),
            "role-protocol": RuleExample(
                title="The code under test takes a narrow role that the fake implements completely",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/dispatch.py": _GOOD_ROLE, _PATH: _GOOD_ROLE_TEST},
                focus_path=_PATH,
                expected_count=0,
                public=True,
                scenario="narrow-role",
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.tree is None or context.generated or not is_test_path(context.path):
            return []
        imports = context.imports
        if not imports.builtin_is_unshadowed("NotImplementedError"):
            return []
        return [
            Diagnostic(
                path=context.path,
                line=node.lineno,
                col=node.col_offset + 1,
                code=self.code,
                severity=Severity.ERROR,
                message=(
                    f"`{node.name}` stubs {stubs} methods with NotImplementedError; let the code under test take a small "
                    "role Protocol the double implements fully, or use create_autospec(Contract, instance=True, "
                    "spec_set=True) and assert the other methods were not called."
                ),
            )
            for node in context.nodes(ast.ClassDef)
            if _double(node, imports)
            if (stubs := sum(_stub(item) for item in node.body)) >= _MIN_STUBS
            if not context.suppressions.is_suppressed(node.lineno, self.code)
        ]


def _double(node: ast.ClassDef, imports: ImportIndex) -> bool:
    return bool(node.bases) and not any(_contract_base(base, imports) for base in node.bases)


def _contract_base(base: ast.expr, imports: ImportIndex) -> bool:
    match base:
        case ast.Subscript(value=target) | target:
            return imports.resolves(target, sources=ABC_SOURCES, symbol="ABC") or any(
                imports.resolves(target, sources=TYPING_SOURCES, symbol=symbol) for symbol in ("Protocol", "Generic")
            )


def _stub(item: ast.stmt) -> bool:
    match item:
        case ast.FunctionDef(body=body) | ast.AsyncFunctionDef(body=body):
            pass
        case _:
            return False
    match body:
        case [ast.Expr(value=ast.Constant(value=str())), *rest]:
            body = rest
        case _:
            pass
    match body:
        case [ast.Raise(exc=ast.Name(id="NotImplementedError") | ast.Call(func=ast.Name(id="NotImplementedError")))]:
            return True
        case _:
            return False
