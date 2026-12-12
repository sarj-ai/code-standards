import ast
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
from sarj_python_lint.rules._nonempty_guards import enclosing_function
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from collections.abc import Iterator

    from sarj_python_lint._file_context import PythonFileContext


_SYNC_IO_METHODS: Final = frozenset(
    {
        "communicate",
        "delete",
        "execute",
        "fetchall",
        "fetchmany",
        "fetchone",
        "patch",
        "poll",
        "post",
        "put",
        "recv",
        "recvfrom",
        "request",
        "sendall",
    }
)
_IO_MODULES: Final = frozenset({"httpx", "requests", "subprocess", "urllib.request"})
_SLEEP_SOURCES: Final = frozenset({"asyncio", "time"})
_TIMEOUT_CONTEXTS: Final = frozenset({"fail_after", "move_on_after", "timeout", "timeout_at"})
_CLOCK_CALLS: Final = frozenset({"monotonic", "monotonic_ns", "now", "perf_counter", "perf_counter_ns", "time"})
_DEADLINE_NAME_RE: Final = re.compile(
    r"(?:^|_)(?:deadline|timeout|expires?|expiry|elapsed|duration|max_wait|budget|until|wait_s|cutoff)(?:$|_)",
    re.IGNORECASE,
)
_STOP_SIGNAL_RE: Final = re.compile(
    r"(?:^|_)(?:stop|stopped|stopping|cancel|cancelled|canceled|close|closed|closing|shut|shutdown|shutting|"
    r"terminate|terminated|running|serving|alive|connected|is_set|exit|exiting)(?:$|_)",
    re.IGNORECASE,
)
_DAEMON_FUNC_RE: Final = re.compile(
    r"(?:^|_)(?:serve|serve_forever|run_forever|listen|daemon|worker_loop|event_loop|main_loop|interval_loop|heartbeat)(?:$|_)",
    re.IGNORECASE,
)
_WAIT_ONLY_METHODS: Final = frozenset({"wait"})
_SHRINK_METHODS: Final = frozenset({"clear", "pop", "popitem", "popleft"})
_EXIT_STMTS: Final = (ast.Break, ast.Return, ast.Raise)

_BAD_EXAMPLE = """\
async def fetch_all_pages(client) -> list[dict[str, object]]:
    items: list[dict[str, object]] = []
    cursor: str | None = ""
    while cursor is not None:
        page = await client.list_items(cursor=cursor)
        items.extend(page.items)
        cursor = page.next_cursor
    return items
"""

_GOOD_EXAMPLE = """\
MAX_PAGES = 100


async def fetch_all_pages(client) -> list[dict[str, object]]:
    items: list[dict[str, object]] = []
    cursor: str | None = ""
    pages = 0
    while cursor is not None and pages < MAX_PAGES:
        pages += 1
        page = await client.list_items(cursor=cursor)
        items.extend(page.items)
        cursor = page.next_cursor
    return items
"""


@final
class RequireBoundedWhileLoop(Rule):
    id = "require-bounded-while-loop"
    code = "SARJ716"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Bound production while loops that perform I/O with an explicit termination limit, deadline, or stop signal.",
        rationale=(
            "An unbounded `while` loop performing network, database, sleep, or async I/O can hang or spin forever "
            "when an upstream API repeats a pagination cursor, drops a terminal sentinel, or stalls indefinitely."
        ),
        remediation=(
            "Add an explicit termination bound: a monotonic deadline check (`time.monotonic() < deadline` or "
            "`async with asyncio.timeout(...)`), a bounded counter (`for _ in range(MAX_PAGES)` or `attempts < MAX_ATTEMPTS`), "
            "a cyclic-cursor `seen` set, or an explicit cancellation/stop-event condition."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Inspects `while` loops inside production functions and methods that execute `await`, `sleep`, or recognized HTTP/DB/subprocess I/O calls.",
            "Exempts loops bounded by a monotonic/clock deadline, `asyncio.timeout`, a modified counter checked in the condition or an exiting branch, a `len(...)` cap, a visited-set cycle check, a shrinking collection drain (`pop`/`popleft`/`clear`), a pure condition-variable `.wait()`, or a lifecycle stop/cancel/shutdown/running signal.",
            "Test files, test-support modules, and generated files are excluded.",
        ),
        examples={
            "unbounded-pagination-loop": RuleExample(
                title="A pagination while loop has no max-pages cap or deadline",
                outcome=ExampleOutcome.MATCH,
                files={"app/pagination.py": _BAD_EXAMPLE},
                focus_path="app/pagination.py",
                expected_count=1,
                public=True,
            ),
            "bounded-pagination-loop": RuleExample(
                title="A pagination while loop enforces an explicit page limit",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/pagination.py": _GOOD_EXAMPLE},
                focus_path="app/pagination.py",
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
            or "while" not in context.source
        ):
            return []
        diagnostics: list[Diagnostic] = []
        for node in context.nodes(ast.While):
            func = enclosing_function(node, context)
            if func is None or _DAEMON_FUNC_RE.search(func.name):
                continue
            if not _loop_performs_io(node, context):
                continue
            if _loop_has_termination_bound(node, context):
                continue
            diagnostics.append(
                Diagnostic(
                    path=context.path,
                    line=node.lineno,
                    col=node.col_offset + 1,
                    code=self.code,
                    severity=Severity.WARNING,
                    message=(
                        "Production `while` loop performs I/O without a visible termination bound; "
                        "add a monotonic deadline, iteration/page cap, or stop-signal guard."
                    ),
                )
            )
        return diagnostics


def _iter_loop_nodes(node: ast.AST) -> Iterator[ast.AST]:
    stack = [node]
    while stack:
        current = stack.pop()
        yield current
        for child in ast.iter_child_nodes(current):
            if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef | ast.Lambda):
                continue
            stack.append(child)


def _loop_performs_io(loop: ast.While, context: PythonFileContext) -> bool:
    awaits: list[ast.Await] = []
    has_sync_io = False
    for sub in _iter_loop_nodes(loop):
        if isinstance(sub, ast.Await):
            awaits.append(sub)
        elif isinstance(sub, ast.Call) and _is_sync_io_call(sub, context):
            has_sync_io = True
    if has_sync_io:
        return True
    if not awaits:
        return False
    return not all(_is_wait_only_await(item) for item in awaits)


def _is_wait_only_await(node: ast.Await) -> bool:
    return (
        isinstance(node.value, ast.Call)
        and isinstance(node.value.func, ast.Attribute)
        and node.value.func.attr in _WAIT_ONLY_METHODS
    )


def _is_sync_io_call(call: ast.Call, context: PythonFileContext) -> bool:
    if context.imports.resolves(call.func, sources=_SLEEP_SOURCES, symbol="sleep"):
        return True
    qualified = context.imports.resolved_qualified_name(call.func)
    if qualified is not None and (
        qualified.rpartition(".")[0] in _IO_MODULES or qualified.startswith(("requests.", "httpx.", "subprocess."))
    ):
        return True
    return isinstance(call.func, ast.Attribute) and call.func.attr in _SYNC_IO_METHODS


def _loop_has_termination_bound(loop: ast.While, context: PythonFileContext) -> bool:
    if _enclosed_in_timeout_context(loop, context):
        return True
    if _expr_has_stop_or_deadline(loop.test):
        return True
    if _is_sentinel_stream_loop(loop.test):
        return True
    if _drains_condition_collection(loop):
        return True
    if _has_len_cap(loop.test):
        return True
    if _has_cycle_seen_guard(loop):
        return True
    bounded_names = _modified_counter_names(loop) | _deadline_derived_names(loop)
    if bounded_names and _expr_compares_any(loop.test, bounded_names):
        return True
    for sub in _iter_loop_nodes(loop):
        if isinstance(sub, ast.If) and _body_exits_loop(sub.body):
            if _expr_has_stop_or_deadline(sub.test) or _has_len_cap(sub.test):
                return True
            if bounded_names and _expr_compares_any(sub.test, bounded_names):
                return True
    return False


def _is_sentinel_stream_loop(test: ast.expr) -> bool:
    match test:
        case (
            ast.Compare(
                left=ast.NamedExpr(value=ast.Await()),
                ops=[ast.IsNot() | ast.NotEq()],
                comparators=[ast.Constant(value=None | "" | b"")],
            )
            | ast.NamedExpr(value=ast.Await())
        ):
            return True
        case _:
            return False


def _expr_key(node: ast.expr) -> str | None:
    match node:
        case ast.Name(id=name):
            return name
        case ast.Attribute(value=value, attr=attr):
            prefix = _expr_key(value)
            return f"{prefix}.{attr}" if prefix is not None else None
        case _:
            return None


def _modified_counter_names(loop: ast.While) -> set[str]:
    counters: set[str] = set()
    for sub in _iter_loop_nodes(loop):
        match sub:
            case ast.AugAssign(target=target, op=ast.Add() | ast.Sub()):
                if (key := _expr_key(target)) is not None:
                    counters.add(key)
            case ast.Assign(
                targets=[target],
                value=ast.BinOp(left=lhs, op=ast.Add() | ast.Sub()),
            ):
                if (key := _expr_key(target)) is not None and _expr_key(lhs) == key:
                    counters.add(key)
            case _:
                pass
    return counters


def _deadline_derived_names(loop: ast.While) -> set[str]:
    names: set[str] = set()
    for sub in _iter_loop_nodes(loop):
        match sub:
            case ast.Assign(targets=[target], value=value) if _expr_has_stop_or_deadline(value):
                if (key := _expr_key(target)) is not None:
                    names.add(key)
            case ast.AnnAssign(target=target, value=ast.expr() as value) if _expr_has_stop_or_deadline(value):
                if (key := _expr_key(target)) is not None:
                    names.add(key)
            case _:
                pass
    return names


def _expr_compares_any(expr: ast.expr, targets: set[str]) -> bool:
    for node in ast.walk(expr):
        if isinstance(node, ast.Compare):
            for sub in ast.walk(node):
                if isinstance(sub, ast.Name | ast.Attribute) and _expr_key(sub) in targets:
                    return True
        elif isinstance(node, ast.Name | ast.Attribute) and node is expr and _expr_key(node) in targets:
            return True
    return False


def _enclosed_in_timeout_context(loop: ast.While, context: PythonFileContext) -> bool:
    current: ast.AST = loop
    while (parent := context.parents.get(current)) is not None:
        if isinstance(parent, ast.FunctionDef | ast.AsyncFunctionDef):
            return False
        if isinstance(parent, ast.With | ast.AsyncWith):
            for item in parent.items:
                if _is_timeout_call(item.context_expr):
                    return True
        current = parent
    return False


def _is_timeout_call(expr: ast.expr) -> bool:
    if not isinstance(expr, ast.Call):
        return False
    match expr.func:
        case ast.Name(id=name) | ast.Attribute(attr=name):
            return name in _TIMEOUT_CONTEXTS
        case _:
            return False


def _expr_has_stop_or_deadline(expr: ast.expr) -> bool:
    for node in ast.walk(expr):
        match node:
            case ast.Name(id=name) if _DEADLINE_NAME_RE.search(name) or _STOP_SIGNAL_RE.search(name):
                return True
            case ast.Attribute(attr=attr) if _DEADLINE_NAME_RE.search(attr) or _STOP_SIGNAL_RE.search(attr):
                return True
            case ast.Call(func=ast.Name(id=name) | ast.Attribute(attr=name)) if name in _CLOCK_CALLS:
                return True
            case _:
                pass
    return False


def _has_len_cap(expr: ast.expr) -> bool:
    for node in ast.walk(expr):
        if isinstance(node, ast.Compare):
            operands = (node.left, *node.comparators)
            if any(
                isinstance(op, ast.Call) and isinstance(op.func, ast.Name) and op.func.id == "len" for op in operands
            ):
                return True
    return False


def _drains_condition_collection(loop: ast.While) -> bool:
    target: str | None = None
    match loop.test:
        case ast.Name() | ast.Attribute():
            target = ast.dump(loop.test)
        case ast.Compare(
            left=ast.Call(func=ast.Name(id="len"), args=[col]),
            ops=[ast.Gt() | ast.GtE() | ast.NotEq()],
        ):
            target = ast.dump(col)
        case _:
            return False
    for sub in _iter_loop_nodes(loop):
        match sub:
            case ast.Call(func=ast.Attribute(value=receiver, attr=attr)) if (
                attr in _SHRINK_METHODS and ast.dump(receiver) == target
            ):
                return True
            case ast.Assign(targets=[lhs], value=ast.Subscript(value=rhs, slice=ast.Slice())) if (
                ast.dump(lhs) == target and ast.dump(rhs) == target
            ):
                return True
            case _:
                pass
    return False


def _has_cycle_seen_guard(loop: ast.While) -> bool:
    added_sets = _sets_added_in_loop(loop)
    if not added_sets:
        return False
    if _expr_tests_membership(loop.test, added_sets, ast.NotIn):
        return True
    return any(
        _expr_tests_membership(sub.test, added_sets, ast.In)
        for sub in _iter_loop_nodes(loop)
        if isinstance(sub, ast.If) and _body_exits_loop(sub.body)
    )


def _sets_added_in_loop(loop: ast.While) -> set[str]:
    return {
        sub.func.value.id
        for sub in _iter_loop_nodes(loop)
        if isinstance(sub, ast.Call)
        and isinstance(sub.func, ast.Attribute)
        and sub.func.attr == "add"
        and isinstance(sub.func.value, ast.Name)
    }


def _expr_tests_membership(expr: ast.expr, names: set[str], op_type: type[ast.cmpop]) -> bool:
    for node in ast.walk(expr):
        if (
            isinstance(node, ast.Compare)
            and any(isinstance(op, op_type) for op in node.ops)
            and any(isinstance(comp, ast.Name) and comp.id in names for comp in node.comparators)
        ):
            return True
    return False


def _body_exits_loop(body: list[ast.stmt]) -> bool:
    return any(isinstance(stmt, _EXIT_STMTS) for stmt in body)
