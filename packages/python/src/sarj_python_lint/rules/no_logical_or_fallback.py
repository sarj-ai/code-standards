import ast
from bisect import bisect_left
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import timedelta
import re
from typing import TYPE_CHECKING, ClassVar, Final, Literal, final, override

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
from sarj_python_lint.rules._annotation_semantics import AnnotationSemantics
from sarj_python_lint.rules._ast_names import is_none
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Set as AbstractSet
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext


type _FunctionNode = ast.FunctionDef | ast.AsyncFunctionDef
type _ExprKey = tuple[str, ...]
type _ScalarKind = Literal["int", "float", "Decimal", "bool", "timedelta"]

_OR_WORD_RE: Final = re.compile(r"\bor\b")
_FALSY_SCALARS: Final[Mapping[str, _ScalarKind]] = {
    "builtins.int": "int",
    "builtins.float": "float",
    "builtins.bool": "bool",
    "decimal.Decimal": "Decimal",
    "datetime.timedelta": "timedelta",
    "pydantic.NonNegativeInt": "int",
    "pydantic.types.NonNegativeInt": "int",
    "pydantic.NonNegativeFloat": "float",
    "pydantic.types.NonNegativeFloat": "float",
    "pydantic.FiniteFloat": "float",
    "pydantic.types.FiniteFloat": "float",
    "pydantic.NonNegativeDecimal": "Decimal",
    "pydantic.types.NonNegativeDecimal": "Decimal",
}
_SCALAR_PRIORITY: Final[tuple[_ScalarKind, ...]] = ("Decimal", "timedelta", "float", "int", "bool")
_NON_OPTIONAL_BUILTINS: Final = frozenset({"str", "int", "float", "bool", "bytes", "None", "object", "Any"})
_DECIMAL_SOURCES: Final = frozenset({"decimal"})
_TYPING_SOURCES: Final = frozenset({"typing", "typing_extensions"})
_UNWRAPPED_TYPING: Final = frozenset({"Annotated", "Final", "Required", "NotRequired", "ReadOnly"})
_TRANSPARENT_CLASS_WRAPPERS: Final = frozenset(
    {"Annotated", "ClassVar", "Final", "NotRequired", "Optional", "ReadOnly", "Required"}
)
_INIT_METHOD_NAMES: Final = frozenset({"__init__", "__post_init__"})
_BINARY_OPERANDS: Final = 2
_FALSY_LABELS: Final[Mapping[_ScalarKind, str]] = {
    "int": "`0`",
    "float": "`0.0`",
    "Decimal": "`Decimal(0)`",
    "bool": "`False`",
    "timedelta": "`timedelta(0)`",
}

_BAD = """\
def resolve_timeout(within: float | None, default_seconds: float) -> float:
    return within or default_seconds
"""

_GOOD = """\
def resolve_timeout(within: float | None, default_seconds: float) -> float:
    return default_seconds if within is None else within
"""


@dataclass(frozen=True, slots=True)
class _OrCandidate:
    node: ast.BoolOp
    fn_stack: tuple[_FunctionNode, ...]
    owner_class: ast.ClassDef | None
    lambda_params: frozenset[str]
    in_bool_call: bool
    is_bool_return: bool
    narrowed: frozenset[_ExprKey]


@dataclass(frozen=True, slots=True)
class _WalkContext:
    fn_stack: tuple[_FunctionNode, ...] = ()
    owner_class: ast.ClassDef | None = None
    direct_class: ast.ClassDef | None = None
    lambda_params: frozenset[str] = frozenset()
    fn_returns_bool: bool = False


@dataclass(frozen=True, slots=True)
class _ExprFlags:
    in_predicate: bool = False
    in_bool_call: bool = False
    in_or: bool = False
    is_bool_return: bool = False


@dataclass(frozen=True, slots=True)
class _CompWalkResult:
    narrowed: frozenset[_ExprKey]
    ctx: _WalkContext


@dataclass(frozen=True, slots=True)
class _NoneCheck:
    key: _ExprKey
    is_none: bool


@dataclass(frozen=True, slots=True)
class _RawAnnotation:
    annotation: ast.expr
    value: ast.expr | None


@dataclass(frozen=True, slots=True)
class _ArgWithDefault:
    arg: ast.arg
    default: ast.expr | None


@dataclass(frozen=True, slots=True, kw_only=True)
class _AnnotationStep:
    adds_none: bool = False
    more: tuple[ast.expr, ...] = ()
    scalar: _ScalarKind | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class _TypingExpansion:
    adds_none: bool = False
    items: tuple[ast.expr, ...]


_PLAIN_EXPR: Final = _ExprFlags()
_PREDICATE_EXPR: Final = _ExprFlags(in_predicate=True)
_BOOL_CALL_EXPR: Final = _ExprFlags(in_bool_call=True)


@final
class NoLogicalOrFallback(Rule):
    id = "no-logical-or-fallback"
    code = "SARJ729"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Avoid logical-or fallbacks on optional numeric, boolean, or duration values.",
        rationale=(
            "Using `x or default` when `x` is `int | None`, `float | None`, `Decimal | None`, `bool | None`, or "
            "`timedelta | None` treats legitimate falsy values (`0`, `0.0`, `Decimal(0)`, `False`, `timedelta(0)`) as "
            "missing and silently replaces them with the fallback."
        ),
        remediation=(
            "Check for `None` explicitly with `default if x is None else x` so explicit zero or `False` values "
            "are preserved."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Checks `or` expressions whose non-final operand is a name or same-file attribute chain statically "
                "annotated in the file as an optional `int`, `float`, `Decimal`, `bool`, `timedelta`, or "
                "zero-inclusive Pydantic numeric scalar (including `Optional[...]`, `T | None`, `Annotated[...]`, same-file type aliases, "
                "`__init__`/`__post_init__` attribute annotations, nested function annotations, closures, and "
                "same-file class inheritance)."
            ),
            (
                "Skips boolean predicate contexts (`if`, `while`, `assert`, `match` guards, ternary conditions, "
                "`not`, `and`, comprehension filters, and `bool(...)`), operands narrowed non-`None` by preceding "
                "`is None`/`is not None` guards or `assert` checks, strictly positive field bounds (`gt>=0`, `ge>0`), "
                "literal falsy-identity fallbacks such as `x or 0` or `flag or False`, and direct boolean "
                "disjunction returns from `-> bool` functions."
            ),
            "No automatic fix is provided because changing `or` to `is None` alters behavior when zero or `False` was intended to fall through.",
            "Tests, test support, and generated files are excluded.",
        ),
        examples={
            "falsy-zero-timeout-fallback": RuleExample(
                title="Logical or silently drops a 0.0 timeout override",
                outcome=ExampleOutcome.MATCH,
                files={"app/timeouts.py": _BAD},
                focus_path="app/timeouts.py",
                expected_count=1,
                public=True,
            ),
            "explicit-none-timeout-fallback": RuleExample(
                title="Explicit None check preserves 0.0 overrides",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/timeouts.py": _GOOD},
                focus_path="app/timeouts.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            is_test_path(context.path)
            or is_test_support_path(context.path)
            or _OR_WORD_RE.search(context.source) is None
            or context.generated
            or (tree := context.tree) is None
        ):
            return []
        or_lines = _or_line_numbers(context.source)
        if not or_lines or not (candidates := _collect_candidates(tree, or_lines)):
            return []
        type_index = _AnnotationIndex(context, tree)
        findings = [
            diagnostic
            for candidate in candidates
            if (diagnostic := self._check_candidate(candidate, type_index, context)) is not None
        ]
        return sorted(findings, key=lambda item: (item.line, item.col))

    def _check_candidate(
        self, candidate: _OrCandidate, type_index: _AnnotationIndex, context: PythonFileContext
    ) -> Diagnostic | None:
        node = candidate.node
        for idx, lhs in enumerate(node.values[:-1]):
            if not isinstance(lhs, ast.Name | ast.Attribute):
                continue
            key = _expr_key(lhs)
            if (
                (key is not None and key in candidate.narrowed)
                or (scalar_kind := type_index.optional_scalar_kind(lhs, candidate)) is None
                or _is_excluded_or_operand(candidate, idx, scalar_kind, context)
            ):
                continue
            if (candidate.in_bool_call and context.imports.builtin_is_unshadowed("bool")) or (
                context.suppressions.is_suppressed(node.lineno, self.code)
            ):
                return None
            return _build_diagnostic(node, lhs, scalar_kind, context.path, self.code)
        return None


def _is_excluded_or_operand(
    candidate: _OrCandidate, idx: int, scalar_kind: _ScalarKind, context: PythonFileContext
) -> bool:
    values = candidate.node.values
    if idx == len(values) - _BINARY_OPERANDS and _is_falsy_identity(values[idx + 1], scalar_kind, context):
        return True
    return scalar_kind == "bool" and candidate.is_bool_return and _has_bool_disjunction_rhs(values[idx + 1 :])


def _build_diagnostic(node: ast.BoolOp, lhs: ast.expr, scalar_kind: _ScalarKind, path: Path, code: str) -> Diagnostic:
    lhs_text = ast.unparse(lhs)
    if len(node.values) == _BINARY_OPERANDS:
        rhs = node.values[1]
        match rhs:
            case ast.IfExp() | ast.Lambda() | ast.NamedExpr():
                rhs_text = f"({ast.unparse(rhs)})"
            case _:
                rhs_text = ast.unparse(rhs)
        message = (
            f"`{lhs_text} or ...` treats falsy {_FALSY_LABELS[scalar_kind]} as missing on optional "
            f"`{scalar_kind}`; use `{rhs_text} if {lhs_text} is None else {lhs_text}` to fall back only on `None`."
        )
    else:
        message = (
            f"`{lhs_text} or ...` treats falsy {_FALSY_LABELS[scalar_kind]} as missing on optional "
            f"`{scalar_kind}`; check `{lhs_text} is None` explicitly to fall back only on `None`."
        )
    return Diagnostic(
        path=path,
        line=node.lineno,
        col=node.col_offset + 1,
        code=code,
        severity=Severity.ERROR,
        message=message,
    )


def _has_bool_disjunction_rhs(values: Sequence[ast.expr]) -> bool:
    return any(isinstance(value, ast.Compare | ast.BoolOp | ast.UnaryOp) for value in values)


def _or_line_numbers(source: str) -> tuple[int, ...]:
    return tuple(
        lineno
        for lineno, line in enumerate(source.splitlines(), start=1)
        if "or" in line and _OR_WORD_RE.search(line) is not None
    )


def _span_has_or(node: ast.stmt, or_lines: tuple[int, ...]) -> bool:
    end_lineno = node.end_lineno
    if end_lineno is None:
        return True
    idx = bisect_left(or_lines, node.lineno)
    return idx < len(or_lines) and or_lines[idx] <= end_lineno


def _collect_candidates(tree: ast.Module, or_lines: tuple[int, ...]) -> list[_OrCandidate]:
    collector = _CandidateCollector(or_lines)
    collector.walk_block(tree.body, _WalkContext(), frozenset())
    return collector.candidates


@final
class _CandidateCollector:
    def __init__(self, or_lines: tuple[int, ...]) -> None:
        self._or_lines = or_lines
        self.candidates: list[_OrCandidate] = []

    def walk_block(
        self, stmts: Sequence[ast.stmt], ctx: _WalkContext, narrowed: frozenset[_ExprKey]
    ) -> frozenset[_ExprKey]:
        cur = narrowed
        for stmt in stmts:
            cur = self._walk_stmt(stmt, ctx, cur)
        return cur

    def _walk_stmt(self, stmt: ast.stmt, ctx: _WalkContext, narrowed: frozenset[_ExprKey]) -> frozenset[_ExprKey]:
        has_or = _span_has_or(stmt, self._or_lines)
        match stmt:
            case ast.FunctionDef() | ast.AsyncFunctionDef():
                if has_or:
                    self._walk_function(stmt, ctx, narrowed)
            case ast.ClassDef():
                if has_or:
                    self._walk_class(stmt, ctx, narrowed)
            case ast.Expr(value=value):
                if has_or:
                    self._walk_expr(value, ctx, narrowed, _PLAIN_EXPR)
            case ast.Return(value=value) if value is not None:
                if has_or:
                    self._walk_expr(value, ctx, narrowed, _ExprFlags(is_bool_return=ctx.fn_returns_bool))
            case ast.Assign(targets=targets, value=value):
                return self._walk_assign(targets, value, ctx, narrowed, has_or=has_or)
            case ast.AnnAssign(target=target, value=value):
                return self._walk_ann_assign(target, value, ctx, narrowed, has_or=has_or)
            case ast.AugAssign(target=target, value=value):
                if has_or:
                    self._walk_expr(target, ctx, narrowed, _PLAIN_EXPR)
                    self._walk_expr(value, ctx, narrowed, _PLAIN_EXPR)
            case ast.If():
                return self._walk_if(stmt, ctx, narrowed, has_or=has_or)
            case ast.Assert(test=test, msg=msg):
                if has_or:
                    self._walk_expr(test, ctx, narrowed, _PREDICATE_EXPR)
                    if msg is not None:
                        self._walk_expr(msg, ctx, narrowed, _PLAIN_EXPR)
                return narrowed | _test_not_none_keys(test)
            case _:
                return self._walk_compound_stmt(stmt, ctx, narrowed, has_or=has_or)
        return narrowed

    def _walk_compound_stmt(
        self, stmt: ast.stmt, ctx: _WalkContext, narrowed: frozenset[_ExprKey], *, has_or: bool
    ) -> frozenset[_ExprKey]:
        if not has_or:
            return _invalidate_keys(narrowed, _assigned_keys_in_block([stmt])) if narrowed else narrowed
        match stmt:
            case (
                ast.For(iter=iter_expr, target=target, body=body, orelse=orelse)
                | ast.AsyncFor(iter=iter_expr, target=target, body=body, orelse=orelse)
            ):
                self._walk_expr(iter_expr, ctx, narrowed, _PLAIN_EXPR)
                loop_mutated = _target_keys(target) | _block_mutated_if_needed(body, narrowed)
                loop_narrowed = _invalidate_keys(narrowed, loop_mutated)
                self.walk_block(body, ctx, loop_narrowed)
                self.walk_block(orelse, ctx, loop_narrowed)
                return _invalidate_keys(loop_narrowed, _block_mutated_if_needed(orelse, loop_narrowed))
            case ast.While(test=test, body=body, orelse=orelse):
                loop_narrowed = _invalidate_keys(narrowed, _block_mutated_if_needed(body, narrowed))
                self._walk_expr(test, ctx, loop_narrowed, _PREDICATE_EXPR)
                self.walk_block(body, ctx, loop_narrowed | _test_not_none_keys(test))
                self.walk_block(orelse, ctx, loop_narrowed)
                return _invalidate_keys(loop_narrowed, _block_mutated_if_needed(orelse, loop_narrowed))
            case ast.With(items=items, body=body) | ast.AsyncWith(items=items, body=body):
                return self._walk_with(items, body, ctx, narrowed)
            case ast.Try() | ast.TryStar():
                return self._walk_try(stmt, ctx, narrowed)
            case ast.Match(subject=subject, cases=cases):
                return self._walk_match(subject, cases, ctx, narrowed)
            case ast.Raise(exc=exc, cause=cause):
                if exc is not None:
                    self._walk_expr(exc, ctx, narrowed, _PLAIN_EXPR)
                if cause is not None:
                    self._walk_expr(cause, ctx, narrowed, _PLAIN_EXPR)
            case ast.Delete(targets=targets):
                for target in targets:
                    self._walk_expr(target, ctx, narrowed, _PLAIN_EXPR)
                return _invalidate_keys(narrowed, _targets_keys(targets)) if narrowed else narrowed
            case _:
                pass
        return narrowed

    def _walk_assign(
        self,
        targets: Sequence[ast.expr],
        value: ast.expr,
        ctx: _WalkContext,
        narrowed: frozenset[_ExprKey],
        *,
        has_or: bool,
    ) -> frozenset[_ExprKey]:
        if has_or:
            self._walk_expr(value, ctx, narrowed, _PLAIN_EXPR)
            for target in targets:
                self._walk_target_expr(target, ctx, narrowed)
        if not narrowed:
            return narrowed
        tkeys = _targets_keys(targets)
        if len(targets) == 1 and _is_non_none_constant(value):
            return _invalidate_child_keys(narrowed, tkeys)
        return _invalidate_keys(narrowed, tkeys)

    def _walk_ann_assign(
        self,
        target: ast.expr,
        value: ast.expr | None,
        ctx: _WalkContext,
        narrowed: frozenset[_ExprKey],
        *,
        has_or: bool,
    ) -> frozenset[_ExprKey]:
        if has_or:
            if value is not None:
                self._walk_expr(value, ctx, narrowed, _PLAIN_EXPR)
            self._walk_target_expr(target, ctx, narrowed)
        if not narrowed or value is None:
            return narrowed
        tkeys = _target_keys(target)
        if _is_non_none_constant(value):
            return _invalidate_child_keys(narrowed, tkeys)
        return _invalidate_keys(narrowed, tkeys)

    def _walk_if(
        self, stmt: ast.If, ctx: _WalkContext, narrowed: frozenset[_ExprKey], *, has_or: bool
    ) -> frozenset[_ExprKey]:
        not_none_keys = _test_not_none_keys(stmt.test)
        is_none_keys = _test_is_none_keys(stmt.test)
        if has_or:
            self._walk_expr(stmt.test, ctx, narrowed, _PREDICATE_EXPR)
            self.walk_block(stmt.body, ctx, narrowed | not_none_keys)
            self.walk_block(stmt.orelse, ctx, narrowed | is_none_keys)
        if not narrowed and not is_none_keys and not not_none_keys:
            return narrowed
        body_mutated = _assigned_keys_in_block(stmt.body)
        orelse_mutated = _assigned_keys_in_block(stmt.orelse)
        post = _invalidate_keys(narrowed, body_mutated | orelse_mutated)
        if is_none_keys and _stmt_always_exits(stmt.body):
            post |= frozenset(k for k in is_none_keys if not _key_affected(k, orelse_mutated))
        elif (assigned_key := _if_assigned_non_none_key(stmt, orelse_mutated)) is not None:
            post |= frozenset((assigned_key,))
        if not_none_keys and stmt.orelse and _stmt_always_exits(stmt.orelse):
            post |= frozenset(k for k in not_none_keys if not _key_affected(k, body_mutated))
        return post

    def _walk_with(
        self, items: Sequence[ast.withitem], body: Sequence[ast.stmt], ctx: _WalkContext, narrowed: frozenset[_ExprKey]
    ) -> frozenset[_ExprKey]:
        cur = narrowed
        for item in items:
            self._walk_expr(item.context_expr, ctx, cur, _PLAIN_EXPR)
            if item.optional_vars is not None:
                self._walk_target_expr(item.optional_vars, ctx, cur)
                if cur:
                    cur = _invalidate_keys(cur, _target_keys(item.optional_vars))
        self.walk_block(body, ctx, cur)
        return _invalidate_keys(cur, _block_mutated_if_needed(body, cur))

    def _walk_try(
        self, stmt: ast.Try | ast.TryStar, ctx: _WalkContext, narrowed: frozenset[_ExprKey]
    ) -> frozenset[_ExprKey]:
        post_body = self.walk_block(stmt.body, ctx, narrowed)
        body_mutated = _block_mutated_if_needed(stmt.body, narrowed)
        handler_base = _invalidate_keys(narrowed, body_mutated)
        all_mutated = set(body_mutated)
        for handler in stmt.handlers:
            h_narrowed = _invalidate_keys(handler_base, frozenset(((handler.name,),))) if handler.name else handler_base
            self.walk_block(handler.body, ctx, h_narrowed)
            if narrowed:
                all_mutated.update(_assigned_keys_in_block(handler.body))
        self.walk_block(stmt.orelse, ctx, post_body)
        if narrowed:
            all_mutated.update(_assigned_keys_in_block(stmt.orelse))
        final_base = _invalidate_keys(narrowed, frozenset(all_mutated))
        self.walk_block(stmt.finalbody, ctx, final_base)
        if narrowed:
            all_mutated.update(_assigned_keys_in_block(stmt.finalbody))
        return _invalidate_keys(narrowed, frozenset(all_mutated))

    def _walk_match(
        self, subject: ast.expr, cases: Sequence[ast.match_case], ctx: _WalkContext, narrowed: frozenset[_ExprKey]
    ) -> frozenset[_ExprKey]:
        self._walk_expr(subject, ctx, narrowed, _PLAIN_EXPR)
        all_mutated: set[_ExprKey] = set()
        for case in cases:
            pat_names = _pattern_bound_keys(case.pattern)
            case_narrowed = _invalidate_keys(narrowed, pat_names)
            if case.guard is not None:
                self._walk_expr(case.guard, ctx, case_narrowed, _PREDICATE_EXPR)
                case_narrowed |= _test_not_none_keys(case.guard)
            self.walk_block(case.body, ctx, case_narrowed)
            if narrowed:
                all_mutated.update(pat_names)
                all_mutated.update(_assigned_keys_in_block(case.body))
        return _invalidate_keys(narrowed, frozenset(all_mutated))

    def _walk_function(self, stmt: _FunctionNode, ctx: _WalkContext, narrowed: frozenset[_ExprKey]) -> None:
        for dec in stmt.decorator_list:
            self._walk_expr(dec, ctx, narrowed, _PLAIN_EXPR)
        self._walk_arg_defaults(stmt.args, ctx, narrowed)
        if ctx.direct_class is not None:
            child_owner: ast.ClassDef | None = ctx.direct_class
        elif ctx.owner_class is not None and "self" not in _arg_names(stmt.args):
            child_owner = ctx.owner_class
        else:
            child_owner = None
        child_ctx = _WalkContext(
            fn_stack=(*ctx.fn_stack, stmt),
            owner_class=child_owner,
            direct_class=None,
            lambda_params=frozenset(),
            fn_returns_bool=_returns_bool(stmt),
        )
        self.walk_block(stmt.body, child_ctx, frozenset())

    def _walk_class(self, stmt: ast.ClassDef, ctx: _WalkContext, narrowed: frozenset[_ExprKey]) -> None:
        for dec in stmt.decorator_list:
            self._walk_expr(dec, ctx, narrowed, _PLAIN_EXPR)
        for base in stmt.bases:
            self._walk_expr(base, ctx, narrowed, _PLAIN_EXPR)
        for kw in stmt.keywords:
            self._walk_expr(kw.value, ctx, narrowed, _PLAIN_EXPR)
        child_ctx = _WalkContext(
            fn_stack=ctx.fn_stack,
            owner_class=ctx.owner_class,
            direct_class=stmt,
            lambda_params=ctx.lambda_params,
            fn_returns_bool=False,
        )
        self.walk_block(stmt.body, child_ctx, frozenset())

    def _walk_arg_defaults(self, args: ast.arguments, ctx: _WalkContext, narrowed: frozenset[_ExprKey]) -> None:
        for default in args.defaults:
            self._walk_expr(default, ctx, narrowed, _PLAIN_EXPR)
        for kw_default in args.kw_defaults:
            if kw_default is not None:
                self._walk_expr(kw_default, ctx, narrowed, _PLAIN_EXPR)

    def _walk_target_expr(self, target: ast.expr, ctx: _WalkContext, narrowed: frozenset[_ExprKey]) -> None:
        match target:
            case ast.Name():
                return
            case ast.Attribute(value=value):
                self._walk_expr(value, ctx, narrowed, _PLAIN_EXPR)
            case ast.Subscript(value=value, slice=slice_expr):
                self._walk_expr(value, ctx, narrowed, _PLAIN_EXPR)
                self._walk_expr(slice_expr, ctx, narrowed, _PLAIN_EXPR)
            case ast.Tuple(elts=elts) | ast.List(elts=elts):
                for elt in elts:
                    self._walk_target_expr(elt, ctx, narrowed)
            case ast.Starred(value=value):
                self._walk_target_expr(value, ctx, narrowed)
            case _:
                pass

    def _walk_expr(self, expr: ast.expr, ctx: _WalkContext, narrowed: frozenset[_ExprKey], flags: _ExprFlags) -> None:
        match expr:
            case ast.Name() | ast.Constant():
                return
            case ast.BoolOp():
                self._walk_boolop(expr, ctx, narrowed, flags)
            case ast.Call():
                self._walk_call(expr, ctx, narrowed)
            case (
                ast.Attribute(value=value)
                | ast.Starred(value=value)
                | ast.Await(value=value)
                | ast.YieldFrom(value=value)
                | ast.NamedExpr(value=value)
            ):
                self._walk_expr(value, ctx, narrowed, _PLAIN_EXPR)
            case ast.BinOp(left=left, right=right):
                self._walk_expr(left, ctx, narrowed, _PLAIN_EXPR)
                self._walk_expr(right, ctx, narrowed, _PLAIN_EXPR)
            case ast.Subscript(value=value, slice=slice_expr):
                self._walk_expr(value, ctx, narrowed, _PLAIN_EXPR)
                self._walk_expr(slice_expr, ctx, narrowed, _PLAIN_EXPR)
            case ast.Compare(left=left, comparators=comparators):
                self._walk_expr(left, ctx, narrowed, _PLAIN_EXPR)
                for comp in comparators:
                    self._walk_expr(comp, ctx, narrowed, _PLAIN_EXPR)
            case ast.UnaryOp(op=ast.Not(), operand=operand):
                self._walk_expr(operand, ctx, narrowed, _PREDICATE_EXPR)
            case ast.UnaryOp(operand=operand):
                self._walk_expr(operand, ctx, narrowed, _PLAIN_EXPR)
            case ast.Tuple(elts=elts) | ast.List(elts=elts) | ast.Set(elts=elts):
                for elt in elts:
                    self._walk_expr(elt, ctx, narrowed, _PLAIN_EXPR)
            case _:
                self._walk_other_expr(expr, ctx, narrowed)

    def _walk_other_expr(self, expr: ast.expr, ctx: _WalkContext, narrowed: frozenset[_ExprKey]) -> None:
        match expr:
            case ast.Dict(keys=keys, values=values):
                for key in keys:
                    if key is not None:
                        self._walk_expr(key, ctx, narrowed, _PLAIN_EXPR)
                for val in values:
                    self._walk_expr(val, ctx, narrowed, _PLAIN_EXPR)
            case ast.JoinedStr(values=values):
                for val in values:
                    self._walk_expr(val, ctx, narrowed, _PLAIN_EXPR)
            case ast.FormattedValue(value=value, format_spec=spec):
                self._walk_expr(value, ctx, narrowed, _PLAIN_EXPR)
                if spec is not None:
                    self._walk_expr(spec, ctx, narrowed, _PLAIN_EXPR)
            case ast.IfExp(test=test, body=body, orelse=orelse):
                self._walk_expr(test, ctx, narrowed, _PREDICATE_EXPR)
                self._walk_expr(body, ctx, narrowed | _test_not_none_keys(test), _PLAIN_EXPR)
                self._walk_expr(orelse, ctx, narrowed | _test_is_none_keys(test), _PLAIN_EXPR)
            case ast.ListComp() | ast.SetComp() | ast.GeneratorExp() | ast.DictComp():
                self._walk_comp_expr(expr, ctx, narrowed)
            case ast.Lambda():
                self._walk_lambda_expr(expr, ctx, narrowed)
            case ast.Yield(value=value) if value is not None:
                self._walk_expr(value, ctx, narrowed, _PLAIN_EXPR)
            case ast.Slice(lower=lower, upper=upper, step=step):
                for bound in (lower, upper, step):
                    if bound is not None:
                        self._walk_expr(bound, ctx, narrowed, _PLAIN_EXPR)
            case _:
                pass

    def _walk_comp_expr(
        self,
        expr: ast.ListComp | ast.SetComp | ast.GeneratorExp | ast.DictComp,
        ctx: _WalkContext,
        narrowed: frozenset[_ExprKey],
    ) -> None:
        comp = self._walk_comprehensions(expr.generators, ctx, narrowed)
        match expr:
            case ast.DictComp(key=key, value=value):
                self._walk_expr(key, comp.ctx, comp.narrowed, _PLAIN_EXPR)
                self._walk_expr(value, comp.ctx, comp.narrowed, _PLAIN_EXPR)
            case _:
                self._walk_expr(expr.elt, comp.ctx, comp.narrowed, _PLAIN_EXPR)

    def _walk_lambda_expr(self, expr: ast.Lambda, ctx: _WalkContext, narrowed: frozenset[_ExprKey]) -> None:
        self._walk_arg_defaults(expr.args, ctx, narrowed)
        names = _arg_names(expr.args)
        lam_ctx = _WalkContext(
            fn_stack=ctx.fn_stack,
            owner_class=None if "self" in names else ctx.owner_class,
            direct_class=None,
            lambda_params=ctx.lambda_params | names,
            fn_returns_bool=False,
        )
        lam_narrowed = _invalidate_keys(narrowed, frozenset((n,) for n in names))
        self._walk_expr(expr.body, lam_ctx, lam_narrowed, _PLAIN_EXPR)

    def _walk_boolop(
        self, expr: ast.BoolOp, ctx: _WalkContext, narrowed: frozenset[_ExprKey], flags: _ExprFlags
    ) -> None:
        if isinstance(expr.op, ast.And):
            cur = narrowed
            for val in expr.values:
                self._walk_expr(val, ctx, cur, _PREDICATE_EXPR)
                cur |= _test_not_none_keys(val)
            return
        if (
            not flags.in_predicate
            and not flags.in_or
            and len(expr.values) >= _BINARY_OPERANDS
            and any(isinstance(v, ast.Name | ast.Attribute) for v in expr.values[:-1])
        ):
            self.candidates.append(
                _OrCandidate(
                    node=expr,
                    fn_stack=ctx.fn_stack,
                    owner_class=ctx.owner_class,
                    lambda_params=ctx.lambda_params,
                    in_bool_call=flags.in_bool_call,
                    is_bool_return=flags.is_bool_return,
                    narrowed=narrowed,
                )
            )
        child_flags = _ExprFlags(
            in_predicate=flags.in_predicate,
            in_bool_call=flags.in_bool_call,
            in_or=True,
            is_bool_return=False,
        )
        cur = narrowed
        for val in expr.values:
            self._walk_expr(val, ctx, cur, child_flags)
            cur |= _test_is_none_keys(val)

    def _walk_call(self, expr: ast.Call, ctx: _WalkContext, narrowed: frozenset[_ExprKey]) -> None:
        self._walk_expr(expr.func, ctx, narrowed, _PLAIN_EXPR)
        match expr:
            case ast.Call(func=ast.Name(id="bool"), args=[arg], keywords=[]):
                self._walk_expr(arg, ctx, narrowed, _BOOL_CALL_EXPR)
                return
            case _:
                pass
        for arg in expr.args:
            self._walk_expr(arg, ctx, narrowed, _PLAIN_EXPR)
        for kw in expr.keywords:
            self._walk_expr(kw.value, ctx, narrowed, _PLAIN_EXPR)

    def _walk_comprehensions(
        self, gens: Sequence[ast.comprehension], ctx: _WalkContext, narrowed: frozenset[_ExprKey]
    ) -> _CompWalkResult:
        cur = narrowed
        bound: set[str] = set()
        for gen in gens:
            self._walk_expr(gen.iter, ctx, cur, _PLAIN_EXPR)
            tkeys = _target_keys(gen.target)
            bound.update(k[0] for k in tkeys if len(k) == 1)
            cur = _invalidate_keys(cur, tkeys)
            for if_expr in gen.ifs:
                self._walk_expr(if_expr, ctx, cur, _PREDICATE_EXPR)
                cur |= _test_not_none_keys(if_expr)
        if not bound:
            return _CompWalkResult(cur, ctx)
        comp_ctx = _WalkContext(
            fn_stack=ctx.fn_stack,
            owner_class=ctx.owner_class,
            direct_class=None,
            lambda_params=ctx.lambda_params | frozenset(bound),
            fn_returns_bool=False,
        )
        return _CompWalkResult(cur, comp_ctx)


@final
class _RawClassIndex:
    __slots__ = ("declared", "param_assigns", "raw_attrs")

    def __init__(self) -> None:
        self.raw_attrs: dict[str, _RawAnnotation] = {}
        self.param_assigns: dict[str, ast.expr] = {}
        self.declared: set[str] = set()


@final
class _AnnotationIndex:
    def __init__(self, context: PythonFileContext, tree: ast.Module) -> None:
        self._context = context
        self._tree = tree
        self._alias_names: frozenset[str] = _possible_alias_names(tree)
        self._module_indexed = False
        self._module_raw: dict[str, _RawAnnotation] = {}
        self._classes_indexed = False
        self._class_by_name: dict[str, ast.ClassDef] = {}
        self._raw_classes: dict[ast.ClassDef, _RawClassIndex] = {}
        self._fn_raw: dict[_FunctionNode, dict[str, _RawAnnotation]] = {}
        self._fn_bound: dict[_FunctionNode, frozenset[str]] = {}
        self._scalar_cache: dict[int, _ScalarKind | None] = {}
        self._class_name_cache: dict[int, str | None] = {}

    def optional_scalar_kind(self, expr: ast.expr, candidate: _OrCandidate) -> _ScalarKind | None:
        match expr:
            case ast.Name(id=name):
                return self._resolve_name_scalar(name, candidate)
            case ast.Attribute():
                key = _expr_key(expr)
                if key is None or len(key) < _BINARY_OPERANDS:
                    return None
                return self._resolve_attr_scalar(key, candidate)
            case _:
                return None

    def _resolve_name_scalar(self, name: str, candidate: _OrCandidate) -> _ScalarKind | None:
        if name in candidate.lambda_params:
            return None
        for fn in reversed(candidate.fn_stack):
            if (raw := self._ensure_fn_raw(fn).get(name)) is not None:
                return self._eval_raw_scalar(raw)
            if name in self._ensure_fn_bound(fn):
                return None
        self._ensure_module_raw()
        if (raw := self._module_raw.get(name)) is not None:
            return self._eval_raw_scalar(raw)
        return None

    def _resolve_attr_scalar(self, parts: _ExprKey, candidate: _OrCandidate) -> _ScalarKind | None:
        if (cur_cls := self._resolve_root_class(parts[0], candidate)) is None:
            return None
        for attr in parts[1:-1]:
            if (next_name := self._resolve_class_attr_type(cur_cls, attr)) is None:
                return None
            self._ensure_classes()
            if (cur_cls := self._class_by_name.get(next_name)) is None:
                return None
        return self._resolve_class_attr_scalar(cur_cls, parts[-1])

    def _resolve_root_class(self, root: str, candidate: _OrCandidate) -> ast.ClassDef | None:
        if root == "self" and candidate.owner_class is not None:
            return candidate.owner_class
        if root in candidate.lambda_params:
            return None
        for fn in reversed(candidate.fn_stack):
            if (raw := self._ensure_fn_raw(fn).get(root)) is not None:
                if (cls_name := self._eval_raw_class_name(raw)) is None:
                    return None
                self._ensure_classes()
                return self._class_by_name.get(cls_name)
            if root in self._ensure_fn_bound(fn):
                return None
        self._ensure_module_raw()
        if (raw := self._module_raw.get(root)) is None or (cls_name := self._eval_raw_class_name(raw)) is None:
            return None
        self._ensure_classes()
        return self._class_by_name.get(cls_name)

    def _resolve_class_attr_scalar(
        self, cls: ast.ClassDef, attr: str, visiting: set[ast.ClassDef] | None = None
    ) -> _ScalarKind | None:
        raw_cls = self._ensure_raw_class(cls)
        if (raw := raw_cls.raw_attrs.get(attr)) is not None:
            return self._eval_raw_scalar(raw)
        if attr in raw_cls.declared or not cls.bases:
            return None
        active: set[ast.ClassDef] = set() if visiting is None else visiting
        if cls in active:
            return None
        active.add(cls)
        self._ensure_classes()
        result: _ScalarKind | None = None
        for base in cls.bases:
            if (base_cls := self._lookup_base_class(base)) is None:
                continue
            if (found := self._resolve_class_attr_scalar(base_cls, attr, active)) is not None:
                result = found
                break
        active.discard(cls)
        return result

    def _resolve_class_attr_type(
        self, cls: ast.ClassDef, attr: str, visiting: set[ast.ClassDef] | None = None
    ) -> str | None:
        raw_cls = self._ensure_raw_class(cls)
        if (raw := raw_cls.raw_attrs.get(attr)) is not None:
            return self._eval_raw_class_name(raw)
        if (param_ann := raw_cls.param_assigns.get(attr)) is not None:
            return self._eval_class_name_expr(param_ann)
        if attr in raw_cls.declared or not cls.bases:
            return None
        active: set[ast.ClassDef] = set() if visiting is None else visiting
        if cls in active:
            return None
        active.add(cls)
        self._ensure_classes()
        result: str | None = None
        for base in cls.bases:
            if (base_cls := self._lookup_base_class(base)) is None:
                continue
            if (found := self._resolve_class_attr_type(base_cls, attr, active)) is not None:
                result = found
                break
        active.discard(cls)
        return result

    def _lookup_base_class(self, base: ast.expr) -> ast.ClassDef | None:
        match base:
            case ast.Subscript(value=ast.Name(id=name)) | ast.Name(id=name):
                return self._class_by_name.get(name)
            case _:
                return None

    def _ensure_module_raw(self) -> None:
        if self._module_indexed:
            return
        self._module_indexed = True
        for stmt in self._tree.body:
            match stmt:
                case ast.AnnAssign(target=ast.Name(id=name), annotation=ann, value=val):
                    self._module_raw[name] = _RawAnnotation(ann, val)
                case _:
                    pass

    def _ensure_classes(self) -> None:
        if self._classes_indexed:
            return
        self._classes_indexed = True
        for cls in _collect_class_defs(self._tree.body):
            self._class_by_name[cls.name] = cls

    def _ensure_raw_class(self, cls: ast.ClassDef) -> _RawClassIndex:
        if (cached := self._raw_classes.get(cls)) is not None:
            return cached
        info = _RawClassIndex()
        for stmt in cls.body:
            match stmt:
                case ast.AnnAssign(target=ast.Name(id=attr), annotation=ann, value=val):
                    info.declared.add(attr)
                    info.raw_attrs[attr] = _RawAnnotation(ann, val)
                case _:
                    pass
        for stmt in cls.body:
            match stmt:
                case ast.FunctionDef(name=name) | ast.AsyncFunctionDef(name=name) if name in _INIT_METHOD_NAMES:
                    _collect_init_raw_attrs(stmt, info)
                case _:
                    pass
        self._raw_classes[cls] = info
        return info

    def _ensure_fn_raw(self, fn: _FunctionNode) -> Mapping[str, _RawAnnotation]:
        if (cached := self._fn_raw.get(fn)) is not None:
            return cached
        raw: dict[str, _RawAnnotation] = {
            item.arg.arg: _RawAnnotation(item.arg.annotation, item.default)
            for item in _iter_args_with_defaults(fn.args)
            if item.arg.annotation is not None
        }
        for stmt in _iter_fn_owned_stmts(fn.body):
            match stmt:
                case ast.AnnAssign(target=ast.Name(id=name), annotation=ann, value=val):
                    raw[name] = _RawAnnotation(ann, val)
                case _:
                    pass
        self._fn_raw[fn] = raw
        return raw

    def _ensure_fn_bound(self, fn: _FunctionNode) -> frozenset[str]:
        if (cached := self._fn_bound.get(fn)) is not None:
            return cached
        bound = _fn_bound_names(fn)
        self._fn_bound[fn] = bound
        return bound

    def _eval_raw_scalar(self, raw: _RawAnnotation) -> _ScalarKind | None:
        if raw.value is not None and _is_positive_bound_call(raw.value):
            return None
        key = id(raw.annotation)
        if key in self._scalar_cache:
            return self._scalar_cache[key]
        result = _optional_scalar_annotation(raw.annotation, self._context, self._alias_names)
        self._scalar_cache[key] = result
        return result

    def _eval_raw_class_name(self, raw: _RawAnnotation) -> str | None:
        if self._eval_raw_scalar(raw) is not None:
            return None
        return self._eval_class_name_expr(raw.annotation)

    def _eval_class_name_expr(self, annotation: ast.expr) -> str | None:
        key = id(annotation)
        if key in self._class_name_cache:
            return self._class_name_cache[key]
        result = _unwrap_class_name(annotation, self._context, self._alias_names)
        self._class_name_cache[key] = result
        return result


def _collect_init_raw_attrs(fn: _FunctionNode, info: _RawClassIndex) -> None:
    param_anns: dict[str, ast.expr] = {
        arg.arg: arg.annotation
        for arg in (*fn.args.posonlyargs, *fn.args.args, *fn.args.kwonlyargs)
        if arg.annotation is not None and arg.arg != "self"
    }
    for stmt in _iter_fn_owned_stmts(fn.body):
        match stmt:
            case ast.AnnAssign(target=ast.Attribute(value=ast.Name(id="self"), attr=attr), annotation=ann, value=val):
                if attr not in info.declared:
                    info.declared.add(attr)
                    info.raw_attrs[attr] = _RawAnnotation(ann, val)
            case ast.Assign(
                targets=[ast.Attribute(value=ast.Name(id="self"), attr=attr)], value=ast.Name(id=param)
            ) if param in param_anns and attr not in info.declared:
                info.param_assigns.setdefault(attr, param_anns[param])
            case _:
                pass


def _possible_alias_names(tree: ast.Module) -> frozenset[str]:
    names: set[str] = set()
    has_type_alias_import = False
    for stmt in tree.body:
        match stmt:
            case ast.TypeAlias(name=ast.Name(id=alias), type_params=[]):
                names.add(alias)
            case _ if _imports_type_alias(stmt):
                has_type_alias_import = True
            case _:
                pass
    if has_type_alias_import:
        names.update(
            stmt.target.id
            for stmt in tree.body
            if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name) and stmt.value is not None
        )
    return frozenset(names)


def _imports_type_alias(stmt: ast.stmt) -> bool:
    match stmt:
        case ast.ImportFrom(module=mod, names=aliases) if mod in _TYPING_SOURCES:
            return any(a.name == "TypeAlias" for a in aliases)
        case ast.Import(names=aliases):
            return any(a.name in _TYPING_SOURCES for a in aliases)
        case _:
            return False


def _annotation_may_use_alias(annotation: ast.expr, alias_names: frozenset[str]) -> bool:
    if not alias_names:
        return False
    pending: list[ast.expr] = [annotation]
    while pending:
        match pending.pop():
            case ast.Name(id=name) if name in alias_names:
                return True
            case ast.Constant(value=str()):
                return True
            case ast.BinOp(left=left, right=right):
                pending.extend((left, right))
            case ast.Subscript(value=value, slice=slice_expr):
                pending.extend((value, slice_expr))
            case ast.Tuple(elts=elts):
                pending.extend(elts)
            case _:
                pass
    return False


def _optional_scalar_annotation(
    annotation: ast.expr, context: PythonFileContext, alias_names: frozenset[str]
) -> _ScalarKind | None:
    match annotation:
        case ast.Name(id=name) if name not in alias_names:
            return None
        case _:
            pass
    use_semantics = _annotation_may_use_alias(annotation, alias_names)
    aliases = context.annotation_semantics.aliases if use_semantics else None
    resolved = (
        context.annotation_semantics.resolve_alias(annotation)
        if use_semantics
        else AnnotationSemantics.parse(annotation)
    )
    if resolved is None:
        return None
    has_none = False
    scalar_kinds: set[_ScalarKind] = set()
    pending: list[ast.expr] = [resolved]
    seen_aliases: set[str] = set()
    while pending:
        if (node := AnnotationSemantics.parse(pending.pop())) is None or (
            step := _step_annotation_node(node, context, aliases, seen_aliases)
        ) is None:
            return None
        has_none = has_none or step.adds_none
        pending.extend(step.more)
        if step.scalar is not None:
            scalar_kinds.add(step.scalar)
    return _choose_scalar_kind(scalar_kinds) if has_none else None


def _step_annotation_node(
    node: ast.expr,
    context: PythonFileContext,
    aliases: object,
    seen_aliases: set[str],
) -> _AnnotationStep | None:
    match node:
        case ast.Name(id=alias) if aliases is not None and alias in context.annotation_semantics.aliases:
            if alias in seen_aliases:
                return None
            seen_aliases.add(alias)
            return _AnnotationStep(more=(context.annotation_semantics.aliases[alias],))
        case ast.Constant(value=None):
            return _AnnotationStep(adds_none=True)
        case ast.BinOp(op=ast.BitOr(), left=left, right=right):
            return _AnnotationStep(more=(right, left))
        case ast.Subscript():
            if (expanded := _expand_typing_subscript(node, context)) is None:
                return None
            return _AnnotationStep(adds_none=expanded.adds_none, more=expanded.items)
        case _:
            qualified = _qualified_scalar(node, context)
            if qualified is None or (scalar_kind := _FALSY_SCALARS.get(qualified)) is None:
                return None
            return _AnnotationStep(scalar=scalar_kind)


def _expand_typing_subscript(node: ast.Subscript, context: PythonFileContext) -> _TypingExpansion | None:
    wrapper = context.module_imports.resolved_symbol(node.value, sources=_TYPING_SOURCES)
    if wrapper == "Optional":
        return _TypingExpansion(adds_none=True, items=(node.slice,))
    if wrapper == "Union":
        match node.slice:
            case ast.Tuple(elts=elts):
                return _TypingExpansion(items=tuple(reversed(elts)))
            case _:
                return _TypingExpansion(items=(node.slice,))
    if wrapper not in _UNWRAPPED_TYPING:
        return None
    match node.slice:
        case ast.Tuple(elts=elts):
            if not elts or (wrapper == "Annotated" and any(_is_positive_bound_call(meta) for meta in elts[1:])):
                return None
            return _TypingExpansion(items=(elts[0],))
        case _:
            return _TypingExpansion(items=(node.slice,))


def _choose_scalar_kind(scalar_kinds: AbstractSet[_ScalarKind]) -> _ScalarKind | None:
    return next((candidate for candidate in _SCALAR_PRIORITY if candidate in scalar_kinds), None)


def _qualified_scalar(node: ast.expr, context: PythonFileContext) -> str | None:
    match node:
        case ast.Name(id=name) if context.module_imports.builtin_is_unshadowed(name):
            return f"builtins.{name}"
        case _:
            return context.module_imports.resolved_qualified_name(node)


def _unwrap_class_name(annotation: ast.expr, context: PythonFileContext, alias_names: frozenset[str]) -> str | None:
    match annotation:
        case ast.Name(id=name) if name not in alias_names:
            return None if name in _NON_OPTIONAL_BUILTINS else name
        case _:
            pass
    members = (
        context.annotation_semantics.transparent_members(annotation)
        if _annotation_may_use_alias(annotation, alias_names)
        else _transparent_members_no_alias(annotation, context)
    )
    non_none = [m for m in members if not is_none(m)]
    if len(non_none) != 1:
        return None
    match non_none[0]:
        case ast.Subscript(value=ast.Name(id=name)) | ast.Name(id=name) if name not in _NON_OPTIONAL_BUILTINS:
            return name
        case _:
            return None


def _transparent_members_no_alias(annotation: ast.expr, context: PythonFileContext) -> tuple[ast.expr, ...]:
    if (resolved := AnnotationSemantics.parse(annotation)) is None:
        return ()
    members: list[ast.expr] = []
    pending: list[ast.expr] = [resolved]
    while pending:
        if (node := AnnotationSemantics.parse(pending.pop())) is None:
            continue
        match node:
            case ast.BinOp(op=ast.BitOr(), left=left, right=right):
                pending.extend((right, left))
            case ast.Subscript(value=wrapper_expr, slice=slice_expr):
                wrapper = context.module_imports.resolved_symbol(wrapper_expr, sources=_TYPING_SOURCES)
                if wrapper == "Union":
                    match slice_expr:
                        case ast.Tuple(elts=elts):
                            pending.extend(reversed(elts))
                        case _:
                            pending.append(slice_expr)
                elif wrapper in _TRANSPARENT_CLASS_WRAPPERS:
                    match slice_expr:
                        case ast.Tuple(elts=[first, *_]):
                            pending.append(first)
                        case _:
                            pending.append(slice_expr)
                else:
                    members.append(node)
            case _:
                members.append(node)
    return tuple(members)


def _collect_class_defs(stmts: list[ast.stmt]) -> list[ast.ClassDef]:
    found: list[ast.ClassDef] = []
    pending: list[list[ast.stmt]] = [stmts]
    while pending:
        for stmt in pending.pop():
            match stmt:
                case ast.ClassDef():
                    found.append(stmt)
                    pending.append(stmt.body)
                case (
                    ast.FunctionDef(body=body)
                    | ast.AsyncFunctionDef(body=body)
                    | ast.With(body=body)
                    | ast.AsyncWith(body=body)
                ):
                    pending.append(body)
                case (
                    ast.If(body=body, orelse=orelse)
                    | ast.For(body=body, orelse=orelse)
                    | ast.AsyncFor(body=body, orelse=orelse)
                    | ast.While(body=body, orelse=orelse)
                ):
                    pending.extend((orelse, body))
                case (
                    ast.Try(body=body, handlers=handlers, orelse=orelse, finalbody=finalbody)
                    | ast.TryStar(body=body, handlers=handlers, orelse=orelse, finalbody=finalbody)
                ):
                    pending.extend((finalbody, orelse, *(h.body for h in handlers), body))
                case ast.Match(cases=cases):
                    pending.extend(case.body for case in cases)
                case _:
                    pass
    return found


def _iter_fn_owned_stmts(stmts: Sequence[ast.stmt]) -> Iterator[ast.stmt]:
    for stmt in stmts:
        yield stmt
        match stmt:
            case (
                ast.If(body=body, orelse=orelse)
                | ast.For(body=body, orelse=orelse)
                | ast.AsyncFor(body=body, orelse=orelse)
                | ast.While(body=body, orelse=orelse)
            ):
                yield from _iter_fn_owned_stmts(body)
                yield from _iter_fn_owned_stmts(orelse)
            case ast.With(body=body) | ast.AsyncWith(body=body):
                yield from _iter_fn_owned_stmts(body)
            case (
                ast.Try(body=body, handlers=handlers, orelse=orelse, finalbody=finalbody)
                | ast.TryStar(body=body, handlers=handlers, orelse=orelse, finalbody=finalbody)
            ):
                yield from _iter_fn_owned_stmts(body)
                for handler in handlers:
                    yield from _iter_fn_owned_stmts(handler.body)
                yield from _iter_fn_owned_stmts(orelse)
                yield from _iter_fn_owned_stmts(finalbody)
            case ast.Match(cases=cases):
                for case in cases:
                    yield from _iter_fn_owned_stmts(case.body)
            case _:
                pass


def _iter_args_with_defaults(args: ast.arguments) -> Iterator[_ArgWithDefault]:
    positional = (*args.posonlyargs, *args.args)
    offset = len(positional) - len(args.defaults)
    for idx, arg in enumerate(positional):
        default = args.defaults[idx - offset] if idx >= offset else None
        yield _ArgWithDefault(arg, default)
    for arg, kw_default in zip(args.kwonlyargs, args.kw_defaults, strict=True):
        yield _ArgWithDefault(arg, kw_default)


def _arg_names(args: ast.arguments) -> frozenset[str]:
    names = [arg.arg for arg in (*args.posonlyargs, *args.args, *args.kwonlyargs)]
    if args.vararg is not None:
        names.append(args.vararg.arg)
    if args.kwarg is not None:
        names.append(args.kwarg.arg)
    return frozenset(names)


def _fn_bound_names(fn: _FunctionNode) -> frozenset[str]:
    bound = set(_arg_names(fn.args))
    non_local: set[str] = set()
    for stmt in _iter_fn_owned_stmts(fn.body):
        _record_stmt_bindings(stmt, bound, non_local)
    bound.difference_update(non_local)
    return frozenset(bound)


def _record_stmt_bindings(stmt: ast.stmt, bound: set[str], non_local: set[str]) -> None:
    match stmt:
        case ast.Global(names=names) | ast.Nonlocal(names=names):
            non_local.update(names)
        case ast.Assign(targets=targets) | ast.Delete(targets=targets):
            for target in targets:
                _collect_store_names(target, bound)
        case (
            ast.AnnAssign(target=target)
            | ast.AugAssign(target=target)
            | ast.For(target=target)
            | ast.AsyncFor(target=target)
        ):
            _collect_store_names(target, bound)
        case ast.With(items=items) | ast.AsyncWith(items=items):
            for item in items:
                if item.optional_vars is not None:
                    _collect_store_names(item.optional_vars, bound)
        case ast.FunctionDef(name=name) | ast.AsyncFunctionDef(name=name) | ast.ClassDef(name=name):
            bound.add(name)
        case _:
            _record_other_bindings(stmt, bound)


def _record_other_bindings(stmt: ast.stmt, bound: set[str]) -> None:
    match stmt:
        case ast.Import(names=aliases):
            bound.update(alias.asname or alias.name.partition(".")[0] for alias in aliases)
        case ast.ImportFrom(names=aliases):
            bound.update(alias.asname or alias.name for alias in aliases if alias.name != "*")
        case ast.Try(handlers=handlers) | ast.TryStar(handlers=handlers):
            bound.update(h.name for h in handlers if h.name is not None)
        case ast.Match(cases=cases):
            for case in cases:
                bound.update(k[0] for k in _pattern_bound_keys(case.pattern))
        case _:
            pass


def _collect_store_names(target: ast.expr, out: set[str]) -> None:
    match target:
        case ast.Name(id=name):
            out.add(name)
        case ast.Tuple(elts=elts) | ast.List(elts=elts):
            for elt in elts:
                _collect_store_names(elt, out)
        case ast.Starred(value=value):
            _collect_store_names(value, out)
        case _:
            pass


def _returns_bool(fn: _FunctionNode) -> bool:
    match fn.returns:
        case ast.Name(id="bool") | ast.Constant(value="bool"):
            return True
        case _:
            return False


def _expr_key(expr: ast.expr) -> _ExprKey | None:
    match expr:
        case ast.Name(id=name):
            return (name,)
        case ast.Attribute(value=ast.Name(id=root), attr=attr):
            return (root, attr)
        case ast.Attribute(value=inner, attr=attr):
            parts: list[str] = [attr]
            cur: ast.expr = inner
            while isinstance(cur, ast.Attribute):
                parts.append(cur.attr)
                cur = cur.value
            if not isinstance(cur, ast.Name):
                return None
            parts.append(cur.id)
            parts.reverse()
            return tuple(parts)
        case _:
            return None


def _test_not_none_keys(expr: ast.expr) -> frozenset[_ExprKey]:
    if (single := _none_test(expr)) is not None:
        return frozenset() if single.is_none else frozenset((single.key,))
    match expr:
        case ast.BoolOp(op=ast.And(), values=values):
            found: set[_ExprKey] = set()
            for val in values:
                found.update(_test_not_none_keys(val))
            return frozenset(found)
        case _:
            return frozenset()


def _test_is_none_keys(expr: ast.expr) -> frozenset[_ExprKey]:
    if (single := _none_test(expr)) is not None:
        return frozenset((single.key,)) if single.is_none else frozenset()
    match expr:
        case ast.BoolOp(op=ast.Or(), values=values):
            found: set[_ExprKey] = set()
            for val in values:
                found.update(_test_is_none_keys(val))
            return frozenset(found)
        case _:
            return frozenset()


def _none_test(expr: ast.expr) -> _NoneCheck | None:
    match expr:
        case ast.UnaryOp(op=ast.Not(), operand=operand):
            inner = _none_compare(operand)
            return _NoneCheck(inner.key, not inner.is_none) if inner is not None else None
        case ast.Compare():
            return _none_compare(expr)
        case _:
            return None


def _none_compare(expr: ast.expr) -> _NoneCheck | None:
    match expr:
        case ast.Compare(left=left, ops=[ast.Is()], comparators=[right]):
            expects_none = True
        case ast.Compare(left=left, ops=[ast.IsNot()], comparators=[right]):
            expects_none = False
        case _:
            return None
    if is_none(right):
        key = _expr_key(left)
    elif is_none(left):
        key = _expr_key(right)
    else:
        return None
    return _NoneCheck(key, expects_none) if key is not None else None


def _stmt_always_exits(stmts: Sequence[ast.stmt]) -> bool:
    for stmt in stmts:
        match stmt:
            case ast.Return() | ast.Raise() | ast.Break() | ast.Continue():
                return True
            case ast.If(body=body, orelse=orelse) if orelse and _stmt_always_exits(body) and _stmt_always_exits(orelse):
                return True
            case ast.With(body=body) | ast.AsyncWith(body=body) if _stmt_always_exits(body):
                return True
            case (
                ast.Try(body=body, handlers=handlers, finalbody=finalbody)
                | ast.TryStar(body=body, handlers=handlers, finalbody=finalbody)
            ):
                if _stmt_always_exits(finalbody) or (
                    _stmt_always_exits(body) and all(_stmt_always_exits(h.body) for h in handlers)
                ):
                    return True
            case _:
                pass
    return False


def _if_assigned_non_none_key(stmt: ast.If, orelse_mutated: frozenset[_ExprKey]) -> _ExprKey | None:
    single = _none_test(stmt.test)
    if (
        single is None
        or not single.is_none
        or not _body_assigns_non_none(stmt.body, single.key)
        or _orelse_invalidates_key(stmt.orelse, single.key, orelse_mutated)
    ):
        return None
    return single.key


def _orelse_invalidates_key(orelse: Sequence[ast.stmt], key: _ExprKey, orelse_mutated: frozenset[_ExprKey]) -> bool:
    return bool(orelse) and not _stmt_always_exits(orelse) and _key_affected(key, orelse_mutated)


def _body_assigns_non_none(stmts: Sequence[ast.stmt], key: _ExprKey) -> bool:
    assigned = False
    for stmt in stmts:
        match stmt:
            case ast.Assign(targets=targets, value=value) if _key_affected(key, _targets_keys(targets)):
                assigned = len(targets) == 1 and _expr_key(targets[0]) == key and not is_none(value)
            case ast.AnnAssign(target=target, value=value) if value is not None and _key_affected(
                key, _target_keys(target)
            ):
                assigned = _expr_key(target) == key and not is_none(value)
            case ast.If(body=body, orelse=orelse):
                assigned = _if_branch_assignment_state(body, orelse, key, current=assigned)
            case _:
                pass
    return assigned


def _if_branch_assignment_state(
    body: Sequence[ast.stmt], orelse: Sequence[ast.stmt], key: _ExprKey, *, current: bool
) -> bool:
    if (
        orelse
        and (_body_assigns_non_none(body, key) or _stmt_always_exits(body))
        and (_body_assigns_non_none(orelse, key) or _stmt_always_exits(orelse))
    ):
        return True
    if _key_affected(key, _assigned_keys_in_block(body) | _assigned_keys_in_block(orelse)):
        return False
    return current


def _is_non_none_constant(expr: ast.expr) -> bool:
    match expr:
        case ast.Constant(value=value) if value is not None:
            return True
        case _:
            return False


def _target_keys(target: ast.expr) -> frozenset[_ExprKey]:
    if (key := _expr_key(target)) is not None:
        return frozenset((key,))
    match target:
        case ast.Tuple(elts=elts) | ast.List(elts=elts):
            found: set[_ExprKey] = set()
            for elt in elts:
                found.update(_target_keys(elt))
            return frozenset(found)
        case ast.Starred(value=value):
            return _target_keys(value)
        case _:
            return frozenset()


def _targets_keys(targets: Sequence[ast.expr]) -> frozenset[_ExprKey]:
    if len(targets) == 1:
        return _target_keys(targets[0])
    found: set[_ExprKey] = set()
    for target in targets:
        found.update(_target_keys(target))
    return frozenset(found)


def _block_mutated_if_needed(stmts: Sequence[ast.stmt], narrowed: frozenset[_ExprKey]) -> frozenset[_ExprKey]:
    return _assigned_keys_in_block(stmts) if narrowed else frozenset()


def _assigned_keys_in_block(stmts: Sequence[ast.stmt]) -> frozenset[_ExprKey]:
    mutated: set[_ExprKey] = set()
    for stmt in _iter_fn_owned_stmts(stmts):
        _record_mutated_keys(stmt, mutated)
    return frozenset(mutated)


def _record_mutated_keys(stmt: ast.stmt, mutated: set[_ExprKey]) -> None:
    match stmt:
        case ast.Assign(targets=targets) | ast.Delete(targets=targets):
            mutated.update(_targets_keys(targets))
        case ast.AnnAssign(target=target, value=value) if value is not None:
            mutated.update(_target_keys(target))
        case ast.For(target=target) | ast.AsyncFor(target=target):
            mutated.update(_target_keys(target))
        case ast.With(items=items) | ast.AsyncWith(items=items):
            for item in items:
                if item.optional_vars is not None:
                    mutated.update(_target_keys(item.optional_vars))
        case ast.Try(handlers=handlers) | ast.TryStar(handlers=handlers):
            mutated.update((h.name,) for h in handlers if h.name is not None)
        case ast.Match(cases=cases):
            for case in cases:
                mutated.update(_pattern_bound_keys(case.pattern))
        case _:
            pass


def _pattern_bound_keys(pattern: ast.pattern) -> frozenset[_ExprKey]:
    names: set[_ExprKey] = set()
    pending: list[ast.pattern] = [pattern]
    while pending:
        match pending.pop():
            case ast.MatchAs(name=name, pattern=sub):
                if name is not None:
                    names.add((name,))
                if sub is not None:
                    pending.append(sub)
            case ast.MatchStar(name=name) if name is not None:
                names.add((name,))
            case ast.MatchSequence(patterns=subs) | ast.MatchOr(patterns=subs):
                pending.extend(subs)
            case ast.MatchMapping(patterns=subs, rest=rest):
                if rest is not None:
                    names.add((rest,))
                pending.extend(subs)
            case ast.MatchClass(patterns=pos_subs, kwd_patterns=kw_subs):
                pending.extend(pos_subs)
                pending.extend(kw_subs)
            case _:
                pass
    return frozenset(names)


def _key_affected(key: _ExprKey, mutated: frozenset[_ExprKey]) -> bool:
    if not mutated:
        return False
    if key in mutated:
        return True
    return any(len(m) < len(key) and key[: len(m)] == m for m in mutated)


def _invalidate_keys(narrowed: frozenset[_ExprKey], mutated: frozenset[_ExprKey]) -> frozenset[_ExprKey]:
    if not narrowed or not mutated:
        return narrowed
    return frozenset(k for k in narrowed if not _key_affected(k, mutated))


def _invalidate_child_keys(narrowed: frozenset[_ExprKey], mutated: frozenset[_ExprKey]) -> frozenset[_ExprKey]:
    if not narrowed or not mutated:
        return narrowed
    return frozenset(k for k in narrowed if not any(len(m) < len(k) and k[: len(m)] == m for m in mutated))


def _is_positive_bound_call(expr: ast.expr) -> bool:
    if not isinstance(expr, ast.Call):
        return False
    match _call_leaf_name(expr.func):
        case "Field":
            return _field_has_positive_bound(expr)
        case "Gt":
            return (val := _bound_arg_value(expr, kw_name="gt")) is not None and val >= 0
        case "Ge":
            return (val := _bound_arg_value(expr, kw_name="ge")) is not None and val > 0
        case _:
            return False


def _call_leaf_name(func: ast.expr) -> str | None:
    match func:
        case ast.Name(id=name):
            return name
        case ast.Attribute(attr=name):
            return name
        case _:
            return None


def _bound_arg_value(expr: ast.Call, *, kw_name: str) -> int | float | None:
    arg = expr.args[0] if expr.args else next((kw.value for kw in expr.keywords if kw.arg == kw_name), None)
    return _numeric_const(arg) if arg is not None else None


def _field_has_positive_bound(expr: ast.Call) -> bool:
    return any(_kw_is_positive_bound(kw) for kw in expr.keywords)


def _kw_is_positive_bound(kw: ast.keyword) -> bool:
    if kw.arg not in {"gt", "ge"} or (val := _numeric_const(kw.value)) is None:
        return False
    return val >= 0 if kw.arg == "gt" else val > 0


def _numeric_const(expr: ast.expr) -> int | float | None:
    match expr:
        case ast.Constant(value=val) if isinstance(val, int | float) and not isinstance(val, bool):
            return val
        case ast.UnaryOp(op=ast.UAdd(), operand=operand):
            return _numeric_const(operand)
        case ast.UnaryOp(op=ast.USub(), operand=operand):
            if (inner := _numeric_const(operand)) is None:
                return None
            return -inner
        case ast.Call() if _call_leaf_name(expr.func) == "timedelta":
            return _timedelta_seconds(expr)
        case _:
            return None


def _timedelta_seconds(call: ast.Call) -> float | None:
    args = [value for arg in call.args if (value := _numeric_const(arg)) is not None]
    kwargs = {
        kw.arg: value for kw in call.keywords if kw.arg is not None and (value := _numeric_const(kw.value)) is not None
    }
    if len(args) != len(call.args) or len(kwargs) != len(call.keywords):
        return None
    try:
        return timedelta(*args, **kwargs).total_seconds()
    except OverflowError, TypeError:
        return None


def _is_falsy_identity(rhs: ast.expr, scalar_kind: _ScalarKind, context: PythonFileContext) -> bool:
    match rhs:
        case ast.Constant(value=value):
            match scalar_kind:
                case "bool":
                    return value is False
                case "int":
                    return type(value) is int and value == 0
                case "float" | "Decimal" | "timedelta":
                    return type(value) in {int, float} and value == 0
        case ast.Call(func=func, args=[arg], keywords=[]) if (
            scalar_kind == "Decimal"
            and context.module_imports.resolves(func, sources=_DECIMAL_SOURCES, symbol="Decimal")
            and isinstance(arg, ast.Constant)
            and arg.value in {0, "0", "0.0"}
        ):
            return True
        case ast.Call() if scalar_kind == "timedelta":
            return _numeric_const(rhs) == 0
        case _:
            return False
