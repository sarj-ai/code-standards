from __future__ import annotations

import ast
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleFile,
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
    "from app.dispatch import CallStore\n\n\nclass FakeCallStore(CallStore):\n"
    "    async def get(self, call_id: str) -> str:\n        return call_id\n\n"
    "    async def upsert(self, call: str) -> None:\n        raise NotImplementedError\n\n"
    "    async def delete(self, call_id: str) -> None:\n        raise NotImplementedError\n"
)
_GOOD = (
    "from unittest.mock import create_autospec\n\nfrom app.dispatch import CallStore\n\n\n"
    "def test_dispatch() -> None:\n    store = create_autospec(CallStore, instance=True, spec_set=True)\n"
    "    store.get.return_value = 'call'\n"
)


@final
class NoUnimplementedTestDouble(Rule):
    id = "no-unimplemented-test-double"
    code = "SARJ753"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Replace a test double that stubs contract methods with NotImplementedError by a spec-checked mock.",
        rationale=(
            "A handwritten double that raises NotImplementedError from most of its methods exists because the test "
            "needs a few methods of a wide contract. The stubs are maintained code that drifts with the contract, and "
            "when many tests stub the same contract the contract is too wide for its consumers."
        ),
        remediation=(
            "Use `create_autospec(Contract, instance=True, spec_set=True)` and configure only the methods the test "
            "uses; signatures are checked, misspelled attributes are rejected, and `assert_not_awaited()` proves a "
            "method was not used. When the same contract is stubbed in many tests, split it into role contracts "
            "(SARJ635)."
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
                "Stubs inherited from a strict test base are counted on that base, not on its subclasses. Methods that "
                "raise NotImplementedError only on some branches are not stubs."
            ),
            "No autofix: the replacement mock is configured by the test that uses it.",
        ),
        examples=(
            RuleExample(
                example_id="stubbed-test-double",
                title="A fake stubs two contract methods",
                outcome=ExampleOutcome.MATCH,
                files=(ExampleFile.python(_PATH, _BAD),),
                focus_path=PurePosixPath(_PATH),
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="autospec",
                title="The test configures a spec-checked mock",
                outcome=ExampleOutcome.NO_MATCH,
                files=(ExampleFile.python(_PATH, _GOOD),),
                focus_path=PurePosixPath(_PATH),
                expected_count=0,
                public=True,
            ),
        ),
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
                severity=Severity.WARNING,
                message=(
                    f"`{node.name}` stubs {stubs} methods with NotImplementedError; use "
                    "create_autospec(Contract, instance=True, spec_set=True) and configure the methods the test uses."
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
