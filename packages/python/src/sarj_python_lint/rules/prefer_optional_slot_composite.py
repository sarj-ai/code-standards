import ast
from collections.abc import Sequence
from itertools import combinations, product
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
from sarj_python_lint.rules._annotation_origins import AnnotationOrigins
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._ast_names import is_none, self_field
from sarj_python_lint.rules._nullable_outcome import nullable_annotation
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
    from collections.abc import Iterator, Mapping, Set as AbstractSet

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

_FLAG_MATCH = """\
from collections import deque


class WordBuffer:
    def __init__(self) -> None:
        self._words: deque[str] = deque()
        self._spilled = False
        self._spilled_count = 0

    def keep(self, word: str) -> None:
        if len(self._words) >= 64:
            self._spilled_count = len(self._words)
            self._words.clear()
            self._spilled = True

    def reset(self) -> None:
        self._spilled = False
        self._spilled_count = 0

    def size(self) -> int:
        return self._spilled_count if self._spilled else len(self._words)
"""

_FLAG_NO_MATCH = """\
from collections import deque
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class _Spilled:
    count: int


class WordBuffer:
    def __init__(self) -> None:
        self._words: deque[str] = deque()
        self._spilled: _Spilled | None = None

    def keep(self, word: str) -> None:
        if len(self._words) >= 64:
            self._spilled = _Spilled(len(self._words))
            self._words.clear()

    def reset(self) -> None:
        self._spilled = None

    def size(self) -> int:
        return self._spilled.count if self._spilled is not None else len(self._words)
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

_LOCAL_MATCH = """\
from datetime import datetime


async def all_rows(store: Store, owner: str) -> list[Row]:
    after_at: datetime | None = None
    after_id: str | None = None
    rows: list[Row] = []
    while True:
        if after_at is not None and after_id is not None:
            page = await store.page(owner, after=(after_at, after_id))
        else:
            page = await store.page(owner)
        if not page:
            return rows
        rows.extend(page)
        after_at = page[-1].created_at
        after_id = page[-1].id
"""

_LOCAL_NO_MATCH = """\
from datetime import datetime


async def all_rows(store: Store, owner: str) -> list[Row]:
    after: tuple[datetime, str] | None = None
    rows: list[Row] = []
    while True:
        page = await store.page(owner, after=after)
        if not page:
            return rows
        rows.extend(page)
        after = (page[-1].created_at, page[-1].id)
"""

_CLEARED_MATCH = """\
class PauseMeter:
    def __init__(self) -> None:
        self._gap: float | None = None
        self._raw_gap: float | None = None

    def record(self, raw: float, *, held: float) -> None:
        self._raw_gap = raw
        self._gap = raw - held

    def last_gap(self) -> float | None:
        return self._gap

    def last_raw_gap(self) -> float | None:
        return self._raw_gap

    def reset(self) -> None:
        self._gap = None
        self._raw_gap = None
"""

_CLEARED_NO_MATCH = """\
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class _Gap:
    raw: float
    held: float


class PauseMeter:
    def __init__(self) -> None:
        self._gap: _Gap | None = None

    def record(self, raw: float, *, held: float) -> None:
        self._gap = _Gap(raw, held)

    def last_gap(self) -> float | None:
        return self._gap.raw - self._gap.held if self._gap is not None else None

    def reset(self) -> None:
        self._gap = None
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
    node: ast.expr | ast.stmt
    message: str


@final
class PreferOptionalSlotComposite(Rule):
    id = "prefer-optional-slot-composite"
    code = "SARJ626"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Hold nullable slots or locals that are always set together as one optional value.",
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
            (
                "A pair that is never re-checked jointly is still reported when both slots are also reset to `None` "
                "together in the same methods outside `__init__`: a value that is set and cleared as a unit is one "
                "optional value, unlike a lazily built dependency that is never cleared. It is reported on the first "
                "value assigned to either slot."
            ),
            (
                "A `bool` flag also pairs with a slot initialized to `None`, `0`, `0.0` or an empty string when, "
                "outside `__init__`, every block that assigns either assigns both, `True` beside a non-placeholder "
                "value and `False` beside the placeholder, and at least one block sets them. Augmented updates of the "
                "slot are allowed. It is reported on the first `if`, conditional expression or boolean chain that "
                "tests the flag and reads the slot. A flag is kept when "
                "the value may itself be `None`: a conditional expression with a `None` branch, a call to a method "
                "of the same class whose return annotation includes `None`, or a parameter annotated with `None` "
                "that the method never compares with `None`."
            ),
            (
                "Two local variables also pair when a function's top-level statements initialize both to `None`, "
                "every block that assigns either assigns both, at least one block assigns both a non-`None` value, "
                "they are reset to `None` in the same blocks, and a check `a is not None and b is not None` (or "
                "`a is None or b is None`) reads them together. The second check may sit one level deeper, as in "
                "`a is None or (b is not None and x < b)`. Parameters, and locals also bound by tuple "
                "unpacking, augmented assignment, loops, `with`, walrus, `match` captures, `del` or `nonlocal`, "
                "are not paired, nor are locals whose assigned value may itself be `None` as described for flags. "
                "One diagnostic per function, on the first joint check."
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
            "flag-beside-its-payload": RuleExample(
                scenario="flag-payload-composite",
                title="An overflow flag is set and cleared with the count it guards",
                outcome=ExampleOutcome.MATCH,
                files={"app/buffer.py": _FLAG_MATCH},
                focus_path="app/buffer.py",
                expected_count=1,
                public=True,
            ),
            "payload-presence-is-the-state": RuleExample(
                scenario="flag-payload-composite",
                title="One optional value replaces the overflow flag and its count",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/buffer.py": _FLAG_NO_MATCH},
                focus_path="app/buffer.py",
                expected_count=0,
                public=True,
            ),
            "locals-assigned-together": RuleExample(
                scenario="optional-local-composite",
                title="A keyset cursor kept as two locals is assigned and re-checked together",
                outcome=ExampleOutcome.MATCH,
                files={"app/rows.py": _LOCAL_MATCH},
                focus_path="app/rows.py",
                expected_count=1,
                public=True,
            ),
            "one-optional-local": RuleExample(
                scenario="optional-local-composite",
                title="One optional tuple holds the keyset cursor",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/rows.py": _LOCAL_NO_MATCH},
                focus_path="app/rows.py",
                expected_count=0,
                public=True,
            ),
            "slots-set-and-cleared-together": RuleExample(
                scenario="optional-slot-lifecycle",
                title="A pause and its raw length are set together and cleared together",
                outcome=ExampleOutcome.MATCH,
                files={"app/pause.py": _CLEARED_MATCH},
                focus_path="app/pause.py",
                expected_count=1,
                public=True,
            ),
            "one-optional-record": RuleExample(
                scenario="optional-slot-lifecycle",
                title="One optional frozen record holds the pause and is cleared in one statement",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/pause.py": _CLEARED_NO_MATCH},
                focus_path="app/pause.py",
                expected_count=0,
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
            finding = _class_finding(cls, context)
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
                    f"`{cls.name}` {finding.message}",
                    severity=Severity.ERROR,
                )
            )
        for function in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef):
            finding = _local_pair_finding(function, context)
            if (
                finding is None
                or context.suppressions.is_suppressed(finding.node.lineno, self.code)
                or context.suppressions.is_suppressed(function.lineno, self.code)
            ):
                continue
            diagnostics.append(
                Diagnostic(
                    context.path,
                    finding.node.lineno,
                    finding.node.col_offset + 1,
                    self.code,
                    f"`{function.name}` {finding.message}",
                    severity=Severity.ERROR,
                )
            )
        return diagnostics


def _local_pair_finding(function: _Method, context: PythonFileContext) -> _Finding | None:
    initial = _none_locals(function)
    if len(initial) < _PAIR:
        return None
    writes = _local_writes(function, initial)
    pairs = [
        _Pair(first, second)
        for first, second in combinations(sorted(writes), _PAIR)
        if writes[first].populated and writes[first] == writes[second]
    ]
    checks = [
        (expression, pair)
        for expression in scope_expressions(function.body)
        for pair in pairs
        if _joint_local_check(expression, pair) and not _local_may_hold_none(function, pair, context)
    ]
    if not checks:
        return None
    node, pair = min(checks, key=lambda item: (item[0].lineno, item[0].col_offset))
    return _Finding(
        node,
        f"always assigns `{pair.first}` and `{pair.second}` together but re-checks them separately. Hold both in "
        "one optional value (a tuple or a frozen record) so a half-set pair cannot exist.",
    )


def _local_may_hold_none(function: _Method, pair: _Pair, context: PythonFileContext) -> bool:
    owner = context.parents.get(function)
    methods = _methods(owner) if isinstance(owner, ast.ClassDef) else []
    writes = [_plain_local_write(statement) for statement in scope_statements(function.body)]
    return any(
        write is not None and write.target.id in pair and _may_be_none(write.value, function, methods, context)
        for write in writes
    )


def _none_locals(function: _Method) -> dict[str, ast.stmt]:
    parameters = {argument.arg for argument in walk_ast(function.args) if isinstance(argument, ast.arg)}
    initial: dict[str, ast.stmt] = {}
    for statement in function.body:
        if (write := _plain_local_write(statement)) is not None and is_none(write.value):
            name = write.target.id
            if name not in parameters:
                initial.setdefault(name, statement)
    return initial


class _LocalWrite(NamedTuple):
    target: ast.Name
    value: ast.expr


class _LocalWrites(NamedTuple):
    populated: frozenset[int]
    cleared: frozenset[int]


def _plain_local_write(statement: ast.stmt) -> _LocalWrite | None:
    match statement:
        case (
            ast.Assign(targets=[ast.Name() as target], value=value)
            | ast.AnnAssign(target=ast.Name() as target, value=ast.expr() as value)
        ):
            return _LocalWrite(target, value)
        case _:
            return None


def _local_writes(function: _Method, initial: Mapping[str, ast.stmt]) -> dict[str, _LocalWrites]:
    populated: dict[str, set[int]] = {name: set() for name in initial}
    cleared: dict[str, set[int]] = {name: set() for name in initial}
    plain: set[int] = set()
    for block_id, block in enumerate(statement_blocks(function.body)):
        for statement in block:
            write = _plain_local_write(statement)
            if write is None or (name := write.target.id) not in initial:
                continue
            plain.add(id(write.target))
            if statement is not initial[name]:
                (cleared if is_none(write.value) else populated)[name].add(block_id)
    rebound = _rebound_names(function, plain)
    return {
        name: _LocalWrites(frozenset(populated[name]), frozenset(cleared[name]))
        for name in initial
        if name not in rebound
    }


def _rebound_names(function: _Method, plain: AbstractSet[int]) -> set[str]:
    rebound: set[str] = set()
    for node in walk_ast(function):
        match node:
            case ast.Name(id=name, ctx=ast.Store() | ast.Del()) if id(node) not in plain:
                rebound.add(name)
            case ast.Nonlocal(names=names) | ast.Global(names=names):
                rebound.update(names)
            case ast.MatchAs(name=str() as name) | ast.MatchStar(name=str() as name):
                rebound.add(name)
            case _:
                pass
    return rebound


def _joint_local_check(expression: ast.expr, pair: _Pair) -> bool:
    match expression:
        case ast.BoolOp(op=ast.And(), values=values):
            op: type[ast.Is | ast.IsNot] = ast.IsNot
            nested_op: type[ast.Is | ast.IsNot] = ast.Is
        case ast.BoolOp(op=ast.Or(), values=values):
            op, nested_op = ast.Is, ast.IsNot
        case _:
            return False
    names = {pair.first, pair.second}
    checked = names & {_none_compared_name(value, op) for value in values}
    nested = {
        _none_compared_name(operand, nested_op)
        for value in values
        if isinstance(value, ast.BoolOp)
        for operand in value.values
    }
    return bool(checked) and names <= checked | nested


def _none_compared_name(value: ast.expr, op: type[ast.Is | ast.IsNot]) -> str | None:
    match value:
        case ast.Compare(left=ast.Name(id=name), ops=[compare], comparators=[right]) if isinstance(
            compare, op
        ) and is_none(right):
            return name
        case _:
            return None


def _class_finding(cls: ast.ClassDef, context: PythonFileContext) -> _Finding | None:
    if is_skipped_stateful_class(cls):
        return None
    methods = _methods(cls)
    others = [method for method in methods if method.name != "__init__"]
    if not others:
        return None
    findings = [*_slot_pair_findings(cls, methods, others), *_flag_findings(cls, methods, others, context)]
    return min(findings, key=lambda item: (item.node.lineno, item.node.col_offset), default=None)


def _methods(cls: ast.ClassDef) -> list[_Method]:
    return [item for item in cls.body if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))]


def _slot_pair_findings(cls: ast.ClassDef, methods: Sequence[_Method], others: Sequence[_Method]) -> Iterator[_Finding]:
    slots = _none_slots(cls, methods)
    if len(slots) < _PAIR:
        return
    writes = _slot_writes(others, slots)
    pairs = _paired_slots(writes)
    checked: set[_Pair] = set()
    for expression in _expressions(others):
        for pair in pairs:
            if (node := _joint_check(expression, pair.first, pair.second)) is not None:
                checked.add(pair)
                yield _Finding(
                    node,
                    f"always sets `self.{pair.first}` and `self.{pair.second}` together but re-checks them "
                    "separately. Hold both in one optional frozen value so a half-set pair cannot exist.",
                )
    for first, second in (pair for pair in pairs if pair not in checked):
        cleared = writes[first].cleared
        if cleared and (node := _first_population(others, frozenset({first, second}))) is not None:
            yield _Finding(
                node,
                f"sets `self.{first}` and `self.{second}` in the same statements and clears both in "
                f"`{min(cleared)}`, so they are one optional value split in two. Hold them in one optional frozen "
                "value set and cleared in one statement so a half-set pair cannot exist.",
            )


def _first_population(methods: Sequence[_Method], pair: frozenset[str]) -> ast.expr | None:
    values = [
        write.value for write in _block_writes(methods, pair) if write.value is not None and not is_none(write.value)
    ]
    return min(values, key=lambda value: (value.lineno, value.col_offset), default=None)


def _flag_findings(
    cls: ast.ClassDef, methods: Sequence[_Method], others: Sequence[_Method], context: PythonFileContext
) -> Iterator[_Finding]:
    initial = _initial_values(cls, methods)
    flags = sorted(attr for attr, value in initial.items() if _is_bool(value))
    payloads = sorted(attr for attr, value in initial.items() if _is_placeholder(value))
    if not flags or not payloads:
        return
    blocks = _block_assignments(others, frozenset((*flags, *payloads)))
    for flag, payload in product(flags, payloads):
        if not _moves_with_flag(blocks, flag, payload) or _may_hold_none(others, payload, context):
            continue
        if (node := _guarded_read(others, flag, payload)) is not None:
            yield _Finding(
                node,
                f"sets `self.{flag}` exactly when it fills `self.{payload}` and clears both together, so the flag "
                f"only repeats whether `self.{payload}` holds a value. Drop the flag and keep the value in one "
                "optional slot whose presence is the state.",
            )


def _initial_values(cls: ast.ClassDef, methods: Sequence[_Method]) -> dict[str, ast.expr]:
    initial = {write.attr: write.value for write in dataclass_field_defaults(cls)}
    for method in methods:
        if method.name == "__init__":
            for statement in scope_statements(method.body):
                initial.update((write.attr, write.value) for write in self_writes(statement))
    return initial


def _is_bool(value: ast.expr) -> bool:
    return isinstance(value, ast.Constant) and isinstance(value.value, bool)


def _is_placeholder(value: ast.expr) -> bool:
    match value:
        case ast.Constant(value=None):
            return True
        case ast.Constant(value=bool()):
            return False
        case ast.Constant(value=int() | float() | str() as constant):
            return not constant
        case _:
            return False


def _block_assignments(methods: Sequence[_Method], attrs: frozenset[str]) -> list[dict[str, ast.expr | None]]:
    assignments: list[dict[str, ast.expr | None]] = []
    for write in _block_writes(methods, attrs):
        if not assignments or write.block != len(assignments) - 1:
            assignments.extend({} for _ in range(write.block - len(assignments) + 1))
        assignments[write.block][write.slot] = write.value
    return [written for written in assignments if written]


def _moves_with_flag(blocks: Sequence[dict[str, ast.expr | None]], flag: str, payload: str) -> bool:
    sets = 0
    for written in blocks:
        if flag not in written and written.get(payload) is None:
            continue
        match written.get(flag), written.get(payload):
            case ast.Constant(value=True), ast.expr() as value if not _is_placeholder(value):
                sets += 1
            case ast.Constant(value=False), ast.expr() as value if _is_placeholder(value):
                pass
            case _:
                return False
    return sets > 0


def _may_hold_none(methods: Sequence[_Method], payload: str, context: PythonFileContext) -> bool:
    return any(
        _may_be_none(write.value, method, methods, context)
        for method in methods
        for write in _block_writes([method], frozenset({payload}))
    )


def _may_be_none(
    value: ast.expr | None, function: _Method, methods: Sequence[_Method], context: PythonFileContext
) -> bool:
    match value:
        case ast.Await(value=inner):
            return _may_be_none(inner, function, methods, context)
        case ast.IfExp(body=body, orelse=orelse):
            return any(is_none(branch) or _may_be_none(branch, function, methods, context) for branch in (body, orelse))
        case ast.Call(func=ast.Attribute(value=ast.Name(id="self"), attr=name)):
            return any(
                method.name == name
                and method.returns is not None
                and nullable_annotation(method.returns, AnnotationOrigins(context))
                for method in methods
            )
        case ast.Name(id=name):
            return _is_unchecked_nullable_parameter(name, function, context)
        case _:
            return False


def _is_unchecked_nullable_parameter(name: str, function: _Method, context: PythonFileContext) -> bool:
    arguments = function.args
    return any(
        argument.arg == name
        and argument.annotation is not None
        and nullable_annotation(argument.annotation, AnnotationOrigins(context))
        for argument in (*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs)
    ) and not any(
        name in {_none_compared_name(expression, ast.Is), _none_compared_name(expression, ast.IsNot)}
        for expression in scope_expressions(function.body)
    )


def _guarded_read(methods: Sequence[_Method], flag: str, payload: str) -> ast.expr | ast.stmt | None:
    reads: list[ast.expr | ast.stmt] = []
    for method in methods:
        reads.extend(
            statement
            for statement in scope_statements(method.body)
            if isinstance(statement, ast.If)
            and _guards(statement.test, [*statement.body, *statement.orelse], flag, payload)
        )
        reads.extend(
            expression for expression in scope_expressions(method.body) if _tests_with(expression, flag, payload)
        )
    return min(reads, key=lambda node: (node.lineno, node.col_offset), default=None)


def _tests_with(expression: ast.expr, flag: str, payload: str) -> bool:
    match expression:
        case ast.IfExp(test=test, body=body, orelse=orelse):
            return _guards(test, [body, orelse], flag, payload)
        case ast.BoolOp(values=values):
            return any(_reads_self(value, flag) for value in values) and any(
                _reads_self(value, payload) and not _reads_self(value, flag) for value in values
            )
        case _:
            return False


def _guards(test: ast.expr, branches: list[ast.stmt] | list[ast.expr], flag: str, payload: str) -> bool:
    return (
        _reads_self(test, flag)
        and not _reads_self(test, payload)
        and any(_reads_self(branch, payload) for branch in branches)
    )


def _paired_slots(writes: Mapping[str, _Writes]) -> list[_Pair]:
    return [
        _Pair(first, second)
        for first, second in combinations(sorted(writes), _PAIR)
        if writes[first].populated and writes[first] == writes[second]
    ]


def _expressions(methods: Sequence[_Method]) -> Iterator[ast.expr]:
    for method in methods:
        yield from scope_expressions(method.body)


def _none_slots(cls: ast.ClassDef, methods: Sequence[_Method]) -> frozenset[str]:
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


def _slot_writes(methods: Sequence[_Method], slots: frozenset[str]) -> dict[str, _Writes]:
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


def _block_writes(methods: Sequence[_Method], slots: frozenset[str]) -> Iterator[_SlotWrite]:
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


def _narrows_twin(values: Sequence[ast.expr], narrowed: str, other: str) -> bool:
    present = {value for value in values if self_is_not_none(value, frozenset({other})) == other}
    return bool(present) and any(value not in present and _reads_self(value, narrowed) for value in values)


def _reads_self(expression: ast.AST, attr: str) -> bool:
    return any(
        isinstance(node, ast.Attribute)
        and node.attr == attr
        and isinstance(node.value, ast.Name)
        and node.value.id == "self"
        for node in walk_ast(expression)
    )
