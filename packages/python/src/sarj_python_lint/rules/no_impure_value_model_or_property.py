import ast
from enum import StrEnum
from typing import TYPE_CHECKING, ClassVar, Final, final, override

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
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from collections.abc import Iterator

    from sarj_python_lint._file_context import PythonFileContext


_PURE_DUNDERS: Final = frozenset({"__eq__", "__hash__", "__repr__"})
_CACHED_PROPERTY_SOURCES: Final = frozenset({"functools"})
_COMPUTED_FIELD_SOURCES: Final = frozenset({"pydantic", "pydantic.fields"})
_VALIDATOR_SOURCES: Final = frozenset({"pydantic", "pydantic.functional_validators"})
_VALIDATOR_SYMBOLS: Final = frozenset({"field_validator", "model_validator"})
_DATETIME_SOURCES: Final = frozenset({"datetime"})
_CLOCK_DATETIME_METHODS: Final = frozenset({"now", "utcnow", "today"})
_CLOCK_TIME_FUNCTIONS: Final = frozenset(
    {
        "time.time",
        "time.time_ns",
        "time.monotonic",
        "time.monotonic_ns",
        "time.perf_counter",
        "time.perf_counter_ns",
    }
)
_ENV_CALLS: Final = frozenset({"os.getenv", "os.putenv", "os.unsetenv"})
_PATH_IO_METHODS: Final = frozenset({"read_text", "read_bytes", "write_text", "write_bytes"})


class _HookKind(StrEnum):
    PROPERTY = "property"
    COMPUTED_FIELD = "computed_field"
    VALIDATOR = "validator"
    DUNDER = "dunder"


_BAD_PROPERTY = """\
from datetime import UTC, datetime
from dataclasses import dataclass


@dataclass(frozen=True)
class AccessToken:
    expires_at: datetime

    @property
    def is_expired(self) -> bool:
        return datetime.now(UTC) >= self.expires_at
"""

_GOOD_PROPERTY = """\
from datetime import datetime
from dataclasses import dataclass


@dataclass(frozen=True)
class AccessToken:
    expires_at: datetime

    def is_expired_at(self, now: datetime) -> bool:
        return now >= self.expires_at
"""

_BAD_NAIVE_NOW = """\
from datetime import datetime


def stamp() -> datetime:
    return datetime.now()
"""

_GOOD_AWARE_NOW = """\
from datetime import UTC, datetime


def stamp() -> datetime:
    return datetime.now(UTC)
"""


@final
class NoImpureValueModelOrProperty(Rule):
    id = "no-impure-value-model-or-property"
    code = "SARJ732"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Keep value-model properties, validators, and dunders pure and avoid naive datetime.now().",
        rationale=(
            "Properties, computed fields, validators, and value dunders (`__eq__`, `__hash__`, `__repr__`) are "
            "expected to be pure, deterministic projections of their inputs. Reading the ambient wall clock, "
            "environment variables, filesystem, or PRNG—or mutating `self` inside a property—couples value "
            "semantics to I/O and makes behavior time- and order-dependent. Naive `datetime.now()` and "
            "`datetime.utcnow()` produce offset-less timestamps that fail or drift across time zones."
        ),
        remediation=(
            "Pass timestamps, configuration values, and loaded file contents as explicit arguments or fields "
            "computed at the I/O boundary. Use `datetime.now(UTC)` instead of naive `datetime.now()` or "
            "`datetime.utcnow()`, and move stateful mutations out of properties into explicit methods."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Checks `@property`, `@computed_field`, `@field_validator`, `@model_validator`, and class dunders "
                "`__eq__`, `__hash__`, and `__repr__` for import-resolved clock reads (`datetime.now`, `utcnow`, "
                "`date.today`, `time.time`, `time.monotonic`, `time.perf_counter`), `os.environ`/`os.getenv`, "
                "filesystem reads/writes (`open`, `read_text`, `read_bytes`, `write_text`, `write_bytes`), and "
                "`random.*` calls."
            ),
            (
                "Checks `self.<attr>` writes in `@property`, `@computed_field`, `__eq__`, `__hash__`, and `__repr__`, "
                "exempting `@cached_property` and lazy slot-backed memoization (`if self._attr is None: self._attr = ...`). "
                "Field normalization writes in `@model_validator` are left to `SARJ401` on frozen models."
            ),
            "Also reports naive `datetime.now()` (no positional argument and no `tz=` keyword) and `datetime.utcnow()` anywhere in non-test production code.",
            "Effects hidden inside helper functions called from hooks are not followed. Tests, test support, and generated files are excluded.",
        ),
        examples={
            "clock-in-property": RuleExample(
                scenario="impure-property",
                title="A property reads the ambient wall clock",
                outcome=ExampleOutcome.MATCH,
                files={"app/token.py": _BAD_PROPERTY},
                focus_path="app/token.py",
                expected_count=1,
                public=True,
            ),
            "explicit-clock-parameter": RuleExample(
                scenario="impure-property",
                title="A method accepts the reference timestamp explicitly",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/token.py": _GOOD_PROPERTY},
                focus_path="app/token.py",
                expected_count=0,
                public=True,
            ),
            "naive-datetime-now": RuleExample(
                scenario="naive-now",
                title="Naive datetime.now() drops timezone awareness",
                outcome=ExampleOutcome.MATCH,
                files={"app/clock.py": _BAD_NAIVE_NOW},
                focus_path="app/clock.py",
                expected_count=1,
                public=True,
            ),
            "aware-datetime-now": RuleExample(
                scenario="naive-now",
                title="Explicit UTC timezone keeps timestamps aware",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/clock.py": _GOOD_AWARE_NOW},
                focus_path="app/clock.py",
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
        ):
            return []
        diagnostics: list[Diagnostic] = []
        reported: set[tuple[int, int]] = set()
        self._collect_hook_findings(context, diagnostics, reported)
        self._collect_naive_datetime_findings(context, diagnostics, reported)
        return sorted(diagnostics, key=lambda item: (item.line, item.col))

    def _collect_hook_findings(
        self, context: PythonFileContext, diagnostics: list[Diagnostic], reported: set[tuple[int, int]]
    ) -> None:
        for fn in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef):
            if (hook_kind := _pure_hook_kind(fn, context)) is None:
                continue
            for node, reason in _hook_impurities(fn, hook_kind, context):
                self._record(context, node, reason, diagnostics, reported)

    def _collect_naive_datetime_findings(
        self, context: PythonFileContext, diagnostics: list[Diagnostic], reported: set[tuple[int, int]]
    ) -> None:
        if "now" not in context.symbol_source and "utcnow" not in context.symbol_source:
            return
        for call in context.nodes(ast.Call):
            if (reason := _naive_datetime_reason(call, context)) is not None:
                self._record(context, call, reason, diagnostics, reported)

    def _record(
        self,
        context: PythonFileContext,
        node: ast.expr,
        reason: str,
        diagnostics: list[Diagnostic],
        reported: set[tuple[int, int]],
    ) -> None:
        key = (node.lineno, node.col_offset)
        if key in reported or context.suppressions.is_suppressed(node.lineno, self.code):
            return
        reported.add(key)
        diagnostics.append(
            Diagnostic(
                path=context.path,
                line=node.lineno,
                col=node.col_offset + 1,
                code=self.code,
                severity=Severity.WARNING,
                message=reason,
            )
        )


def _pure_hook_kind(fn: ast.FunctionDef | ast.AsyncFunctionDef, context: PythonFileContext) -> _HookKind | None:
    if any(
        context.module_imports.resolves(
            decorator.func if isinstance(decorator, ast.Call) else decorator,
            sources=_CACHED_PROPERTY_SOURCES,
            symbol="cached_property",
        )
        for decorator in fn.decorator_list
    ):
        return None
    for decorator in fn.decorator_list:
        target = decorator.func if isinstance(decorator, ast.Call) else decorator
        if (
            isinstance(target, ast.Name)
            and target.id == "property"
            and context.imports.builtin_is_unshadowed("property")
        ):
            return _HookKind.PROPERTY
        if context.module_imports.resolves(target, sources=_COMPUTED_FIELD_SOURCES, symbol="computed_field"):
            return _HookKind.COMPUTED_FIELD
        if context.module_imports.resolved_symbol(target, sources=_VALIDATOR_SOURCES) in _VALIDATOR_SYMBOLS:
            return _HookKind.VALIDATOR
    if fn.name in _PURE_DUNDERS and isinstance(context.parents.get(fn), ast.ClassDef):
        return _HookKind.DUNDER
    return None


def _hook_impurities(
    fn: ast.FunctionDef | ast.AsyncFunctionDef, hook_kind: _HookKind, context: PythonFileContext
) -> Iterator[tuple[ast.expr, str]]:
    label = {
        _HookKind.PROPERTY: f"@property `{fn.name}`",
        _HookKind.COMPUTED_FIELD: f"@computed_field `{fn.name}`",
        _HookKind.VALIDATOR: f"validator `{fn.name}`",
        _HookKind.DUNDER: f"`{fn.name}`",
    }[hook_kind]
    check_self_mutation = hook_kind is not _HookKind.VALIDATOR
    for node in _walk_function_body(fn):
        if isinstance(node, ast.Call):
            effect = _impure_call_effect(node, context)
            if effect is not None:
                yield (
                    node,
                    (
                        f"{label} performs impure {effect} (`{ast.unparse(node.func)}`); "
                        "pass the value explicitly from the I/O boundary instead."
                    ),
                )
        elif isinstance(node, ast.Attribute) and context.module_imports.resolved_qualified_name(node) == "os.environ":
            yield (
                node,
                (
                    f"{label} accesses ambient process environment (`os.environ`); "
                    "inject configuration explicitly instead."
                ),
            )
        elif check_self_mutation:
            mutated = _self_mutation_target(node, fn, context)
            if mutated is not None:
                yield (
                    mutated,
                    (
                        f"{label} mutates `self.{mutated.attr}`; keep properties and value dunders side-effect free "
                        "(or use `@functools.cached_property` for memoization)."
                    ),
                )


def _walk_function_body(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> Iterator[ast.AST]:
    pending: list[ast.AST] = list(reversed(fn.body))
    while pending:
        node = pending.pop()
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            continue
        yield node
        pending.extend(reversed(tuple(ast.iter_child_nodes(node))))


def _impure_call_effect(call: ast.Call, context: PythonFileContext) -> str | None:
    func = call.func
    if isinstance(func, ast.Attribute):
        if func.attr in _CLOCK_DATETIME_METHODS and context.module_imports.resolved_qualified_name(func.value) in {
            "datetime.datetime",
            "datetime.date",
        }:
            return "wall-clock read"
        if func.attr in _PATH_IO_METHODS:
            return "filesystem I/O"
    qualified = context.module_imports.resolved_qualified_name(func)
    if qualified in _CLOCK_TIME_FUNCTIONS:
        return "ambient clock read"
    if qualified in _ENV_CALLS:
        return "environment access"
    if qualified is not None and qualified.startswith("random."):
        return "ambient PRNG read"
    if isinstance(func, ast.Name) and func.id == "open" and context.imports.builtin_is_unshadowed("open"):
        return "filesystem I/O"
    return None


def _self_mutation_target(
    node: ast.AST, fn: ast.FunctionDef | ast.AsyncFunctionDef, context: PythonFileContext
) -> ast.Attribute | None:
    targets: list[ast.expr]
    match node:
        case ast.Assign(targets=assigned):
            targets = assigned
        case ast.AnnAssign(target=target, value=ast.expr()):
            targets = [target]
        case ast.AugAssign(target=target):
            targets = [target]
        case ast.Delete(targets=deleted):
            targets = deleted
        case _:
            return None
    positional = [*fn.args.posonlyargs, *fn.args.args]
    receiver = positional[0].arg if positional else "self"
    for target in targets:
        if (
            isinstance(target, ast.Attribute)
            and isinstance(target.value, ast.Name)
            and target.value.id == receiver
            and not _is_lazy_memoization(node, target, receiver, context)
        ):
            return target
    return None


def _is_lazy_memoization(statement: ast.AST, target: ast.Attribute, receiver: str, context: PythonFileContext) -> bool:
    if not isinstance(statement, ast.Assign) or not target.attr.startswith("_"):
        return False
    parent = context.parents.get(statement)
    if not isinstance(parent, ast.If) or statement not in parent.body:
        return False
    match parent.test:
        case ast.Compare(
            left=ast.Attribute(value=ast.Name(id=lhs_receiver), attr=lhs_attr),
            ops=[ast.Is()],
            comparators=[ast.Constant(value=None)],
        ):
            return lhs_receiver == receiver and lhs_attr == target.attr
        case _:
            return False


def _naive_datetime_reason(call: ast.Call, context: PythonFileContext) -> str | None:
    func = call.func
    if not isinstance(func, ast.Attribute):
        return None
    if not context.module_imports.resolves(func.value, sources=_DATETIME_SOURCES, symbol="datetime"):
        return None
    if func.attr == "utcnow":
        return "`datetime.utcnow()` returns a deprecated naive timestamp; use `datetime.now(UTC)` instead."
    if func.attr == "now" and not call.args and not any(kw.arg in {"tz", None} for kw in call.keywords):
        return "`datetime.now()` without a timezone returns a naive timestamp; pass `UTC` (e.g. `datetime.now(UTC)`)."
    return None
