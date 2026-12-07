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
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._imports import ImportIndex


_MAX_OPERATIONS = 12
_EXAMPLE_PATH = "app/contract.py"


def _example_source(count: int) -> str:
    return "from abc import ABC, abstractmethod\n\n\nclass Contract(ABC):\n" + "\n".join(
        f"    @abstractmethod\n    def operation_{index}(self) -> None: ...\n" for index in range(1, count + 1)
    )


@final
class NoWideInterface(Rule):
    id = "no-wide-interface"
    code = "SARJ635"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Split an ABC or Protocol that declares more than 12 operations.",
        rationale=(
            "Every implementation and fake must supply the whole interface, and consumers depend on methods they never call."
        ),
        remediation=(
            "Group operations by role into separate contracts, type each consumer against the contract it uses, "
            "and let one implementation satisfy several contracts."
        ),
        category=RuleCategory.ARCHITECTURE,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Width counts each public method name declared directly in the class once, excluding properties and inherited methods.",
            "Direct Protocols count all such methods, and other classes count only methods decorated with abc.abstractmethod.",
            "Each counted X_many with a counted X reduces width by one, as does get_by_ids paired with get when get_many is absent.",
        ),
        examples=(
            RuleExample(
                example_id="thirteen-abstract-operations",
                title="An ABC declares thirteen operations",
                outcome=ExampleOutcome.MATCH,
                files=(ExampleFile.python(_EXAMPLE_PATH, _example_source(_MAX_OPERATIONS + 1)),),
                focus_path=PurePosixPath(_EXAMPLE_PATH),
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="twelve-abstract-operations",
                title="An ABC declares twelve operations",
                outcome=ExampleOutcome.NO_MATCH,
                files=(ExampleFile.python(_EXAMPLE_PATH, _example_source(_MAX_OPERATIONS)),),
                focus_path=PurePosixPath(_EXAMPLE_PATH),
                expected_count=0,
                public=True,
            ),
        ),
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if is_test_path(context.path) or is_test_support_path(context.path) or context.generated:
            return []
        tree = context.tree
        if tree is None:
            return []
        imports = context.imports
        diagnostics: list[Diagnostic] = []
        for node in tree.body:
            if not isinstance(node, ast.ClassDef):
                continue
            width = _operation_width(node, imports)
            if width <= _MAX_OPERATIONS:
                continue
            start = min((decorator.lineno for decorator in node.decorator_list), default=node.lineno)
            if any(context.suppressions.is_suppressed(line, self.code) for line in range(start, node.lineno + 1)):
                continue
            diagnostics.append(
                Diagnostic(
                    path=context.path,
                    line=node.lineno,
                    col=node.col_offset + 1,
                    code=self.code,
                    severity=Severity.WARNING,
                    message=(
                        f"`{node.name}` declares {width} operations; split it into focused contracts "
                        f"of at most {_MAX_OPERATIONS} that consumers compose."
                    ),
                )
            )
        return diagnostics


def _operation_width(node: ast.ClassDef, imports: ImportIndex) -> int:
    protocol = any(
        imports.resolves(
            base.value if isinstance(base, ast.Subscript) else base, sources=TYPING_SOURCES, symbol="Protocol"
        )
        for base in node.bases
    )
    names = {
        method.name
        for method in node.body
        if isinstance(method, ast.FunctionDef | ast.AsyncFunctionDef)
        and not method.name.startswith("_")
        and (
            protocol
            or any(
                imports.resolves(decorator, sources=ABC_SOURCES, symbol="abstractmethod")
                for decorator in method.decorator_list
            )
        )
        and not any(_is_property(decorator, imports) for decorator in method.decorator_list)
    }
    width = len(names) - sum(name.endswith("_many") and name.removesuffix("_many") in names for name in names)
    if {"get", "get_by_ids"} <= names and "get_many" not in names:
        width -= 1
    return width


def _is_property(decorator: ast.expr, imports: ImportIndex) -> bool:
    match decorator:
        case ast.Name(id="property") if imports.builtin_is_unshadowed("property"):
            return True
        case ast.Attribute(value=ast.Name(), attr="setter" | "deleter"):
            return True
        case _:
            return imports.resolved_qualified_name(decorator) in {"builtins.property", "functools.cached_property"}
