import ast
from typing import TYPE_CHECKING, ClassVar, Final, final, override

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
from sarj_python_lint.rules._binding_inventory import BindingInventory
from sarj_python_lint.rules._imports import ImportIndex


if TYPE_CHECKING:
    from collections.abc import Mapping

    from sarj_python_lint._file_context import PythonFileContext


_TIMEDELTA: Final = frozenset({"datetime.timedelta"})
_DATETIME_OR_TIMEDELTA: Final = _TIMEDELTA | {"datetime.datetime"}
_PATH: Final = "app/cleanup.py"
_REJECT: Final = """from datetime import timedelta

RETENTION = timedelta(days=30)


def expires_in() -> int:
    return RETENTION.seconds
"""
_ACCEPT: Final = """from datetime import timedelta

RETENTION = timedelta(days=30)


def expires_in() -> int:
    return RETENTION // timedelta(seconds=1)
"""
_PARTS: Final = """from datetime import timedelta


def describe(age: timedelta) -> str:
    return f"{age.days} days and {age.seconds // 3600} hours"
"""


@final
class NoTimedeltaSeconds(ProjectRule):
    id = "no-timedelta-seconds"
    code = "SARJ890"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Read the whole length of a timedelta, not `.seconds`, which leaves out its days.",
        rationale=(
            "`timedelta(days=30).seconds` is 0 and `timedelta(seconds=-1).seconds` is 86399, because `.seconds` is only "
            "the part below one day. Code that reads it as the length works until somebody raises the constant to a "
            "day or more, or a difference turns negative. The Python documentation calls this a somewhat common bug."
        ),
        remediation=(
            "Use `value // timedelta(seconds=1)` for whole seconds or `value.total_seconds()` for a float. When the "
            "parts are meant, read `.days` next to `.seconds`."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Reports `.seconds` on a `timedelta(...)` call, on a difference where one side is known to be a datetime or timedelta, and on a name that stands for one of these. The name must be bound exactly once: assigned such a value, or annotated as `timedelta` or `timedelta | None`. It may be imported by name from the project module that assigns it a `timedelta(...)` or annotates it.",
            "A side of a difference is known when it is a call of `datetime`, `timedelta`, `datetime.now(...)` or `datetime.fromtimestamp(...)`, or a name of this module that is bound once to such a call or annotated as one of the two types.",
            "Silent when the surrounding function, or for a read outside functions the other code outside functions, also reads any `.days`, or divides the same value, compares its size or reads its `total_seconds`. The code then takes the value apart or knows its length.",
            "Attributes such as `self.timeout.seconds`, results of other calls, other arithmetic, re-exported constants and `.microseconds` are not checked.",
        ),
        examples={
            "days-left-out": RuleExample(
                title="Thirty days become zero seconds",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _REJECT},
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "whole-length": RuleExample(
                title="The whole length is counted",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _ACCEPT},
                focus_path=_PATH,
                expected_count=0,
                public=True,
            ),
            "taken-apart": RuleExample(
                title="Days and seconds are read together",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _PARTS},
                focus_path=_PATH,
                expected_count=0,
                public=False,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.tree is None or ".seconds" not in context.symbol_source:
            return []
        return [
            self._diagnostic(context, read)
            for read in context.nodes(ast.Attribute)
            if read.attr == "seconds"
            and isinstance(read.ctx, ast.Load)
            and self._is_timedelta(context, read.value)
            and not _handles_days(context, read)
        ]

    def _is_timedelta(self, context: PythonFileContext, value: ast.expr) -> bool:
        if not isinstance(value, ast.Name):
            return _makes_timedelta(value, context)
        match _only_binding(context.binding_inventory, value):
            case ast.alias() as alias:
                return self._imports_timedelta(context, alias, value)
            case binding:
                return _declares(binding, context.parents, context.module_imports, _TIMEDELTA) or (
                    binding is not None and _makes_timedelta(_assigned_value(binding, context.parents), context)
                )

    def _imports_timedelta(self, context: PythonFileContext, alias: ast.alias, name: ast.Name) -> bool:
        project = self.project_indexes
        if project is None or context.parents[context.parents[alias]] is not context.tree:
            return False
        unit = project.unit(context.path)
        symbol = None if unit is None else project.resolve(unit, name)
        source = None if symbol is None else project.source_unit(symbol.module)
        if symbol is None or source is None or source.tree is None:
            return False
        inventory = BindingInventory.from_tree(source.tree)
        bindings = inventory.bindings.get(source.tree, {}).get(symbol.name, ())
        return (
            len(bindings) == 1
            and symbol.name not in inventory.external_bindings
            and _declares(
                bindings[0], inventory.parents, ImportIndex.from_tree(source.tree, module_scope_only=True), _TIMEDELTA
            )
        )

    def _diagnostic(self, context: PythonFileContext, read: ast.Attribute) -> Diagnostic:
        value = ast.unparse(read.value)
        if isinstance(read.value, ast.BinOp):
            value = f"({value})"
        return Diagnostic(
            path=context.path,
            line=read.lineno,
            col=read.col_offset + 1,
            code=self.code,
            message=(
                f"`.seconds` leaves out the days of `{value}`; use `{value} // timedelta(seconds=1)` or "
                "`total_seconds()`"
            ),
            severity=Severity.WARNING,
        )


def _only_binding(inventory: BindingInventory, name: ast.Name) -> ast.AST | None:
    own = scope = inventory.scope(name)
    while scope is not None and (
        name.id not in inventory.bindings.get(scope, {}) or (isinstance(scope, ast.ClassDef) and scope is not own)
    ):
        scope = inventory.scope(scope)
    bindings = inventory.bindings.get(scope, {}).get(name.id, ())
    return bindings[0] if len(bindings) == 1 and name.id not in inventory.external_bindings else None


def _makes_timedelta(value: ast.expr | None, context: PythonFileContext) -> bool:
    match value:
        case ast.BinOp(left=left, op=ast.Sub(), right=right):
            return _is_point_or_span(left, context) or _is_point_or_span(right, context)
        case _:
            return _calls(value, context.module_imports, _TIMEDELTA)


def _is_point_or_span(side: ast.expr, context: PythonFileContext) -> bool:
    if isinstance(side, ast.Name):
        binding = _only_binding(context.binding_inventory, side)
        return _declares(binding, context.parents, context.module_imports, _DATETIME_OR_TIMEDELTA)
    return _calls(side, context.module_imports, _DATETIME_OR_TIMEDELTA)


def _declares(
    binding: ast.AST | None, parents: Mapping[ast.AST, ast.AST], imports: ImportIndex, types: frozenset[str]
) -> bool:
    if binding is None:
        return False
    owner = parents.get(binding)
    if isinstance(binding, ast.arg):
        packed = isinstance(owner, ast.arguments) and (binding is owner.vararg or binding is owner.kwarg)
        return not packed and _names(binding.annotation, imports, types)
    return (isinstance(owner, ast.AnnAssign) and _names(owner.annotation, imports, types)) or _calls(
        _assigned_value(binding, parents), imports, types
    )


def _assigned_value(binding: ast.AST, parents: Mapping[ast.AST, ast.AST]) -> ast.expr | None:
    match parents.get(binding):
        case ast.Assign(targets=targets, value=value) if binding in targets:
            return value
        case ast.AnnAssign(value=value):
            return value
        case _:
            return None


def _calls(value: ast.expr | None, imports: ImportIndex, types: frozenset[str]) -> bool:
    match value:
        case ast.Call(func=ast.Attribute(value=owner, attr="now" | "fromtimestamp")):
            return _names(owner, imports, types - _TIMEDELTA)
        case ast.Call(func=called):
            return _names(called, imports, types)
        case _:
            return False


def _names(annotation: ast.expr | None, imports: ImportIndex, types: frozenset[str]) -> bool:
    match annotation:
        case ast.BinOp(left=left, op=ast.BitOr(), right=ast.Constant(value=None)):
            return _names(left, imports, types)
        case ast.Name() | ast.Attribute():
            return imports.resolved_qualified_name(annotation) in types
        case _:
            return False


def _handles_days(context: PythonFileContext, read: ast.Attribute) -> bool:
    value = ast.dump(read.value)
    outermost = _outermost_function(context, read)
    nodes = context.nodes(ast.AST) if outermost is None else walk_ast(outermost)
    return any(
        _shows_days(node, value) and (outermost is not None or _outermost_function(context, node) is None)
        for node in nodes
    )


def _outermost_function(context: PythonFileContext, node: ast.AST) -> ast.AST | None:
    outermost = None
    owner = context.parents.get(node)
    while owner is not None:
        if isinstance(owner, ast.FunctionDef | ast.AsyncFunctionDef):
            outermost = owner
        owner = context.parents.get(owner)
    return outermost


def _shows_days(node: ast.AST, value: str) -> bool:
    match node:
        case ast.Attribute(attr="days"):
            return True
        case ast.Attribute(value=measured, attr="total_seconds"):
            operands = [measured]
        case ast.BinOp(left=left, op=ast.FloorDiv() | ast.Mod() | ast.Div()):
            operands = [left]
        case ast.Call(func=ast.Name(id="divmod"), args=arguments):
            operands = arguments[:1]
        case ast.Compare(left=left, ops=operators, comparators=comparators) if any(
            isinstance(operator, ast.Lt | ast.LtE | ast.Gt | ast.GtE) for operator in operators
        ):
            operands = [left, *comparators]
        case _:
            return False
    return any(ast.dump(operand) == value for operand in operands)
