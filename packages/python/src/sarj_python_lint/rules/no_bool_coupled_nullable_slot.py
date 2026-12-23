from __future__ import annotations

import ast
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, NamedTuple, final, override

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
    self_is_none,
    self_is_not_none,
    self_writes,
    statement_blocks,
)


if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Sequence, Set as AbstractSet

    from sarj_python_lint._file_context import PythonFileContext


_EXITS: Final = (ast.Return, ast.Raise, ast.Continue, ast.Break)

_MATCH = """\
class Ownership:
    def __init__(self) -> None:
        self._owner: str | None = None
        self._deadline: float | None = None
        self._committed = False

    def reserve(self, owner: str, deadline: float) -> None:
        self._owner = owner
        self._deadline = deadline

    def commit(self) -> None:
        if self._owner is not None and not self._committed:
            self._committed = True
            self._deadline = None
"""

_NO_MATCH = """\
from dataclasses import dataclass, field
from typing import Literal, final


@final
@dataclass(frozen=True, slots=True)
class _Unowned:
    kind: Literal["unowned"] = field(init=False, default="unowned")


@final
@dataclass(frozen=True, slots=True)
class _Reserved:
    owner: str
    deadline: float
    kind: Literal["reserved"] = field(init=False, default="reserved")


@final
@dataclass(frozen=True, slots=True)
class _Committed:
    owner: str
    kind: Literal["committed"] = field(init=False, default="committed")


class Ownership:
    def __init__(self) -> None:
        self._state: _Unowned | _Reserved | _Committed = _Unowned()

    def reserve(self, owner: str, deadline: float) -> None:
        self._state = _Reserved(owner, deadline)

    def commit(self) -> None:
        match self._state:
            case _Reserved(owner=owner):
                self._state = _Committed(owner)
            case _Unowned() | _Committed():
                return
"""


class _InitSlots(NamedTuple):
    false_flags: frozenset[str]
    true_flags: frozenset[str]
    nullables: frozenset[str]


class _LiveActivity(NamedTuple):
    live_false_flags: frozenset[str]
    live_true_flags: frozenset[str]
    populated_nullables: frozenset[str]

    @property
    def all_flags(self) -> frozenset[str]:
        return self.live_false_flags | self.live_true_flags


class _BlockWrites(NamedTuple):
    true_flags: tuple[str, ...]
    false_flags: tuple[str, ...]
    populated_nullables: tuple[str, ...]
    cleared_nullables: tuple[str, ...]


class _Pair(NamedTuple):
    flag: str
    payload: str


class _Evidence(NamedTuple):
    node: ast.stmt | ast.expr
    flag: str
    payload: str


@final
class NoBoolCoupledNullableSlot(Rule):
    id = "no-bool-coupled-nullable-slot"
    code = "SARJ696"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Replace a boolean flag coupled to a nullable slot with a tagged state union.",
        rationale=(
            "A stateful class that pairs a `False`- or `True`-initialized boolean flag on `self` with a "
            "`None`-initialized sibling slot and toggles them together or guards them jointly allows illegal "
            "combinations such as `(flag=True, payload=None)` or `(flag=False, payload=value)`."
        ),
        remediation=(
            "Replace the `(bool, T | None)` pair with a single `self._state` union of "
            "`@final @dataclass(frozen=True, slots=True)` state variants so each variant carries only the fields "
            "valid in that state, and dispatch with exhaustive `match self._state:`."
        ),
        category=RuleCategory.ARCHITECTURE,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Inspects stateful classes and non-frozen mutable `@dataclass` classes with mutating methods that do "
                "not inherit directly from `BaseModel`, `BaseSettings`, `TypedDict`, `NamedTuple`, `Enum`, `StrEnum`, "
                "`IntEnum`, or `Protocol`. Frozen dataclasses and methodless data records are skipped."
            ),
            (
                "Requires a `False`- or `True`-initialized boolean attribute `self.<flag>` (flipped in a method) and "
                "a `None`-initialized sibling `self.<payload>` (populated in a method), plus direct coupling evidence "
                "in methods: flipping `self.<flag>` while clearing `self.<payload> = None` in the same block, toggling "
                "the flag and payload in opposite directions across blocks, guarding `self.<flag>` or `not self.<flag>` "
                "alongside `self.<payload> is not None` (`and`) or `self.<payload> is None` (`or`), a one-way latch "
                "guard (`if self.<payload> is None:`, `if not self.<flag>:`, or an early-exit `if self.<flag>: return` "
                "/ `if self.<payload> is not None: return`) that flips `self.<flag>` and populates `self.<payload>` "
                "together in one guarded block, however deeply nested, or a sequential early-exit flag guard followed "
                "by `assert self.<payload> is not None` or `if self.<payload> is None: raise`. Truthiness checks such "
                "as `if not self.<payload>:` count as `None` checks."
            ),
            "Reports at most one diagnostic per class on the first evidence site. Tests and generated files are skipped.",
        ),
        examples={
            "bool-flag-coupled-to-nullable-slot": RuleExample(
                scenario="bool-coupled-nullable-slot",
                title="A committed boolean flag manually clears a nullable deadline",
                outcome=ExampleOutcome.MATCH,
                files={"app/ownership.py": _MATCH},
                focus_path="app/ownership.py",
                expected_count=1,
                public=True,
            ),
            "tagged-state-variants": RuleExample(
                scenario="bool-coupled-nullable-slot",
                title="Only the reserved state carries a deadline",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/ownership.py": _NO_MATCH},
                focus_path="app/ownership.py",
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
                    f"`{cls.name}` couples boolean flag `self.{evidence.flag}` with nullable slot "
                    f"`self.{evidence.payload}`. Replace the pair with a single `self._state` union of "
                    "`@final @dataclass(frozen=True, slots=True)` variants so illegal combinations are "
                    "unrepresentable.",
                    severity=Severity.ERROR,
                )
            )
        return diagnostics


def _class_evidence(cls: ast.ClassDef) -> _Evidence | None:
    if is_skipped_stateful_class(cls):
        return None
    methods = [item for item in cls.body if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))]
    non_init = [method for method in methods if method.name != "__init__"]
    if not non_init:
        return None
    init_slots = _init_slots(cls, methods)
    if not (init_slots.false_flags or init_slots.true_flags) or not init_slots.nullables:
        return None
    activity = _live_activity(non_init, init_slots)
    if not activity.all_flags or not activity.populated_nullables:
        return None
    candidates = [item for item in _collect_evidence(non_init, activity) if item.flag != item.payload]
    if not candidates:
        return None
    return min(candidates, key=lambda item: (item.node.lineno, item.node.col_offset))


def _init_slots(cls: ast.ClassDef, methods: Sequence[ast.FunctionDef | ast.AsyncFunctionDef]) -> _InitSlots:
    false_flags: set[str] = set()
    true_flags: set[str] = set()
    nullables: set[str] = set()
    for write in dataclass_field_defaults(cls):
        _classify_init_value(write.attr, write.value, false_flags, true_flags, nullables)
    for method in methods:
        if method.name == "__init__":
            _record_init_method_slots(method.body, false_flags, true_flags, nullables)
    return _InitSlots(frozenset(false_flags), frozenset(true_flags), frozenset(nullables))


def _record_init_method_slots(
    body: Sequence[ast.stmt], false_flags: set[str], true_flags: set[str], nullables: set[str]
) -> None:
    for statement in scope_statements(body):
        for write in self_writes(statement):
            _classify_init_value(write.attr, write.value, false_flags, true_flags, nullables)


def _classify_init_value(
    attr: str, value: ast.expr, false_flags: set[str], true_flags: set[str], nullables: set[str]
) -> None:
    if _is_bool_const(value, expected=False):
        false_flags.add(attr)
    elif _is_bool_const(value, expected=True):
        true_flags.add(attr)
    elif is_none(value):
        nullables.add(attr)


def _live_activity(methods: Sequence[ast.FunctionDef | ast.AsyncFunctionDef], init_slots: _InitSlots) -> _LiveActivity:
    live_false_flags: set[str] = set()
    live_true_flags: set[str] = set()
    populated_nullables: set[str] = set()
    for method in methods:
        for statement in scope_statements(method.body):
            for write in self_writes(statement):
                if write.attr in init_slots.false_flags and _is_bool_const(write.value, expected=True):
                    live_false_flags.add(write.attr)
                elif write.attr in init_slots.true_flags and _is_bool_const(write.value, expected=False):
                    live_true_flags.add(write.attr)
                elif write.attr in init_slots.nullables and not is_none(write.value):
                    populated_nullables.add(write.attr)
    return _LiveActivity(frozenset(live_false_flags), frozenset(live_true_flags), frozenset(populated_nullables))


class _ToggleState:
    __slots__ = ("false_with_none", "false_with_value", "true_with_none", "true_with_value")

    def __init__(self) -> None:
        self.true_with_value: dict[_Pair, ast.stmt] = {}
        self.false_with_none: set[_Pair] = set()
        self.false_with_value: dict[_Pair, ast.stmt] = {}
        self.true_with_none: set[_Pair] = set()


def _collect_evidence(
    methods: Sequence[ast.FunctionDef | ast.AsyncFunctionDef], activity: _LiveActivity
) -> Iterator[_Evidence]:
    toggles = _ToggleState()
    for method in methods:
        yield from _guard_evidence(method.body, activity)
        for block in statement_blocks(method.body):
            yield from _sequential_guard_evidence(block, activity)
            yield from _latch_evidence(block, activity)
            writes = _block_writes(block, activity)
            yield from _flip_clears_evidence(block, writes, activity)
            _record_paired_toggles(block, writes, toggles)
    for pair, anchor in toggles.true_with_value.items():
        if pair in toggles.false_with_none:
            yield _Evidence(anchor, pair.flag, pair.payload)
    for pair, anchor in toggles.false_with_value.items():
        if pair in toggles.true_with_none:
            yield _Evidence(anchor, pair.flag, pair.payload)


def _guard_evidence(body: Sequence[ast.stmt], activity: _LiveActivity) -> Iterator[_Evidence]:
    for expr in scope_expressions(body):
        match expr:
            case ast.BoolOp(op=ast.And(), values=terms):
                yield from _bool_guard_evidence(expr, terms, activity, slot_check=_self_present)
            case ast.BoolOp(op=ast.Or(), values=terms):
                yield from _bool_guard_evidence(expr, terms, activity, slot_check=_self_absent)
            case _:
                pass


def _sequential_guard_evidence(block: Sequence[ast.stmt], activity: _LiveActivity) -> Iterator[_Evidence]:
    for index, stmt in enumerate(block):
        guarded_flags = _terminating_flag_guard(stmt, activity.all_flags)
        if guarded_flags:
            yield from _tail_presence_evidence(block[index + 1 :], guarded_flags, activity.populated_nullables)


def _latch_evidence(block: Sequence[ast.stmt], activity: _LiveActivity) -> Iterator[_Evidence]:
    for index, stmt in enumerate(block):
        if not isinstance(stmt, ast.If):
            continue
        yield from _nested_latch_evidence(stmt, activity)
        if not stmt.orelse and stmt.body and isinstance(stmt.body[-1], _EXITS):
            yield from _early_exit_latch_evidence(stmt, block[index + 1 :], activity)


def _nested_latch_evidence(stmt: ast.If, activity: _LiveActivity) -> Iterator[_Evidence]:
    if (payload := _self_absent(stmt.test, activity.populated_nullables)) is not None:
        yield from _payload_latch_evidence(stmt, payload, stmt.body, activity)
    elif (flag := _initial_flag_test(stmt.test, activity)) is not None:
        yield from _flag_latch_evidence(stmt, flag, stmt.body, activity)


def _early_exit_latch_evidence(stmt: ast.If, tail: Sequence[ast.stmt], activity: _LiveActivity) -> Iterator[_Evidence]:
    if (payload := _self_present(stmt.test, activity.populated_nullables)) is not None:
        yield from _payload_latch_evidence(stmt, payload, tail, activity)
    elif (flag := _latched_flag_test(stmt.test, activity)) is not None:
        yield from _flag_latch_evidence(stmt, flag, tail, activity)


def _payload_latch_evidence(
    guard: ast.If, payload: str, guarded: Sequence[ast.stmt], activity: _LiveActivity
) -> Iterator[_Evidence]:
    for block in statement_blocks(list(guarded)):
        writes = _block_writes(block, activity)
        if payload in writes.populated_nullables:
            for flag in _flipped_flags(writes, activity):
                yield _Evidence(guard, flag, payload)


def _flag_latch_evidence(
    guard: ast.If, flag: str, guarded: Sequence[ast.stmt], activity: _LiveActivity
) -> Iterator[_Evidence]:
    for block in statement_blocks(list(guarded)):
        writes = _block_writes(block, activity)
        if flag in _flipped_flags(writes, activity):
            for payload in writes.populated_nullables:
                yield _Evidence(guard, flag, payload)


def _flipped_flags(writes: _BlockWrites, activity: _LiveActivity) -> list[str]:
    return [flag for flag in writes.true_flags if flag in activity.live_false_flags] + [
        flag for flag in writes.false_flags if flag in activity.live_true_flags
    ]


def _initial_flag_test(node: ast.expr, activity: _LiveActivity) -> str | None:
    if (polarity := _self_flag_polarity(node, activity.all_flags)) is None:
        return None
    if (not polarity.truthy and polarity.attr in activity.live_false_flags) or (
        polarity.truthy and polarity.attr in activity.live_true_flags
    ):
        return polarity.attr
    return None


def _latched_flag_test(node: ast.expr, activity: _LiveActivity) -> str | None:
    if (polarity := _self_flag_polarity(node, activity.all_flags)) is None:
        return None
    if (polarity.truthy and polarity.attr in activity.live_false_flags) or (
        not polarity.truthy and polarity.attr in activity.live_true_flags
    ):
        return polarity.attr
    return None


def _terminating_flag_guard(stmt: ast.stmt, all_flags: frozenset[str]) -> list[str]:
    if not (isinstance(stmt, ast.If) and not stmt.orelse and stmt.body and isinstance(stmt.body[-1], _EXITS)):
        return []
    return [flag for term in _or_terms(stmt.test) if (flag := _self_flag_read(term, all_flags)) is not None]


def _tail_presence_evidence(
    tail: Sequence[ast.stmt], guarded_flags: Sequence[str], nullables: frozenset[str]
) -> Iterator[_Evidence]:
    written_attrs: set[str] = set()
    for later in tail:
        yield from _statement_presence_evidence(later, guarded_flags, nullables, written_attrs)
        written_attrs.update(write.attr for s in scope_statements([later]) for write in self_writes(s))


def _statement_presence_evidence(
    stmt: ast.stmt, guarded_flags: Sequence[str], nullables: frozenset[str], written_attrs: AbstractSet[str]
) -> Iterator[_Evidence]:
    for payload, anchor in _payload_presence_checks(stmt, nullables):
        if payload in written_attrs:
            continue
        for flag in guarded_flags:
            if flag not in written_attrs:
                yield _Evidence(anchor, flag, payload)


def _or_terms(node: ast.expr) -> list[ast.expr]:
    if isinstance(node, ast.BoolOp) and isinstance(node.op, ast.Or):
        return list(node.values)
    return [node]


def _payload_presence_checks(stmt: ast.stmt, nullables: frozenset[str]) -> Iterator[tuple[str, ast.stmt | ast.expr]]:
    match stmt:
        case ast.Assert(test=test):
            for term in _and_terms(test):
                if (payload := _self_present(term, nullables)) is not None:
                    yield payload, stmt
        case ast.If(test=test, body=body, orelse=[]) if body and isinstance(body[-1], ast.Raise):
            for term in _or_terms(test):
                if (payload := _self_absent(term, nullables)) is not None:
                    yield payload, stmt
        case _:
            pass


def _and_terms(node: ast.expr) -> list[ast.expr]:
    if isinstance(node, ast.BoolOp) and isinstance(node.op, ast.And):
        return list(node.values)
    return [node]


def _bool_guard_evidence(
    expr: ast.expr,
    terms: Sequence[ast.expr],
    activity: _LiveActivity,
    *,
    slot_check: Callable[[ast.expr, frozenset[str]], str | None],
) -> Iterator[_Evidence]:
    flags = [attr for term in terms if (attr := _self_flag_read(term, activity.all_flags))]
    payloads = [attr for term in terms if (attr := slot_check(term, activity.populated_nullables))]
    for flag in flags:
        for payload in payloads:
            yield _Evidence(expr, flag, payload)


def _self_present(node: ast.expr, slots: frozenset[str]) -> str | None:
    return self_is_not_none(node, slots) or _self_truthy(node, slots)


def _self_absent(node: ast.expr, slots: frozenset[str]) -> str | None:
    match node:
        case ast.UnaryOp(op=ast.Not(), operand=operand):
            return _self_truthy(operand, slots)
        case _:
            return self_is_none(node, slots)


def _self_truthy(node: ast.expr, slots: frozenset[str]) -> str | None:
    match node:
        case (
            ast.Attribute(value=ast.Name(id="self"), attr=attr)
            | ast.NamedExpr(value=ast.Attribute(value=ast.Name(id="self"), attr=attr))
        ) if attr in slots:
            return attr
        case _:
            return None


@dataclass(frozen=True, slots=True)
class _FlagPolarity:
    attr: str
    truthy: bool


def _self_flag_read(node: ast.expr, flags: frozenset[str]) -> str | None:
    polarity = _self_flag_polarity(node, flags)
    return None if polarity is None else polarity.attr


def _self_flag_polarity(node: ast.expr, flags: frozenset[str]) -> _FlagPolarity | None:
    match node:
        case ast.Attribute(value=ast.Name(id="self"), attr=attr) if attr in flags:
            return _FlagPolarity(attr, truthy=True)
        case ast.UnaryOp(op=ast.Not(), operand=ast.Attribute(value=ast.Name(id="self"), attr=attr)) if attr in flags:
            return _FlagPolarity(attr, truthy=False)
        case (
            ast.Compare(
                left=ast.Attribute(value=ast.Name(id="self"), attr=attr),
                ops=[ast.Is() | ast.Eq()],
                comparators=[ast.Constant(value=bool() as expected)],
            )
            | ast.Compare(
                left=ast.Constant(value=bool() as expected),
                ops=[ast.Is() | ast.Eq()],
                comparators=[ast.Attribute(value=ast.Name(id="self"), attr=attr)],
            )
        ) if attr in flags:
            return _FlagPolarity(attr, truthy=expected)
        case (
            ast.Compare(
                left=ast.Attribute(value=ast.Name(id="self"), attr=attr),
                ops=[ast.IsNot() | ast.NotEq()],
                comparators=[ast.Constant(value=bool() as expected)],
            )
            | ast.Compare(
                left=ast.Constant(value=bool() as expected),
                ops=[ast.IsNot() | ast.NotEq()],
                comparators=[ast.Attribute(value=ast.Name(id="self"), attr=attr)],
            )
        ) if attr in flags:
            return _FlagPolarity(attr, truthy=not expected)
        case _:
            return None


def _block_writes(block: Sequence[ast.stmt], activity: _LiveActivity) -> _BlockWrites:
    true_flags: list[str] = []
    false_flags: list[str] = []
    populated_nullables: list[str] = []
    cleared_nullables: list[str] = []
    for statement in block:
        for write in self_writes(statement):
            if write.attr in activity.all_flags:
                if _is_bool_const(write.value, expected=True):
                    true_flags.append(write.attr)
                elif _is_bool_const(write.value, expected=False):
                    false_flags.append(write.attr)
            elif write.attr in activity.populated_nullables:
                if is_none(write.value):
                    cleared_nullables.append(write.attr)
                else:
                    populated_nullables.append(write.attr)
    return _BlockWrites(tuple(true_flags), tuple(false_flags), tuple(populated_nullables), tuple(cleared_nullables))


def _flip_clears_evidence(
    block: Sequence[ast.stmt], writes: _BlockWrites, activity: _LiveActivity
) -> Iterator[_Evidence]:
    for flag in writes.true_flags:
        if flag not in activity.live_false_flags:
            continue
        anchor = _first_flag_statement(block, flag, expected=True)
        if anchor is None:
            continue
        for payload in writes.cleared_nullables:
            yield _Evidence(anchor, flag, payload)
    for flag in writes.false_flags:
        if flag not in activity.live_true_flags:
            continue
        anchor = _first_flag_statement(block, flag, expected=False)
        if anchor is None:
            continue
        for payload in writes.cleared_nullables:
            yield _Evidence(anchor, flag, payload)


def _record_paired_toggles(
    block: Sequence[ast.stmt],
    writes: _BlockWrites,
    toggles: _ToggleState,
) -> None:
    for flag in writes.true_flags:
        anchor = _first_flag_statement(block, flag, expected=True)
        if anchor is not None:
            for payload in writes.populated_nullables:
                toggles.true_with_value.setdefault(_Pair(flag, payload), anchor)
        toggles.true_with_none.update(_Pair(flag, payload) for payload in writes.cleared_nullables)
    for flag in writes.false_flags:
        anchor = _first_flag_statement(block, flag, expected=False)
        if anchor is not None:
            for payload in writes.populated_nullables:
                toggles.false_with_value.setdefault(_Pair(flag, payload), anchor)
        toggles.false_with_none.update(_Pair(flag, payload) for payload in writes.cleared_nullables)


def _first_flag_statement(block: Sequence[ast.stmt], flag: str, *, expected: bool) -> ast.stmt | None:
    for statement in block:
        if any(
            write.attr == flag and _is_bool_const(write.value, expected=expected) for write in self_writes(statement)
        ):
            return statement
    return None


def _is_bool_const(node: ast.expr, *, expected: bool) -> bool:
    match node:
        case ast.Constant(value=bool() as val):
            return val is expected
        case _:
            return False
