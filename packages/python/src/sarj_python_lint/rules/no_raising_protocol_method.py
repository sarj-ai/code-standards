from __future__ import annotations

import ast
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, final, override

from sarj_python_lint._fixes import python_source_hash
from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleFile,
    ExampleOutcome,
    Fix,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
    TextEdit,
)
from sarj_python_lint.rules._imports import TYPING_SOURCES


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._imports import ImportIndex


_PATH = "app/lifecycle.py"
_BAD = (
    "from typing import Protocol\n\n\nclass ConnectionPool(Protocol):\n"
    "    async def open(self) -> None:\n        raise NotImplementedError\n\n"
    "    def stats(self) -> dict[str, int]: ...\n"
)
_FIXED = (
    "from typing import Protocol\n\n\nclass ConnectionPool(Protocol):\n"
    "    async def open(self) -> None:\n        ...\n\n"
    "    def stats(self) -> dict[str, int]: ...\n"
)
_ALL_RAISING = (
    "from typing import Protocol\n\n\nclass ConnectionPool(Protocol):\n"
    "    async def open(self) -> None:\n        raise NotImplementedError\n\n"
    "    async def close(self) -> None:\n        raise NotImplementedError\n"
)
_ALL_RAISING_FIXED = (
    "from typing import Protocol\n\n\nclass ConnectionPool(Protocol):\n"
    "    async def open(self) -> None:\n        ...\n\n"
    "    async def close(self) -> None:\n        ...\n"
)
_ABC = (
    "from abc import ABC, abstractmethod\n\n\nclass ConnectionPool(ABC):\n"
    "    @abstractmethod\n    async def open(self) -> None: ...\n\n"
    "    @abstractmethod\n    async def close(self) -> None: ...\n"
)


@final
class NoRaisingProtocolMethod(Rule):
    id = "no-raising-protocol-method"
    code = "SARJ752"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Give Protocol methods an ellipsis body instead of raising NotImplementedError.",
        rationale=(
            "A Protocol is a structural type: implementations satisfy it by shape and never inherit its bodies. "
            "A raising body makes the type look like an inheritable base class, and a subclass that forgets a method "
            "fails at call time instead of at instantiation."
        ),
        remediation=(
            "Use `...` as the body when the type is structural. When implementations are meant to inherit, "
            "make it an ABC whose methods are decorated with abc.abstractmethod, which is the preferred form when "
            "every method is unimplemented."
        ),
        category=RuleCategory.ARCHITECTURE,
        autofix=AutofixPolicy.SAFE,
        limitations=(
            (
                "Checks methods defined directly in a class with typing.Protocol among its bases whose body, after an "
                "optional docstring, is one raise of the unshadowed builtin NotImplementedError, bare or called with any "
                "arguments."
            ),
            (
                "The fix replaces the raise with `...` and keeps the docstring. A subclass that inherits the Protocol "
                "explicitly and calls the method without overriding it would then receive None; type checkers report "
                "such a subclass as abstract on instantiation."
            ),
            (
                "The rule does not convert a Protocol into an ABC: whether implementations should inherit is a design "
                "choice, so the message recommends it only when every method of the class raises."
            ),
        ),
        examples=(
            RuleExample(
                example_id="raising-protocol-method",
                title="A Protocol method raises NotImplementedError",
                outcome=ExampleOutcome.MATCH,
                files=(ExampleFile.python(_PATH, _BAD),),
                focus_path=PurePosixPath(_PATH),
                expected_count=1,
                fixed_files=(ExampleFile.python(_PATH, _FIXED),),
                public=True,
            ),
            RuleExample(
                example_id="all-methods-raise",
                title="Every Protocol method raises NotImplementedError",
                outcome=ExampleOutcome.MATCH,
                files=(ExampleFile.python(_PATH, _ALL_RAISING),),
                focus_path=PurePosixPath(_PATH),
                expected_count=2,
                fixed_files=(ExampleFile.python(_PATH, _ALL_RAISING_FIXED),),
                public=False,
            ),
            RuleExample(
                example_id="abstract-base-class",
                title="Implementations inherit an ABC with abstract methods",
                outcome=ExampleOutcome.NO_MATCH,
                files=(ExampleFile.python(_PATH, _ABC),),
                focus_path=PurePosixPath(_PATH),
                expected_count=0,
                public=True,
            ),
        ),
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.tree is None or context.generated or "Protocol" not in context.source:
            return []
        imports = context.imports
        if not imports.builtin_is_unshadowed("NotImplementedError"):
            return []
        digest = python_source_hash(context.source)
        return [
            Diagnostic(
                path=context.path,
                line=statement.lineno,
                col=statement.col_offset + 1,
                code=self.code,
                severity=Severity.WARNING,
                message=f"Protocol method `{node.name}.{method.name}` raises NotImplementedError; {advice}.",
                fixes=_fixes(statement, digest),
            )
            for node in context.nodes(ast.ClassDef)
            if any(_is_protocol(base, imports) for base in node.bases)
            for method, statement, advice in _raising_methods(node)
            if not context.suppressions.is_suppressed(statement.lineno, self.code)
        ]


def _raising_methods(node: ast.ClassDef) -> list[tuple[ast.FunctionDef | ast.AsyncFunctionDef, ast.Raise, str]]:
    methods = [item for item in node.body if isinstance(item, ast.FunctionDef | ast.AsyncFunctionDef)]
    raising = [(method, statement) for method in methods if (statement := _raising_statement(method))]
    advice = (
        "use `...`, or make it an ABC with abc.abstractmethod since no method is implemented"
        if len(raising) == len(methods)
        else "use `...` as the body of a structural method"
    )
    return [(method, statement, advice) for method, statement in raising]


def _is_protocol(base: ast.expr, imports: ImportIndex) -> bool:
    match base:
        case ast.Subscript(value=target) | target:
            return imports.resolves(target, sources=TYPING_SOURCES, symbol="Protocol")


def _raising_statement(method: ast.FunctionDef | ast.AsyncFunctionDef) -> ast.Raise | None:
    body = method.body
    match body:
        case [ast.Expr(value=ast.Constant(value=str())), *rest]:
            body = rest
        case _:
            pass
    match body:
        case [
            ast.Raise(
                exc=ast.Name(id="NotImplementedError") | ast.Call(func=ast.Name(id="NotImplementedError")), cause=None
            ) as statement
        ]:
            return statement
        case _:
            return None


def _fixes(statement: ast.Raise, digest: str) -> tuple[Fix, ...]:
    if statement.end_lineno is None or statement.end_col_offset is None:
        return ()
    edit = TextEdit(
        statement.lineno, statement.col_offset + 1, statement.end_lineno, statement.end_col_offset + 1, "..."
    )
    return (Fix("Replace the raise with `...`", AutofixPolicy.SAFE, digest, (edit,)),)
