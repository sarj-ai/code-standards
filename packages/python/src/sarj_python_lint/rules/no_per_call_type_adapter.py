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
from sarj_python_lint.rules._httpx_clients import COMPREHENSIONS
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


_ADAPTERS = frozenset({"pydantic.TypeAdapter", "pydantic.type_adapter.TypeAdapter"})
_ROOT_MODELS = frozenset({"pydantic.RootModel", "pydantic.root_model.RootModel"})
_CACHES = frozenset({"functools.cache", "functools.lru_cache", "functools.cached_property"})
_BAD = "from pydantic import TypeAdapter\ndef parse(raw):\n    return TypeAdapter(list[int]).validate_json(raw)\n"
_GOOD = "from pydantic import TypeAdapter\nINTS = TypeAdapter(list[int])\ndef parse(raw):\n    return INTS.validate_json(raw)\n"
_BAD_ROOT_MODEL = (
    "from pydantic import RootModel\ndef parse(raw):\n    return RootModel[list[int]].model_validate_json(raw).root\n"
)
_GOOD_ROOT_MODEL = "from pydantic import RootModel\nclass Ints(RootModel[list[int]]):\n    pass\ndef parse(raw):\n    return Ints.model_validate_json(raw).root\n"


@final
class NoPerCallTypeAdapter(Rule):
    id = "no-per-call-type-adapter"
    code = "SARJ621"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Reuse pydantic TypeAdapters and named RootModel subclasses across calls.",
        rationale="Each TypeAdapter construction rebuilds the pydantic-core validator and serializer for its type. RootModel parametrization repeats a generic cache lookup and can rebuild the model after garbage collection.",
        remediation="Hoist the adapter to a module constant, or build it in a functools.cache factory keyed by the type when the type is only known at run time. Declare a named RootModel subclass at module level.",
        category=RuleCategory.PERFORMANCE,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Reports an import-proven pydantic TypeAdapter call or RootModel subscription whose nearest enclosing scope, through comprehensions, is a function or lambda, unless that function is decorated with functools.cache, lru_cache or cached_property. RootModel subscriptions in annotations or class bases are skipped.",
            "Test and test-support paths are skipped. See https://docs.pydantic.dev/latest/concepts/performance/#typeadapter-instantiated-once .",
        ),
        examples=(
            RuleExample(
                example_id="per-call-adapter",
                title="Do not build an adapter on every call",
                outcome=ExampleOutcome.MATCH,
                files=(ExampleFile.python("app/parse.py", _BAD),),
                focus_path=PurePosixPath("app/parse.py"),
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="module-adapter",
                title="Reuse a module-level adapter",
                outcome=ExampleOutcome.NO_MATCH,
                files=(ExampleFile.python("app/parse.py", _GOOD),),
                focus_path=PurePosixPath("app/parse.py"),
                expected_count=0,
                public=True,
            ),
            RuleExample(
                example_id="per-call-root-model",
                scenario="root-model",
                title="Parametrize a root model on every call",
                outcome=ExampleOutcome.MATCH,
                files=(ExampleFile.python("app/parse.py", _BAD_ROOT_MODEL),),
                focus_path=PurePosixPath("app/parse.py"),
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="module-root-model",
                scenario="root-model",
                title="Reuse a module-level root model subclass",
                outcome=ExampleOutcome.NO_MATCH,
                files=(ExampleFile.python("app/parse.py", _GOOD_ROOT_MODEL),),
                focus_path=PurePosixPath("app/parse.py"),
                expected_count=0,
                public=True,
            ),
        ),
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        symbols = context.symbol_source
        if (
            not any(name in symbols for name in ("TypeAdapter", "RootModel"))
            or context.tree is None
            or context.generated
            or is_test_path(context.path)
            or is_test_support_path(context.path)
        ):
            return []
        return [
            Diagnostic(
                path=context.path,
                line=node.lineno,
                col=node.col_offset + 1,
                code=self.code,
                severity=Severity.WARNING,
                message=message,
            )
            for node in context.nodes(ast.Call, ast.Subscript)
            if (message := _message(context, node)) is not None
            and _per_call(context, node)
            and not context.suppressions.is_suppressed(node.lineno, self.code)
        ]


def _message(context: PythonFileContext, node: ast.Call | ast.Subscript) -> str | None:
    match node:
        case ast.Call(func=func) if context.imports.resolved_qualified_name(func) in _ADAPTERS:
            return (
                "pydantic TypeAdapter built on every call; hoist it to a module constant or a functools.cache factory"
            )
        case ast.Subscript(value=value, ctx=ast.Load()) if context.imports.resolved_qualified_name(
            value
        ) in _ROOT_MODELS and not _annotation_or_base(context, node):
            return "pydantic RootModel parametrised on every call; declare a named RootModel subclass at module level"
        case _:
            return None


def _annotation_or_base(context: PythonFileContext, node: ast.AST) -> bool:
    parents = context.parents
    while (parent := parents.get(node)) is not None and not isinstance(parent, ast.stmt | ast.arg):
        node = parent
    match parent:
        case ast.AnnAssign(annotation=annotation) | ast.arg(annotation=annotation):
            return node is annotation
        case ast.FunctionDef(returns=returns) | ast.AsyncFunctionDef(returns=returns):
            return node is returns
        case ast.ClassDef(bases=bases):
            return node in bases
        case _:
            return False


def _per_call(context: PythonFileContext, node: ast.AST) -> bool:
    scope = context.binding_inventory.scope(node)
    while isinstance(scope, COMPREHENSIONS):
        scope = context.binding_inventory.scope(scope)
    match scope:
        case ast.Lambda():
            return True
        case ast.FunctionDef() | ast.AsyncFunctionDef():
            return not any(
                context.imports.resolved_qualified_name(
                    decorator.func if isinstance(decorator, ast.Call) else decorator
                )
                in _CACHES
                for decorator in scope.decorator_list
            )
        case _:
            return False
