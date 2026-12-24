from __future__ import annotations

import ast
from typing import TYPE_CHECKING, ClassVar, final, override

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
from sarj_python_lint.rules._binding_inventory import enclosing_scope


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rule_base import DiagnosticSeverity


@final
class NoNonlocalStatement(Rule):
    id = "no-nonlocal-statement"
    code = "SARJ578"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Reject `nonlocal` statements; pass state explicitly or give it a typed owner.",
        rationale=(
            "Rebinding an enclosing function's variables hides state changes across callable boundaries. "
            "An explicit return value or typed state owner makes that dependency visible."
        ),
        remediation=(
            "Return the updated value and assign it in the caller, or move callback state onto a typed owner. "
            "Do not just delete the declaration: that changes Python's name binding and can break the callable."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Every authored Python nonlocal statement is reported once, including read-only declarations and multiple names.",
            "Ruff PLW0602, PLW0603 and PLW0604 own the separate global-statement ban; this rule does not duplicate them.",
            "Comments, strings, generated and vendored sources are excluded. Malformed source is left to the syntax checker.",
            "A one-item list or one-key dict used only through that item and rewritten by a nested function is a warning.",
            "There is no automatic fix because rewriting closure state requires a semantic change.",
        ),
        examples={
            "hidden-closure-rebinding": RuleExample(
                title="A callback rebinds its enclosing function's state",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/counter.py": "def increment(value: int) -> int:\n"
                    "    def update() -> None:\n"
                    "        nonlocal value\n"
                    "        value += 1\n"
                    "    update()\n"
                    "    return value\n"
                },
                focus_path="app/counter.py",
                expected_count=1,
                public=True,
            ),
            "one-item-container": RuleExample(
                title="A one-item list stands in for the rebound variable",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/counter.py": "def increment(value: int) -> int:\n"
                    "    current = [value]\n"
                    "    def update() -> None:\n"
                    "        current[0] += 1\n"
                    "    update()\n"
                    "    return current[0]\n"
                },
                focus_path="app/counter.py",
                expected_count=1,
            ),
            "explicit-state-return": RuleExample(
                title="The caller assigns an explicit return value",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/counter.py": "def increment(value: int) -> int:\n"
                    "    def update(current: int) -> int:\n"
                    "        return current + 1\n"
                    "    return update(value)\n"
                },
                focus_path="app/counter.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.generated or context.tree is None:
            return []
        found = [
            self._diagnostic(context, node, "`nonlocal` hides closure rebinding", Severity.ERROR)
            for node in context.nodes(ast.Nonlocal)
        ] + [
            self._diagnostic(
                context,
                box,
                f"`{box.id}` holds one value that a nested function rewrites, like `nonlocal`",
                Severity.WARNING,
            )
            for box in _rewritten_boxes(context)
        ]
        return [item for item in found if not context.suppressions.is_suppressed(item.line, self.code)]

    def _diagnostic(
        self, context: PythonFileContext, node: ast.Nonlocal | ast.Name, problem: str, severity: DiagnosticSeverity
    ) -> Diagnostic:
        return Diagnostic(
            path=context.path,
            line=node.lineno,
            col=node.col_offset + 1,
            code=self.code,
            message=f"{problem}; return the updated value or use an explicit typed state owner.",
            severity=severity,
        )


def _rewritten_boxes(context: PythonFileContext) -> list[ast.Name]:
    boxes = {
        box: node.slice
        for node in context.nodes(ast.Subscript)
        if isinstance(node.ctx, ast.Store)
        and isinstance(node.value, ast.Name)
        and isinstance(node.slice, ast.Constant)
        and (box := _box_of_enclosing_function(context, node, node.value.id)) is not None
        and _creates_one_item(context.parents[box], node.slice)
    }
    return [box for box, key in boxes.items() if _only_holds_its_item(context, box, key)]


def _box_of_enclosing_function(context: PythonFileContext, node: ast.AST, name: str) -> ast.Name | None:
    writer = enclosing_scope(context.parents, node)
    if not isinstance(writer, ast.FunctionDef | ast.AsyncFunctionDef):
        return None
    bindings = context.binding_inventory.bindings
    scope: ast.AST | None = writer
    while scope is not None:
        if not isinstance(scope, ast.ClassDef) and (found := bindings.get(scope, {}).get(name)):
            is_outer = scope is not writer and isinstance(scope, ast.FunctionDef | ast.AsyncFunctionDef)
            return found[0] if is_outer and len(found) == 1 and isinstance(found[0], ast.Name) else None
        scope = enclosing_scope(context.parents, scope)
    return None


def _creates_one_item(assignment: ast.AST, key: ast.Constant) -> bool:
    match assignment:
        case ast.Assign(targets=[ast.Name()], value=value) | ast.AnnAssign(value=value):
            match value:
                case ast.List(elts=[item]):
                    return key.value == 0 and not isinstance(item, ast.Starred)
                case ast.Dict(keys=[ast.Constant(value=only_key)]):
                    return key.value == only_key
                case _:
                    return False
        case _:
            return False


def _only_holds_its_item(context: PythonFileContext, box: ast.Name, key: ast.Constant) -> bool:
    owner = enclosing_scope(context.parents, box)
    return all(
        _reads_item(context.parents[read], read, key)
        for read in context.binding_inventory.reads.get(box.id, ())
        if _is_inside(context, read, owner)
    )


def _reads_item(use: ast.AST, box: ast.Name, key: ast.Constant) -> bool:
    match use:
        case ast.Subscript(value=value, slice=ast.Constant(value=index), ctx=ast.Load() | ast.Store()):
            return value is box and index == key.value
        case _:
            return False


def _is_inside(context: PythonFileContext, node: ast.AST, owner: ast.AST | None) -> bool:
    scope = enclosing_scope(context.parents, node)
    while scope is not None and scope is not owner:
        scope = enclosing_scope(context.parents, scope)
    return scope is not None
