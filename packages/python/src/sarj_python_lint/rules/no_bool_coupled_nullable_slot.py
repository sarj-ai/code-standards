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
    is_skipped_stateful_class,
    scope_expressions,
    scope_statements,
    self_is_none,
    self_is_not_none,
    self_writes,
    statement_blocks,
)


if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from sarj_python_lint._file_context import PythonFileContext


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
    flags: frozenset[str]
    nullables: frozenset[str]


class _LiveActivity(NamedTuple):
    set_true_flags: frozenset[str]
    populated_nullables: frozenset[str]


class _BlockWrites(NamedTuple):
    true_flags: list[str]
    false_flags: list[str]
    populated_nullables: list[str]
    cleared_nullables: list[str]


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
            "A stateful class that pairs a `False`-initialized boolean flag on `self` with a `None`-initialized "
            "sibling slot and toggles them together or guards them jointly allows illegal combinations such as "
            "`(flag=True, payload=None)` or `(flag=False, payload=value)`."
        ),
        remediation=(
            "Replace the `(bool, T | None)` pair with a single `self._state` union of "
            "`@final @dataclass(frozen=True, slots=True)` state variants so each variant carries only the fields "
            "valid in that state, and dispatch with exhaustive `match self._state:`."
        ),
        category=RuleCategory.ARCHITECTURE,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Only inspects non-dataclass classes that do not inherit directly from `BaseModel`, `BaseSettings`, `TypedDict`, `NamedTuple`, `Enum`, `StrEnum`, `IntEnum`, or `Protocol`.",
            "Requires a `False`-initialized boolean attribute `self.<flag>` and a `None`-initialized sibling `self.<payload>` in `__init__`, plus direct coupling evidence in methods: setting `self.<flag> = True` while clearing `self.<payload> = None` in the same block, toggling `self.<flag> = True` with non-`None` payload in one block and `self.<flag> = False` with `None` payload in another, guarding `self.<flag>` or `not self.<flag>` alongside `self.<payload> is not None` in an `and` expression, or guarding `self.<flag>` or `not self.<flag>` alongside `self.<payload> is None` in an `or` expression.",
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
    init_slots = _init_slots(methods)
    if not init_slots.flags or not init_slots.nullables:
        return None
    non_init = [method for method in methods if method.name != "__init__"]
    if not non_init:
        return None
    activity = _live_activity(non_init, init_slots)
    if not activity.set_true_flags or not activity.populated_nullables:
        return None
    candidates = list(_collect_evidence(non_init, activity))
    if not candidates:
        return None
    return min(candidates, key=lambda item: (item.node.lineno, item.node.col_offset))


def _init_slots(methods: list[ast.FunctionDef | ast.AsyncFunctionDef]) -> _InitSlots:
    flags: set[str] = set()
    nullables: set[str] = set()
    for method in methods:
        if method.name != "__init__":
            continue
        for statement in scope_statements(method.body):
            for write in self_writes(statement):
                if _is_bool_const(write.value, expected=False):
                    flags.add(write.attr)
                elif is_none(write.value):
                    nullables.add(write.attr)
    return _InitSlots(frozenset(flags), frozenset(nullables))


def _live_activity(methods: list[ast.FunctionDef | ast.AsyncFunctionDef], init_slots: _InitSlots) -> _LiveActivity:
    set_true_flags: set[str] = set()
    populated_nullables: set[str] = set()
    for method in methods:
        for statement in scope_statements(method.body):
            for write in self_writes(statement):
                if write.attr in init_slots.flags and _is_bool_const(write.value, expected=True):
                    set_true_flags.add(write.attr)
                elif write.attr in init_slots.nullables and not is_none(write.value):
                    populated_nullables.add(write.attr)
    return _LiveActivity(frozenset(set_true_flags), frozenset(populated_nullables))


def _collect_evidence(
    methods: list[ast.FunctionDef | ast.AsyncFunctionDef], activity: _LiveActivity
) -> Iterator[_Evidence]:
    true_with_value: dict[_Pair, ast.stmt] = {}
    false_with_none: set[_Pair] = set()
    for method in methods:
        yield from _guard_evidence(method.body, activity)
        for block in statement_blocks(method.body):
            writes = _block_writes(block, activity)
            yield from _true_clears_evidence(block, writes)
            _record_paired_toggles(block, writes, true_with_value, false_with_none)
    for pair, anchor in true_with_value.items():
        if pair in false_with_none:
            yield _Evidence(anchor, pair.flag, pair.payload)


def _guard_evidence(body: list[ast.stmt], activity: _LiveActivity) -> Iterator[_Evidence]:
    for expr in scope_expressions(body):
        match expr:
            case ast.BoolOp(op=ast.And(), values=terms):
                yield from _bool_guard_evidence(expr, terms, activity, slot_check=self_is_not_none)
            case ast.BoolOp(op=ast.Or(), values=terms):
                yield from _bool_guard_evidence(expr, terms, activity, slot_check=self_is_none)
            case _:
                pass


def _bool_guard_evidence(
    expr: ast.expr,
    terms: list[ast.expr],
    activity: _LiveActivity,
    *,
    slot_check: Callable[[ast.expr, frozenset[str]], str | None],
) -> Iterator[_Evidence]:
    flags = [attr for term in terms if (attr := _self_flag_read(term, activity.set_true_flags))]
    payloads = [attr for term in terms if (attr := slot_check(term, activity.populated_nullables))]
    for flag in flags:
        for payload in payloads:
            yield _Evidence(expr, flag, payload)


def _self_flag_read(node: ast.expr, flags: frozenset[str]) -> str | None:
    match node:
        case ast.Attribute(value=ast.Name(id="self"), attr=attr) if attr in flags:
            return attr
        case ast.UnaryOp(op=ast.Not(), operand=ast.Attribute(value=ast.Name(id="self"), attr=attr)) if attr in flags:
            return attr
        case _:
            return None


def _block_writes(block: list[ast.stmt], activity: _LiveActivity) -> _BlockWrites:
    true_flags: list[str] = []
    false_flags: list[str] = []
    populated_nullables: list[str] = []
    cleared_nullables: list[str] = []
    for statement in block:
        for write in self_writes(statement):
            if write.attr in activity.set_true_flags:
                if _is_bool_const(write.value, expected=True):
                    true_flags.append(write.attr)
                elif _is_bool_const(write.value, expected=False):
                    false_flags.append(write.attr)
            elif write.attr in activity.populated_nullables:
                if is_none(write.value):
                    cleared_nullables.append(write.attr)
                else:
                    populated_nullables.append(write.attr)
    return _BlockWrites(true_flags, false_flags, populated_nullables, cleared_nullables)


def _true_clears_evidence(block: list[ast.stmt], writes: _BlockWrites) -> Iterator[_Evidence]:
    for flag in writes.true_flags:
        anchor = _first_flag_statement(block, flag, expected=True)
        if anchor is None:
            continue
        for payload in writes.cleared_nullables:
            yield _Evidence(anchor, flag, payload)


def _record_paired_toggles(
    block: list[ast.stmt],
    writes: _BlockWrites,
    true_with_value: dict[_Pair, ast.stmt],
    false_with_none: set[_Pair],
) -> None:
    for flag in writes.true_flags:
        anchor = _first_flag_statement(block, flag, expected=True)
        if anchor is None:
            continue
        for payload in writes.populated_nullables:
            true_with_value.setdefault(_Pair(flag, payload), anchor)
    for flag in writes.false_flags:
        false_with_none.update(_Pair(flag, payload) for payload in writes.cleared_nullables)


def _first_flag_statement(block: list[ast.stmt], flag: str, *, expected: bool) -> ast.stmt | None:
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
