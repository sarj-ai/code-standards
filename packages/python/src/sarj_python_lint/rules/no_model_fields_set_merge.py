from __future__ import annotations

import ast
from dataclasses import dataclass
import re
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
from sarj_python_lint.rules._ast_index import statement_blocks
from sarj_python_lint.rules._sql import strip_sql_noise
from sarj_python_lint.rules._store_writes import Function, own_nodes
from sarj_python_lint.rules._suite_flow import statement_dominates


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence

    from sarj_python_lint._file_context import PythonFileContext


_EXAMPLE_PATH = "app/scenario_config.py"
_BAD = """\
from __future__ import annotations

from pydantic import BaseModel


class ScenarioConfig(BaseModel):
    calling_window_id: str | None = None

    def preserve_calling_window_if_omitted(self, stored: ScenarioConfig | None) -> None:
        if "calling_window_id" not in self.model_fields_set:
            self.calling_window_id = stored.calling_window_id if stored is not None else None
"""
_GOOD = """\
from pydantic import BaseModel


class ScenarioConfig(BaseModel):
    calling_window_id: str | None = None


class ScenarioConfigPatch(BaseModel):
    calling_window_id: str | None = None


def apply_patch(patch: ScenarioConfigPatch, stored: ScenarioConfig | None) -> ScenarioConfig:
    current = stored if stored is not None else ScenarioConfig()
    return current.model_copy(update=patch.model_dump(exclude_unset=True))
"""
_BODY_IMPORTS = frozenset({"fastapi", "fastapi.param_functions"})
_SQL_IMPORTS = frozenset({"psycopg.sql"})
_POSITIONAL_PLACEHOLDER = re.compile(r"%%|%s")
_SQL_FALLBACK = re.compile(
    r"\b(?P<field>[a-z_][a-z_0-9]*)\s*=\s*CASE\s+WHEN\s+(?P<flag>%s)\s+THEN\s+%s"
    r"(?:(?!\bEND\b).)*?\bELSE\s+(?P=field)\s+END\b",
    re.IGNORECASE | re.DOTALL,
)


@final
@dataclass(frozen=True, slots=True)
class _Field:
    receiver: ast.expr
    name: str

    def is_incoming(self, node: ast.AST) -> bool:
        return isinstance(node, ast.Attribute) and node.attr == self.name and ast.compare(node.value, self.receiver)


@final
class NoModelFieldsSetMerge(Rule):
    id = "no-model-fields-set-merge"
    code = "SARJ783"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Use a typed patch for field-by-field Pydantic updates.",
        rationale=(
            "String membership in `model_fields_set` hides the distinction between an omitted field and a supplied "
            "value from the type checker and from field renames."
        ),
        remediation=(
            "Declare a patch with an explicit unset sentinel for fields that need individual handling, or apply a "
            "separate patch model with `model_copy(update=patch.model_dump(exclude_unset=True))`."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Requires a literal field name or a name bound to a string literal, plus a matching conditional update "
                "or fallback. The Pydantic-specific attribute serves as the model signal for imported and local models."
            ),
            "Follows one local Boolean flag and positional SQL UPDATE CASE fallbacks with a matching field parameter.",
            "Ignores generic iteration, assertions, and Annotated FastAPI JSON Merge Patch body parameters.",
        ),
        examples={
            "scenario-field-preserved-by-membership": RuleExample(
                title="A scenario update preserves a calling window by testing field presence",
                outcome=ExampleOutcome.MATCH,
                files={_EXAMPLE_PATH: _BAD},
                focus_path=_EXAMPLE_PATH,
                expected_count=1,
                public=True,
            ),
            "scenario-field-carried-by-patch": RuleExample(
                title="A scenario patch carries the caller's fields",
                outcome=ExampleOutcome.NO_MATCH,
                files={_EXAMPLE_PATH: _GOOD},
                focus_path=_EXAMPLE_PATH,
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if "model_fields_set" not in context.symbol_source or context.generated or context.tree is None:
            return []
        return [
            diagnostic
            for function in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef)
            if (matches := _function_matches(function, context))
            and (diagnostic := _diagnostic(context, matches)) is not None
        ]


def _diagnostic(context: PythonFileContext, matches: Mapping[ast.Compare, str]) -> Diagnostic | None:
    if (first := min(matches, key=lambda node: (node.lineno, node.col_offset), default=None)) is None:
        return None
    fields = ", ".join(f"`{name}`" for name in sorted(set(matches.values())))
    return Diagnostic(
        context.path,
        first.lineno,
        first.col_offset + 1,
        NoModelFieldsSetMerge.code,
        f"Use a typed patch to merge {fields}. Apply only supplied fields or give the patch fields an explicit unset state.",
        severity=Severity.ERROR,
    )


def _function_matches(function: Function, context: PythonFileContext) -> dict[ast.Compare, str]:
    aliases = _field_set_aliases(function)
    matches: dict[ast.Compare, str] = {}
    for comparison in own_nodes(function):
        if (
            not isinstance(comparison, ast.Compare)
            or (field := _field(comparison, aliases, context)) is None
            or _merge_patch_body(field.receiver, context)
        ):
            continue
        if any(_selects_update(use, field, function, context) for use in _uses(comparison, context)):
            matches[comparison] = field.name
    return matches


def _field_set_aliases(function: Function) -> frozenset[str]:
    aliases: set[str] = set()
    for statement in function.body:
        match statement:
            case (
                ast.Assign(targets=[ast.Name() as target], value=value)
                | ast.AnnAssign(target=ast.Name() as target, value=value)
            ) if isinstance(value, ast.Attribute) and value.attr == "model_fields_set":
                aliases.add(target.id)
            case _:
                continue
    return frozenset(aliases)


def _field(comparison: ast.Compare, aliases: frozenset[str], context: PythonFileContext) -> _Field | None:
    match comparison:
        case ast.Compare(left=left, ops=[ast.In() | ast.NotIn()], comparators=[right]):
            receiver = _field_set_receiver(right, aliases, context)
            if receiver is not None:
                value = _literal_binding(left, context) if isinstance(left, ast.Name) else left
                if isinstance(value, ast.Constant) and isinstance(value.value, str):
                    return _Field(receiver, value.value)
            return None
        case _:
            return None


def _field_set_receiver(node: ast.expr, aliases: frozenset[str], context: PythonFileContext) -> ast.expr | None:
    match node:
        case ast.Attribute(value=(ast.Name() | ast.Attribute()) as receiver, attr="model_fields_set"):
            return receiver
        case ast.Name(id=name) if name in aliases:
            match _literal_binding(node, context):
                case ast.Attribute(value=ast.Name() as receiver, attr="model_fields_set"):
                    provenance = context.static_resource_provenance
                    if (
                        receiver.id not in provenance.external_bindings
                        and isinstance(provenance.runtime_binding(receiver.id, receiver), ast.arg)
                        and provenance.scope(receiver) is provenance.scope(node)
                    ):
                        return receiver
                    return None
                case _:
                    return None
        case _:
            return None


def _literal_binding(node: ast.Name, context: PythonFileContext) -> ast.expr | None:
    provenance = context.static_resource_provenance
    binding = provenance.runtime_binding(node.id, node)
    if node.id in provenance.external_bindings or not isinstance(binding, ast.Name):
        return None
    return provenance.assignment_value(binding, node)


def _merge_patch_body(receiver: ast.expr, context: PythonFileContext) -> bool:
    if "application/merge-patch+json" not in context.source or not isinstance(receiver, ast.Name):
        return False
    binding = context.static_resource_provenance.runtime_binding(receiver.id, receiver)
    if not isinstance(binding, ast.arg):
        return False
    parts = context.fastapi.annotated_parts(binding.annotation)
    return parts is not None and any(_merge_patch_marker(marker, context) for marker in parts.metadata)


def _merge_patch_marker(marker: ast.expr, context: PythonFileContext) -> bool:
    return (
        isinstance(marker, ast.Call)
        and context.module_imports.resolves(marker.func, sources=_BODY_IMPORTS, symbol="Body")
        and any(
            keyword.arg == "media_type"
            and isinstance(keyword.value, ast.Constant)
            and keyword.value.value == "application/merge-patch+json"
            for keyword in marker.keywords
        )
    )


def _uses(comparison: ast.Compare, context: PythonFileContext) -> Iterator[ast.expr]:
    value = _boolean_root(comparison, context)
    yield value
    match context.parents.get(value):
        case (
            ast.Assign(targets=[ast.Name() as target], value=assigned)
            | ast.AnnAssign(target=ast.Name() as target, value=assigned)
        ) if value is assigned:
            assignment = context.parents[target]
            if not isinstance(assignment, ast.Assign | ast.AnnAssign):
                return
            provenance = context.static_resource_provenance
            if target.id in provenance.external_bindings:
                return
            for read in provenance.binding_reads(target.id, target):
                if statement_dominates(assignment, read, context.parents):
                    yield _boolean_root(read, context)
        case _:
            return


def _boolean_root(node: ast.expr, context: PythonFileContext) -> ast.expr:
    while isinstance(parent := context.parents.get(node), ast.BoolOp) or (
        isinstance(parent, ast.UnaryOp) and isinstance(parent.op, ast.Not)
    ):
        node = parent
    return node


def _selects_update(value: ast.expr, field: _Field, function: Function, context: PythonFileContext) -> bool:
    match context.parents.get(value):
        case ast.IfExp(test=test, body=body, orelse=orelse) if test is value:
            return _chooses_value(body, orelse, field)
        case ast.If(test=test) as branch if test is value:
            return _branch_update(branch, field, function)
        case ast.Tuple() | ast.List() as parameters:
            call = context.parents.get(parameters)
            return isinstance(call, ast.Call) and _sql_update(call, parameters, value, field, context)
        case _:
            return False


def _chooses_value(body: ast.expr, orelse: ast.expr, field: _Field) -> bool:
    if ast.compare(body, orelse):
        return False
    if field.is_incoming(body) or field.is_incoming(orelse):
        return True
    return (ast.compare(body, field.receiver) and _copies_field(orelse, field)) or (
        ast.compare(orelse, field.receiver) and _copies_field(body, field)
    )


def _copies_field(node: ast.AST, field: _Field) -> bool:
    match node:
        case ast.Call(func=ast.Attribute(value=receiver)) if ast.compare(receiver, field.receiver):
            return any(
                isinstance(key, ast.Constant) and key.value == field.name
                for update in _copy_updates(node)
                for key in update.keys
            )
        case _:
            return False


def _copy_updates(node: ast.expr) -> Iterator[ast.Dict]:
    match node:
        case ast.Call(func=ast.Attribute(attr="model_copy"), keywords=keywords):
            yield from (
                keyword.value for keyword in keywords if keyword.arg == "update" and isinstance(keyword.value, ast.Dict)
            )
        case _:
            return


def _branch_update(branch: ast.If, field: _Field, function: Function) -> bool:
    suite = next((block for block in statement_blocks(function.body) if branch in block), None)
    if not suite:
        return False
    index = suite.index(branch)
    if isinstance(first := branch.body[-1], ast.Return) and first.value is not None:
        alternate = branch.orelse or suite[index + 1 : index + 2]
        if (
            alternate
            and isinstance(second := alternate[0], ast.Return)
            and second.value is not None
            and _chooses_value(first.value, second.value, field)
        ):
            return True
    if len(branch.body) == len(branch.orelse) == 1 and _paired_assignment(branch, field):
        return True
    previous = suite[:index]
    return any(_guarded_write(statement, field, previous, function) for statement in (*branch.body, *branch.orelse))


def _paired_assignment(branch: ast.If, field: _Field) -> bool:
    first, second = _assignment(branch.body[0]), _assignment(branch.orelse[0])
    return (
        first is not None
        and second is not None
        and ast.compare(first[0], second[0])
        and _chooses_value(first[1], second[1], field)
    )


def _assignment(statement: ast.stmt) -> tuple[ast.expr, ast.expr] | None:
    match statement:
        case ast.Assign(targets=[target], value=value) | ast.AnnAssign(target=target, value=ast.expr() as value):
            return target, value
        case ast.AugAssign(target=target, op=ast.BitOr(), value=value):
            return target, value
        case _:
            return None


def _guarded_write(statement: ast.stmt, field: _Field, previous: Sequence[ast.stmt], function: Function) -> bool:
    if isinstance(statement, ast.Return):
        return statement.value is not None and _copies_incoming(statement.value, field)
    if (assignment := _assignment(statement)) is None:
        return False
    target, value = assignment
    if _copies_incoming(value, field):
        return True
    reads_incoming = any(map(field.is_incoming, own_nodes(value)))
    match target:
        case ast.Attribute(attr=name):
            return (field.is_incoming(target) and not reads_incoming) or (name == field.name and reads_incoming)
        case ast.Subscript(value=ast.Attribute()):
            return reads_incoming
        case ast.Subscript(value=ast.Name() as mapping) | (ast.Name() as mapping):
            return (reads_incoming and _used_as_update(mapping, function)) or (
                isinstance(target, ast.Name) and _initialized_from_field(target, previous, field)
            )
        case _:
            return False


def _copies_incoming(value: ast.expr, field: _Field) -> bool:
    return any(field.is_incoming(item) for update in _copy_updates(value) for item in update.values)


def _initialized_from_field(target: ast.Name, previous: Sequence[ast.stmt], field: _Field) -> bool:
    for statement in reversed(previous):
        if (assignment := _assignment(statement)) is not None and ast.compare(target, assignment[0]):
            return field.is_incoming(assignment[1])
    return False


def _used_as_update(mapping: ast.Name, function: Function) -> bool:
    return any(
        _applies_mapping(node, mapping.id)
        for node in own_nodes(function)
        if isinstance(node, ast.Call) and node.lineno > mapping.lineno
    )


def _applies_mapping(call: ast.Call, name: str) -> bool:
    match call.func:
        case ast.Attribute(attr="model_copy"):
            values = [keyword.value for keyword in call.keywords if keyword.arg == "update"]
        case ast.Attribute(attr="model_validate"):
            values = call.args[:1]
        case _:
            return False
    return any(_includes_mapping(value, name) for value in values)


def _includes_mapping(value: ast.expr, name: str) -> bool:
    match value:
        case ast.Name(id=identifier):
            return identifier == name
        case ast.Dict(keys=keys, values=values):
            return any(
                key is None and isinstance(item, ast.Name) and item.id == name
                for key, item in zip(keys, values, strict=True)
            )
        case _:
            return False


def _sql_update(
    call: ast.Call, parameters: ast.Tuple | ast.List, flag: ast.expr, field: _Field, context: PythonFileContext
) -> bool:
    match call:
        case ast.Call(func=ast.Attribute(attr="execute"), args=[query, args]) if args is parameters:
            text = _sql_text(query, context)
        case _:
            return False
    if text is None:
        return False
    index = parameters.elts.index(flag)
    if index + 1 == len(parameters.elts) or not field.is_incoming(parameters.elts[index + 1]):
        return False
    sql = strip_sql_noise(text)
    placeholders = [item.start() for item in _POSITIONAL_PLACEHOLDER.finditer(sql) if item[0] == "%s"]
    return len(placeholders) == len(parameters.elts) and any(
        item["field"].lower() == field.name and item.start("flag") == placeholders[index]
        for item in _SQL_FALLBACK.finditer(sql)
    )


def _sql_text(query: ast.expr, context: PythonFileContext) -> str | None:
    match query:
        case ast.Call(func=ast.Attribute(value=ast.Call() as constructor, attr="format"), args=[]):
            query = constructor
        case _:
            pass
    match query:
        case ast.Constant(value=str() as text):
            return text
        case ast.Call(func=constructor, args=[ast.Constant(value=str() as text)], keywords=[]) if (
            context.module_imports.resolves(constructor, sources=_SQL_IMPORTS, symbol="SQL")
        ):
            return text
        case _:
            return None
