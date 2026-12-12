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
from sarj_python_lint.rules._nonempty_guards import in_try_except
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path
from sarj_python_lint.rules._suite_flow import previous_statements


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


_SPLIT_METHODS: Final = frozenset({"rsplit", "split", "splitlines"})
_INDEX_EXCEPTIONS: Final = frozenset({"Exception", "IndexError", "LookupError"})
_RE_SOURCES: Final = frozenset({"re", "regex"})
_EXITS: Final = (ast.Return, ast.Raise, ast.Break, ast.Continue)
_LEAF_SEPARATORS: Final = frozenset({".", "/", "_", "\n", "\r"})

_BAD_EXAMPLE = """\
def extract_bearer_token(authorization: str) -> str:
    return authorization.split(" ", 1)[1]
"""

_GOOD_EXAMPLE = """\
def extract_bearer_token(authorization: str) -> str | None:
    scheme, sep, token = authorization.partition(" ")
    if not sep or scheme.casefold() != "bearer":
        return None
    return token
"""


@final
class NoUnguardedSplitIndex(Rule):
    id = "no-unguarded-split-index"
    code = "SARJ718"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Guard split(), rsplit(), and splitlines() indexing or use partition() and rpartition().",
        rationale=(
            "Indexing `s.split(...)[1]` without proving the delimiter is present raises `IndexError` on malformed "
            "input, while `s.rsplit(sep, 1)[-1]` silently returns the entire input when `sep` is absent."
        ),
        remediation=(
            "Use `head, sep, tail = s.partition(sep)` / `rpartition(sep)` and check `sep`, or guard with "
            "`if sep in s:` or `try ... except IndexError` before indexing."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Flags `s.split(...)[k]`, `s.rsplit(...)[k]`, and `s.splitlines()[k]` in production code when `k >= 1`, or when `k == -1` on `split(sep)`/`rsplit(sep)` with an explicit non-leaf delimiter (excluding `/`, `.`, `_`, `\\n`, `\\r` leaf extractions).",
            "Exempts constant string literals containing the delimiter, `re.split` / compiled regex calls, `s.split()[0]`, `try ... except IndexError`, and dominating `if sep in s:` / `len(...)` / `s.count(sep)` guards.",
            "Test files, test-support modules, and generated files are excluded.",
        ),
        examples={
            "unguarded-split-index": RuleExample(
                title="Indexing split()[1] without checking the delimiter raises IndexError on malformed input",
                outcome=ExampleOutcome.MATCH,
                files={"app/auth.py": _BAD_EXAMPLE},
                focus_path="app/auth.py",
                expected_count=1,
                public=True,
            ),
            "total-partition": RuleExample(
                title="Use partition() to destructure into a total 3-tuple",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/auth.py": _GOOD_EXAMPLE},
                focus_path="app/auth.py",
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
            or "split" not in context.source
        ):
            return []
        return [
            finding
            for node in context.nodes(ast.Subscript)
            if (finding := _check_subscript(node, context, self.code)) is not None
        ]


def _check_subscript(node: ast.Subscript, context: PythonFileContext, code: str) -> Diagnostic | None:
    call = node.value
    if not isinstance(call, ast.Call):
        return None
    func = call.func
    if not isinstance(func, ast.Attribute) or func.attr not in _SPLIT_METHODS or _is_regex_split(call, context):
        return None
    if (index := _int_literal(node.slice)) is None:
        return None
    method = func.attr
    receiver = func.value
    sep_node = _separator_arg(call, method)
    sep_value = _str_or_bytes_literal(sep_node) if sep_node is not None else None
    if index >= 1:
        return _check_positive_split(
            node,
            receiver,
            method=method,
            sep_node=sep_node,
            sep_value=sep_value,
            index=index,
            context=context,
            code=code,
        )
    if index == -1 and method in {"split", "rsplit"} and sep_node is not None:
        return _check_negative_split(
            node, receiver, method=method, sep_node=sep_node, sep_value=sep_value, context=context, code=code
        )
    return None


def _check_positive_split(
    node: ast.Subscript,
    receiver: ast.expr,
    *,
    method: str,
    sep_node: ast.expr | None,
    sep_value: str | bytes | None,
    index: int,
    context: PythonFileContext,
    code: str,
) -> Diagnostic | None:
    if (
        _literal_receiver_has_enough_parts(receiver, method, sep_value, index)
        or in_try_except(node, context, _INDEX_EXCEPTIONS)
        or _dominated_by_split_guard(node, receiver, sep_node, index, context)
    ):
        return None
    preferred = "rpartition" if method == "rsplit" else "partition"
    suggestion = (
        f"use `{preferred}()` and check the separator"
        if method != "splitlines" and index == 1
        else "check `len(parts)` or guard with `if sep in s:`"
    )
    return Diagnostic(
        path=context.path,
        line=node.lineno,
        col=node.col_offset + 1,
        code=code,
        severity=Severity.WARNING,
        message=f"Unguarded `.{method}()[{index}]` raises `IndexError` when fewer than {index + 1} parts exist; {suggestion}.",
    )


def _check_negative_split(
    node: ast.Subscript,
    receiver: ast.expr,
    *,
    method: str,
    sep_node: ast.expr,
    sep_value: str | bytes | None,
    context: PythonFileContext,
    code: str,
) -> Diagnostic | None:
    if (
        sep_value in _LEAF_SEPARATORS
        or _literal_receiver_has_enough_parts(receiver, method, sep_value, 1)
        or in_try_except(node, context, _INDEX_EXCEPTIONS)
        or _dominated_by_split_guard(node, receiver, sep_node, 1, context)
    ):
        return None
    preferred = "rpartition" if method == "rsplit" else "partition"
    return Diagnostic(
        path=context.path,
        line=node.lineno,
        col=node.col_offset + 1,
        code=code,
        severity=Severity.WARNING,
        message=(
            f"`.{method}(sep)[-1]` silently returns the whole string when the delimiter is absent; "
            f"prefer `{preferred}()` and check the separator."
        ),
    )


def _is_regex_split(call: ast.Call, context: PythonFileContext) -> bool:
    if context.imports.resolves(call.func, sources=_RE_SOURCES, symbol="split"):
        return True
    if not isinstance(call.func, ast.Attribute):
        return False
    receiver = call.func.value
    if not isinstance(receiver, ast.Name):
        return False
    if (binding := context.static_resource_provenance.binding(receiver.id, call)) is None:
        return False
    parent = context.parents.get(binding)
    value: ast.expr | None = None
    if (isinstance(parent, ast.Assign) and len(parent.targets) == 1 and parent.targets[0] is binding) or (
        isinstance(parent, ast.AnnAssign) and parent.target is binding
    ):
        value = parent.value
    return isinstance(value, ast.Call) and context.imports.resolves(value.func, sources=_RE_SOURCES, symbol="compile")


def _separator_arg(call: ast.Call, method: str) -> ast.expr | None:
    if method == "splitlines":
        return None
    if call.args:
        arg = call.args[0]
        return None if isinstance(arg, ast.Constant) and arg.value is None else arg
    for kw in call.keywords:
        if kw.arg == "sep":
            return None if isinstance(kw.value, ast.Constant) and kw.value.value is None else kw.value
    return None


def _str_or_bytes_literal(expr: ast.expr) -> str | bytes | None:
    if isinstance(expr, ast.Constant) and isinstance(expr.value, str | bytes):
        return expr.value
    return None


def _int_literal(expr: ast.expr) -> int | None:
    match expr:
        case ast.Constant(value=int() as value) if not isinstance(value, bool):
            return value
        case ast.UnaryOp(op=ast.USub(), operand=ast.Constant(value=int() as value)) if not isinstance(value, bool):
            return -value
        case _:
            return None


def _literal_receiver_has_enough_parts(receiver: ast.expr, method: str, sep: str | bytes | None, index: int) -> bool:
    if not isinstance(receiver, ast.Constant):
        return False
    val = receiver.value
    if isinstance(val, str):
        if method == "splitlines":
            return len(val.splitlines()) > index
        if isinstance(sep, str) or sep is None:
            return len(val.split(sep)) > index
    if isinstance(val, bytes):
        if method == "splitlines":
            return len(val.splitlines()) > index
        if isinstance(sep, bytes) or sep is None:
            return len(val.split(sep)) > index
    return False


def _dominated_by_split_guard(
    node: ast.Subscript,
    receiver: ast.expr,
    sep: ast.expr | None,
    index: int,
    context: PythonFileContext,
) -> bool:
    recv_dump = ast.dump(receiver)
    sep_dump = ast.dump(sep) if sep is not None else None
    current: ast.AST = node
    while (parent := context.parents.get(current)) is not None:
        if _branch_guards_split(parent, current, recv_dump, sep_dump, index):
            return True
        if isinstance(current, ast.stmt) and any(
            _stmt_guards_split(sibling, recv_dump, sep_dump, index) for sibling in previous_statements(current, parent)
        ):
            return True
        if isinstance(parent, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda):
            return False
        current = parent
    return False


def _branch_guards_split(parent: ast.AST, child: ast.AST, recv: str, sep: str | None, index: int) -> bool:
    match parent:
        case ast.If(test=test, body=body, orelse=orelse):
            if child in body:
                return _positive_split_guard(test, recv, sep, index)
            if child in orelse:
                return _negative_split_guard(test, recv, sep, index)
        case ast.IfExp(test=test, body=body, orelse=orelse):
            if child is body:
                return _positive_split_guard(test, recv, sep, index)
            if child is orelse:
                return _negative_split_guard(test, recv, sep, index)
        case ast.BoolOp(op=ast.And(), values=values) if isinstance(child, ast.expr) and child in values:
            return any(_positive_split_guard(prev, recv, sep, index) for prev in values[: values.index(child)])
        case (
            ast.ListComp(generators=gens)
            | ast.SetComp(generators=gens)
            | ast.DictComp(generators=gens)
            | ast.GeneratorExp(generators=gens)
        ):
            return any(_positive_split_guard(cond, recv, sep, index) for gen in gens for cond in gen.ifs)
        case _:
            pass
    return False


def _stmt_guards_split(statement: ast.stmt, recv: str, sep: str | None, index: int) -> bool:
    match statement:
        case ast.If(test=test, body=[*_, last]) if isinstance(last, _EXITS) and not statement.orelse:
            return _negative_split_guard(test, recv, sep, index)
        case ast.Assert(test=test):
            return _positive_split_guard(test, recv, sep, index)
        case _:
            return False


def _positive_split_guard(test: ast.expr, recv: str, sep: str | None, index: int) -> bool:
    match test:
        case ast.BoolOp(op=ast.And(), values=values):
            return any(_positive_split_guard(v, recv, sep, index) for v in values)
        case ast.UnaryOp(op=ast.Not(), operand=operand):
            return _negative_split_guard(operand, recv, sep, index)
        case ast.Compare(left=left, ops=[ast.In()], comparators=[right]) if sep is not None and index == 1:
            return ast.dump(left) == sep and ast.dump(right) == recv
        case ast.Compare(left=left, ops=[op], comparators=[right]):
            return _positive_count_guard(left, op, right, recv=recv, sep=sep, index=index)
        case _:
            return False


def _negative_split_guard(test: ast.expr, recv: str, sep: str | None, index: int) -> bool:
    match test:
        case ast.BoolOp(op=ast.Or(), values=values):
            return any(_negative_split_guard(v, recv, sep, index) for v in values)
        case ast.UnaryOp(op=ast.Not(), operand=operand):
            return _positive_split_guard(operand, recv, sep, index)
        case ast.Compare(left=left, ops=[ast.NotIn()], comparators=[right]) if sep is not None and index == 1:
            return ast.dump(left) == sep and ast.dump(right) == recv
        case ast.Compare(left=left, ops=[op], comparators=[right]):
            return _negative_count_guard(left, op, right, recv=recv, sep=sep, index=index)
        case _:
            return False


def _positive_count_guard(
    left: ast.expr, op: ast.cmpop, right: ast.expr, *, recv: str, sep: str | None, index: int
) -> bool:
    num = _int_literal(right)
    if num is None or sep is None or not _is_matching_count_call(left, recv, sep):
        return False
    return (
        (isinstance(op, ast.GtE) and num >= index)
        or (isinstance(op, ast.Gt) and num >= index - 1)
        or (isinstance(op, ast.Eq) and num >= index)
    )


def _negative_count_guard(
    left: ast.expr, op: ast.cmpop, right: ast.expr, *, recv: str, sep: str | None, index: int
) -> bool:
    num = _int_literal(right)
    if num is None or sep is None or not _is_matching_count_call(left, recv, sep):
        return False
    return (isinstance(op, ast.Lt) and num >= index) or (isinstance(op, ast.LtE) and num >= index - 1)


def _is_matching_count_call(expr: ast.expr, recv: str, sep: str) -> bool:
    if not isinstance(expr, ast.Call) or not isinstance(expr.func, ast.Attribute):
        return False
    return (
        expr.func.attr == "count"
        and len(expr.args) == 1
        and ast.dump(expr.func.value) == recv
        and ast.dump(expr.args[0]) == sep
    )
