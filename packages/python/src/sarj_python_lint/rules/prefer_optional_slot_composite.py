import ast
from itertools import combinations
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
from sarj_python_lint.rules._ast_names import is_none, self_field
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
    from collections.abc import Iterator

    from sarj_python_lint._file_context import PythonFileContext


_MATCH = """\
from dataclasses import dataclass, field


@dataclass(slots=True)
class EchoTiming:
    sent_at: dict[int, float] = field(default_factory=dict)
    heard_cycle: int | None = None
    heard_at: float | None = None

    def hear(self, cycle: int, now: float) -> None:
        if self.heard_cycle is None:
            self.heard_cycle = cycle
            self.heard_at = now

    def round_trip(self, cycle: int) -> float | None:
        if self.heard_cycle == cycle and self.heard_at is not None:
            return self.heard_at - self.sent_at[cycle]
        return None
"""

_NO_MATCH = """\
from dataclasses import dataclass, field


@dataclass(frozen=True, slots=True)
class _Heard:
    cycle: int
    at: float


@dataclass(slots=True)
class EchoTiming:
    sent_at: dict[int, float] = field(default_factory=dict)
    heard: _Heard | None = None

    def hear(self, cycle: int, now: float) -> None:
        if self.heard is None:
            self.heard = _Heard(cycle, now)

    def round_trip(self, cycle: int) -> float | None:
        if self.heard is not None and self.heard.cycle == cycle:
            return self.heard.at - self.sent_at[cycle]
        return None
"""

type _Method = ast.FunctionDef | ast.AsyncFunctionDef

_PAIR = 2


class _Writes(NamedTuple):
    populated: frozenset[int]
    cleared: frozenset[str]


class _Pair(NamedTuple):
    first: str
    second: str


class _Finding(NamedTuple):
    node: ast.expr
    first: str
    second: str


@final
class PreferOptionalSlotComposite(Rule):
    id = "prefer-optional-slot-composite"
    code = "SARJ626"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Hold nullable slots that are always set together as one optional value.",
        rationale=(
            "Two `None`-initialized slots on `self` that every method sets in the same block, and clears in the "
            "same methods, are one optional value split in two. The type still admits one set without the other, "
            "so readers re-test the second slot after narrowing the first (`self.cycle == x and self.at is not "
            "None`), and a half-set pair is silently skipped instead of being impossible."
        ),
        remediation=(
            "Replace the slots with one `self._x: _Pair | None` holding a `@dataclass(frozen=True, slots=True)` "
            "of both values, assign it in one statement, and narrow it once (`if self._x is not None:`)."
        ),
        category=RuleCategory.ARCHITECTURE,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Inspects stateful classes and non-frozen `@dataclass` classes that do not inherit directly from "
                "`BaseModel`, `BaseSettings`, `TypedDict`, `NamedTuple`, `Enum`, `StrEnum`, `IntEnum` or `Protocol`. "
                "A slot is a `self.<name> = None` in `__init__` or a dataclass field defaulting to `None`."
            ),
            (
                "Two slots pair only when, outside `__init__`, every statement block that assigns either a "
                "non-`None` value assigns both, at least one such block exists, and both are reset to `None` in the "
                "same methods. A slot set alone anywhere, or written only through augmented assignment, is not paired."
            ),
            (
                "A pair is reported only when a method re-checks both: an `and` chain with `self.<b> is not None` "
                "beside another operand reading `self.<a>`, or an `or` chain with `self.<a> is None` and "
                "`self.<b> is None`. Lazily initialized dependencies that are never tested together are not "
                "reported. One diagnostic per class, on the first joint check. Tests and generated files are skipped."
            ),
        ),
        examples={
            "slots-set-together": RuleExample(
                scenario="optional-slot-composite",
                title="A cycle and its timestamp are set together and re-checked together",
                outcome=ExampleOutcome.MATCH,
                files={"app/echo.py": _MATCH},
                focus_path="app/echo.py",
                expected_count=1,
                public=True,
            ),
            "one-optional-value": RuleExample(
                scenario="optional-slot-composite",
                title="One optional frozen value holds the cycle and its timestamp",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/echo.py": _NO_MATCH},
                focus_path="app/echo.py",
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
            finding = _class_finding(cls)
            if (
                finding is None
                or context.suppressions.is_suppressed(finding.node.lineno, self.code)
                or context.suppressions.is_suppressed(cls.lineno, self.code)
            ):
                continue
            diagnostics.append(
                Diagnostic(
                    context.path,
                    finding.node.lineno,
                    finding.node.col_offset + 1,
                    self.code,
                    f"`{cls.name}` always sets `self.{finding.first}` and `self.{finding.second}` together but "
                    "re-checks them separately. Hold both in one optional frozen value so a half-set pair cannot "
                    "exist.",
                    severity=Severity.WARNING,
                )
            )
        return diagnostics


def _class_finding(cls: ast.ClassDef) -> _Finding | None:
    if is_skipped_stateful_class(cls):
        return None
    methods = [item for item in cls.body if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))]
    others = [method for method in methods if method.name != "__init__"]
    slots = _none_slots(cls, methods)
    if len(slots) < _PAIR or not others:
        return None
    pairs = _paired_slots(_slot_writes(others, slots))
    findings = [
        _Finding(node, first, second)
        for expression in _expressions(others)
        for first, second in pairs
        if (node := _joint_check(expression, first, second)) is not None
    ]
    return min(findings, key=lambda item: (item.node.lineno, item.node.col_offset), default=None)


def _paired_slots(writes: dict[str, _Writes]) -> list[_Pair]:
    return [
        _Pair(first, second)
        for first, second in combinations(sorted(writes), _PAIR)
        if writes[first].populated and writes[first] == writes[second]
    ]


def _expressions(methods: list[_Method]) -> Iterator[ast.expr]:
    for method in methods:
        yield from scope_expressions(method.body)


def _none_slots(cls: ast.ClassDef, methods: list[_Method]) -> frozenset[str]:
    slots = {write.attr for write in dataclass_field_defaults(cls) if is_none(write.value)}
    for method in methods:
        if method.name == "__init__":
            slots.update(
                write.attr
                for statement in scope_statements(method.body)
                for write in self_writes(statement)
                if is_none(write.value)
            )
    return frozenset(slots)


class _SlotWrite(NamedTuple):
    slot: str
    method: str
    block: int
    value: ast.expr | None


def _slot_writes(methods: list[_Method], slots: frozenset[str]) -> dict[str, _Writes]:
    populated: dict[str, set[int]] = {slot: set() for slot in slots}
    cleared: dict[str, set[str]] = {slot: set() for slot in slots}
    augmented: set[str] = set()
    for write in _block_writes(methods, slots):
        if write.value is None:
            augmented.add(write.slot)
        elif is_none(write.value):
            cleared[write.slot].add(write.method)
        else:
            populated[write.slot].add(write.block)
    return {
        slot: _Writes(frozenset() if slot in augmented else frozenset(populated[slot]), frozenset(cleared[slot]))
        for slot in slots
    }


def _block_writes(methods: list[_Method], slots: frozenset[str]) -> Iterator[_SlotWrite]:
    blocks = ((method, block) for method in methods for block in statement_blocks(method.body))
    for block_id, (method, block) in enumerate(blocks):
        for statement in block:
            yield from _statement_writes(statement, _SlotWrite("", method.name, block_id, None), slots)


def _statement_writes(statement: ast.stmt, site: _SlotWrite, slots: frozenset[str]) -> Iterator[_SlotWrite]:
    match statement:
        case ast.AugAssign(target=target) if (attr := self_field(target)) in slots:
            yield site._replace(slot=attr)
        case _:
            for write in self_writes(statement):
                if write.attr in slots:
                    yield site._replace(slot=write.attr, value=write.value)


def _joint_check(expression: ast.expr, first: str, second: str) -> ast.expr | None:
    match expression:
        case ast.BoolOp(op=ast.Or(), values=values):
            pair = frozenset({first, second})
            return expression if pair <= {self_is_none(value, pair) for value in values} else None
        case ast.BoolOp(op=ast.And(), values=values):
            narrowed = _narrows_twin(values, first, second) or _narrows_twin(values, second, first)
            return expression if narrowed else None
        case _:
            return None


def _narrows_twin(values: list[ast.expr], narrowed: str, other: str) -> bool:
    present = [value for value in values if self_is_not_none(value, frozenset({other})) == other]
    return bool(present) and any(value not in present and _reads_self(value, narrowed) for value in values)


def _reads_self(expression: ast.expr, attr: str) -> bool:
    return any(
        isinstance(node, ast.Attribute)
        and node.attr == attr
        and isinstance(node.value, ast.Name)
        and node.value.id == "self"
        for node in ast.walk(expression)
    )
