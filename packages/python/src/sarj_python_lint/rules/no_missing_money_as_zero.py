from __future__ import annotations

import ast
import re
from typing import TYPE_CHECKING, Final, final, override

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
from sarj_python_lint.rules._ast_index import children as child_nodes, walk as walk_ast
from sarj_python_lint.rules._ast_names import terminal_name
from sarj_python_lint.rules._model_scope import unwrap_annotation
from sarj_python_lint.rules._paths import is_test_path


if TYPE_CHECKING:
    from collections.abc import Collection, Iterator

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._project_index import ProjectIndexSet, SourceUnit


_Function = ast.FunctionDef | ast.AsyncFunctionDef
_MONEY: Final = frozenset({"amount", "balance", "bill", "cost", "fee", "fees", "limit", "price", "tax", "total", "vat"})
_NOT_MONEY: Final = frozenset({"count", "loyalty", "points"})
_NUMERIC: Final = frozenset({"int", "float", "Decimal", "NonNegativeInt", "NonNegativeFloat", "NonNegativeDecimal"})
_CONVERSIONS: Final = frozenset({"Decimal", "float", "int", "str"})
_ARITHMETIC: Final = (ast.Add, ast.Sub, ast.Mult)
_WORD: Final = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+")
_MAX_DEPTH: Final = 4
_PAIR: Final = 2
_PATH = "app/limits.py"
_BAD = (
    "from decimal import Decimal\nfrom pydantic import BaseModel\n\n\nclass Quick(BaseModel):\n"
    "    daily_limit_used: float | None = None\n\n\n"
    "def need(amount: Decimal, quick: Quick) -> Decimal:\n"
    "    return amount + Decimal(str(quick.daily_limit_used or 0))\n"
)
_GOOD = _BAD.replace(
    "-> Decimal:\n    return amount",
    "-> Decimal | None:\n    if quick.daily_limit_used is None:\n        return None\n    return amount",
).replace("quick.daily_limit_used or 0", "quick.daily_limit_used")


@final
class NoMissingMoneyAsZero(ProjectRule):
    id = "no-missing-money-as-zero"
    code = "SARJ707"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Branch on a missing money amount instead of reading it as zero.",
        rationale=(
            "An amount, balance, limit, fee or price declared `| None` is None when it was not reported. "
            "`x or 0` and parse helpers that fall back to 0 turn that into a measured zero, so a limit check, "
            "a price or a balance comparison runs on a number nobody reported."
        ),
        remediation=(
            "Test `x is None` first and take an explicit branch (refuse, re-ask or mark the result unpriced), "
            "or keep `Decimal | None` through the parse and let the reader decide."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Reports `x or 0` (also `0.0` and `Decimal(0)`) when `x` is a parameter, local or attribute chain "
                "whose declared type, read through first-party classes, is an optional int, float or Decimal; its "
                "name or the assigned name is money-like (amount, balance, fee, price, limit; not points or counts); and the result, through Decimal, float, int or "
                "str conversions, is added, subtracted, multiplied, summed or compared, directly or through a local."
            ),
            (
                "A coalesce passed directly to max or min, or whose source is tested with `is None` later in the "
                "function, is not reported. PositiveInt and similar types that exclude zero are not numeric here."
            ),
            (
                "Also reports a call of a same-module helper that returns its numeric fallback parameter, defaulted "
                "to 0, when the call omits the fallback and reads a money-like key of a mapping whose presence is not "
                "tested first."
            ),
            "Tests and generated files are excluded.",
        ),
        examples={
            "limit-used-as-zero": RuleExample(
                title="An unreported daily limit usage is added as zero",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _BAD},
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "limit-used-branched": RuleExample(
                title="An unreported daily limit usage takes its own branch",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _GOOD},
                focus_path=_PATH,
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        project = self.project_indexes
        if (
            project is None
            or context.tree is None
            or context.generated
            or is_test_path(context.path)
            or (unit := project.unit(context.path)) is None
        ):
            return []
        findings = [
            *(
                (
                    node,
                    (
                        f"`{ast.unparse(node.values[0])}` is None when it was not reported, and `or 0` reads that as "
                        "a measured zero in this sum or comparison; branch on `is None` first (refuse, re-ask or mark "
                        "it unpriced)."
                    ),
                )
                for function in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef)
                for node in _coalesces(function, context, project, unit)
            ),
            *(
                (
                    call,
                    (
                        f"`{ast.unparse(call.func)}` falls back to 0 when this money key is missing; return "
                        "`Decimal | None` for a missing key and let the caller branch on None."
                    ),
                )
                for call in _zero_fallback_calls(context, context.tree)
            ),
        ]
        return [
            Diagnostic(context.path, node.lineno, node.col_offset + 1, self.code, message, severity=Severity.ERROR)
            for node, message in findings
            if not context.suppressions.is_suppressed(node.lineno, self.code)
        ]


def _coalesces(
    function: _Function, context: PythonFileContext, project: ProjectIndexSet, unit: SourceUnit
) -> Iterator[ast.BoolOp]:
    flow = _Flow(function, context)
    for node in flow.own_nodes():
        if not (isinstance(node, ast.BoolOp) and isinstance(node.op, ast.Or) and len(node.values) == _PAIR):
            continue
        source, fallback = node.values
        if not _zero(fallback) or flow.tested_later(source, node.lineno):
            continue
        sink = flow.sink(node)
        if sink is None or not (_money(source) or _money_target(sink)):
            continue
        if _optional_number(_Declared(function, context, project, unit).annotation(source, _MAX_DEPTH)):
            yield node


class _Flow:
    def __init__(self, function: _Function, context: PythonFileContext) -> None:
        self._function = function
        self._context = context

    def own_nodes(self) -> Iterator[ast.AST]:
        pending: list[ast.AST] = list(self._function.body)
        while pending:
            node = pending.pop()
            yield node
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
                pending.extend(child_nodes(node))

    def tested_later(self, source: ast.expr, line: int) -> bool:
        shape = ast.dump(source)
        return any(
            isinstance(node, ast.Compare)
            and node.lineno > line
            and isinstance(node.ops[0], (ast.Is, ast.IsNot))
            and ast.dump(node.left) == shape
            for node in self.own_nodes()
        )

    def sink(self, node: ast.expr) -> ast.AST | None:
        value, parent = node, self._context.parents.get(node)
        while isinstance(parent, ast.Call) and terminal_name(parent.func) in _CONVERSIONS and value in parent.args:
            value, parent = parent, self._context.parents.get(parent)
        match parent:
            case ast.BinOp(op=op) if isinstance(op, _ARITHMETIC):
                return parent
            case ast.Compare() | ast.AugAssign():
                return parent
            case ast.GeneratorExp() if isinstance(sum_call := self._context.parents.get(parent), ast.Call):
                return sum_call if terminal_name(sum_call.func) == "sum" else None
            case ast.Assign(targets=[ast.Name(id=name)]) if self._computed(name):
                return parent
            case _:
                return None

    def _computed(self, name: str) -> bool:
        return any(
            isinstance(node, ast.Name)
            and node.id == name
            and isinstance(node.ctx, ast.Load)
            and isinstance(self._context.parents.get(node), (ast.BinOp, ast.Compare))
            for node in self.own_nodes()
        )


class _Declared:
    def __init__(
        self, function: _Function, context: PythonFileContext, project: ProjectIndexSet, unit: SourceUnit
    ) -> None:
        self._function = function
        self._context = context
        self._project = project
        self._unit = unit

    def annotation(self, node: ast.expr, depth: int) -> tuple[ast.expr, SourceUnit] | None:
        match node:
            case ast.Name(id=name):
                if (local := _local_annotation(self._function, name)) is not None:
                    return local, self._unit
                value = _single_assignment(self._function, name)
                return None if value is None or depth == 0 else self.annotation(value, depth - 1)
            case ast.Attribute(value=ast.Name(id="self"), attr=attr):
                owner = self._context.parents.get(self._function)
                field = _class_field(owner, attr) if isinstance(owner, ast.ClassDef) else None
                return None if field is None else (field, self._unit)
            case ast.Attribute(value=base, attr=attr) if depth > 0:
                declared = self.annotation(base, depth - 1)
                return None if declared is None else self._field(declared, attr)
            case _:
                return None

    def _field(self, declared: tuple[ast.expr, SourceUnit], attr: str) -> tuple[ast.expr, SourceUnit] | None:
        annotation, unit = declared
        core = unwrap_annotation(annotation).core
        if (local := _module_class(unit, core)) is not None:
            field = _class_field(local, attr)
            return None if field is None else (field, unit)
        summary = None if core is None else self._project.class_for(unit, core)
        if summary is None or (field := summary.fields.get(attr)) is None:
            return None
        owner = self._project.source_unit(summary.symbol.module)
        return None if owner is None else (field, owner)


def _local_annotation(function: _Function, name: str) -> ast.expr | None:
    arguments = function.args
    for argument in (*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs):
        if argument.arg == name:
            return argument.annotation
    for node in walk_ast(function):
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id == name:
            return node.annotation
    return None


def _single_assignment(function: _Function, name: str) -> ast.expr | None:
    bindings = [
        node
        for node in walk_ast(function)
        if isinstance(node, ast.Name) and node.id == name and not isinstance(node.ctx, ast.Load)
    ]
    if len(bindings) != 1:
        return None
    assignment = next(
        (
            node
            for node in walk_ast(function)
            if isinstance(node, ast.Assign) and len(node.targets) == 1 and node.targets[0] is bindings[0]
        ),
        None,
    )
    return None if assignment is None else assignment.value


def _module_class(unit: SourceUnit, core: ast.expr | None) -> ast.ClassDef | None:
    if unit.tree is None or not isinstance(core, ast.Name):
        return None
    return next(
        (node for node in unit.tree.body if isinstance(node, ast.ClassDef) and node.name == core.id),
        None,
    )


def _class_field(owner: ast.ClassDef, attr: str) -> ast.expr | None:
    for statement in owner.body:
        if (
            isinstance(statement, ast.AnnAssign)
            and isinstance(statement.target, ast.Name)
            and statement.target.id == attr
        ):
            return statement.annotation
    return None


def _optional_number(declared: tuple[ast.expr, SourceUnit] | None) -> bool:
    if declared is None:
        return False
    unwrapped = unwrap_annotation(declared[0])
    return unwrapped.optional and unwrapped.core is not None and terminal_name(unwrapped.core) in _NUMERIC


def _zero(node: ast.expr) -> bool:
    match node:
        case ast.Constant(value=int() | float() as value) if not isinstance(value, bool):
            return value == 0
        case ast.Call(func=func, args=[ast.Constant(value=0 | "0")]) if terminal_name(func) == "Decimal":
            return True
        case _:
            return False


def _words(name: str) -> set[str]:
    return {match.group().lower() for match in _WORD.finditer(name)}


def _money(node: ast.expr) -> bool:
    name = terminal_name(node)
    return name is not None and _money_words(_words(name))


def _money_words(words: Collection[str]) -> bool:
    return not _MONEY.isdisjoint(words) and _NOT_MONEY.isdisjoint(words)


def _money_target(sink: ast.AST) -> bool:
    match sink:
        case ast.Assign(targets=[ast.Name(id=name)]) | ast.AugAssign(target=ast.Name(id=name)):
            return _money_words(_words(name))
        case ast.AugAssign(target=ast.Attribute(attr=name) | ast.Subscript(value=ast.Attribute(attr=name))):
            return _money_words(_words(name))
        case _:
            return False


def _zero_fallback_calls(context: PythonFileContext, tree: ast.Module) -> Iterator[ast.Call]:
    helpers = dict(_zero_fallback_helpers(tree))
    if not helpers:
        return
    for node in walk_ast(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in helpers):
            continue
        name, position = helpers[node.func.id]
        omitted = len(node.args) <= position and all(keyword.arg != name for keyword in node.keywords)
        key = _money_key(node.args[0]) if omitted and node.args else None
        if key is not None and not _presence_checked(context, node, key) and not _non_money_sink(context, node):
            yield node


def _presence_checked(context: PythonFileContext, call: ast.Call, key: str) -> bool:
    node: ast.AST | None = context.parents.get(call)
    while node is not None and not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
        match node:
            case ast.If(test=test) | ast.IfExp(test=test) if any(
                isinstance(item, ast.Compare)
                and isinstance(item.left, ast.Constant)
                and item.left.value == key
                and isinstance(item.ops[0], ast.In)
                for item in walk_ast(test)
            ):
                return True
            case _:
                node = context.parents.get(node)
    return False


def _non_money_sink(context: PythonFileContext, call: ast.Call) -> bool:
    node: ast.AST | None = context.parents.get(call)
    while isinstance(node, ast.expr | ast.keyword):
        match node:
            case ast.keyword(arg=str() as name) if not _NOT_MONEY.isdisjoint(_words(name)):
                return True
            case ast.Call(func=func) if (name := terminal_name(func)) is not None and not _NOT_MONEY.isdisjoint(
                _words(name)
            ):
                return True
            case _:
                node = context.parents.get(node)
    return False


def _zero_fallback_helpers(tree: ast.Module) -> Iterator[tuple[str, tuple[str, int]]]:
    for function in tree.body:
        if not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        positional = [*function.args.posonlyargs, *function.args.args]
        defaults = dict(
            zip(positional[len(positional) - len(function.args.defaults) :], function.args.defaults, strict=True)
        )
        for position, argument in enumerate(positional):
            default = defaults.get(argument)
            if default is not None and _zero(default) and _returns_name(function, argument.arg):
                yield function.name, (argument.arg, position)


def _returns_name(function: _Function, name: str) -> bool:
    return any(
        isinstance(node, ast.Return) and isinstance(node.value, ast.Name) and node.value.id == name
        for node in walk_ast(function)
    )


def _money_key(node: ast.expr) -> str | None:
    match node:
        case (
            ast.Call(func=ast.Attribute(attr="get"), args=[ast.Constant(value=str() as key), *_])
            | ast.Subscript(slice=ast.Constant(value=str() as key))
        ) if _money_words(_words(key)):
            return key
        case _:
            return None
