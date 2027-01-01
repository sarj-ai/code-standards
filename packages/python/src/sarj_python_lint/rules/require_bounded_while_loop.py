import ast
from dataclasses import dataclass, field
import re
from typing import TYPE_CHECKING, Final, final, override

from sarj_python_lint._fixes import python_source_hash
from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    Fix,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
    TextEdit,
)
from sarj_python_lint.rules._ast_index import children as child_nodes, walk as walk_ast
from sarj_python_lint.rules._comments import comment_line_numbers
from sarj_python_lint.rules._nonempty_guards import enclosing_function
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path
from sarj_python_lint.rules._suite_flow import following_statements


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence, Set as AbstractSet

    from sarj_python_lint._file_context import PythonFileContext


_WHILE_STMT_RE: Final = re.compile(r"^[ \t\ufeff]*while\b", re.MULTILINE)
_IO_IMPORT_RE: Final = re.compile(
    r"^[ \t]*(?:from|import)\b.*\b(?:asyncio|httpx|requests|subprocess|time|urllib)\b",
    re.MULTILINE,
)
_IO_SOURCE_TOKENS: Final = (
    "await",
    "sleep",
    "httpx",
    "requests",
    "subprocess",
    "urllib",
    ".communicate",
    ".delete",
    ".execute",
    ".fetchall",
    ".fetchmany",
    ".fetchone",
    ".patch",
    ".poll",
    ".post",
    ".put",
    ".recv",
    ".recvfrom",
    ".request",
    ".sendall",
)
_IO_IMPORT_TOKENS: Final = ("sleep", "httpx", "requests", "subprocess", "urllib")
_HTTP_GET_KWARGS: Final = frozenset(
    {"allow_redirects", "auth", "cookies", "follow_redirects", "headers", "params", "timeout"}
)
_HTTP_GET_KWARG_RE: Final = re.compile(
    r"\b(?:allow_redirects|auth|cookies|follow_redirects|headers|params|timeout)\s*="
)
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
_ASYNCIO_SOURCES: Final = frozenset({"asyncio"})
_TYPING_SOURCES: Final = frozenset({"typing", "typing_extensions"})
_NEVER_SYMBOLS: Final = frozenset({"Never", "NoReturn"})
_TIMEOUT_CONTEXTS: Final = frozenset({"fail_after", "move_on_after", "timeout", "timeout_at"})
_CLOCK_CALLS: Final = frozenset(
    {"clock", "monotonic", "monotonic_ns", "now", "perf_counter", "perf_counter_ns", "time"}
)
_DEADLINE_NAME_RE: Final = re.compile(
    r"(?:^|_)(?:deadline|timeout|expires?|expiry|elapsed|duration|max_wait|budget|until|wait_s|cutoff)(?:$|_)",
    re.IGNORECASE,
)
_STOP_SIGNAL_RE: Final = re.compile(
    r"(?:^|_)(?:stop|stopped|stopping|cancel|cancelled|canceled|cancellation|cancelling|canceling|"
    r"close|closed|closing|shut|shutdown|shutting|terminate|terminated|running|serving|alive|"
    r"connected|is_set|exit|exiting)(?:$|_)",
    re.IGNORECASE,
)
_DAEMON_FUNC_RE: Final = re.compile(
    r"(?:^|_)(?:serve|forever|listen|daemon|heartbeat|keep_alive|keepalive|"
    r"(?:worker|event|main|interval|watch|poll|flush|prompting)_loop)(?:$|_)|^_?loop$",
    re.IGNORECASE,
)
_KEEPER_FUNC_RE: Final = re.compile(r"^_*keep_", re.IGNORECASE)
_WAIT_ONLY_METHODS: Final = frozenset({"wait"})
_GROW_METHODS: Final = frozenset({"append", "extend", "update"})
_SHRINK_METHODS: Final = frozenset({"clear", "pop", "popitem", "popleft"})
_EXIT_STMTS: Final = (ast.Break, ast.Return, ast.Raise)
_OUTER_EXIT_STMTS: Final = (ast.Return, ast.Raise)
_ORDER_COMPARE_OPS: Final = (ast.Lt, ast.LtE, ast.Gt, ast.GtE)
_COUNTER_COMPARE_OPS: Final = (ast.Lt, ast.LtE, ast.Gt, ast.GtE, ast.Eq, ast.NotEq)
_DEADLINE_COMPARE_OPS: Final = (ast.Lt, ast.LtE, ast.Gt, ast.GtE, ast.Eq, ast.NotEq, ast.Is, ast.IsNot)
_SENTINEL_COMPARE_OPS: Final = (ast.Is, ast.IsNot, ast.Eq, ast.NotEq)
_ANEXT_MIN_DEFAULT_ARGS: Final = 2
_WAIT_FOR_MIN_POS_ARGS: Final = 2
_DRAIN_MIN_BODY_LEN: Final = 2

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


_DRAIN_EXAMPLE = """\
async def relay(queue, send) -> None:
    while True:
        if (event := await queue.get()) is None:
            return
        await send(event)
"""

_FIXED_DRAIN_EXAMPLE = """\
async def relay(queue, send) -> None:
    while (event := await queue.get()) is not None:
        await send(event)
"""


@dataclass(frozen=True, slots=True)
class _FileHints:
    has_io_import: bool
    has_never: bool
    has_import_alias: bool
    has_shield: bool
    has_wait_for: bool


@dataclass(frozen=True, slots=True)
class _IOLoop:
    node: ast.While
    function: ast.FunctionDef | ast.AsyncFunctionDef
    cursor: str | None


@dataclass(frozen=True, slots=True)
class _PageFeedback:
    helper: str
    cursor: str


@dataclass(slots=True)
class _LoopFacts:
    has_anext: bool = False
    anext_default_targets: dict[str, str | None] = field(default_factory=dict)
    counters: set[str] = field(default_factory=set)
    deadline_names: set[str] = field(default_factory=set)
    added_sets: dict[str, set[str]] = field(default_factory=dict)
    grown_cols: set[str] = field(default_factory=set)
    shrunk_cols: set[str] = field(default_factory=set)
    catches_stop_async: bool = False
    has_sleep: bool = False
    exits: bool = False
    assigned: dict[str, list[ast.expr]] = field(default_factory=dict)
    timeout_budgets: set[str] = field(default_factory=set)
    ifs: list[ast.If] = field(default_factory=list)
    exiting_ifs: list[ast.If] = field(default_factory=list)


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
            "a cyclic-cursor `seen` set, a guard that raises when an ordered cursor does not advance "
            "(`if last_seq <= after_seq: raise ...`), or an explicit cancellation/stop-event condition."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.SAFE,
        limitations=(
            "Inspects `while` loops inside production functions and methods that execute `await`, `sleep`, or recognized HTTP/DB/subprocess I/O calls (including HTTP `.get(...)` calls with request keywords).",
            "Exempts loops bounded by a monotonic/clock deadline, `asyncio.timeout`, private helpers whose every same-module call site is wrapped in `asyncio.timeout` or `asyncio.wait_for`, `-> Never`/`NoReturn` and daemon-named functions, modified or derived counters checked in the condition or an exiting branch (including `else:` exits and inverted `continue` + trailing exit), grown-collection `len(...)` caps, visited-set cycle checks, shrinking collection drains (`pop`/`popleft`/`clear`/slice), `anext(...)` drain loops, pure `.wait()` / `asyncio.shield(...)` waits, or lifecycle stop/cancel/shutdown/running signals.",
            "Also exempts a condition variable that is reassigned in the loop and passed to `asyncio.timeout(...)` there, a flag that only a clock comparison sets and whose value forces an exit, a wait budget that a deadline was built from and that a call refreshes from that deadline before an exit at zero, an exit when an ordered cursor does not advance, and `while True` loops in `keep_*` functions that sleep first, or that sleep and never exit.",
            "A `while (page := await fetch(cursor))` loop is reported when a whole call argument is a name that the loop replaces or increases, because that is pagination and not a stream drain. Names inside a larger argument expression, such as a remaining byte count, are not cursors.",
            "The safe fix moves an awaited `is None` sentinel guard from the top of a `while True` drain into the loop condition. It applies only when the receiver is a plain dotted name and the call takes no arguments or integer constants. It abstains when the loop sleeps, rebinds the receiver or stores to its attributes or items, on comments, on `else` branches, and on a `return` that is not the last step of the function.",
            "Inner `break` statements inside nested `for`/`while` loops do not exempt an outer `while` loop. Test files, test-support modules, and generated files are excluded.",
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
            "sentinel-drain-autofix": RuleExample(
                title="A queue drain states its sentinel in the loop condition",
                outcome=ExampleOutcome.MATCH,
                files={"app/relay.py": _DRAIN_EXAMPLE},
                fixed_files={"app/relay.py": _FIXED_DRAIN_EXAMPLE},
                focus_path="app/relay.py",
                expected_count=1,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        source = context.source
        if (
            is_test_path(context.path)
            or is_test_support_path(context.path)
            or not _source_has_candidate_while_loop(source)
            or context.generated
            or context.tree is None
        ):
            return []
        hints = _FileHints(
            has_io_import=(
                any(tok in source for tok in _IO_IMPORT_TOKENS) and _IO_IMPORT_RE.search(source) is not None
            ),
            has_never="Never" in source or "NoReturn" in source,
            has_import_alias=" as " in source,
            has_shield="shield" in source,
            has_wait_for="wait_for" in source,
        )
        bounded_helpers: dict[ast.FunctionDef | ast.AsyncFunctionDef, bool] = {}
        diagnostics: list[Diagnostic] = []
        for candidate in _production_io_loops(context, hints):
            node, func = candidate.node, candidate.function
            facts = _collect_loop_facts(node, context)
            if (
                _is_keeper_loop(node, func, facts)
                or _loop_has_termination_bound(node, facts, context, cursor=candidate.cursor)
                or _spends_clock_budget(node, func)
            ):
                continue
            if _is_private_helper_bounded(func, context, hints, bounded_helpers):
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
                    fixes=_sentinel_drain_fix(node, facts, context),
                )
            )
        return diagnostics


def _production_io_loops(context: PythonFileContext, hints: _FileHints) -> Iterator[_IOLoop]:
    for loop in context.nodes(ast.While):
        performs_io = _loop_performs_io(loop, context, hints)
        if not performs_io and not hints.has_io_import:
            continue
        func = enclosing_function(loop, context)
        if func is None or _DAEMON_FUNC_RE.search(func.name) or _returns_never(func, context, hints):
            continue
        cursor = None if performs_io else _sync_http_feedback_cursor(loop, func, context)
        if performs_io or cursor is not None:
            yield _IOLoop(node=loop, function=func, cursor=cursor)


def _is_keeper_loop(loop: ast.While, func: ast.FunctionDef | ast.AsyncFunctionDef, facts: _LoopFacts) -> bool:
    if _KEEPER_FUNC_RE.search(func.name) is None or not facts.has_sleep or not isinstance(loop.test, ast.Constant):
        return False
    match loop.body[0]:
        case ast.Expr(value=ast.Await(value=ast.Call(func=ast.Attribute(attr="sleep") | ast.Name(id="sleep")))):
            return True
        case _:
            return not facts.exits


def _source_has_candidate_while_loop(source: str) -> bool:
    return "while" in source and _WHILE_STMT_RE.search(source) is not None and _source_may_perform_io(source)


def _source_may_perform_io(source: str) -> bool:
    return any(tok in source for tok in _IO_SOURCE_TOKENS) or (
        ".get(" in source and _HTTP_GET_KWARG_RE.search(source) is not None
    )


def _returns_never(
    func: ast.FunctionDef | ast.AsyncFunctionDef,
    context: PythonFileContext,
    hints: _FileHints,
) -> bool:
    if not hints.has_never or func.returns is None:
        return False
    match func.returns:
        case ast.Constant(value=str() as text):
            return text.rpartition(".")[-1] in _NEVER_SYMBOLS
        case ast.Name(id=name) as ret:
            return name in _NEVER_SYMBOLS or (
                hints.has_import_alias
                and context.annotation_imports.resolved_symbol(ret, sources=_TYPING_SOURCES) in _NEVER_SYMBOLS
            )
        case ast.Attribute(attr=attr) as ret:
            return attr in _NEVER_SYMBOLS or (
                hints.has_import_alias
                and context.annotation_imports.resolved_symbol(ret, sources=_TYPING_SOURCES) in _NEVER_SYMBOLS
            )
        case _:
            return False


def _loop_performs_io(loop: ast.While, context: PythonFileContext, hints: _FileHints) -> bool:
    stack: list[ast.AST] = [loop.test, *loop.body]
    while stack:
        sub = stack.pop()
        if isinstance(sub, ast.Await):
            if not _is_wait_only_await(sub, context, hints):
                return True
        elif isinstance(sub, ast.Call) and _is_sync_io_call(sub, context, hints):
            return True
        for child in child_nodes(sub):
            if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef | ast.Lambda):
                continue
            stack.append(child)
    return False


def _sync_http_feedback_cursor(
    loop: ast.While, func: ast.FunctionDef | ast.AsyncFunctionDef, context: PythonFileContext
) -> str | None:
    match context.parents.get(func):
        case ast.ClassDef(body=members) if not func.decorator_list:
            pass
        case _:
            return None
    positional = func.args.posonlyargs + func.args.args
    if not positional:
        return None
    conditions = [loop.test]
    if isinstance(loop.test, ast.BoolOp) and isinstance(loop.test.op, ast.And):
        conditions = loop.test.values
    cursor_keys = {_expr_key(condition) for condition in conditions}
    for statement in loop.body:
        if (feedback := _page_replacement_feedback(statement, positional[0].arg)) is None:
            continue
        if feedback.cursor in cursor_keys and _uses_http_request_params(members, feedback.helper, context):
            return feedback.cursor
    return None


def _page_replacement_feedback(statement: ast.stmt, receiver: str) -> _PageFeedback | None:
    match statement:
        case ast.Assign(targets=[ast.Name(id=page)], value=ast.Call(args=[ast.Call() as call], keywords=[])):
            pass
        case _:
            return None
    match call:
        case ast.Call(
            func=ast.Attribute(value=ast.Name(id=owner), attr=helper),
            args=[_, ast.Dict(keys=[*_, ast.Constant(value=str())], values=[*_, token])],
            keywords=[],
        ) if owner == receiver and helper.startswith("_"):
            pass
        case _:
            return None
    match token:
        case ast.Attribute(value=ast.Name(id=previous), attr=attribute) if previous == page:
            return _PageFeedback(helper=helper, cursor=f"{page}.{attribute}")
        case _:
            return None


def _uses_http_request_params(members: Sequence[ast.stmt], helper: str, context: PythonFileContext) -> bool:
    methods = [
        member
        for member in members
        if isinstance(member, ast.FunctionDef | ast.AsyncFunctionDef) and member.name == helper
    ]
    match methods:
        case [
            ast.FunctionDef(
                args=arguments,
                decorator_list=[],
                body=[
                    ast.Assign(targets=[ast.Name(id=request_name)], value=ast.Call(func=constructor) as request),
                    ast.Return(value=ast.Attribute(value=ast.Call(args=transport_args), attr="text")),
                ],
            )
        ]:
            pass
        case _:
            return False
    match arguments.posonlyargs + arguments.args:
        case [_, _, ast.arg(arg=params), *_]:
            return (
                context.imports.resolves(constructor, sources=frozenset({"httpx"}), symbol="Request")
                and any(
                    keyword.arg == "params" and isinstance(keyword.value, ast.Name) and keyword.value.id == params
                    for keyword in request.keywords
                )
                and any(isinstance(arg, ast.Name) and arg.id == request_name for arg in transport_args)
            )
        case _:
            return False


def _collect_loop_facts(loop: ast.While, context: PythonFileContext) -> _LoopFacts:
    facts = _LoopFacts()
    arith_assigns: list[tuple[str, ast.expr]] = []
    stack: list[tuple[ast.AST, bool]] = [(loop.test, False), *((stmt, False) for stmt in loop.body)]
    while stack:
        sub, in_nested = stack.pop()
        _record_loop_node(sub, facts, arith_assigns, context, in_nested=in_nested)
        child_nested = in_nested or isinstance(sub, ast.While | ast.For | ast.AsyncFor)
        for child in child_nodes(sub):
            if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef | ast.Lambda):
                continue
            stack.append((child, child_nested))
    if facts.counters and arith_assigns:
        for key, rhs in arith_assigns:
            if _operand_keys(rhs) & facts.counters:
                facts.counters.add(key)
    return facts


def _record_loop_node(
    sub: ast.AST,
    facts: _LoopFacts,
    arith_assigns: list[tuple[str, ast.expr]],
    context: PythonFileContext,
    *,
    in_nested: bool,
) -> None:
    match sub:
        case ast.Await():
            _record_anext_await(sub, facts, context)
        case ast.Call():
            _record_call(sub, facts)
        case ast.Return() | ast.Break():
            facts.exits = True
        case ast.Assign(targets=[ast.Tuple(elts=targets)], value=value):
            for target in targets:
                if (key := _expr_key(target)) is not None:
                    facts.assigned.setdefault(key, []).append(value)
        case ast.With() | ast.AsyncWith():
            facts.timeout_budgets |= _timeout_budgets(sub.items)
        case ast.AugAssign(target=target, op=ast.Add() | ast.Sub()):
            if (key := _expr_key(target)) is not None:
                facts.counters.add(key)
                if isinstance(sub.op, ast.Add):
                    facts.grown_cols.add(key)
        case ast.Assign(targets=[target], value=value):
            _record_assignment(target, value, facts, arith_assigns)
        case ast.AnnAssign(target=target, value=ast.expr() as value):
            _record_assignment(target, value, facts, arith_assigns)
        case ast.ExceptHandler():
            if _catches_stop_async_iteration(sub.type) and _stmts_exit_loop(sub.body, nested_loop=in_nested):
                facts.catches_stop_async = True
        case ast.If():
            facts.ifs.append(sub)
            if _if_exits_loop(sub, context, nested_loop=in_nested):
                facts.exiting_ifs.append(sub)
        case _:
            pass


def _timeout_budgets(items: Sequence[ast.withitem]) -> set[str]:
    calls = [item.context_expr for item in items if isinstance(item.context_expr, ast.Call)]
    return {
        key
        for call in calls
        if _is_timeout_call(call)
        for argument in call.args
        if (key := _expr_key(argument)) is not None
    }


def _record_call(call: ast.Call, facts: _LoopFacts) -> None:
    if isinstance(call.func, ast.Name | ast.Attribute) and (_expr_key(call.func) or "").rpartition(".")[-1] == "sleep":
        facts.has_sleep = True
    if not isinstance(call.func, ast.Attribute) or (key := _expr_key(call.func.value)) is None:
        return
    attr = call.func.attr
    if attr == "add":
        values = facts.added_sets.setdefault(key, set())
        if len(call.args) == 1 and not call.keywords and (value := _expr_key(call.args[0])) is not None:
            values.add(value)
        facts.grown_cols.add(key)
    elif attr in _GROW_METHODS:
        facts.grown_cols.add(key)
    elif attr in _SHRINK_METHODS:
        facts.shrunk_cols.add(key)


def _record_assignment(
    target: ast.expr,
    value: ast.expr,
    facts: _LoopFacts,
    arith_assigns: list[tuple[str, ast.expr]],
) -> None:
    if (key := _expr_key(target)) is None:
        return
    facts.assigned.setdefault(key, []).append(value)
    if _expr_has_stop_or_deadline(value):
        facts.deadline_names.add(key)
    match value:
        case ast.BinOp(left=lhs, op=ast.Add() | ast.Sub()):
            if _expr_key(lhs) == key:
                facts.counters.add(key)
                if isinstance(value.op, ast.Add):
                    facts.grown_cols.add(key)
            else:
                arith_assigns.append((key, value))
        case ast.Subscript(value=rhs, slice=ast.Slice()) if _expr_key(rhs) == key:
            facts.shrunk_cols.add(key)
        case _:
            pass


def _record_anext_await(await_node: ast.Await, facts: _LoopFacts, context: PythonFileContext) -> None:
    if (anext_call := _extract_anext_call(await_node.value)) is None:
        return
    facts.has_anext = True
    if len(anext_call.args) < _ANEXT_MIN_DEFAULT_ARGS:
        return
    default_arg = anext_call.args[1]
    if isinstance(default_arg, ast.Constant) and default_arg.value is None:
        sentinel_key: str | None = None
    elif (sentinel_key := _expr_key(default_arg)) is None:
        return
    target = _assigned_target(await_node, context)
    if target is not None and (key := _expr_key(target)) is not None:
        facts.anext_default_targets[key] = sentinel_key


def _extract_anext_call(expr: ast.expr) -> ast.Call | None:
    if not isinstance(expr, ast.Call):
        return None
    if isinstance(expr.func, ast.Name) and expr.func.id == "anext":
        return expr
    if _is_wait_for_expr(expr) and expr.args:
        first = expr.args[0]
        if isinstance(first, ast.Call) and isinstance(first.func, ast.Name) and first.func.id == "anext":
            return first
    return None


def _assigned_target(expr: ast.expr, context: PythonFileContext) -> ast.expr | None:
    match context.parents.get(expr):
        case ast.Assign(targets=[target], value=value) if value is expr:
            return target
        case ast.AnnAssign(target=target, value=value) if value is expr:
            return target
        case ast.NamedExpr(target=target, value=value) if value is expr:
            return target
        case _:
            return None


def _is_wait_only_await(node: ast.Await, context: PythonFileContext, hints: _FileHints) -> bool:
    if not isinstance(node.value, ast.Call):
        return False
    func = node.value.func
    if isinstance(func, ast.Attribute) and func.attr in _WAIT_ONLY_METHODS:
        return True
    return hints.has_shield and context.imports.resolves(func, sources=_ASYNCIO_SOURCES, symbol="shield")


def _is_sync_io_call(call: ast.Call, context: PythonFileContext, hints: _FileHints) -> bool:
    if isinstance(call.func, ast.Attribute):
        attr = call.func.attr
        if attr in _SYNC_IO_METHODS:
            return True
        if attr == "get" and any(kw.arg in _HTTP_GET_KWARGS for kw in call.keywords):
            return True
    if not hints.has_io_import:
        return False
    if context.imports.resolves(call.func, sources=_SLEEP_SOURCES, symbol="sleep"):
        return True
    qualified = context.imports.resolved_qualified_name(call.func)
    return qualified is not None and (
        qualified.rpartition(".")[0] in _IO_MODULES or qualified.startswith(("requests.", "httpx.", "subprocess."))
    )


def _loop_has_termination_bound(
    loop: ast.While, facts: _LoopFacts, context: PythonFileContext, *, cursor: str | None
) -> bool:
    if (
        _enclosed_in_timeout_context(loop, context)
        or _expr_has_stop_or_deadline(loop.test)
        or _is_sentinel_stream_loop(loop.test, facts)
        or _drains_condition_collection(loop, facts.shrunk_cols)
    ):
        return True
    caps_items = cursor is None and _has_len_cap(loop.test, facts.grown_cols)
    if (
        caps_items
        or _has_cycle_seen_guard(loop, facts, cursor=cursor)
        or _expr_compares_any(loop.test, facts.counters, _COUNTER_COMPARE_OPS)
        or _expr_compares_any(loop.test, facts.deadline_names, _DEADLINE_COMPARE_OPS)
        or _expr_compares_any(loop.test, facts.timeout_budgets & facts.assigned.keys(), _ORDER_COMPARE_OPS)
    ):
        return True
    if facts.has_anext and (facts.catches_stop_async or _enclosed_in_stop_async_try(loop, context)):
        return True
    if any(
        _exiting_if_bounds_loop(sub.test, facts, cursor=cursor) or _requires_cursor_progress(sub, facts)
        for sub in facts.exiting_ifs
    ):
        return True
    latches = _deadline_latches(facts)
    return any(
        isinstance(sub.body[-1], _EXIT_STMTS) and _flag_forces(sub.test, key, value=value)
        for sub in facts.exiting_ifs
        for key, value in latches.items()
    )


def _deadline_latches(facts: _LoopFacts) -> dict[str, bool]:
    clocked = {key for key, values in facts.assigned.items() if any(_expr_reads_clock(value) for value in values)}
    latches: dict[str, bool] = {}
    for sub in facts.ifs:
        if _expr_reads_clock(sub.test) or _expr_compares_any(sub.test, clocked, _ORDER_COMPARE_OPS):
            latches.update(_assigned_flags((*sub.body, *sub.orelse)))
    return {key: value for key, value in latches.items() if len(facts.assigned.get(key, ())) == 1}


def _assigned_flags(stmts: Sequence[ast.stmt]) -> dict[str, bool]:
    flags: dict[str, bool] = {}
    for stmt in stmts:
        match stmt:
            case ast.Assign(targets=[ast.Name(id=name)], value=ast.Constant(value=bool() as value)):
                flags[name] = value
            case _:
                pass
    return flags


def _flag_forces(test: ast.expr, name: str, *, value: bool) -> bool:
    match test:
        case ast.Name(id=found):
            return value and found == name
        case ast.UnaryOp(op=ast.Not(), operand=ast.Name(id=found)):
            return not value and found == name
        case ast.BoolOp(op=ast.Or(), values=values):
            return any(_flag_forces(item, name, value=value) for item in values)
        case _:
            return False


def _spends_clock_budget(loop: ast.While, func: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    budgets = {budget for stmt in loop.body if (budget := _exhausted_budget(stmt)) is not None}
    if not budgets or any(isinstance(node, ast.Continue) for node in walk_ast(loop)):
        return False
    return any(_refreshes_budget(stmt, budgets, loop, func) for stmt in loop.body)


def _exhausted_budget(stmt: ast.stmt) -> str | None:
    match stmt:
        case ast.If(
            test=ast.Compare(left=ast.Name(id=budget), ops=[ast.Lt() | ast.LtE()], comparators=[ast.Constant(value=0)]),
            body=[*_, ast.Break() | ast.Return() | ast.Raise()],
        ):
            return budget
        case _:
            return None


def _refreshes_budget(
    stmt: ast.stmt, budgets: AbstractSet[str], loop: ast.While, func: ast.FunctionDef | ast.AsyncFunctionDef
) -> bool:
    match stmt:
        case ast.Assign(
            targets=[ast.Name(id=budget)], value=ast.Await(value=ast.Call(args=args)) | ast.Call(args=args)
        ) if budget in budgets and _stores_once(loop, budget):
            return any(isinstance(arg, ast.Name) and _is_deadline_for(arg.id, budget, loop, func) for arg in args)
        case _:
            return False


def _is_deadline_for(name: str, budget: str, loop: ast.While, func: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    if not _stores_once(func, name):
        return False
    for node in walk_ast(func):
        match node:
            case ast.Assign(targets=[ast.Name(id=target)], value=ast.BinOp(left=left, op=ast.Add(), right=right)) if (
                target == name and node.lineno < loop.lineno
            ):
                return any(
                    _expr_key(amount) == budget and _expr_reads_clock(clock)
                    for clock, amount in ((left, right), (right, left))
                )
            case _:
                pass
    return False


def _stores_once(scope: ast.AST, name: str) -> bool:
    return (
        sum(
            isinstance(node, ast.Name) and node.id == name and isinstance(node.ctx, ast.Store)
            for node in walk_ast(scope)
        )
        == 1
    )


def _requires_cursor_progress(guard: ast.If, facts: _LoopFacts) -> bool:
    match guard.test:
        case ast.Compare(left=following, ops=[ast.LtE()], comparators=[current]):
            pass
        case ast.Compare(left=current, ops=[ast.GtE()], comparators=[following]):
            pass
        case _:
            return False
    if (key := _expr_key(current)) is None or not isinstance(guard.body[-1], _EXIT_STMTS):
        return False
    expected = ast.dump(following)
    return any(ast.dump(value) == expected for value in facts.assigned.get(key, ()))


def _exiting_if_bounds_loop(test: ast.expr, facts: _LoopFacts, *, cursor: str | None) -> bool:
    return (
        _expr_has_stop_or_deadline(test)
        or (cursor is None and _has_len_cap(test, facts.grown_cols))
        or _expr_compares_any(test, facts.counters, _COUNTER_COMPARE_OPS)
        or _expr_compares_any(test, facts.deadline_names, _DEADLINE_COMPARE_OPS)
        or _is_anext_sentinel_exit(test, facts.anext_default_targets)
    )


def _is_sentinel_stream_loop(test: ast.expr, facts: _LoopFacts) -> bool:
    match test:
        case (
            ast.Compare(
                left=ast.NamedExpr(value=ast.Await() as read),
                ops=[ast.IsNot() | ast.NotEq()],
                comparators=[ast.Constant(value=None | "" | b"")],
            )
            | ast.NamedExpr(value=ast.Await() as read)
        ):
            return not _reads_loop_cursor(read, facts)
        case _:
            return False


def _reads_loop_cursor(read: ast.Await, facts: _LoopFacts) -> bool:
    if not isinstance(read.value, ast.Call):
        return False
    arguments = (*read.value.args, *(keyword.value for keyword in read.value.keywords))
    keys = {key for argument in arguments if (key := _expr_key(argument)) is not None}
    return any(
        key in facts.grown_cols
        or any(
            key not in {_expr_key(node) for node in walk_ast(value) if isinstance(node, ast.Name | ast.Attribute)}
            for value in facts.assigned.get(key, ())
        )
        for key in keys
    )


def _sentinel_drain_fix(loop: ast.While, facts: _LoopFacts, context: PythonFileContext) -> tuple[Fix, ...]:
    if (
        not (isinstance(loop.test, ast.Constant) and loop.test.value is True)
        or loop.orelse
        or len(loop.body) < _DRAIN_MIN_BODY_LEN
        or not isinstance(guard := loop.body[0], ast.If)
        or guard.orelse
    ):
        return ()
    match guard.test:
        case ast.Compare(
            left=ast.NamedExpr(value=ast.Await() as read) as binding,
            ops=[ast.Is()],
            comparators=[ast.Constant(value=None)],
        ):
            pass
        case _:
            return ()
    match guard.body:
        case [ast.Break()]:
            pass
        case [ast.Return(value=None)] if _ends_function(loop, context):
            pass
        case _:
            return ()
    following = loop.body[1]
    if (
        facts.has_sleep
        or not _reads_plain_stream(read, loop)
        or isinstance(following, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef)
    ):
        return ()
    first_line = following.lineno
    if (
        first_line <= (guard.end_lineno or guard.lineno)
        or guard.lineno == loop.lineno
        or comment_line_numbers(context.source).intersection(range(loop.lineno, first_line))
        or (segment := ast.get_source_segment(context.source, binding)) is None
    ):
        return ()
    edits = (
        TextEdit(
            loop.test.lineno,
            loop.test.col_offset + 1,
            loop.test.end_lineno or loop.test.lineno,
            (loop.test.end_col_offset or 0) + 1,
            f"({segment}) is not None",
        ),
        TextEdit(guard.lineno, 1, first_line, 1, ""),
    )
    return (
        Fix(
            "Move the sentinel into the loop condition",
            AutofixPolicy.SAFE,
            python_source_hash(context.source),
            edits,
        ),
    )


def _reads_plain_stream(read: ast.Await, loop: ast.While) -> bool:
    if (
        not isinstance(read.value, ast.Call)
        or read.value.keywords
        or not all(isinstance(arg, ast.Constant) and isinstance(arg.value, int) for arg in read.value.args)
        or (source := _expr_key(read.value.func)) is None
    ):
        return False
    stored = {
        root.id
        for node in walk_ast(loop)
        if isinstance(node, ast.Name | ast.Attribute | ast.Subscript) and not isinstance(node.ctx, ast.Load)
        for root in walk_ast(node)
        if isinstance(root, ast.Name)
    }
    return source.partition(".")[0] not in stored


def _ends_function(node: ast.stmt, context: PythonFileContext) -> bool:
    current: ast.AST = node
    while (parent := context.parents.get(current)) is not None:
        if isinstance(current, ast.stmt) and following_statements(current, parent):
            return False
        match parent:
            case ast.FunctionDef() | ast.AsyncFunctionDef():
                return True
            case ast.Try() | ast.TryStar():
                if current in parent.finalbody or (current in parent.body and parent.orelse):
                    return False
            case ast.If() | ast.With() | ast.AsyncWith() | ast.ExceptHandler() | ast.Match() | ast.match_case():
                pass
            case _:
                return False
        current = parent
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


def _operand_keys(expr: ast.expr) -> set[str]:
    keys: set[str] = set()
    stack: list[ast.expr] = [expr]
    while stack:
        current = stack.pop()
        if (key := _expr_key(current)) is not None:
            keys.add(key)
            continue
        match current:
            case ast.BinOp(left=left, right=right):
                stack.extend((left, right))
            case ast.UnaryOp(operand=operand):
                stack.append(operand)
            case ast.NamedExpr(target=target, value=value):
                stack.extend((target, value))
            case _:
                pass
    return keys


def _expr_compares_any(
    expr: ast.expr,
    targets: set[str],
    ops_allowed: tuple[type[ast.cmpop], ...],
) -> bool:
    if not targets:
        return False
    stack: list[ast.expr] = [expr]
    while stack:
        node = stack.pop()
        match node:
            case ast.BoolOp(values=values):
                stack.extend(values)
            case ast.UnaryOp(op=ast.Not(), operand=operand):
                stack.append(operand)
            case ast.Compare(left=left, ops=ops, comparators=comparators):
                if any(isinstance(op, ops_allowed) for op in ops) and (
                    bool(_operand_keys(left) & targets) or any(_operand_keys(comp) & targets for comp in comparators)
                ):
                    return True
            case ast.Name() | ast.Attribute():
                if _expr_key(node) in targets:
                    return True
            case _:
                pass
    return False


def _is_anext_sentinel_exit(expr: ast.expr, anext_targets: Mapping[str, str | None]) -> bool:
    if not anext_targets:
        return False
    stack: list[ast.expr] = [expr]
    while stack:
        match stack.pop():
            case ast.BoolOp(values=values):
                stack.extend(values)
            case ast.UnaryOp(op=ast.Not(), operand=operand):
                stack.append(operand)
            case ast.Compare(left=left, ops=[op], comparators=[right]) if isinstance(op, _SENTINEL_COMPARE_OPS):
                if _pair_matches_anext_sentinel(left, right, anext_targets) or _pair_matches_anext_sentinel(
                    right, left, anext_targets
                ):
                    return True
            case _:
                pass
    return False


def _pair_matches_anext_sentinel(
    target_expr: ast.expr,
    sentinel_expr: ast.expr,
    anext_targets: Mapping[str, str | None],
) -> bool:
    key = _expr_key(target_expr)
    if key is None or key not in anext_targets:
        return False
    expected = anext_targets[key]
    if expected is None:
        return isinstance(sentinel_expr, ast.Constant) and sentinel_expr.value is None
    return _expr_key(sentinel_expr) == expected


def _enclosed_in_timeout_context(node: ast.AST, context: PythonFileContext) -> bool:
    current: ast.AST = node
    while (parent := context.parents.get(current)) is not None:
        if isinstance(parent, ast.FunctionDef | ast.AsyncFunctionDef):
            return False
        if (
            isinstance(parent, ast.With | ast.AsyncWith)
            and isinstance(current, ast.stmt)
            and current in parent.body
            and any(_is_timeout_call(item.context_expr) for item in parent.items)
        ):
            return True
        current = parent
    return False


def _enclosed_in_stop_async_try(loop: ast.While, context: PythonFileContext) -> bool:
    current: ast.AST = loop
    while (parent := context.parents.get(current)) is not None:
        if isinstance(parent, ast.FunctionDef | ast.AsyncFunctionDef):
            return False
        if (
            isinstance(parent, ast.Try | ast.TryStar)
            and isinstance(current, ast.stmt)
            and current in parent.body
            and any(_catches_stop_async_iteration(handler.type) for handler in parent.handlers)
        ):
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


def _expr_reads_clock(expr: ast.expr) -> bool:
    return any(
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name | ast.Attribute)
        and (_expr_key(node.func) or "").rpartition(".")[-1].lstrip("_") in _CLOCK_CALLS
        for node in walk_ast(expr)
    )


def _expr_has_stop_or_deadline(expr: ast.expr) -> bool:
    for node in walk_ast(expr):
        match node:
            case ast.Name(id=name) if _DEADLINE_NAME_RE.search(name) or _STOP_SIGNAL_RE.search(name):
                return True
            case ast.Attribute(attr=attr) if _DEADLINE_NAME_RE.search(attr) or _STOP_SIGNAL_RE.search(attr):
                return True
            case ast.Call(func=ast.Name(id=name) | ast.Attribute(attr=name)) if name.lstrip("_") in _CLOCK_CALLS:
                return True
            case _:
                pass
    return False


def _has_len_cap(expr: ast.expr, grown_cols: set[str]) -> bool:
    if not grown_cols:
        return False
    stack: list[ast.expr] = [expr]
    while stack:
        match stack.pop():
            case ast.BoolOp(values=values):
                stack.extend(values)
            case ast.UnaryOp(op=ast.Not(), operand=operand):
                stack.append(operand)
            case ast.Compare(left=left, ops=ops, comparators=comparators):
                if any(isinstance(op, _ORDER_COMPARE_OPS) for op in ops) and (
                    _expr_has_grown_len(left, grown_cols)
                    or any(_expr_has_grown_len(comp, grown_cols) for comp in comparators)
                ):
                    return True
            case _:
                pass
    return False


def _expr_has_grown_len(expr: ast.expr, grown_cols: AbstractSet[str]) -> bool:
    stack: list[ast.expr] = [expr]
    while stack:
        match stack.pop():
            case ast.Call(func=ast.Name(id="len"), args=[col], keywords=[]):
                if (key := _expr_key(col)) is not None and key in grown_cols:
                    return True
            case ast.BinOp(left=left, right=right):
                stack.extend((left, right))
            case ast.UnaryOp(operand=operand):
                stack.append(operand)
            case ast.NamedExpr(value=value):
                stack.append(value)
            case _:
                pass
    return False


def _drains_condition_collection(loop: ast.While, shrunk_cols: AbstractSet[str]) -> bool:
    if not shrunk_cols:
        return False
    target: str | None = None
    match loop.test:
        case ast.Name() | ast.Attribute():
            target = _expr_key(loop.test)
        case ast.Compare(
            left=ast.Call(func=ast.Name(id="len"), args=[col]),
            ops=[ast.Gt() | ast.GtE() | ast.NotEq()],
        ):
            target = _expr_key(col)
        case _:
            return False
    return target is not None and target in shrunk_cols


def _has_cycle_seen_guard(loop: ast.While, facts: _LoopFacts, *, cursor: str | None) -> bool:
    sets: AbstractSet[str] = facts.added_sets.keys()
    if cursor is not None:
        sets = {
            name
            for name, values in facts.added_sets.items()
            if cursor in values and name not in facts.assigned and name not in facts.shrunk_cols
        }
    if not sets:
        return False
    if _expr_tests_membership(loop.test, sets, (ast.NotIn,), cursor=cursor):
        return True
    return any(_expr_tests_membership(sub.test, sets, (ast.In, ast.NotIn), cursor=cursor) for sub in facts.exiting_ifs)


def _expr_tests_membership(
    expr: ast.expr,
    names: AbstractSet[str],
    op_types: tuple[type[ast.cmpop], ...],
    *,
    cursor: str | None,
) -> bool:
    for node in walk_ast(expr):
        if (
            isinstance(node, ast.Compare)
            and (cursor is None or _expr_key(node.left) == cursor)
            and any(isinstance(op, op_types) for op in node.ops)
            and any(_expr_key(comp) in names for comp in node.comparators)
        ):
            return True
    return False


def _catches_stop_async_iteration(exc_type: ast.expr | None) -> bool:
    match exc_type:
        case ast.Name(id="StopAsyncIteration"):
            return True
        case ast.Tuple(elts=elts):
            return any(isinstance(elt, ast.Name) and elt.id == "StopAsyncIteration" for elt in elts)
        case _:
            return False


def _stmts_exit_loop(body: Sequence[ast.stmt], *, nested_loop: bool) -> bool:
    exit_types = _OUTER_EXIT_STMTS if nested_loop else _EXIT_STMTS
    return any(isinstance(stmt, exit_types) for stmt in body)


def _if_exits_loop(node: ast.If, context: PythonFileContext, *, nested_loop: bool) -> bool:
    if _stmts_exit_loop(node.body, nested_loop=nested_loop) or _stmts_exit_loop(node.orelse, nested_loop=nested_loop):
        return True
    if nested_loop or node.orelse or not node.body or not isinstance(node.body[-1], ast.Continue):
        return False
    if (parent := context.parents.get(node)) is None:
        return False
    return _stmts_exit_loop(following_statements(node, parent), nested_loop=False)


def _is_private_helper_bounded(
    func: ast.FunctionDef | ast.AsyncFunctionDef,
    context: PythonFileContext,
    hints: _FileHints,
    cache: dict[ast.FunctionDef | ast.AsyncFunctionDef, bool],
) -> bool:
    if (cached := cache.get(func)) is not None:
        return cached
    result = _private_helper_bounded_at_all_callers(func, context, hints)
    cache[func] = result
    return result


def _private_helper_bounded_at_all_callers(
    func: ast.FunctionDef | ast.AsyncFunctionDef,
    context: PythonFileContext,
    hints: _FileHints,
) -> bool:
    name = func.name
    if not name.startswith("_") or (name.startswith("__") and name.endswith("__")):
        return False
    refs = _collect_helper_references(func, name, context)
    if not refs:
        return False
    calls: list[ast.Call] = []
    for ref in refs:
        parent = context.parents.get(ref)
        if not isinstance(parent, ast.Call) or parent.func is not ref:
            return False
        calls.append(parent)
    return all(
        _enclosed_in_timeout_context(call, context) or _is_wrapped_in_wait_for(call, context, hints) for call in calls
    )


def _collect_helper_references(
    func: ast.FunctionDef | ast.AsyncFunctionDef,
    name: str,
    context: PythonFileContext,
) -> list[ast.expr]:
    if isinstance(context.parents.get(func), ast.ClassDef):
        return [attr for attr in context.nodes(ast.Attribute) if attr.attr == name]
    if (enclosing := enclosing_function(func, context)) is not None:
        return [node for node in walk_ast(enclosing) if isinstance(node, ast.Name) and node.id == name]
    return [node for node in context.nodes(ast.Name) if node.id == name]


def _is_wrapped_in_wait_for(call: ast.Call, context: PythonFileContext, hints: _FileHints) -> bool:
    if not hints.has_wait_for:
        return False
    parent = context.parents.get(call)
    if not isinstance(parent, ast.Call):
        return False
    is_coro_arg = (bool(parent.args) and parent.args[0] is call) or any(
        kw.arg == "fut" and kw.value is call for kw in parent.keywords
    )
    if not is_coro_arg or not _wait_for_has_timeout(parent):
        return False
    return _is_wait_for_expr(parent) or context.imports.resolves(
        parent.func, sources=_ASYNCIO_SOURCES, symbol="wait_for"
    )


def _is_wait_for_expr(call: ast.Call) -> bool:
    match call.func:
        case ast.Name(id="wait_for") | ast.Attribute(attr="wait_for"):
            return True
        case _:
            return False


def _wait_for_has_timeout(call: ast.Call) -> bool:
    if len(call.args) >= _WAIT_FOR_MIN_POS_ARGS:
        return not (isinstance(call.args[1], ast.Constant) and call.args[1].value is None)
    return any(
        kw.arg == "timeout" and not (isinstance(kw.value, ast.Constant) and kw.value.value is None)
        for kw in call.keywords
    )
