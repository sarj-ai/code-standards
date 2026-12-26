from __future__ import annotations

import ast
from collections import defaultdict
from dataclasses import dataclass
from itertools import chain, combinations
from typing import TYPE_CHECKING, NamedTuple, final, override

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
from sarj_python_lint.rules._ast_index import walk
from sarj_python_lint.rules._ast_names import assigned_values, is_none, self_field
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules._state_machine_ast import (
    dataclass_field_defaults,
    is_skipped_stateful_class,
    scope_expressions,
    scope_statements,
    self_is_not_none,
    self_writes,
    statement_blocks,
)
from sarj_python_lint.rules._suite_flow import previous_statements


if TYPE_CHECKING:
    from collections.abc import Collection, Iterator, Mapping, Sequence

    from sarj_python_lint._file_context import PythonFileContext


_MIN_SLOTS = 2
type _Method = ast.FunctionDef | ast.AsyncFunctionDef
type _Pair = frozenset[str]

_MATCH = """\
import asyncio


class Runner:
    def __init__(self) -> None:
        self._scheduled: asyncio.Handle | None = None
        self._running: asyncio.Task[None] | None = None

    def schedule(self, handle: asyncio.Handle) -> None:
        if self._scheduled is not None or self._running is not None:
            return
        self._scheduled = handle

    def start(self, task: asyncio.Task[None]) -> None:
        self._scheduled = None
        self._running = task

    def finish(self) -> None:
        self._running = None
"""

_NO_MATCH = """\
import asyncio
from dataclasses import dataclass, field
from typing import Literal, final


@final
@dataclass(frozen=True, slots=True)
class _Idle:
    kind: Literal["idle"] = field(init=False, default="idle")


@final
@dataclass(frozen=True, slots=True)
class _Scheduled:
    handle: asyncio.Handle
    kind: Literal["scheduled"] = field(init=False, default="scheduled")


@final
@dataclass(frozen=True, slots=True)
class _Running:
    task: asyncio.Task[None]
    kind: Literal["running"] = field(init=False, default="running")


class Runner:
    def __init__(self) -> None:
        self._state: _Idle | _Scheduled | _Running = _Idle()

    def schedule(self, handle: asyncio.Handle) -> None:
        match self._state:
            case _Idle():
                self._state = _Scheduled(handle)
            case _Scheduled() | _Running():
                return
"""


class _SlotActivity(NamedTuple):
    assigned: frozenset[str]
    cleared: frozenset[str]


class _Evidence(NamedTuple):
    node: ast.stmt | ast.expr
    first: str
    second: str

    @property
    def pair(self) -> _Pair:
        return frozenset((self.first, self.second))


class _BlockSlotWrites(NamedTuple):
    cleared: tuple[str, ...]
    assigned: tuple[str, ...]


@final
class PreferExplicitStateUnion(Rule):
    id = "prefer-explicit-state-union"
    code = "SARJ695"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Model mutually exclusive nullable slots as an explicit state union.",
        rationale=(
            "A stateful class that stores separate `None`-initialized lifecycle slots on `self` and manually clears "
            "one slot while populating another, or checks both slots before filling one, encodes a state machine implicitly. "
            "Illegal combinations where multiple slots are populated remain representable and every "
            "transition has to remember to clear every sibling slot."
        ),
        remediation=(
            "Replace the mutually exclusive nullable slots with a single `self._state` attribute typed as a union of "
            "`@final @dataclass(frozen=True, slots=True)` state variants and dispatch transitions with exhaustive "
            "`match self._state:`."
        ),
        category=RuleCategory.ARCHITECTURE,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Inspects stateful classes and non-frozen mutable `@dataclass` classes with mutating methods that do "
                "not inherit directly from `BaseModel`, `BaseSettings`, `TypedDict`, `NamedTuple`, `Enum`, `StrEnum`, "
                "`IntEnum`, or `Protocol`. Frozen dataclasses and methodless data records are skipped."
            ),
            "Requires at least two `None`-initialized lifecycle slots (private `self._*` attributes in `__init__` or `None`-defaulted fields on a mutable `@dataclass`) and evidence in methods such as a transition block clearing one slot to `None` while assigning another to a non-`None` value, or an `if self.<a_slot> is not None: ... elif self.<b_slot> is not None:` chain.",
            "A test like `self.a is not None or self.b is not None` on two assigned and cleared slots counts only if another transition or dispatch involves the same pair, or the test guards an assignment to either slot. Looks through local names, predicates, raising helpers and delegated writes on self. Joint assignments and independent direct setters weaken this evidence. Does not infer exclusion from separate empty checks or prove every write is guarded.",
            "Reports at most one diagnostic per class on the first evidence site. Tests and generated files are skipped.",
        ),
        examples={
            "mutually-exclusive-nullable-slots": RuleExample(
                scenario="explicit-state-union",
                title="Separate nullable handle and task slots encode an implicit lifecycle",
                outcome=ExampleOutcome.MATCH,
                files={"app/runner.py": _MATCH},
                focus_path="app/runner.py",
                expected_count=1,
                public=True,
            ),
            "explicit-state-variants": RuleExample(
                scenario="explicit-state-union",
                title="One state attribute holds frozen dataclass variants dispatched with match",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/runner.py": _NO_MATCH},
                focus_path="app/runner.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.tree is None or context.generated or is_test_path(context.path):
            return []
        diagnostics: list[Diagnostic] = []
        for cls in context.nodes(ast.ClassDef):
            evidence = _class_evidence(cls, context)
            if (
                evidence is None
                or context.suppressions.is_suppressed(evidence.node.lineno, self.code)
                or context.suppressions.is_suppressed(cls.lineno, self.code)
            ):
                continue
            diagnostics.append(
                Diagnostic(
                    context.path,
                    evidence.node.lineno,
                    evidence.node.col_offset + 1,
                    self.code,
                    f"`{cls.name}` manages mutually exclusive nullable slots (`self.{evidence.first}`, "
                    f"`self.{evidence.second}`) across its lifecycle. Model the lifecycle as a single "
                    "`self._state` union of `@final @dataclass(frozen=True, slots=True)` variants and "
                    "dispatch transitions with exhaustive `match`.",
                    severity=Severity.ERROR,
                )
            )
        return diagnostics


def _class_evidence(cls: ast.ClassDef, context: PythonFileContext) -> _Evidence | None:
    if is_skipped_stateful_class(cls):
        return None
    methods = [item for item in cls.body if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))]
    slots = _init_nullable_slots(cls, methods)
    if len(slots) < _MIN_SLOTS:
        return None
    non_init = [method for method in methods if method.name != "__init__"]
    if not non_init:
        return None
    activity = _slot_activity(non_init, slots)
    candidates: list[_Evidence] = []
    reads: dict[str, list[_Evidence]] = {}
    for method in non_init:
        candidates.extend(_swap_evidence(method.body, slots))
        candidates.extend(_elif_guard_evidence(method.body, slots, activity))
        if found := list(_or_guard_evidence(method.body, slots, activity)):
            reads.setdefault(method.name, []).extend(found)
    if reads:
        supported = {item.pair for item in candidates}
        supported.update(_guarded_pairs(non_init, reads, context))
        candidates.extend(item for item in chain.from_iterable(reads.values()) if item.pair in supported)
    return min(candidates, key=lambda item: (item.node.lineno, item.node.col_offset), default=None)


def _init_nullable_slots(cls: ast.ClassDef, methods: Sequence[_Method]) -> frozenset[str]:
    slots: set[str] = {write.attr for write in dataclass_field_defaults(cls) if is_none(write.value)}
    for method in methods:
        if method.name != "__init__":
            continue
        for statement in scope_statements(method.body):
            for write in self_writes(statement):
                if _is_private_slot(write.attr) and is_none(write.value):
                    slots.add(write.attr)
    return frozenset(slots)


def _is_private_slot(attr: str) -> bool:
    return attr.startswith("_") and not attr.startswith("__")


def _slot_activity(methods: Sequence[_Method], slots: frozenset[str]) -> _SlotActivity:
    assigned: set[str] = set()
    cleared: set[str] = set()
    for method in methods:
        for statement in scope_statements(method.body):
            for write in self_writes(statement):
                if write.attr not in slots:
                    continue
                if is_none(write.value):
                    cleared.add(write.attr)
                else:
                    assigned.add(write.attr)
    return _SlotActivity(frozenset(assigned), frozenset(cleared))


def _swap_evidence(body: list[ast.stmt], slots: frozenset[str]) -> Iterator[_Evidence]:
    for block in statement_blocks(body):
        writes = _block_slot_writes(block, slots)
        for cleared_attr in writes.cleared:
            for assigned_attr in writes.assigned:
                if cleared_attr != assigned_attr:
                    anchor = _first_slot_statement(block, cleared_attr)
                    if anchor is not None:
                        yield _Evidence(anchor, cleared_attr, assigned_attr)


def _block_slot_writes(block: Sequence[ast.stmt], slots: frozenset[str]) -> _BlockSlotWrites:
    cleared: list[str] = []
    assigned: list[str] = []
    for statement in block:
        for write in self_writes(statement):
            if write.attr not in slots:
                continue
            if is_none(write.value):
                cleared.append(write.attr)
            else:
                assigned.append(write.attr)
    return _BlockSlotWrites(tuple(cleared), tuple(assigned))


def _first_slot_statement(block: Sequence[ast.stmt], target_attr: str) -> ast.stmt | None:
    for statement in block:
        if any(write.attr == target_attr and is_none(write.value) for write in self_writes(statement)):
            return statement
    return None


def _or_guard_evidence(body: Sequence[ast.stmt], slots: frozenset[str], activity: _SlotActivity) -> Iterator[_Evidence]:
    live_slots = slots & activity.assigned & activity.cleared
    if len(live_slots) < _MIN_SLOTS:
        return
    for expr in scope_expressions(body):
        match expr:
            case ast.BoolOp(op=ast.Or(), values=terms):
                tested = list(dict.fromkeys(attr for term in terms if (attr := self_is_not_none(term, live_slots))))
                for first, second in combinations(tested, _MIN_SLOTS):
                    yield _Evidence(expr, first, second)
            case _:
                pass


@dataclass(frozen=True, slots=True)
class _Guard:
    direct: frozenset[ast.AST]
    predicates: frozenset[str]
    raising: frozenset[str]


def _guarded_pairs(
    methods: Sequence[_Method], reads: Mapping[str, list[_Evidence]], context: PythonFileContext
) -> Iterator[_Pair]:
    raising = frozenset(method.name for method in methods if _can_raise(method))
    by_pair: defaultdict[_Pair, dict[ast.AST, str]] = defaultdict(dict)
    for name, group in reads.items():
        for read in group:
            by_pair[read.pair][read.node] = name
    for pair, owners in by_pair.items():
        guard = _Guard(frozenset(owners), _linked_methods(methods, owners.values()), raising)
        if _guards_write(methods, pair, guard, context):
            yield pair


def _can_raise(method: _Method) -> bool:
    return any(isinstance(stmt, (ast.Raise, ast.Assert)) for stmt in scope_statements(method.body))


def _linked_methods(methods: Sequence[_Method], roots: Collection[str]) -> frozenset[str]:
    pending = set(roots)
    names = set(roots)
    while pending:
        linked = {
            method.name
            for method in methods
            if any(self_field(expr) in pending for expr in scope_expressions(method.body))
        }
        pending = linked - names
        names.update(pending)
    return frozenset(names)


def _guards_write(methods: Sequence[_Method], pair: _Pair, guard: _Guard, context: PythonFileContext) -> bool:
    direct = {method: list(_direct_writes(method, pair)) for method in methods}
    if pair <= _standalone_setters(methods):
        return False
    writers = _linked_methods(methods, {method.name for method, sites in direct.items() if sites})
    for method in methods:
        if method.name not in writers:
            continue
        sites = chain(direct[method], _delegated_writes(method, writers))
        if any(_is_guarded(site, method, guard, context) for site in sites):
            return True
    return False


def _standalone_setters(methods: Sequence[_Method]) -> set[str]:
    referenced = {self_field(expr) for method in methods for expr in scope_expressions(method.body)}
    independent: set[str] = set()
    for method in methods:
        if method.name in referenced or len(method.body) != 1:
            continue
        writes = list(self_writes(method.body[0]))
        if len(writes) == 1 and not isinstance(writes[0].value, ast.IfExp) and not is_none(writes[0].value):
            independent.add(writes[0].attr)
    return independent


def _direct_writes(method: _Method, pair: _Pair) -> Iterator[ast.expr]:
    for block in statement_blocks(method.body):
        writes = [
            write for stmt in block for write in self_writes(stmt) if write.attr in pair and not is_none(write.value)
        ]
        filled = {write.attr for write in writes if not isinstance(write.value, ast.IfExp)}
        if filled == pair:
            continue
        yield from (write.value for write in writes)


def _delegated_writes(method: _Method, writers: frozenset[str]) -> Iterator[ast.expr]:
    for expr in scope_expressions(method.body):
        if isinstance(expr, ast.Call) and self_field(expr.func) in writers:
            yield expr
        if isinstance(expr, ast.Attribute) and isinstance(expr.ctx, ast.Store) and self_field(expr) in writers:
            yield expr


def _is_guarded(site: ast.expr, method: _Method, guard: _Guard, context: PythonFileContext) -> bool:
    bindings = {
        target.id: value
        for target, value in assigned_values(list(scope_statements(method.body)))
        if isinstance(target, ast.Name) and target.lineno < site.lineno
    }
    pending = list(_controlling_tests(site, context, guard.raising))
    while pending:
        for node in walk(pending.pop()):
            if node in guard.direct or self_field(node) in guard.predicates:
                return True
            if isinstance(node, ast.Name) and node.id in bindings:
                pending.append(bindings.pop(node.id))
    return False


def _controlling_tests(site: ast.expr, context: PythonFileContext, raising: Collection[str]) -> Iterator[ast.expr]:
    if isinstance(site, ast.IfExp):
        yield site.test
    yield from _guard_calls(site, raising)
    node: ast.AST = site
    while (parent := context.parents.get(node)) is not None:
        if isinstance(node, ast.stmt):
            yield from _prior_guards(previous_statements(node, parent), raising)
        match parent:
            case ast.FunctionDef() | ast.AsyncFunctionDef():
                break
            case ast.If() | ast.While() | ast.IfExp() if node is not parent.test:
                yield parent.test
            case ast.BoolOp() if isinstance(node, ast.expr):
                yield from parent.values[: parent.values.index(node)]
            case ast.Match() if isinstance(node, ast.match_case):
                yield parent.subject
                yield from _case_guards(parent, node)
            case _:
                pass
        node = parent


def _case_guards(statement: ast.Match, branch: ast.match_case) -> Iterator[ast.expr]:
    for case in statement.cases:
        if case.guard:
            yield case.guard
        if case is branch:
            break


def _prior_guards(statements: Sequence[ast.stmt], raising: Collection[str]) -> Iterator[ast.expr]:
    for stmt in statements:
        match stmt:
            case ast.Assert() | ast.While():
                yield stmt.test
            case ast.If() if _exits(stmt.body):
                if not (isinstance(stmt.test, ast.BoolOp) and isinstance(stmt.test.op, ast.And)):
                    yield stmt.test
            case ast.Expr() | ast.Assign() | ast.AnnAssign() if stmt.value is not None:
                yield from _guard_calls(stmt.value, raising)
            case _:
                pass


def _exits(body: Sequence[ast.stmt]) -> bool:
    if not body:
        return False
    last = body[-1]
    if isinstance(last, ast.If):
        return _exits(last.body) and _exits(last.orelse)
    return isinstance(last, (ast.Return, ast.Raise, ast.Break, ast.Continue))


def _guard_calls(expr: ast.expr, raising: Collection[str]) -> Iterator[ast.expr]:
    if isinstance(expr, ast.Await) and isinstance(expr.value, ast.Call):
        yield from (arg for arg in expr.value.args if self_field(arg))
    for node in walk(expr):
        if isinstance(node, ast.Call) and self_field(node.func) in raising:
            yield node.func


def _elif_guard_evidence(
    body: Sequence[ast.stmt], slots: frozenset[str], activity: _SlotActivity
) -> Iterator[_Evidence]:
    active_slots = slots & activity.assigned
    if len(active_slots) < _MIN_SLOTS:
        return
    for statement in scope_statements(body):
        if not isinstance(statement, ast.If):
            continue
        tested = _elif_chain_slots(statement, active_slots)
        if len(tested) >= _MIN_SLOTS and any(slot in activity.cleared for slot in tested[:2]):
            yield _Evidence(statement, tested[0], tested[1])


def _elif_chain_slots(statement: ast.If, active_slots: frozenset[str]) -> list[str]:
    tested: dict[str, None] = {}
    branch: ast.If | None = statement
    while branch is not None:
        if (slot := self_is_not_none(branch.test, active_slots)) is not None:
            tested.setdefault(slot, None)
        branch = branch.orelse[0] if len(branch.orelse) == 1 and isinstance(branch.orelse[0], ast.If) else None
    return list(tested)
