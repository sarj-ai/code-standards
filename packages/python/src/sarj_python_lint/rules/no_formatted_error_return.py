from __future__ import annotations

import ast
from collections.abc import Mapping, Sequence, Set as AbstractSet
from enum import Enum, auto
import re
from string import Formatter
from typing import TYPE_CHECKING, final, override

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
from sarj_python_lint.rules._annotation_semantics import union_members
from sarj_python_lint.rules._ast_index import children as child_nodes
from sarj_python_lint.rules._inherited_contract import inherited_contract
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path
from sarj_python_lint.rules._store_writes import own_nodes


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._store_writes import Function


_FAILURE_WORDS = frozenset({"error", "failure", "fault", "issue", "mismatch", "problem", "reason", "violation"})
_FAILURE_NAMES = _FAILURE_WORDS | {f"{word}s" for word in _FAILURE_WORDS - {"mismatch"}} | {"mismatches"}
_ERROR_KEYWORDS = _FAILURE_NAMES | {"detail"}
_STRING_CONTAINERS = frozenset({"Iterable", "Iterator", "Sequence", "Generator", "List", "Set", "FrozenSet", "Tuple"})
_VALUE_WRAPPERS = frozenset({"frozenset", "list", "set", "sorted", "tuple"})
_PERCENT_FIELD = re.compile(r"%(?:\([^)]+\))?[#0 +\-]*\d*(?:\.\d+)?[diouxXeEfFgGcrsa]")
_BAD = """def over_budget(durations: dict[str, float], ceilings: dict[str, float], default: float) -> list[str]:
    violations: list[str] = []
    for node_id, seconds in sorted(durations.items()):
        ceiling = ceilings.get(node_id, default)
        if seconds > ceiling:
            violations.append(f"{node_id}: {seconds:.2f}s exceeds {ceiling:.2f}s")
        elif seconds > ceiling * 0.8:
            print(f"::warning::{node_id} is approaching its duration ceiling")
    return violations


def check_budget(durations: dict[str, float], ceilings: dict[str, float], default: float) -> int:
    violations = over_budget(durations, ceilings, default)
    for violation in violations:
        print(f"::error::{violation}")
    return 1 if violations else 0
"""
_GOOD = """from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True, slots=True)
class BudgetFinding:
    node_id: str
    seconds: float
    ceiling: float
    kind: Literal["over_budget", "near_ceiling"]


def over_budget(durations: dict[str, float], ceilings: dict[str, float], default: float) -> list[BudgetFinding]:
    findings: list[BudgetFinding] = []
    for node_id, seconds in sorted(durations.items()):
        ceiling = ceilings.get(node_id, default)
        if seconds > ceiling:
            findings.append(BudgetFinding(node_id, seconds, ceiling, "over_budget"))
        elif seconds > ceiling * 0.8:
            findings.append(BudgetFinding(node_id, seconds, ceiling, "near_ceiling"))
    return findings


def check_budget(durations: dict[str, float], ceilings: dict[str, float], default: float) -> int:
    exceeded = False
    for finding in over_budget(durations, ceilings, default):
        level = "error" if finding.kind == "over_budget" else "warning"
        exceeded |= finding.kind == "over_budget"
        print(f"::{level}::{finding.node_id}: {finding.seconds:.2f}s (ceiling {finding.ceiling:.2f}s)")
    return 1 if exceeded else 0
"""


class _FailureUse(Enum):
    PRESENT = auto()
    ABSENT = auto()


@final
class NoFormattedErrorReturn(Rule):
    id = "no-formatted-error-return"
    code = "SARJ787"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Return failure records instead of rendered failure text.",
        rationale=(
            "A formatted failure string discards the values that explain the failure. Callers need those "
            "values to classify findings, choose wording, or render the same outcome in another format."
        ),
        remediation=(
            "Return a frozen record with a Literal or enum kind and the interpolated values as fields. "
            "Render the record with __str__ or a formatter where the caller prints, logs, or raises it."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Checks nullable strings and homogeneous string collections. Requires runtime interpolation in a "
                "returned, yielded or accumulated value plus a failure name or an observed same-module failure consumer."
            ),
            (
                "Fixed text, inherited and decorated contracts, nested functions, tests and callers that fail on "
                "absence abstain. Function aliases and dynamic or cross-module callers are outside the analysis."
            ),
            "A result record changes the caller's contract, so migration is manual.",
        ),
        examples={
            "rendered-budget-violations": RuleExample(
                title="String violations lose durations and ceilings",
                outcome=ExampleOutcome.MATCH,
                files={"app/check_test_duration_budget.py": _BAD},
                focus_path="app/check_test_duration_budget.py",
                expected_count=1,
                public=True,
            ),
            "structured-budget-findings": RuleExample(
                title="Structured budget findings leave rendering to the command",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/check_test_duration_budget.py": _GOOD},
                focus_path="app/check_test_duration_budget.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        signals = context.symbol_source
        if "->" not in signals or "str" not in signals:
            return []
        if (
            context.generated
            or context.tree is None
            or is_test_path(context.path)
            or is_test_support_path(context.path)
        ):
            return []
        facts = AnnotationOrigins(context)
        if facts.provenance.wildcard or facts.provenance.dynamic_namespace:
            return []
        candidates = _rendered_returns(facts)
        if not candidates:
            return []
        uses = _failure_consumers(facts, candidates)
        return [
            Diagnostic(
                context.path,
                function.lineno,
                function.col_offset + 1,
                self.code,
                f"`{function.name}` returns rendered failure text. Return a frozen record with the "
                "interpolated values and a Literal or enum kind, then format it at the consumer.",
                severity=Severity.ERROR,
            )
            for function, named in candidates.items()
            if _FailureUse.ABSENT not in uses.get(function, ())
            and (named or _FailureUse.PRESENT in uses.get(function, ()))
            and not context.suppressions.is_suppressed(function.lineno, self.code)
        ]


def _rendered_returns(facts: AnnotationOrigins) -> dict[Function, bool]:
    candidates: dict[Function, bool] = {}
    for function in facts.context.nodes(ast.FunctionDef, ast.AsyncFunctionDef):
        if not _eligible_producer(function, facts):
            continue
        nodes = list(own_nodes(function))
        results = _returned_values(nodes)
        names = _result_names(results, function, facts)
        if _contains_rendering([*results, *_accumulated_values(nodes, names)], function, facts):
            candidates[function] = _failure_name(function.name) or any(_failure_name(name) for name in names)
    return candidates


def _eligible_producer(function: Function, facts: AnnotationOrigins) -> bool:
    owner = facts.context.parents.get(function)
    return (
        isinstance(owner, ast.Module | ast.ClassDef)
        and not inherited_contract(owner)
        and not function.name.startswith("__")
        and not function.decorator_list
        and function.returns is not None
        and _string_result(function.returns, facts)
    )


def _string_result(annotation: ast.expr, facts: AnnotationOrigins) -> bool:
    if (resolved := facts.resolve_annotation(annotation)) is None:
        return False
    parsed = resolved.expression
    match union_members(parsed, facts.context.imports):
        case [ast.Constant(value=None), item] | [item, ast.Constant(value=None)]:
            return facts.builtin(item, "str", resolved.at)
        case _:
            pass
    if not isinstance(parsed, ast.Subscript):
        return False
    name = _container_name(parsed.value, resolved.at, facts)
    return name is not None and _string_elements(name, parsed.slice, resolved.at, facts)


def _container_name(node: ast.expr, at: ast.expr, facts: AnnotationOrigins) -> str | None:
    if isinstance(node, ast.Name) and node.id in _VALUE_WRAPPERS - {"sorted"} and facts.builtin(node, node.id, at):
        return node.id
    if (qualified := facts.qualified(node, at)) is None:
        return None
    module, _, name = qualified.rpartition(".")
    return name.lower() if module in {"typing", "collections.abc"} and name in _STRING_CONTAINERS else None


def _string_elements(name: str, annotation: ast.expr, at: ast.expr, facts: AnnotationOrigins) -> bool:
    match annotation:
        case ast.Tuple(elts=[element, ast.Constant(value=value)]) if name == "tuple" and value is Ellipsis:
            return facts.builtin(element, "str", at)
        case ast.Tuple(elts=[element, _, _]) if name == "generator":
            return facts.builtin(element, "str", at)
        case _:
            return name != "tuple" and facts.builtin(annotation, "str", at)


def _returned_values(nodes: Sequence[ast.AST]) -> list[ast.expr]:
    values: list[ast.expr] = []
    for node in nodes:
        match node:
            case (
                ast.Return(value=ast.expr() as value)
                | ast.Yield(value=ast.expr() as value)
                | ast.YieldFrom(value=value)
            ):
                values.append(value)
            case _:
                pass
    return values


def _result_names(values: Sequence[ast.expr], function: Function, facts: AnnotationOrigins) -> set[str]:
    pending = list(values)
    names: set[str] = set()
    while pending:
        value = pending.pop()
        if isinstance(value, ast.Name) and facts.provenance.scope(value) is function and value.id not in names:
            names.add(value.id)
            pending.extend(_bound_values(value, function, facts))
        elif isinstance(value, ast.Call) and _collection_wrapper(value, facts):
            pending.extend(value.args[:1])
        elif isinstance(value, ast.IfExp):
            pending.extend((value.body, value.orelse))
    return names


def _bound_values(node: ast.Name, function: Function, facts: AnnotationOrigins) -> list[ast.expr]:
    values: list[ast.expr] = []
    if facts.provenance.scope(node) is not function or node.id in facts.provenance.external_bindings:
        return values
    for binding in facts.provenance.bindings.get(function, {}).get(node.id, ()):
        if not isinstance(binding, ast.Name):
            continue
        match facts.context.parents.get(binding):
            case (
                ast.Assign(targets=[ast.Name()], value=value)
                | ast.AnnAssign(value=ast.expr() as value)
                | ast.NamedExpr(value=value)
            ):
                values.append(value)
            case _:
                pass
    return values


def _accumulated_values(nodes: Sequence[ast.AST], names: AbstractSet[str]) -> list[ast.expr]:
    values: list[ast.expr] = []
    for node in nodes:
        match node:
            case ast.Call(
                func=ast.Attribute(value=ast.Name(id=name), attr="append" | "add" | "extend"), args=[value], keywords=[]
            ) if name in names:
                values.append(value)
            case ast.AugAssign(target=ast.Name(id=name), op=ast.Add() | ast.BitOr(), value=value) if name in names:
                values.append(value)
            case _:
                pass
    return values


def _contains_rendering(values: list[ast.expr], function: Function, facts: AnnotationOrigins) -> bool:
    seen: set[ast.expr] = set()
    while values:
        value = values.pop()
        if value in seen:
            continue
        seen.add(value)
        if _runtime_rendering(value, facts):
            return True
        values.extend(_result_parts(value, function, facts))
    return False


def _result_parts(value: ast.expr, function: Function, facts: AnnotationOrigins) -> list[ast.expr]:
    match value:
        case ast.Name():
            return _bound_values(value, function, facts)
        case ast.List(elts=items) | ast.Set(elts=items) | ast.Tuple(elts=items):
            return items
        case ast.ListComp(elt=inner) | ast.SetComp(elt=inner) | ast.GeneratorExp(elt=inner) | ast.Starred(value=inner):
            return [inner]
        case ast.IfExp(body=body, orelse=orelse) | ast.BinOp(left=body, op=ast.Add() | ast.BitOr(), right=orelse):
            return [body, orelse]
        case ast.Call() if _collection_wrapper(value, facts):
            return value.args[:1]
        case _:
            return []


def _collection_wrapper(call: ast.Call, facts: AnnotationOrigins) -> bool:
    return (
        isinstance(call.func, ast.Name)
        and call.func.id in _VALUE_WRAPPERS
        and facts.builtin(call.func, call.func.id, call)
    )


def _runtime_rendering(value: ast.expr, facts: AnnotationOrigins) -> bool:
    match value:
        case ast.JoinedStr(values=segments):
            return any(
                isinstance(segment, ast.FormattedValue)
                and (
                    _runtime_value(segment.value, facts)
                    or (
                        isinstance(segment.format_spec, ast.JoinedStr)
                        and _runtime_rendering(segment.format_spec, facts)
                    )
                )
                for segment in segments
            )
        case ast.Call(func=ast.Attribute(value=ast.Constant(value=str() as template), attr="format")):
            return any(_runtime_value(argument, facts) for argument in _format_values(template, value))
        case ast.BinOp(left=ast.Constant(value=str() as template), op=ast.Mod(), right=argument):
            return _PERCENT_FIELD.search(template.replace("%%", "")) is not None and _runtime_value(argument, facts)
        case _:
            return False


def _format_values(template: str, call: ast.Call) -> list[ast.expr]:
    try:
        fields = [field for _, field, _, _ in Formatter().parse(template) if field is not None]
    except ValueError:
        return []
    values: list[ast.expr] = []
    automatic = 0
    arguments = {str(index): arg for index, arg in enumerate(call.args)}
    arguments.update({item.arg: item.value for item in call.keywords if item.arg is not None})
    for field in fields:
        key = field.partition(".")[0].partition("[")[0]
        if not key:
            key = str(automatic)
            automatic += 1
        if (value := arguments.get(key)) is not None:
            values.append(value)
    return values


def _runtime_value(value: ast.expr, facts: AnnotationOrigins) -> bool:
    match value:
        case ast.Name():
            return not _literal_binding(value, facts)
        case ast.Attribute():
            return True
        case ast.Call():
            if not (_collection_wrapper(value, facts) or _literal_join(value)):
                return True
            return any(_runtime_value(arg, facts) for arg in (*value.args, *(entry.value for entry in value.keywords)))
        case _:
            return any(_runtime_value(node, facts) for node in child_nodes(value) if isinstance(node, ast.expr))


def _literal_join(call: ast.Call) -> bool:
    match call.func:
        case ast.Attribute(value=ast.Constant(value=str()), attr="join"):
            return True
        case _:
            return False


def _literal_binding(node: ast.Name, facts: AnnotationOrigins) -> bool:
    binding = facts.binding(node.id, node)
    if not isinstance(binding, ast.Name):
        return False
    match facts.context.parents.get(binding):
        case ast.Assign(value=ast.Constant()) | ast.AnnAssign(value=ast.Constant()):
            return True
        case ast.AnnAssign() as assignment if isinstance(facts.context.parents.get(assignment), ast.Module):
            return _fixed_final(assignment, facts)
        case _:
            return False


def _fixed_final(assignment: ast.AnnAssign, facts: AnnotationOrigins) -> bool:
    annotation = assignment.annotation
    wrapper = annotation.value if isinstance(annotation, ast.Subscript) else annotation
    if facts.qualified(wrapper, annotation) not in {"typing.Final", "typing_extensions.Final"}:
        return False
    value = assignment.value
    if isinstance(value, ast.Call) and len(value.args) == 1 and not value.keywords:
        if not facts.builtin(value.func, "frozenset", value):
            return False
        value = value.args[0]
    return isinstance(value, ast.List | ast.Set | ast.Tuple) and all(
        isinstance(element, ast.Constant)
        or (isinstance(element, ast.Attribute) and facts.qualified(element.value, element) is not None)
        for element in value.elts
    )


def _failure_name(name: str) -> bool:
    return not _FAILURE_NAMES.isdisjoint(name.lower().split("_"))


def _failure_consumers(
    facts: AnnotationOrigins, candidates: Mapping[Function, bool]
) -> dict[Function, set[_FailureUse]]:
    uses: dict[Function, set[_FailureUse]] = {}
    for call in facts.context.nodes(ast.Call):
        if not isinstance(call.func, ast.Name):
            continue
        producer = facts.binding(call.func.id, call)
        if isinstance(producer, ast.FunctionDef | ast.AsyncFunctionDef) and producer in candidates:
            uses.setdefault(producer, set()).update(_call_consumption(call, facts))
    return uses


def _call_consumption(call: ast.Call, facts: AnnotationOrigins) -> set[_FailureUse]:
    parents = facts.context.parents
    parent = parents.get(call)
    value = parent if isinstance(parent, ast.Await) else call
    parent = parents.get(value)
    subjects: list[ast.expr] = [value]
    match parent:
        case ast.Assign(targets=[ast.Name() as target]) | ast.AnnAssign(target=ast.Name() as target):
            subjects.extend(facts.provenance.binding_reads(target.id, target))
        case ast.NamedExpr():
            subjects.append(parent)
        case _:
            pass
    return {use for subject in subjects if (use := _consumption(subject, facts)) is not None}


def _consumption(value: ast.expr, facts: AnnotationOrigins) -> _FailureUse | None:
    parents = facts.context.parents
    parent = parents.get(value)
    match parent:
        case ast.Raise():
            return _FailureUse.PRESENT
        case ast.keyword(arg=str() as name) if name in _ERROR_KEYWORDS:
            return _FailureUse.PRESENT
        case ast.Call(func=ast.Name(id=name)) if name.endswith(("Error", "Exception")) and isinstance(
            parents.get(parent), ast.Raise
        ):
            return _FailureUse.PRESENT
        case _:
            return _guard_consumption(value, facts)


def _guard_consumption(value: ast.expr, facts: AnnotationOrigins) -> _FailureUse | None:
    parents = facts.context.parents
    condition = parents.get(value)
    present = True
    match condition:
        case ast.UnaryOp(op=ast.Not()):
            present = False
        case ast.Compare(
            left=left, ops=[ast.Is() | ast.IsNot() as operator], comparators=[ast.Constant(value=None)]
        ) if left is value:
            present = isinstance(operator, ast.IsNot)
        case _:
            condition = value
    statement = parents.get(condition)
    if not isinstance(statement, ast.If) or statement.test is not condition:
        return None
    positive, negative = (statement.body, statement.orelse) if present else (statement.orelse, statement.body)
    if any(_failure_exit(item, facts) for item in negative):
        return _FailureUse.ABSENT
    return _FailureUse.PRESENT if any(_failure_exit(item, facts) for item in positive) else None


def _failure_exit(statement: ast.stmt, facts: AnnotationOrigins) -> bool:
    match statement:
        case ast.Raise():
            return True
        case ast.Return(value=ast.Constant(value=value)):
            return type(value) is int and value != 0
        case ast.Expr(value=ast.Call(func=callee)):
            return facts.qualified(callee, statement) == "sys.exit"
        case _:
            return False
