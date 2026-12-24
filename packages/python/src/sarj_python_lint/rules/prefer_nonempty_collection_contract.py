from __future__ import annotations

import ast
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
from sarj_python_lint.rules._ast_index import children as child_nodes
from sarj_python_lint.rules._ast_names import terminal_name
from sarj_python_lint.rules._nonempty_guards import is_builtin_call, resolve_static_int
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from collections.abc import Sequence, Set as AbstractSet

    from sarj_python_lint._file_context import PythonFileContext


_COLLECTION_CONTAINERS: Final = frozenset({"list", "Sequence", "MutableSequence"})
_MATERIALIZING_BUILTINS: Final = frozenset({"frozenset", "list", "set", "tuple"})
_MUTATING_METHODS: Final = frozenset({"add", "append", "extend", "insert", "setdefault", "update"})
_EXITS: Final = (ast.Return, ast.Raise, ast.Continue, ast.Break)
_SCOPES: Final = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)
_GUARD_RAISE_EXEMPT_PREFIXES: Final = ("parse_", "validate_", "_validate_", "check_", "ensure_", "from_", "new_")
_VALIDATOR_DECORATORS: Final = frozenset({"model_validator", "field_validator", "root_validator"})
_HTTP_ROUTE_METHODS: Final = frozenset({"get", "post", "put", "patch", "delete", "options", "head", "api_route"})
_TOP_GUARD_WINDOW: Final = 3
_VARIADIC_TUPLE_LEN: Final = 2

_BAD_EXAMPLE: Final = """\
from collections.abc import Sequence


def first_item(items: Sequence[str]) -> str:
    return items[0]
"""

_GOOD_EXAMPLE: Final = """\
from collections.abc import Sequence


def first_item(first: str, rest: Sequence[str] = ()) -> str:
    _ = rest
    return first
"""


@final
class PreferNonemptyCollectionContract(Rule):
    id = "prefer-nonempty-collection-contract"
    code = "SARJ726"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Encode non-empty collection requirements in the signature instead of indexing `[0]`/`[-1]` unguarded or raising at entry.",
        rationale=(
            "Indexing `items[0]` or `items[-1]` on a parameter typed `list[T]`, `Sequence[T]`, or `tuple[T, ...]` "
            "without a dominating emptiness check can fail with `IndexError` at runtime, while repeating "
            "`if not items: raise ValueError(...)` at the top of internal functions validates what the type contract "
            "should already prove."
        ),
        remediation=(
            "Encode non-emptiness in the contract: accept `(first: T, rest: Sequence[T])`, use a `NonEmptySequence[T]` "
            "value object, or constrain Pydantic inputs with `Field(min_length=1)`."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Reports parameters annotated `list[T]`, `Sequence[T]`, `MutableSequence[T]`, or variadic "
                "`tuple[T, ...]`, and typed `*args`, when the function either reads `param[0]`/`param[-1]` or unpacks "
                "`first, *rest = param` without a dominating emptiness guard, or immediately executes "
                "`if not param: raise ...` / `if len(param) == 0: raise ...` at function entry."
            ),
            (
                "Exempts fixed-length tuples (`tuple[T, U]`), `Annotated` parameters carrying `min_length >= 1` / "
                "`MinLen`, mutable single-element reference cells (`param[0] = ...` / `param[0] += ...`), `IndexError` "
                "handlers, boundary parsers/validators (`parse_*`, `validate_*`, `from_*`, Pydantic validators, FastAPI "
                "route handlers) and `@override` methods for entry guards, and `NonEmpty*` wrapper constructors."
            ),
            "Tests, test-support modules, and generated files are excluded.",
        ),
        examples={
            "unguarded-first-index": RuleExample(
                title="Sequence parameter is indexed at [0] without an emptiness check",
                outcome=ExampleOutcome.MATCH,
                files={"app/batch.py": _BAD_EXAMPLE},
                focus_path="app/batch.py",
                expected_count=1,
                public=True,
            ),
            "head-and-tail-contract": RuleExample(
                title="Non-emptiness is represented directly in the signature",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/batch.py": _GOOD_EXAMPLE},
                focus_path="app/batch.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            context.tree is None
            or context.generated
            or is_test_path(context.path)
            or is_test_support_path(context.path)
        ):
            return []
        diagnostics: list[Diagnostic] = []
        for fn in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef):
            diagnostics.extend(_check_function(fn, context, self.code))
        return sorted(diagnostics, key=lambda item: (item.line, item.col))


def _check_function(
    fn: ast.FunctionDef | ast.AsyncFunctionDef, context: PythonFileContext, code: str
) -> list[Diagnostic]:
    params = _variable_length_collection_params(fn)
    if not params:
        return []
    diagnostics: list[Diagnostic] = []
    reported: set[str] = set()
    if not _is_boundary_validator(fn, context):
        for param, guard_stmt in _entry_emptiness_raises(fn.body, params, context):
            if param in reported or context.suppressions.is_suppressed(guard_stmt.lineno, code):
                continue
            reported.add(param)
            message = (
                f"`{fn.name}` rejects an empty `{param}` at runtime; encode non-emptiness in the signature "
                "(e.g. `NonEmptySequence[T]`, `(first, rest)`, or `Field(min_length=1)`)."
            )
            diagnostics.append(
                Diagnostic(context.path, guard_stmt.lineno, guard_stmt.col_offset + 1, code, message, Severity.WARNING)
            )
    for read, param in _nonempty_reads(fn, params - reported - _mutated_or_rebound_params(fn, params)):
        if (
            param in reported
            or context.suppressions.is_suppressed(read.lineno, code)
            or _is_guarded(read, param, fn, context)
            or _handles_failure(read, context)
        ):
            continue
        reported.add(param)
        contract = (
            f"take the first value as its own parameter (`first: T, *{param}: T`)"
            if fn.args.vararg is not None and fn.args.vararg.arg == param
            else "encode non-emptiness in the type contract (e.g. `NonEmptySequence[T]` or `(first, rest)`)"
        )
        message = (
            f"`{ast.unparse(read)}` assumes `{param}` is non-empty without a dominating check; {contract} or guard it."
        )
        diagnostics.append(Diagnostic(context.path, read.lineno, read.col_offset + 1, code, message, Severity.WARNING))
    return diagnostics


def _variable_length_collection_params(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> set[str]:
    found: set[str] = set()
    for arg in (*fn.args.posonlyargs, *fn.args.args, *fn.args.kwonlyargs):
        if arg.arg in {"self", "cls"} or arg.annotation is None:
            continue
        if _is_unconstrained_variable_collection(arg.annotation):
            found.add(arg.arg)
    if (
        (rest := fn.args.vararg) is not None
        and rest.annotation is not None
        and _can_name_first_argument(rest.annotation)
    ):
        found.add(rest.arg)
    return found


def _can_name_first_argument(annotation: ast.expr) -> bool:
    owner = annotation.value if isinstance(annotation, ast.Subscript) else annotation
    return not isinstance(owner, ast.Starred) and terminal_name(owner) not in {"args", "Any", "object", "Unpack"}


def _is_unconstrained_variable_collection(annotation: ast.expr) -> bool:
    current = annotation
    while isinstance(current, ast.Subscript) and terminal_name(current.value) == "Annotated":
        if isinstance(current.slice, ast.Tuple):
            if any(_has_nonempty_metadata(meta) for meta in current.slice.elts[1:]):
                return False
            current = current.slice.elts[0]
        else:
            current = current.slice
    if not isinstance(current, ast.Subscript):
        return False
    container = terminal_name(current.value)
    if container in _COLLECTION_CONTAINERS:
        return True
    if container == "tuple" and isinstance(current.slice, ast.Tuple) and len(current.slice.elts) == _VARIADIC_TUPLE_LEN:
        return isinstance(current.slice.elts[1], ast.Constant) and current.slice.elts[1].value is Ellipsis
    return False


def _has_nonempty_metadata(meta: ast.expr) -> bool:
    if isinstance(meta, ast.Call):
        callee = terminal_name(meta.func)
        if callee == "MinLen":
            return True
        if callee == "Field":
            for kw in meta.keywords:
                if kw.arg == "min_length" and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, int):
                    return kw.value.value >= 1
    return False


def _is_boundary_validator(fn: ast.FunctionDef | ast.AsyncFunctionDef, context: PythonFileContext) -> bool:
    if fn.name.startswith(_GUARD_RAISE_EXEMPT_PREFIXES):
        return True
    owner = context.parents.get(fn)
    if (
        isinstance(owner, ast.ClassDef)
        and fn.name in {"__init__", "__new__", "__post_init__"}
        and any(token in owner.name for token in ("NonEmpty", "Chain", "Ring", "Pool"))
    ):
        return True
    for decorator in fn.decorator_list:
        target = decorator.func if isinstance(decorator, ast.Call) else decorator
        if terminal_name(target) in _VALIDATOR_DECORATORS | {"override"}:
            return True
        if (
            isinstance(decorator, ast.Call)
            and isinstance(decorator.func, ast.Attribute)
            and decorator.func.attr in _HTTP_ROUTE_METHODS
        ):
            return True
    return False


def _entry_emptiness_raises(
    body: Sequence[ast.stmt], params: AbstractSet[str], context: PythonFileContext
) -> list[tuple[str, ast.If]]:
    stmts = list(body)
    if (
        stmts
        and isinstance(stmts[0], ast.Expr)
        and isinstance(stmts[0].value, ast.Constant)
        and isinstance(stmts[0].value.value, str)
    ):
        stmts = stmts[1:]
    hits: list[tuple[str, ast.If]] = []
    for stmt in stmts[:_TOP_GUARD_WINDOW]:
        if not isinstance(stmt, ast.If) or stmt.orelse or not stmt.body or not isinstance(stmt.body[-1], ast.Raise):
            continue
        hits.extend((param, stmt) for param in params if _entry_test_rejects_empty(stmt.test, param, context))
    return hits


def _entry_test_rejects_empty(test: ast.expr, param: str, context: PythonFileContext) -> bool:
    match test:
        case ast.BoolOp(op=ast.Or(), values=values):
            return any(_entry_test_rejects_empty(value, param, context) for value in values)
        case ast.Compare(ops=[ast.NotEq()]) | ast.UnaryOp(operand=ast.Call(func=ast.Name(id="any"))):
            return False
        case _:
            return _test_checks_empty(test, frozenset({param}), context)


def _mutated_or_rebound_params(fn: ast.FunctionDef | ast.AsyncFunctionDef, params: AbstractSet[str]) -> set[str]:
    excluded: set[str] = set()
    stack: list[ast.AST] = list(fn.body)
    while stack:
        current = stack.pop()
        if isinstance(current, _SCOPES):
            continue
        match current:
            case ast.Name(id=name, ctx=ast.Store() | ast.Del()) if name in params:
                excluded.add(name)
            case ast.Subscript(value=ast.Name(id=name), ctx=ast.Store() | ast.Del()) if name in params:
                excluded.add(name)
            case _:
                pass
        stack.extend(child_nodes(current))
    return excluded


def _nonempty_reads(
    fn: ast.FunctionDef | ast.AsyncFunctionDef, params: AbstractSet[str]
) -> list[tuple[ast.Subscript | ast.Assign, str]]:
    if not params:
        return []
    found: list[tuple[ast.Subscript | ast.Assign, str]] = []
    stack: list[ast.AST] = list(fn.body)
    while stack:
        current = stack.pop()
        if isinstance(current, _SCOPES):
            continue
        match current:
            case ast.Subscript(value=ast.Name(id=name), slice=index, ctx=ast.Load()) if (
                name in params and _is_zero_or_neg_one(index)
            ):
                found.append((current, name))
            case ast.Assign(targets=[ast.Tuple(elts=targets) | ast.List(elts=targets)], value=ast.Name(id=name)) if (
                name in params and len(targets) > 1 and any(isinstance(target, ast.Starred) for target in targets)
            ):
                found.append((current, name))
            case _:
                pass
        stack.extend(child_nodes(current))
    return sorted(found, key=lambda read: (read[0].lineno, read[0].col_offset))


def _handles_failure(read: ast.Subscript | ast.Assign, context: PythonFileContext) -> bool:
    caught = {"Exception"} | ({"ValueError"} if isinstance(read, ast.Assign) else {"IndexError", "LookupError"})
    child: ast.AST = read
    while (parent := context.parents.get(child)) is not None and not isinstance(child, _SCOPES):
        if (
            isinstance(parent, ast.Try)
            and child in parent.body
            and any(_catches(handler, caught) for handler in parent.handlers)
        ):
            return True
        child = parent
    return False


def _is_zero_or_neg_one(node: ast.expr) -> bool:
    match node:
        case ast.Constant(value=0) | ast.UnaryOp(op=ast.USub(), operand=ast.Constant(value=1)):
            return True
        case _:
            return False


def _is_guarded(
    sub: ast.Subscript | ast.Assign, param: str, fn: ast.FunctionDef | ast.AsyncFunctionDef, context: PythonFileContext
) -> bool:
    witnesses = _derived_witnesses(sub, param, fn, context)
    child: ast.AST = sub
    parent = context.parents.get(sub)
    while parent is not None:
        if _parent_guards_child(parent, child, witnesses, context):
            return True
        if isinstance(child, ast.stmt) and any(
            _statement_dominates_nonempty(prev, witnesses, context) for prev in _preceding_statements(parent, child)
        ):
            return True
        if parent is fn:
            return False
        child = parent
        parent = context.parents.get(parent)
    return False


def _derived_witnesses(
    sub: ast.Subscript | ast.Assign, param: str, fn: ast.FunctionDef | ast.AsyncFunctionDef, context: PythonFileContext
) -> frozenset[str]:
    chain: list[tuple[ast.AST, ast.AST]] = []
    child: ast.AST = sub
    parent = context.parents.get(sub)
    while parent is not None:
        chain.append((parent, child))
        if parent is fn:
            break
        child = parent
        parent = context.parents.get(parent)
    unsafe = _mutated_or_multi_assigned_names(fn)
    witnesses: set[str] = {param}
    for anc, step in reversed(chain):
        if not isinstance(step, ast.stmt):
            continue
        for prev in _preceding_statements(anc, step):
            if (binding := _single_name_binding(prev)) is None:
                continue
            name, rhs = binding
            if name not in unsafe and _is_empty_when_source_empty(rhs, witnesses, context):
                witnesses.add(name)
    return frozenset(witnesses)


def _mutated_or_multi_assigned_names(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> frozenset[str]:
    counts: dict[str, int] = {}
    mutated: set[str] = set()
    stack: list[ast.AST] = list(fn.body)
    while stack:
        current = stack.pop()
        if isinstance(current, _SCOPES):
            continue
        match current:
            case ast.Name(id=name, ctx=ast.Store() | ast.Del()):
                counts[name] = counts.get(name, 0) + 1
            case ast.AugAssign(target=ast.Name(id=name)):
                mutated.add(name)
            case ast.Call(func=ast.Attribute(value=ast.Name(id=name), attr=attr)) if attr in _MUTATING_METHODS:
                mutated.add(name)
            case _:
                pass
        stack.extend(child_nodes(current))
    return frozenset(mutated | {name for name, count in counts.items() if count > 1})


def _single_name_binding(stmt: ast.stmt) -> tuple[str, ast.expr] | None:
    match stmt:
        case ast.Assign(targets=[ast.Name(id=name)], value=rhs):
            return name, rhs
        case ast.AnnAssign(target=ast.Name(id=name), value=rhs) if rhs is not None:
            return name, rhs
        case _:
            return None


def _is_empty_when_source_empty(expr: ast.expr, witnesses: AbstractSet[str], context: PythonFileContext) -> bool:
    match expr:
        case (
            ast.ListComp(generators=[first, *_])
            | ast.SetComp(generators=[first, *_])
            | ast.DictComp(generators=[first, *_])
        ):
            return isinstance(first.iter, ast.Name) and first.iter.id in witnesses
        case ast.Call(func=ast.Name(id=callee), args=[arg], keywords=[]) if (
            callee in _MATERIALIZING_BUILTINS and is_builtin_call(expr, callee, context)
        ):
            return _is_iterable_empty_when_source_empty(arg, witnesses, context)
        case ast.Call(func=ast.Name(id="sorted"), args=[arg]) if is_builtin_call(expr, "sorted", context):
            return isinstance(arg, ast.Name) and arg.id in witnesses
        case _:
            return False


def _is_iterable_empty_when_source_empty(
    expr: ast.expr, witnesses: AbstractSet[str], context: PythonFileContext
) -> bool:
    match expr:
        case ast.Name(id=name) if name in witnesses:
            return True
        case (
            ast.GeneratorExp(generators=[first, *_])
            | ast.ListComp(generators=[first, *_])
            | ast.SetComp(generators=[first, *_])
        ):
            return isinstance(first.iter, ast.Name) and first.iter.id in witnesses
        case ast.Call(func=ast.Name(id="filter"), args=[_, source], keywords=[]) if is_builtin_call(
            expr, "filter", context
        ):
            return isinstance(source, ast.Name) and source.id in witnesses
        case ast.Call(func=ast.Name(id="map"), args=[_, source, *_], keywords=[]) if is_builtin_call(
            expr, "map", context
        ):
            return isinstance(source, ast.Name) and source.id in witnesses
        case _:
            return False


def _parent_guards_child(
    parent: ast.AST, child: ast.AST, witnesses: AbstractSet[str], context: PythonFileContext
) -> bool:
    match parent:
        case ast.If(test=test, body=body, orelse=orelse):
            return (child in body and _test_implies_nonempty(test, witnesses, context)) or (
                child in orelse and _test_checks_empty(test, witnesses, context)
            )
        case ast.IfExp(test=test, body=body, orelse=orelse):
            return (child is body and _test_implies_nonempty(test, witnesses, context)) or (
                child is orelse and _test_checks_empty(test, witnesses, context)
            )
        case ast.BoolOp():
            return _boolop_guards_child(parent, child, witnesses, context)
        case ast.While(test=test, body=body) if child in body:
            return _test_implies_nonempty(test, witnesses, context)
        case ast.match_case(pattern=pattern, body=body) if child in body:
            return isinstance(pattern, ast.MatchSequence) and bool(pattern.patterns)
        case ast.comprehension(ifs=ifs):
            return any(_test_implies_nonempty(cond, witnesses, context) for cond in ifs)
        case _:
            return _runs_per_item(parent, child, witnesses)


def _runs_per_item(parent: ast.AST, child: ast.AST, witnesses: AbstractSet[str]) -> bool:
    match parent:
        case ast.For(iter=ast.Name(id=name), body=body):
            return child in body and name in witnesses
        case (
            ast.ListComp(generators=[first, *_])
            | ast.SetComp(generators=[first, *_])
            | ast.DictComp(generators=[first, *_])
            | ast.GeneratorExp(generators=[first, *_])
        ):
            return child is not first and isinstance(first.iter, ast.Name) and first.iter.id in witnesses
        case _:
            return False


def _boolop_guards_child(
    parent: ast.BoolOp, child: ast.AST, witnesses: AbstractSet[str], context: PythonFileContext
) -> bool:
    if child not in parent.values:
        return False
    earlier = parent.values[: parent.values.index(child)]  # pyright: ignore[reportArgumentType] -- child is a member of values.
    match parent.op:
        case ast.And():
            return any(_test_implies_nonempty(item, witnesses, context) for item in earlier)
        case ast.Or():
            return any(_test_checks_empty(item, witnesses, context) for item in earlier)
        case _:
            return False


def _catches(handler: ast.ExceptHandler, names: AbstractSet[str]) -> bool:
    if handler.type is None:
        return True
    types = handler.type.elts if isinstance(handler.type, ast.Tuple) else [handler.type]
    return any(terminal_name(t) in names for t in types)


def _preceding_statements(parent: ast.AST, child: ast.stmt) -> list[ast.stmt]:
    blocks: list[list[ast.stmt]] = []
    match parent:
        case ast.If() | ast.For() | ast.AsyncFor() | ast.While():
            blocks = [parent.body, parent.orelse]
        case ast.Try() | ast.TryStar():
            blocks = [parent.body, parent.orelse, parent.finalbody]
        case (
            ast.FunctionDef()
            | ast.AsyncFunctionDef()
            | ast.With()
            | ast.AsyncWith()
            | ast.ExceptHandler()
            | ast.match_case()
        ):
            blocks = [parent.body]
        case _:
            pass
    for block in blocks:
        if child in block:
            return block[: block.index(child)]
    return []


def _statement_dominates_nonempty(stmt: ast.stmt, witnesses: AbstractSet[str], context: PythonFileContext) -> bool:
    match stmt:
        case ast.Assert(test=test):
            return _test_implies_nonempty(test, witnesses, context)
        case ast.If(test=test, body=body, orelse=[]) if body and isinstance(body[-1], _EXITS):
            return _test_checks_empty(test, witnesses, context)
        case ast.Expr(value=ast.Call(func=ast.Attribute(value=ast.Name(id=name), attr="append"))):
            return name in witnesses
        case _:
            return False


def _test_implies_nonempty(test: ast.expr, witnesses: AbstractSet[str], context: PythonFileContext) -> bool:
    match test:
        case ast.Name(id=name) if name in witnesses:
            return True
        case ast.Call(func=ast.Name(id="bool" | "len"), args=[ast.Name(id=name)], keywords=[]) if name in witnesses:
            return True
        case ast.Call(func=ast.Name(id="any"), args=[arg], keywords=[]) if is_builtin_call(test, "any", context):
            return _is_iterable_empty_when_source_empty(arg, witnesses, context)
        case ast.BoolOp(op=ast.And(), values=values):
            return any(_test_implies_nonempty(v, witnesses, context) for v in values)
        case ast.Compare(left=left, ops=[ast.In()], comparators=[ast.Set(elts=sizes) | ast.Tuple(elts=sizes)]):
            return _is_len_of(left, witnesses) and all((resolve_static_int(size, context) or 0) > 0 for size in sizes)
        case ast.Compare(left=left, ops=[op], comparators=[right]):
            return _len_compare_implies_nonempty(left, op, right, witnesses, context)
        case _:
            return False


def _test_checks_empty(test: ast.expr, witnesses: AbstractSet[str], context: PythonFileContext) -> bool:
    match test:
        case ast.UnaryOp(op=ast.Not(), operand=operand):
            return _test_implies_nonempty(operand, witnesses, context)
        case ast.BoolOp(op=ast.Or(), values=values):
            return any(_test_checks_empty(v, witnesses, context) for v in values)
        case ast.Compare(left=left, ops=[op], comparators=[right]):
            return _len_compare_checks_empty(left, op, right, witnesses, context)
        case _:
            return False


def _is_len_of(node: ast.expr, witnesses: AbstractSet[str]) -> bool:
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "len"
        and len(node.args) == 1
        and not node.keywords
        and isinstance(node.args[0], ast.Name)
        and node.args[0].id in witnesses
    )


def _length_bound(bound: ast.expr, op: ast.cmpop, context: PythonFileContext) -> int | None:
    if (value := resolve_static_int(bound, context)) is not None:
        return value
    is_imported_exact_size = isinstance(op, ast.Eq | ast.NotEq) and (terminal_name(bound) or "").isupper()
    return 1 if is_imported_exact_size else None


def _len_compare_implies_nonempty(
    left: ast.expr, op: ast.cmpop, right: ast.expr, witnesses: AbstractSet[str], context: PythonFileContext
) -> bool:
    if _is_len_of(left, witnesses) and (val := _length_bound(right, op, context)) is not None:
        return (
            (isinstance(op, ast.Gt) and val >= 0)
            or (isinstance(op, ast.GtE) and val >= 1)
            or (isinstance(op, ast.Eq) and val >= 1)
            or (isinstance(op, ast.NotEq) and val == 0)
        )
    if _is_len_of(right, witnesses) and (val := _length_bound(left, op, context)) is not None:
        return (
            (isinstance(op, ast.Lt) and val >= 0)
            or (isinstance(op, ast.LtE) and val >= 1)
            or (isinstance(op, ast.Eq) and val >= 1)
            or (isinstance(op, ast.NotEq) and val == 0)
        )
    return False


def _len_compare_checks_empty(
    left: ast.expr, op: ast.cmpop, right: ast.expr, witnesses: AbstractSet[str], context: PythonFileContext
) -> bool:
    if _is_len_of(left, witnesses) and (val := _length_bound(right, op, context)) is not None:
        return (
            (isinstance(op, ast.Eq) and val == 0)
            or (isinstance(op, ast.LtE) and val >= 0)
            or (isinstance(op, ast.Lt) and val >= 1)
            or (isinstance(op, ast.NotEq) and val >= 1)
        )
    if _is_len_of(right, witnesses) and (val := _length_bound(left, op, context)) is not None:
        return (
            (isinstance(op, ast.Eq) and val == 0)
            or (isinstance(op, ast.GtE) and val >= 0)
            or (isinstance(op, ast.Gt) and val >= 1)
            or (isinstance(op, ast.NotEq) and val >= 1)
        )
    return False
