import ast
from dataclasses import dataclass
import re
from typing import TYPE_CHECKING, Final, final, override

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
from sarj_python_lint.rules._ast_names import argument_names
from sarj_python_lint.rules._declared_types import DeclaredTypes
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext


_CODE: Final = r"(?:SAR|USD|EUR|GBP|AED|KWD|BHD|QAR|OMR|EGP|JOD)"
_GAP: Final = r"[^\S\n]*"
_ARABIC: Final = r"(?:ريالا?ً?|ر\.س|دولار)"
_MENTIONS_CURRENCY: Final = re.compile(rf"[$€£¥₹﷼⃁]|{_CODE}|{_ARABIC}")
_CURRENCY_BEFORE: Final = re.compile(rf"(?:[$€£¥₹﷼⃁]|(?<![\w/→]){_CODE}){_GAP}\Z")
_CURRENCY_AFTER: Final = re.compile(rf"{_GAP}(?:[€﷼⃁]|(?:{_CODE}|{_ARABIC})(?!\w|/{_CODE}))")
_NOT_AN_AMOUNT_AFTER: Final = re.compile(
    r"\s*(?:[%$^\\]|(?:[KMBT]|bn|mn|mm|million|billion|trillion|thousand|ألف|مليون|مليار)(?!\w))", re.IGNORECASE
)
_RATE_BEFORE_NUMBER: Final = re.compile(rf"(?:=|(?<![\w.,])1(?:\.0+)?\s*{_CODE}\s*(?:≈|:|is|equals))\s*$")
_RATE_BEFORE_CURRENCY: Final = re.compile(r"(?:^|(?<![\w.,])1(?:\.0+)?(?:\s*[^\W\d]+)?)\s*=\s*\S+\s*$")
_FIXED_POINT: Final = re.compile(r"[-+ ]?0?(?:\.\d+)?[fF]")
_BARE_FORMAT_SPEC: Final = re.compile(r"^[+-]?\{[^{}:!]*:([-+ ]?0?(?:\.\d+)?[fF])\}$")
_BARE_RAW_FORMAT: Final = re.compile(r"^[+-]?\{(?:0|)?(?:!s)?\}$")
_SIGN_ONLY: Final = frozenset({"", "+", "-"})
_LOGGER: Final = re.compile(r"(?:^|_)(?:log|logger|logging)$", re.IGNORECASE)
_NUMERIC_HEADS: Final = frozenset({"float", "int"})
_FLOAT_ARITHMETIC: Final = (ast.Add, ast.Sub, ast.Mult)
_INT_ARITHMETIC: Final = (ast.Add, ast.Sub, ast.Mult, ast.FloorDiv, ast.Mod, ast.Pow)
_MAX_DEPTH: Final = 6
_MIN_VARIADIC_ARGS: Final = 2
_GROUPING_THRESHOLD: Final = 1000
_UNFORMATTED_CONVERSIONS: Final = frozenset({-1, ord("s")})
_EMPTY_NAMES: Final[frozenset[str]] = frozenset()
_UNGROUPED: Final = (
    "This amount has no thousands separators, so a large one reads like 1234567.50. Add a comma to the format, as in "
    "`:,.2f`, or call the shared money formatter."
)
_RAW_FLOAT: Final = (
    "A float without a format reads 50.0 for fifty and 1234567.5 for a large amount. Give it separators and the decimals "
    "this amount needs, as in `:,.2f`, or call the shared money formatter."
)
_PATH: Final = "app/receipts.py"
_BODY: Final = """\
def receipt(amount: float) -> str:
    return f"Paid SAR {{amount{spec}}}"
"""
_HELPER_BODY: Final = """\
def _plain(amount: float) -> str:
    return str(int(amount)) if float(amount).is_integer() else str(amount)


def receipt(amount: float) -> str:
    return f"Paid SAR {{{expr}}}"
"""

type _Scope = ast.Module | ast.FunctionDef | ast.AsyncFunctionDef


@dataclass(frozen=True, slots=True)
class _ScopeBindings:
    singles: Mapping[str, ast.expr]
    helpers: Mapping[str, ast.FunctionDef]
    bound: frozenset[str]
    mutated_params: frozenset[str]
    stable: frozenset[str]


@dataclass(frozen=True, slots=True)
class _ReturnSite:
    expr: ast.expr
    bounded: frozenset[str]


@dataclass(frozen=True, slots=True)
class _EnclosingScope:
    scope: _Scope
    inner_shadowed: frozenset[str]


@dataclass(frozen=True, slots=True)
class _EvalContext:
    scope: _Scope
    seen_names: frozenset[str]
    seen_funcs: frozenset[str]
    param_floats: Mapping[str, bool]
    inner_shadowed: frozenset[str]
    depth: int
    bounded: frozenset[str] = _EMPTY_NAMES

    def deeper(self, *, seen_name: str | None = None, bounded: frozenset[str] | None = None) -> _EvalContext:
        return _EvalContext(
            scope=self.scope,
            seen_names=self.seen_names if seen_name is None else self.seen_names | {seen_name},
            seen_funcs=self.seen_funcs,
            param_floats=self.param_floats,
            inner_shadowed=self.inner_shadowed,
            depth=self.depth + 1,
            bounded=self.bounded if bounded is None else bounded,
        )


@final
class NoUngroupedCurrency(Rule):
    id = "no-ungrouped-currency"
    code = "SARJ867"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Show money with thousands separators, not as a raw float or a bare `:.2f`.",
        rationale=(
            "An f-string writes a float the way Python does: fifty riyals become `SAR 50.0`. The format `:.2f` fixes "
            "the decimals, but a large amount still reads `SAR 1234567.50`, where a missing digit is easy to overlook."
        ),
        remediation=(
            "Add a comma to the format, as in `{amount:,.2f}`; it does not change the rounding. For a float without a "
            "format, also choose the decimals: two for riyals, three for Kuwaiti dinars, more for a cost below one "
            "cent. If the app has a money formatter, call that. There is no autofix because a program may read the text back."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Reports an f-string value directly beside a currency sign or code. The codes are SAR, USD, EUR, GBP, "
                "AED, KWD, BHD, QAR, OMR, EGP and JOD, and the Arabic words for riyal and dollar after the number."
            ),
            (
                "A value without a format is reported when its declared type is `float` or `float | None` (including "
                "through another file in the project), when it is computed from floats (`+`, `-`, `*`, numeric `/`, "
                "`round(x, n)`, `abs`, `min`, `max`), when converted via `str(...)`, `!s`, or unformatted `format(...)`, "
                "or when produced by a single-assigned local variable or a same-file helper that returns an unformatted "
                "float string or ungrouped fixed-point text. `Decimal`, `int` and unknown types are silent."
            ),
            (
                "Does not follow helpers imported from another file, decorated helpers, reassigned locals, top-level "
                "`str.format()` or `%` formatting of the outer currency sentence, or a currency held in a variable. "
                "A negative amount still shows its minus sign after the currency."
            ),
            (
                "Skips scaled amounts such as `$1.2M`, exchange rates such as `1 USD = 3.75 SAR`, calls on a logger, "
                "tests, test support code, generated files and files below `scripts`. Text that only a program reads, "
                "such as a product feed, is reported too."
            ),
        ),
        examples={
            "raw-float": RuleExample(
                title="A receipt for fifty riyals says SAR 50.0",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _BODY.format(spec="")},
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "grouped": RuleExample(
                title="The format sets the decimals and the separators",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _BODY.format(spec=":,.2f")},
                focus_path=_PATH,
                expected_count=0,
                public=True,
            ),
            "plain-helper": RuleExample(
                title="A local helper returning str(amount) drops separators and trailing zeros",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _HELPER_BODY.format(expr="_plain(amount)")},
                focus_path=_PATH,
                expected_count=1,
                public=True,
                scenario="helper",
            ),
            "grouped-helper": RuleExample(
                title="Grouping the amount directly keeps separators and halalas",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _HELPER_BODY.format(expr="amount:,.2f")},
                focus_path=_PATH,
                expected_count=0,
                public=True,
                scenario="helper",
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        path = context.path
        if (
            context.tree is None
            or not _MENTIONS_CURRENCY.search(context.source)
            or context.generated
            or _is_internal(path)
        ):
            return []
        checker = _CurrencyChecker(context, context.tree, DeclaredTypes(context))
        return [
            Diagnostic(path, value.lineno, value.col_offset + 1, self.code, message, severity=Severity.WARNING)
            for text in context.nodes(ast.JoinedStr)
            for value in _amounts(text)
            if (message := checker.problem(value)) is not None and not _is_logged(text, context)
        ]


class _CurrencyChecker:
    def __init__(self, context: PythonFileContext, tree: ast.Module, types: DeclaredTypes) -> None:
        self._context = context
        self._tree = tree
        self._types = types
        self._bindings: dict[_Scope, _ScopeBindings] = {}
        self._walrus_by_scope: Mapping[ast.AST, frozenset[str]] = _index_walrus_names(context, tree)

    def problem(self, value: ast.FormattedValue) -> str | None:
        enclosing = self._enclosing_scope(value)
        ctx = _EvalContext(
            scope=enclosing.scope,
            seen_names=_EMPTY_NAMES,
            seen_funcs=_EMPTY_NAMES,
            param_floats={},
            inner_shadowed=enclosing.inner_shadowed,
            depth=0,
        )
        return self._formatted_value_problem(value, ctx)

    def _formatted_value_problem(self, value: ast.FormattedValue, ctx: _EvalContext) -> str | None:
        match value.format_spec:
            case None if value.conversion in _UNFORMATTED_CONVERSIONS:
                return self._expr_problem(value.value, ctx)
            case ast.JoinedStr(values=[ast.Constant(value=str() as spec)]) if _FIXED_POINT.fullmatch(spec):
                return None if _is_bounded_value(value.value, ctx.bounded) else _UNGROUPED
            case _:
                return None

    def _expr_problem(self, expr: ast.expr, ctx: _EvalContext) -> str | None:
        if ctx.depth > _MAX_DEPTH:
            return None
        if self._is_float(expr, ctx):
            return _RAW_FLOAT
        next_ctx = ctx.deeper()
        match expr:
            case ast.IfExp(test=test, body=body, orelse=orelse):
                walrus = self._walrus_by_scope.get(ctx.scope, _EMPTY_NAMES)
                left_bounded = (ctx.bounded | _bounded_when_true(test)) - walrus
                right_bounded = (ctx.bounded | _bounded_when_false(test)) - walrus
                left = self._expr_problem(body, ctx.deeper(bounded=left_bounded))
                right = self._expr_problem(orelse, ctx.deeper(bounded=right_bounded))
                return _RAW_FLOAT if _RAW_FLOAT in {left, right} else left or right
            case ast.JoinedStr():
                return self._bare_fstring_problem(expr, next_ctx)
            case ast.Call():
                return self._call_problem(expr, next_ctx)
            case ast.Name(id=name) if name not in ctx.seen_names and name not in ctx.inner_shadowed:
                info = self._scope_info(ctx.scope)
                if (bound := info.singles.get(name)) is None:
                    return None
                return self._expr_problem(bound, ctx.deeper(seen_name=name, bounded=ctx.bounded & info.stable))
            case _:
                return None

    def _call_problem(self, call: ast.Call, ctx: _EvalContext) -> str | None:
        match call:
            case ast.Call(func=ast.Name(id="str"), args=[arg], keywords=[]) if self._is_builtin("str", ctx):
                return _RAW_FLOAT if self._is_float(arg, ctx) else None
            case ast.Call(func=ast.Name(id="format"), args=[arg], keywords=[]) if self._is_builtin("format", ctx):
                return _RAW_FLOAT if self._is_float(arg, ctx) else None
            case ast.Call(
                func=ast.Name(id="format"),
                args=[arg, ast.Constant(value=str() as spec)],
                keywords=[],
            ) if self._is_builtin("format", ctx) and _FIXED_POINT.fullmatch(spec):
                return None if _is_bounded_value(arg, ctx.bounded) else _UNGROUPED
            case ast.Call(func=ast.Attribute(value=ast.Constant(value=str() as tmpl), attr="format")):
                return self._str_format_problem(tmpl, call, ctx)
            case ast.Call(func=ast.Name(id=fn_name)) if (
                fn_name not in ctx.seen_funcs and fn_name not in ctx.inner_shadowed
            ):
                return self._helper_call_problem(call, fn_name, ctx)
            case _:
                return None

    def _str_format_problem(self, tmpl: str, call: ast.Call, ctx: _EvalContext) -> str | None:
        if _BARE_FORMAT_SPEC.fullmatch(tmpl):
            if len(call.args) == 1 and not call.keywords and _is_bounded_value(call.args[0], ctx.bounded):
                return None
            return _UNGROUPED
        if _BARE_RAW_FORMAT.fullmatch(tmpl) and len(call.args) == 1 and not call.keywords:
            return _RAW_FLOAT if self._is_float(call.args[0], ctx) else None
        return None

    def _helper_call_problem(self, call: ast.Call, fn_name: str, ctx: _EvalContext) -> str | None:
        if (helper := self._resolve_helper(ctx.scope, fn_name)) is None:
            return None
        param_floats = self._bind_helper_floats(helper, call, ctx)
        seen_funcs = ctx.seen_funcs | {fn_name}
        walrus = self._walrus_by_scope.get(helper, _EMPTY_NAMES)
        found: str | None = None
        for site in _direct_returns(helper, walrus):
            helper_ctx = _EvalContext(
                scope=helper,
                seen_names=_EMPTY_NAMES,
                seen_funcs=seen_funcs,
                param_floats=param_floats,
                inner_shadowed=_EMPTY_NAMES,
                depth=ctx.depth + 1,
                bounded=site.bounded,
            )
            reason = self._expr_problem(site.expr, helper_ctx)
            if reason == _RAW_FLOAT:
                return _RAW_FLOAT
            if reason is not None:
                found = reason
        return found

    def _bind_helper_floats(self, helper: ast.FunctionDef, call: ast.Call, ctx: _EvalContext) -> dict[str, bool]:
        bound: dict[str, bool] = {}
        for param, arg in zip([*helper.args.posonlyargs, *helper.args.args], call.args, strict=False):
            if isinstance(arg, ast.Starred):
                break
            if param.annotation is None:
                bound[param.arg] = self._is_float(arg, ctx)
        by_name = {param.arg: param for param in (*helper.args.args, *helper.args.kwonlyargs)}
        for kw in call.keywords:
            if kw.arg is not None and (param := by_name.get(kw.arg)) is not None and param.annotation is None:
                bound[param.arg] = self._is_float(kw.value, ctx)
        return bound

    def _bare_fstring_problem(self, text: ast.JoinedStr, ctx: _EvalContext) -> str | None:
        formatted = [part for part in text.values if isinstance(part, ast.FormattedValue)]
        if len(formatted) != 1:
            return None
        target = formatted[0]
        index = text.values.index(target)
        before = "".join(
            part.value for part in text.values[:index] if isinstance(part, ast.Constant) and isinstance(part.value, str)
        )
        after = "".join(
            part.value
            for part in text.values[index + 1 :]
            if isinstance(part, ast.Constant) and isinstance(part.value, str)
        )
        if before not in _SIGN_ONLY or after:
            return None
        return self._formatted_value_problem(target, ctx)

    def _is_float(self, expr: ast.expr, ctx: _EvalContext) -> bool:
        if ctx.depth > _MAX_DEPTH:
            return False
        match expr:
            case ast.Name():
                return self._name_is_float(expr, ctx)
            case ast.Constant(value=float()):
                return True
            case _ if (known := self._types.of(expr)) is not None and known.without_none.head == "float":
                return True
            case _:
                return self._compound_is_float(expr, ctx.deeper())

    def _name_is_float(self, expr: ast.Name, ctx: _EvalContext) -> bool:
        if (known := self._types.of(expr)) is not None and known.without_none.head == "float":
            return True
        name = expr.id
        if name in ctx.inner_shadowed:
            return False
        info = self._scope_info(ctx.scope)
        if name in ctx.param_floats and name not in info.mutated_params:
            return ctx.param_floats[name]
        if name in ctx.seen_names or (bound := info.singles.get(name)) is None:
            return False
        return self._is_float(bound, ctx.deeper(seen_name=name))

    def _compound_is_float(self, expr: ast.expr, next_ctx: _EvalContext) -> bool:
        match expr:
            case ast.UnaryOp(op=ast.UAdd() | ast.USub(), operand=operand):
                return self._is_float(operand, next_ctx)
            case ast.IfExp(body=body, orelse=orelse):
                return self._is_float(body, next_ctx) or self._is_float(orelse, next_ctx)
            case ast.BinOp(op=op, left=left, right=right) if isinstance(op, _FLOAT_ARITHMETIC):
                return (self._is_float(left, next_ctx) and self._is_numeric(right, next_ctx)) or (
                    self._is_float(right, next_ctx) and self._is_numeric(left, next_ctx)
                )
            case ast.BinOp(op=ast.Div(), left=left, right=right):
                return self._is_numeric(left, next_ctx) and self._is_numeric(right, next_ctx)
            case ast.Call():
                return self._call_returns_float(expr, next_ctx)
            case _:
                return False

    def _call_returns_float(self, call: ast.Call, ctx: _EvalContext) -> bool:
        match call.func:
            case ast.Name(id=name) if self._is_builtin(name, ctx):
                return self._builtin_returns_float(name, call, ctx)
            case _:
                return False

    def _builtin_returns_float(self, name: str, call: ast.Call, ctx: _EvalContext) -> bool:
        match name:
            case "float":
                return True
            case "abs" if len(call.args) == 1 and not call.keywords:
                return self._is_float(call.args[0], ctx)
            case "round":
                return (target := _round_float_target(call)) is not None and self._is_float(target, ctx)
            case "min" | "max" if (
                len(call.args) >= _MIN_VARIADIC_ARGS
                and not call.keywords
                and not any(isinstance(arg, ast.Starred) for arg in call.args)
            ):
                return all(self._is_numeric(arg, ctx) for arg in call.args) and any(
                    self._is_float(arg, ctx) for arg in call.args
                )
            case _:
                return False

    def _is_numeric(self, expr: ast.expr, ctx: _EvalContext) -> bool:
        if ctx.depth > _MAX_DEPTH:
            return False
        next_ctx = ctx.deeper()
        match expr:
            case ast.Constant(value=int() | float() as val) if not isinstance(val, bool):
                return True
            case ast.UnaryOp(op=ast.UAdd() | ast.USub(), operand=operand):
                return self._is_numeric(operand, next_ctx)
            case ast.BinOp(op=op, left=left, right=right) if isinstance(op, _INT_ARITHMETIC):
                return self._is_numeric(left, next_ctx) and self._is_numeric(right, next_ctx)
            case _:
                pass
        if (known := self._types.of(expr)) is not None and known.without_none.head in _NUMERIC_HEADS:
            return True
        return self._is_float(expr, next_ctx)

    def _enclosing_scope(self, node: ast.AST) -> _EnclosingScope:
        shadowed: set[str] = set()
        current: ast.AST | None = self._context.parents.get(node)
        while current is not None:
            match current:
                case ast.FunctionDef() | ast.AsyncFunctionDef() | ast.Module():
                    return _EnclosingScope(current, frozenset(shadowed))
                case ast.Lambda():
                    shadowed.update(argument_names(current.args))
                    shadowed.update(self._walrus_by_scope.get(current, _EMPTY_NAMES))
                case (
                    ast.ListComp(generators=gens)
                    | ast.SetComp(generators=gens)
                    | ast.DictComp(generators=gens)
                    | ast.GeneratorExp(generators=gens)
                ):
                    for gen in gens:
                        _collect_target_names(gen.target, shadowed)
                case ast.ClassDef():
                    shadowed.update(
                        _collect_scope_bindings(
                            current.body, _EMPTY_NAMES, self._walrus_by_scope.get(current, _EMPTY_NAMES)
                        ).bound
                    )
                case _:
                    pass
            current = self._context.parents.get(current)
        return _EnclosingScope(self._tree, frozenset(shadowed))

    def _scope_info(self, scope: _Scope) -> _ScopeBindings:
        if (info := self._bindings.get(scope)) is None:
            params: frozenset[str] = (
                frozenset(argument_names(scope.args))
                if isinstance(scope, (ast.FunctionDef, ast.AsyncFunctionDef))
                else _EMPTY_NAMES
            )
            info = _collect_scope_bindings(scope.body, params, self._walrus_by_scope.get(scope, _EMPTY_NAMES))
            self._bindings[scope] = info
        return info

    def _resolve_helper(self, scope: _Scope, name: str) -> ast.FunctionDef | None:
        current: ast.AST | None = scope
        while current is not None:
            if isinstance(current, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Module)):
                info = self._scope_info(current)
                if (helper := info.helpers.get(name)) is not None:
                    return helper
                if name in info.bound:
                    return None
            current = self._context.parents.get(current)
        return None

    def _is_builtin(self, name: str, ctx: _EvalContext) -> bool:
        if name in ctx.inner_shadowed:
            return False
        current: ast.AST | None = ctx.scope
        while current is not None:
            if (
                isinstance(current, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Module))
                and name in self._scope_info(current).bound
            ):
                return False
            current = self._context.parents.get(current)
        return True


def _round_float_target(call: ast.Call) -> ast.expr | None:
    if (
        len(call.args) == _MIN_VARIADIC_ARGS
        and not call.keywords
        and not any(isinstance(arg, ast.Starred) for arg in call.args)
    ):
        return None if _is_none_constant(call.args[1]) else call.args[0]
    if (
        len(call.args) == 1
        and not isinstance(call.args[0], ast.Starred)
        and len(call.keywords) == 1
        and call.keywords[0].arg == "ndigits"
    ):
        return None if _is_none_constant(call.keywords[0].value) else call.args[0]
    if not call.args and len(call.keywords) == _MIN_VARIADIC_ARGS:
        by_name = {kw.arg: kw.value for kw in call.keywords}
        number = by_name.get("number")
        ndigits = by_name.get("ndigits")
        return number if number is not None and ndigits is not None and not _is_none_constant(ndigits) else None
    return None


def _is_none_constant(node: ast.expr) -> bool:
    return isinstance(node, ast.Constant) and node.value is None


def _is_bounded_value(expr: ast.expr, bounded: frozenset[str]) -> bool:
    match expr:
        case ast.Name(id=name):
            return name in bounded
        case ast.Call(func=ast.Name(id="abs"), args=[ast.Name(id=name)], keywords=[]):
            return name in bounded
        case _:
            return False


def _index_walrus_names(context: PythonFileContext, tree: ast.Module) -> Mapping[ast.AST, frozenset[str]]:
    by_scope: dict[ast.AST, set[str]] = {}
    for named in context.nodes(ast.NamedExpr):
        by_scope.setdefault(_walrus_owner(named, context, tree), set()).add(named.target.id)
    return {owner: frozenset(names) for owner, names in by_scope.items()}


def _walrus_owner(node: ast.AST, context: PythonFileContext, tree: ast.Module) -> ast.AST:
    current: ast.AST | None = context.parents.get(node)
    while current is not None:
        if isinstance(current, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda, ast.Module)):
            return current
        current = context.parents.get(current)
    return tree


def _collect_scope_bindings(
    body: Sequence[ast.stmt], params: frozenset[str], walrus_names: frozenset[str]
) -> _ScopeBindings:
    singles: dict[str, ast.expr] = {}
    blocked: set[str] = set(params) | set(walrus_names)
    bound: set[str] = set(params) | set(walrus_names)
    mutated_params: set[str] = set(params & walrus_names)
    helpers: dict[str, ast.FunctionDef] = {}
    blocked_helpers: set[str] = set(walrus_names)

    top_level_singles: set[str] = set()

    def mark_bound(name: str, value: ast.expr | None, *, top_level: bool = False) -> None:
        bound.add(name)
        if name in params:
            mutated_params.add(name)
        blocked_helpers.add(name)
        helpers.pop(name, None)
        if value is None or name in blocked or name in singles:
            blocked.add(name)
            singles.pop(name, None)
            top_level_singles.discard(name)
        else:
            singles[name] = value
            if top_level:
                top_level_singles.add(name)

    def visit_block(stmts: Sequence[ast.stmt], *, top_level: bool) -> None:
        for stmt in stmts:
            _collect_stmt_bindings(stmt, top_level=top_level)

    def _collect_stmt_bindings(stmt: ast.stmt, *, top_level: bool) -> None:
        match stmt:
            case ast.FunctionDef(name=name, decorator_list=[]) if top_level:
                bound.add(name)
                if name in params:
                    mutated_params.add(name)
                if name in blocked_helpers or name in helpers:
                    blocked_helpers.add(name)
                    helpers.pop(name, None)
                else:
                    helpers[name] = stmt
                blocked.add(name)
                singles.pop(name, None)
                top_level_singles.discard(name)
            case ast.FunctionDef(name=name) | ast.AsyncFunctionDef(name=name) | ast.ClassDef(name=name):
                mark_bound(name, None)
            case ast.Import(names=aliases) | ast.ImportFrom(names=aliases):
                for alias in aliases:
                    mark_bound(alias.asname or alias.name.split(".", 1)[0], None)
            case ast.Assign(targets=[ast.Name(id=name)], value=value):
                mark_bound(name, value, top_level=top_level)
            case ast.AnnAssign(target=ast.Name(id=name), value=value) if value is not None:
                mark_bound(name, value, top_level=top_level)
            case ast.Assign(targets=targets):
                for name in _targets_names(targets):
                    mark_bound(name, None)
            case ast.AnnAssign(target=target) | ast.AugAssign(target=target):
                for name in _targets_names((target,)):
                    mark_bound(name, None)
            case _:
                _collect_compound_bindings(stmt)

    def _collect_compound_bindings(stmt: ast.stmt) -> None:
        for name in _compound_header_names(stmt):
            mark_bound(name, None)
        for child_block in _compound_child_blocks(stmt):
            visit_block(child_block, top_level=False)

    visit_block(body, top_level=True)
    return _ScopeBindings(
        singles=singles,
        helpers=helpers,
        bound=frozenset(bound),
        mutated_params=frozenset(mutated_params),
        stable=frozenset((params - mutated_params) | top_level_singles),
    )


def _compound_header_names(stmt: ast.stmt) -> Iterator[str]:
    match stmt:
        case ast.For(target=target) | ast.AsyncFor(target=target):
            yield from _targets_names((target,))
        case ast.With(items=items) | ast.AsyncWith(items=items):
            for item in items:
                if item.optional_vars is not None:
                    yield from _targets_names((item.optional_vars,))
        case ast.Try(handlers=handlers) | ast.TryStar(handlers=handlers):
            for handler in handlers:
                if handler.name is not None:
                    yield handler.name
        case ast.Match(cases=cases):
            for case in cases:
                yield from _pattern_names(case.pattern)
        case _:
            pass


def _compound_child_blocks(stmt: ast.stmt) -> Iterator[Sequence[ast.stmt]]:
    match stmt:
        case (
            ast.For(body=body, orelse=orelse)
            | ast.AsyncFor(body=body, orelse=orelse)
            | ast.If(body=body, orelse=orelse)
            | ast.While(body=body, orelse=orelse)
        ):
            yield body
            yield orelse
        case ast.With(body=body) | ast.AsyncWith(body=body):
            yield body
        case (
            ast.Try(body=body, handlers=handlers, orelse=orelse, finalbody=finalbody)
            | ast.TryStar(body=body, handlers=handlers, orelse=orelse, finalbody=finalbody)
        ):
            yield body
            for handler in handlers:
                yield handler.body
            yield orelse
            yield finalbody
        case ast.Match(cases=cases):
            for case in cases:
                yield case.body
        case _:
            pass


def _targets_names(targets: Sequence[ast.AST]) -> set[str]:
    names: set[str] = set()
    for target in targets:
        _collect_target_names(target, names)
    return names


def _collect_target_names(target: ast.AST, names: set[str]) -> None:
    match target:
        case ast.Name(id=name):
            names.add(name)
        case ast.Tuple(elts=elts) | ast.List(elts=elts):
            for elt in elts:
                _collect_target_names(elt, names)
        case ast.Starred(value=value):
            _collect_target_names(value, names)
        case _:
            pass


def _pattern_names(pattern: ast.pattern) -> set[str]:
    names: set[str] = set()
    stack: list[ast.pattern] = [pattern]
    while stack:
        match stack.pop():
            case ast.MatchAs(name=name, pattern=sub):
                if name is not None:
                    names.add(name)
                if sub is not None:
                    stack.append(sub)
            case ast.MatchStar(name=name) if name is not None:
                names.add(name)
            case ast.MatchSequence(patterns=subs) | ast.MatchOr(patterns=subs):
                stack.extend(subs)
            case ast.MatchMapping(patterns=subs, rest=rest):
                if rest is not None:
                    names.add(rest)
                stack.extend(subs)
            case ast.MatchClass(patterns=subs, kwd_patterns=kwd_subs):
                stack.extend(subs)
                stack.extend(kwd_subs)
            case _:
                pass
    return names


def _direct_returns(func: ast.FunctionDef, walrus_names: frozenset[str]) -> Iterator[_ReturnSite]:
    sites: list[_ReturnSite] = []
    _walk_returns(func.body, _EMPTY_NAMES, walrus_names, sites)
    yield from sites


def _walk_returns(
    stmts: Sequence[ast.stmt],
    bounded: frozenset[str],
    walrus_names: frozenset[str],
    out: list[_ReturnSite],
) -> frozenset[str]:
    current = bounded
    for stmt in stmts:
        match stmt:
            case ast.FunctionDef() | ast.AsyncFunctionDef() | ast.ClassDef():
                continue
            case ast.Return(value=value) if value is not None:
                out.append(_ReturnSite(value, current))
            case ast.If():
                current = _walk_if_returns(stmt, current, walrus_names, out)
            case (
                ast.For(body=body, orelse=orelse)
                | ast.AsyncFor(body=body, orelse=orelse)
                | ast.While(body=body, orelse=orelse)
            ):
                current -= _rebound_in_stmt_tree(stmt)
                _walk_returns(body, current, walrus_names, out)
                _walk_returns(orelse, current, walrus_names, out)
            case ast.With(body=body) | ast.AsyncWith(body=body):
                current -= _rebound_in_stmt(stmt)
                current = _walk_returns(body, current, walrus_names, out)
            case ast.Try() | ast.TryStar():
                current = _walk_try_returns(stmt, current, walrus_names, out)
            case ast.Match(cases=cases):
                for case in cases:
                    _walk_returns(case.body, current - _pattern_names(case.pattern), walrus_names, out)
                current -= _rebound_in_stmt_tree(stmt)
            case _:
                current -= _rebound_in_stmt(stmt)
    return current


def _walk_try_returns(
    stmt: ast.Try | ast.TryStar,
    bounded: frozenset[str],
    walrus_names: frozenset[str],
    out: list[_ReturnSite],
) -> frozenset[str]:
    body_rebound = _rebound_in_block(stmt.body)
    body_after = _walk_returns(stmt.body, bounded, walrus_names, out)
    handler_start = bounded - body_rebound
    handler_rebound: set[str] = set()
    for handler in stmt.handlers:
        h_drop = frozenset({handler.name}) if handler.name is not None else _EMPTY_NAMES
        _walk_returns(handler.body, handler_start - h_drop, walrus_names, out)
        handler_rebound.update(h_drop)
        handler_rebound.update(_rebound_in_block(handler.body))
    _walk_returns(stmt.orelse, body_after, walrus_names, out)
    before_final = bounded - body_rebound - _rebound_in_block(stmt.orelse) - handler_rebound
    _walk_returns(stmt.finalbody, before_final, walrus_names, out)
    return bounded - _rebound_in_stmt_tree(stmt)


def _walk_if_returns(
    stmt: ast.If,
    bounded: frozenset[str],
    walrus_names: frozenset[str],
    out: list[_ReturnSite],
) -> frozenset[str]:
    body_bounded = (bounded | _bounded_when_true(stmt.test)) - walrus_names
    body_after = _walk_returns(stmt.body, body_bounded, walrus_names, out)
    else_start = (bounded | _bounded_when_false(stmt.test)) - walrus_names
    if not stmt.orelse:
        return else_start if _always_exits(stmt.body) else bounded & body_after
    else_after = _walk_returns(stmt.orelse, else_start, walrus_names, out)
    body_exits = _always_exits(stmt.body)
    else_exits = _always_exits(stmt.orelse)
    if body_exits and else_exits:
        return _EMPTY_NAMES
    if body_exits:
        return else_after
    if else_exits:
        return body_after
    return body_after & else_after


def _rebound_in_stmt_tree(stmt: ast.stmt) -> frozenset[str]:
    if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return _EMPTY_NAMES
    names: set[str] = set(_rebound_in_stmt(stmt))
    names.update(_compound_header_names(stmt))
    for child_block in _compound_child_blocks(stmt):
        names.update(_rebound_in_block(child_block))
    return frozenset(names)


def _rebound_in_block(stmts: Sequence[ast.stmt]) -> frozenset[str]:
    names: set[str] = set()
    for stmt in stmts:
        names.update(_rebound_in_stmt_tree(stmt))
    return frozenset(names)


def _rebound_in_stmt(stmt: ast.stmt) -> frozenset[str]:
    match stmt:
        case ast.Assign(targets=targets):
            return frozenset(_targets_names(targets))
        case (
            ast.AnnAssign(target=target)
            | ast.AugAssign(target=target)
            | ast.For(target=target)
            | ast.AsyncFor(target=target)
        ):
            return frozenset(_targets_names((target,)))
        case ast.With(items=items) | ast.AsyncWith(items=items):
            return frozenset(
                name
                for item in items
                if item.optional_vars is not None
                for name in _targets_names((item.optional_vars,))
            )
        case _:
            return frozenset()


def _bounded_when_false(test: ast.expr) -> frozenset[str]:
    match test:
        case ast.Compare(left=left, ops=[op], comparators=[right]):
            name = (
                _abs_var_name(left)
                if _is_upper_cut(op, right)
                else _abs_var_name(right)
                if _is_upper_cut(_flip_op(op), left)
                else None
            )
            return frozenset({name}) if name is not None else _EMPTY_NAMES
        case _:
            return _EMPTY_NAMES


def _bounded_when_true(test: ast.expr) -> frozenset[str]:
    match test:
        case ast.Compare(left=left, ops=[op], comparators=[right]):
            name = (
                _abs_var_name(left)
                if _is_below_cut(op, right)
                else _abs_var_name(right)
                if _is_below_cut(_flip_op(op), left)
                else None
            )
            return frozenset({name}) if name is not None else _EMPTY_NAMES
        case _:
            return _EMPTY_NAMES


def _abs_var_name(expr: ast.expr) -> str | None:
    match expr:
        case ast.Call(func=ast.Name(id="abs"), args=[ast.Name(id=name)], keywords=[]):
            return name
        case _:
            return None


def _is_upper_cut(op: ast.cmpop | None, limit_node: ast.expr) -> bool:
    if not (isinstance(limit_node, ast.Constant) and isinstance(limit_node.value, (int, float))) or isinstance(
        limit_node.value, bool
    ):
        return False
    limit = limit_node.value
    return (isinstance(op, ast.GtE) and limit <= _GROUPING_THRESHOLD) or (
        isinstance(op, ast.Gt) and limit < _GROUPING_THRESHOLD
    )


def _is_below_cut(op: ast.cmpop | None, limit_node: ast.expr) -> bool:
    if not (isinstance(limit_node, ast.Constant) and isinstance(limit_node.value, (int, float))) or isinstance(
        limit_node.value, bool
    ):
        return False
    limit = limit_node.value
    return (isinstance(op, ast.Lt) and limit <= _GROUPING_THRESHOLD) or (
        isinstance(op, ast.LtE) and limit < _GROUPING_THRESHOLD
    )


def _flip_op(op: ast.cmpop) -> ast.cmpop | None:
    match op:
        case ast.Lt():
            return ast.Gt()
        case ast.LtE():
            return ast.GtE()
        case ast.Gt():
            return ast.Lt()
        case ast.GtE():
            return ast.LtE()
        case _:
            return None


def _always_exits(stmts: Sequence[ast.stmt]) -> bool:
    for stmt in stmts:
        match stmt:
            case ast.Return() | ast.Raise():
                return True
            case ast.If(body=body, orelse=orelse) if orelse and _always_exits(body) and _always_exits(orelse):
                return True
            case _:
                pass
    return False


def _is_internal(path: Path) -> bool:
    return is_test_path(path) or is_test_support_path(path) or "scripts" in path.parts


def _amounts(text: ast.JoinedStr) -> Iterator[ast.FormattedValue]:
    for index, value in enumerate(text.values):
        if isinstance(value, ast.FormattedValue) and _shows_money(
            before=_fixed_text(text, index - 1), after=_fixed_text(text, index + 1)
        ):
            yield value


def _fixed_text(text: ast.JoinedStr, index: int) -> str:
    match text.values[index : index + 1] if index >= 0 else []:
        case [ast.Constant(value=str() as fixed)]:
            return fixed
        case _:
            return ""


def _shows_money(*, before: str, after: str) -> bool:
    if _CURRENCY_BEFORE.search(before):
        return not _NOT_AN_AMOUNT_AFTER.match(after) and not _RATE_BEFORE_CURRENCY.search(before)
    return _CURRENCY_AFTER.match(after) is not None and not _RATE_BEFORE_NUMBER.search(before)


def _is_logged(text: ast.JoinedStr, context: PythonFileContext) -> bool:
    node: ast.AST | None = text
    while node is not None and not isinstance(node, ast.stmt):
        match node:
            case ast.Call(func=ast.Attribute(value=ast.Name(id=name) | ast.Attribute(attr=name))) if _LOGGER.search(
                name
            ):
                return True
            case _:
                node = context.parents.get(node)
    return False
