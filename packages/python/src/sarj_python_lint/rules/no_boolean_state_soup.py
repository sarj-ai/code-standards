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
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules._state_machine_ast import (
    dataclass_field_defaults,
    is_skipped_stateful_class,
    scope_expressions,
    scope_statements,
    self_writes,
)


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


_MIN_MUTABLE_BOOLS = 3
_MIN_METHOD_BOOLS = 2
_MIN_GUARDING_METHODS = 2
_MAX_DISPLAYED_FLAGS = 4

_MATCH = """\
class CuePlayback:
    def __init__(self) -> None:
        self._started = False
        self._cancelled = False
        self._released = False

    def mark_started(self) -> None:
        if not self._started and not self._cancelled:
            self._started = True

    def release(self) -> None:
        if not self._started and not self._released:
            self._released = True

    def stop(self) -> None:
        self._cancelled = True
        self.release()
"""

_NO_MATCH = """\
from dataclasses import dataclass, field
from typing import Literal, final


@final
@dataclass(frozen=True, slots=True)
class _Queued:
    kind: Literal["queued"] = field(init=False, default="queued")


@final
@dataclass(frozen=True, slots=True)
class _Started:
    kind: Literal["started"] = field(init=False, default="started")


@final
@dataclass(frozen=True, slots=True)
class _Cancelled:
    kind: Literal["cancelled"] = field(init=False, default="cancelled")


class CuePlayback:
    def __init__(self) -> None:
        self._state: _Queued | _Started | _Cancelled = _Queued()

    def mark_started(self) -> None:
        match self._state:
            case _Queued():
                self._state = _Started()
            case _Started() | _Cancelled():
                return
"""


class _SoupEvidence(NamedTuple):
    flags: tuple[str, ...]
    methods: tuple[str, ...]


@final
class NoBooleanStateSoup(Rule):
    id = "no-boolean-state-soup"
    code = "SARJ697"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Collapse correlated mutable lifecycle booleans into an explicit state enum or union.",
        rationale=(
            "A stateful class with three or more mutable boolean flags on `self` combined across multiple method "
            "guards creates 2^N representable combinations where most are illegal states. Every new transition has "
            "to update and check every flag consistently."
        ),
        remediation=(
            "Collapse the correlated lifecycle booleans into an explicit `StrEnum` phase or a single `self._state` "
            "union of `@final @dataclass(frozen=True, slots=True)` state variants and dispatch with exhaustive `match`."
        ),
        category=RuleCategory.ARCHITECTURE,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Inspects stateful classes and non-frozen mutable `@dataclass` classes with mutating methods that do "
                "not inherit directly from `BaseModel`, `BaseSettings`, `TypedDict`, `NamedTuple`, `Enum`, `StrEnum`, "
                "`IntEnum`, or `Protocol`. Frozen dataclasses and methodless data records are skipped."
            ),
            "Requires at least three boolean attributes initialized to `True` or `False` in `__init__` or as mutable `@dataclass` field defaults that are each mutated in at least one method outside `__init__`, and at least two methods that inspect two or more of those mutable flags in `if`, conditional expression, or `and`/`or` guards. Immutable configuration and feature-flag classes are skipped.",
            "Reports at most one diagnostic per class on the class definition line. Tests and generated files are skipped.",
        ),
        examples={
            "correlated-lifecycle-booleans": RuleExample(
                scenario="boolean-state-soup",
                title="Three mutable lifecycle booleans are combined across multiple method guards",
                outcome=ExampleOutcome.MATCH,
                files={"app/playback.py": _MATCH},
                focus_path="app/playback.py",
                expected_count=1,
                public=True,
            ),
            "explicit-state-variants": RuleExample(
                scenario="boolean-state-soup",
                title="One state union replaces correlated lifecycle flags",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/playback.py": _NO_MATCH},
                focus_path="app/playback.py",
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
            if evidence is None or context.suppressions.is_suppressed(cls.lineno, self.code):
                continue
            diagnostics.append(
                Diagnostic(
                    context.path,
                    cls.lineno,
                    cls.col_offset + 1,
                    self.code,
                    f"`{cls.name}` tracks {len(evidence.flags)} mutable boolean flags "
                    f"({_format_flags(evidence.flags)}) combined in guards across {len(evidence.methods)} methods. "
                    "Collapse correlated lifecycle booleans into an explicit state enum or a `self._state` union of "
                    "`@final @dataclass(frozen=True, slots=True)` variants.",
                    severity=Severity.ERROR,
                )
            )
        return diagnostics


def _class_evidence(cls: ast.ClassDef) -> _SoupEvidence | None:
    if is_skipped_stateful_class(cls):
        return None
    methods = [item for item in cls.body if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))]
    init_bools = _init_bool_attrs(cls, methods)
    if len(init_bools) < _MIN_MUTABLE_BOOLS:
        return None
    non_init = [method for method in methods if method.name != "__init__"]
    mutated = _mutated_bool_attrs(non_init, init_bools)
    if len(mutated) < _MIN_MUTABLE_BOOLS:
        return None
    guarding_methods = tuple(method.name for method in non_init if _method_guards_multiple(method.body, mutated))
    if len(guarding_methods) < _MIN_GUARDING_METHODS:
        return None
    return _SoupEvidence(tuple(sorted(mutated)), guarding_methods)


def _init_bool_attrs(cls: ast.ClassDef, methods: list[ast.FunctionDef | ast.AsyncFunctionDef]) -> frozenset[str]:
    attrs: set[str] = set()
    for write in dataclass_field_defaults(cls):
        match write.value:
            case ast.Constant(value=bool()):
                attrs.add(write.attr)
            case _:
                pass
    for method in methods:
        if method.name != "__init__":
            continue
        for statement in scope_statements(method.body):
            for write in self_writes(statement):
                match write.value:
                    case ast.Constant(value=bool()):
                        attrs.add(write.attr)
                    case _:
                        pass
    return frozenset(attrs)


def _mutated_bool_attrs(
    methods: list[ast.FunctionDef | ast.AsyncFunctionDef], init_bools: frozenset[str]
) -> frozenset[str]:
    mutated: set[str] = set()
    for method in methods:
        for statement in scope_statements(method.body):
            mutated.update(write.attr for write in self_writes(statement) if write.attr in init_bools)
            if (aug_attr := _self_aug_attr(statement)) is not None and aug_attr in init_bools:
                mutated.add(aug_attr)
    return frozenset(mutated)


def _self_aug_attr(statement: ast.stmt) -> str | None:
    match statement:
        case ast.AugAssign(target=ast.Attribute(value=ast.Name(id="self"), attr=attr)):
            return attr
        case _:
            return None


def _method_guards_multiple(body: list[ast.stmt], mutated: frozenset[str]) -> bool:
    guarded: set[str] = set()
    for statement in scope_statements(body):
        match statement:
            case ast.If(test=test):
                guarded.update(_self_attrs_in(test, mutated))
            case _:
                pass
    for expr in scope_expressions(body):
        match expr:
            case ast.IfExp(test=test):
                guarded.update(_self_attrs_in(test, mutated))
            case ast.BoolOp():
                guarded.update(_self_attrs_in(expr, mutated))
            case _:
                pass
    return len(guarded) >= _MIN_METHOD_BOOLS


def _self_attrs_in(expr: ast.expr, candidates: frozenset[str]) -> set[str]:
    found: set[str] = set()
    stack: list[ast.AST] = [expr]
    while stack:
        node = stack.pop()
        match node:
            case ast.FunctionDef() | ast.AsyncFunctionDef() | ast.Lambda() | ast.ClassDef():
                continue
            case ast.Attribute(value=ast.Name(id="self"), attr=attr) if attr in candidates:
                found.add(attr)
            case _:
                pass
        stack.extend(ast.iter_child_nodes(node))
    return found


def _format_flags(flags: tuple[str, ...]) -> str:
    shown = [f"`self.{name}`" for name in flags[:_MAX_DISPLAYED_FLAGS]]
    remaining = len(flags) - len(shown)
    if remaining > 0:
        shown.append(f"+{remaining} more")
    return ", ".join(shown)
