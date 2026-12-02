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
_CACHES = frozenset({"functools.cache", "functools.lru_cache", "functools.cached_property"})
_BAD = "from pydantic import TypeAdapter\ndef parse(raw):\n    return TypeAdapter(list[int]).validate_json(raw)\n"
_GOOD = "from pydantic import TypeAdapter\nINTS = TypeAdapter(list[int])\ndef parse(raw):\n    return INTS.validate_json(raw)\n"


@final
class NoPerCallTypeAdapter(Rule):
    id = "no-per-call-type-adapter"
    code = "SARJ621"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Build a pydantic TypeAdapter once instead of on every call.",
        rationale="Each TypeAdapter construction rebuilds the pydantic-core validator and serializer for its type, so building one inside a function repeats that work on every call.",
        remediation="Hoist the adapter to a module constant, or build it in a functools.cache factory keyed by the type when the type is only known at run time.",
        category=RuleCategory.PERFORMANCE,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Reports an import-proven pydantic TypeAdapter call whose nearest enclosing scope, through comprehensions, is a function or lambda, unless that function is decorated with functools.cache, lru_cache or cached_property.",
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
        ),
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            "TypeAdapter" not in context.symbol_source
            or context.tree is None
            or context.generated
            or is_test_path(context.path)
            or is_test_support_path(context.path)
        ):
            return []
        return [
            Diagnostic(
                path=context.path,
                line=call.lineno,
                col=call.col_offset + 1,
                code=self.code,
                severity=Severity.WARNING,
                message="pydantic TypeAdapter built on every call; hoist it to a module constant or a functools.cache factory",
            )
            for call in context.nodes(ast.Call)
            if context.imports.resolved_qualified_name(call.func) in _ADAPTERS
            and _per_call(context, call)
            and not context.suppressions.is_suppressed(call.lineno, self.code)
        ]


def _per_call(context: PythonFileContext, call: ast.Call) -> bool:
    scope = context.binding_inventory.scope(call)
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
