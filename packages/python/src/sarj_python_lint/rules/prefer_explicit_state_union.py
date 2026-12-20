from __future__ import annotations

import ast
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
from sarj_python_lint.rules._ast_names import is_none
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


if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from sarj_python_lint._file_context import PythonFileContext


_MIN_SLOTS = 2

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
            "one slot while populating another, or checks whether either slot is populated, encodes a state machine "
            "implicitly. Illegal combinations where multiple slots are populated remain representable and every "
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
            "Requires at least two `None`-initialized lifecycle slots (private `self._*` attributes in `__init__` or `None`-defaulted fields on a mutable `@dataclass`) and direct mutual-exclusion evidence in methods: a transition block clearing one slot to `None` while assigning another to a non-`None` value, an `or` guard testing `self.<a_slot> is not None or self.<b_slot> is not None` on two live lifecycle slots, or an `if self.<a_slot> is not None: ... elif self.<b_slot> is not None:` chain.",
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
            evidence = _class_evidence(cls)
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


def _class_evidence(cls: ast.ClassDef) -> _Evidence | None:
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
    candidates = [item for method in non_init for item in _method_evidence(method, slots, activity)]
    if not candidates:
        return None
    return min(candidates, key=lambda item: (item.node.lineno, item.node.col_offset))


def _init_nullable_slots(
    cls: ast.ClassDef, methods: Sequence[ast.FunctionDef | ast.AsyncFunctionDef]
) -> frozenset[str]:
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


def _slot_activity(methods: Sequence[ast.FunctionDef | ast.AsyncFunctionDef], slots: frozenset[str]) -> _SlotActivity:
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


def _method_evidence(
    method: ast.FunctionDef | ast.AsyncFunctionDef,
    slots: frozenset[str],
    activity: _SlotActivity,
) -> Iterator[_Evidence]:
    yield from _swap_evidence(method.body, slots)
    yield from _or_guard_evidence(method.body, slots, activity)
    yield from _elif_guard_evidence(method.body, slots, activity)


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
                if len(tested) >= _MIN_SLOTS:
                    yield _Evidence(expr, tested[0], tested[1])
            case _:
                pass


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
