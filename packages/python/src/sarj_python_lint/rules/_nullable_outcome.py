from __future__ import annotations

import ast
from typing import TYPE_CHECKING

from sarj_python_lint.rule_base import Diagnostic, Severity
from sarj_python_lint.rules._annotation_origins import AnnotationOrigins
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._pydantic_field_contract import unique_members


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence, Set as AbstractSet

    from sarj_python_lint._file_context import PythonFileContext


RESULT_SHAPE = (
    "`Success[T] | Failure[E]`: two frozen generic variants with a Literal `kind` discriminator joined by one "
    "`type Result[T, E]` alias"
)
_RECORD_BASES = frozenset(
    {
        "pydantic.BaseModel",
        "pydantic.main.BaseModel",
        "typing.TypedDict",
        "typing_extensions.TypedDict",
        "msgspec.Struct",
        "typing.NamedTuple",
    }
)
_RECORD_DECORATORS = frozenset({"dataclasses.dataclass", "attrs.define", "attrs.frozen", "attr.s", "attr.dataclass"})
_IDENTITY_DECORATORS = frozenset({"typing.final", "typing_extensions.final"})
_OPTIONAL = frozenset({"typing.Optional", "typing_extensions.Optional"})
_UNION = frozenset({"typing.Union", "typing_extensions.Union"})
_WRAPPERS = frozenset(
    {
        "typing.Annotated",
        "typing_extensions.Annotated",
        "typing.Required",
        "typing_extensions.Required",
        "typing.NotRequired",
        "typing_extensions.NotRequired",
        "typing.ReadOnly",
        "typing_extensions.ReadOnly",
    }
)
_METADATA = frozenset({"typing.ClassVar", "typing_extensions.ClassVar", "typing.Final", "typing_extensions.Final"})
_LITERAL = frozenset({"typing.Literal", "typing_extensions.Literal"})
_ERROR_FIELDS = frozenset({"error", "err", "failure", "exception", "error_message", "failure_reason"})
_STATUS_FIELDS = frozenset({"status", "state", "phase", "outcome"})
_SUCCESS_FIELDS = frozenset({"ok", "passed", "success", "succeeded", "is_success", "is_successful"})
_PAYLOAD_FIELDS = frozenset({"value", "data", "payload", "result", "output", "response"})
_SUCCESS_TAGS = frozenset({"ok", "success", "succeeded", "passed", "complete", "completed"})
_ERROR_TAGS = frozenset({"error", "failure", "failed", "rejected"})
_MAX_MEMBERS = 128
_NUMERIC_PRIMITIVES = frozenset({"int", "float", "complex"})
_NUMERIC_DOMAINS = frozenset(
    {
        "decimal.Decimal",
        "fractions.Fraction",
        "pydantic.PositiveFloat",
        "pydantic.NonNegativeFloat",
        "pydantic.NegativeFloat",
        "pydantic.NonPositiveFloat",
        "pydantic.PositiveInt",
        "pydantic.NonNegativeInt",
        "pydantic.NegativeInt",
        "pydantic.NonPositiveInt",
        "pydantic.FiniteFloat",
        "pydantic.StrictFloat",
        "pydantic.StrictInt",
    }
)


def nullable_outcome_diagnostics(context: PythonFileContext, code: str) -> list[Diagnostic]:
    if context.tree is None or context.generated or context.has_wildcard_import:
        return []
    if not any(name in context.symbol_source for name in _ERROR_FIELDS):
        return []
    facts = AnnotationOrigins(context)
    records = _records(context.tree, facts, context)
    fields = {model.name: record_fields(model, facts) for model in records}
    flagged = {
        model.name: first for model in records if (first := nullable_outcome_field(model, fields[model.name], facts))
    }
    migrated = _migration_tags(context.tree)
    findings: list[Diagnostic] = []
    for model in records:
        first = flagged.get(model.name)
        if (
            first is None
            or context.suppressions.is_suppressed(first.lineno, code)
            or _legacy_reader(model, fields[model.name], migrated, flagged.keys() | {model.name}, fields)
        ):
            continue
        findings.append(
            Diagnostic(
                context.path,
                first.lineno,
                first.col_offset + 1,
                code,
                f"{model.name} holds a nullable error beside success, payload or status state; return "
                f"{RESULT_SHAPE}, keeping partial progress as typed context on the failure variant. For a published "
                "or persisted shape, add the discriminator with a default tag and accept the old shape on input "
                "until every reader has migrated.",
                severity=Severity.ERROR,
            )
        )
    return findings


def nullable_outcome_field(
    model: ast.ClassDef, fields: Mapping[str, ast.AnnAssign], facts: AnnotationOrigins
) -> ast.AnnAssign | None:
    errors = [field for name, field in fields.items() if _failure_field(name, field.annotation, facts)]
    if not errors:
        return None
    flags = any(
        (name in _SUCCESS_FIELDS and _boolean(field.annotation, facts))
        or (
            name in _STATUS_FIELDS
            and not nullable_annotation(field.annotation, facts)
            and not _single_literal(field.annotation, facts)
        )
        for name, field in fields.items()
    )
    finite_tag = any(_outcome_tag(field.annotation, facts) for field in fields.values())
    payload = any(
        name in _PAYLOAD_FIELDS and nullable_annotation(field.annotation, facts) for name, field in fields.items()
    )
    named_result = model.name.endswith(("Result", "Outcome")) and len(fields) > len(errors)
    return errors[0] if flags or finite_tag or payload or named_result else None


def _records(tree: ast.Module, facts: AnnotationOrigins, context: PythonFileContext) -> list[ast.ClassDef]:
    classes = [node for node in tree.body if isinstance(node, ast.ClassDef)]
    names = {model.name for model in classes if _record(model, facts)}
    inherited = _single_bases(classes, names)
    while extended := {name for name, base in inherited.items() if base in names and name not in names}:
        names |= extended
    local = {model.name for model in classes}
    names |= _imported_records({name for name, base in inherited.items() if base not in local}, context)
    return [model for model in classes if model.name in names]


def _single_bases(classes: Sequence[ast.ClassDef], records: AbstractSet[str]) -> dict[str, str]:
    return {
        model.name: base.id
        for model in classes
        if model.name not in records
        and not model.decorator_list
        and len(model.bases) == 1
        and isinstance(base := model.bases[0], ast.Name)
    }


def _imported_records(candidates: AbstractSet[str], context: PythonFileContext) -> set[str]:
    project = context.session.project
    unit = project.unit(context.path) if project is not None else None
    if project is None or unit is None:
        return set()
    return {name for name in candidates if project.class_inherits_from(unit, name, _RECORD_BASES)}


def _migration_tags(tree: ast.Module) -> set[tuple[str, str]]:
    hooks = [
        node
        for node in walk_ast(tree)
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
        and any(_migrating(decorator) for decorator in node.decorator_list)
    ]
    return {
        item for hook in hooks for node in walk_ast(hook) if isinstance(node, ast.Dict) for item in _string_items(node)
    }


def _string_items(node: ast.Dict) -> Iterator[tuple[str, str]]:
    for key, value in zip(node.keys, node.values, strict=True):
        match key, value:
            case ast.Constant(value=str() as name), ast.Constant(value=str() as tag):
                yield name, tag
            case _:
                pass


def _migrating(decorator: ast.expr) -> bool:
    return isinstance(decorator, ast.Call) and any(
        keyword.arg == "mode" and isinstance(keyword.value, ast.Constant) and keyword.value.value in {"before", "wrap"}
        for keyword in decorator.keywords
    )


def _legacy_reader(
    model: ast.ClassDef,
    fields: Mapping[str, ast.AnnAssign],
    migrated: AbstractSet[tuple[str, str]],
    flagged: AbstractSet[str],
    records: Mapping[str, dict[str, ast.AnnAssign]],
) -> bool:
    if any(
        isinstance(field.value, ast.Constant) and (name, field.value.value) in migrated
        for name, field in fields.items()
    ):
        return True
    errors = {name for name in fields if name in _ERROR_FIELDS}
    targets = records.keys() - flagged
    return any(_upgrades(method, targets, errors) for method in model.body)


def _upgrades(method: ast.stmt, targets: AbstractSet[str], errors: AbstractSet[str]) -> bool:
    if not (isinstance(method, ast.FunctionDef) and isinstance(method.returns, ast.Name)):
        return False
    target = method.returns.id
    return target in targets and any(
        isinstance(call, ast.Call)
        and isinstance(call.func, ast.Name)
        and call.func.id == target
        and any(_self_attribute(node) in errors for keyword in call.keywords for node in walk_ast(keyword.value))
        for call in walk_ast(method)
    )


def _self_attribute(node: ast.AST) -> str | None:
    match node:
        case ast.Attribute(value=ast.Name(id="self"), attr=attribute):
            return attribute
        case _:
            return None


def record_fields(model: ast.ClassDef, facts: AnnotationOrigins) -> dict[str, ast.AnnAssign]:
    fields: dict[str, ast.AnnAssign] = {}
    unique = unique_members(model)
    for member in model.body:
        match member:
            case ast.AnnAssign(target=ast.Name(id=name)) if name in unique and not name.startswith("_"):
                if not _metadata(member.annotation, facts):
                    fields[name] = member
            case _:
                pass
    return fields


def _record(model: ast.ClassDef, facts: AnnotationOrigins) -> bool:
    decorators = [
        facts.qualified(node.func if isinstance(node, ast.Call) else node, node) for node in model.decorator_list
    ]
    if any(name not in _RECORD_DECORATORS | _IDENTITY_DECORATORS for name in decorators):
        return False
    return (len(model.bases) == 1 and facts.qualified(model.bases[0], model.bases[0]) in _RECORD_BASES) or (
        not model.bases and any(name in _RECORD_DECORATORS for name in decorators)
    )


def _metadata(annotation: ast.expr, facts: AnnotationOrigins) -> bool:
    resolved = facts.resolve_annotation(annotation)
    return (
        resolved is not None
        and isinstance(resolved.expression, ast.Subscript)
        and facts.qualified(resolved.expression.value, resolved.at) in _METADATA
    )


def nullable_annotation(annotation: ast.expr, facts: AnnotationOrigins) -> bool:
    pending = [(annotation, annotation)]
    for _ in range(_MAX_MEMBERS):
        if not pending:
            return False
        node, at = pending.pop()
        resolved = facts.resolve_annotation(node, at=at)
        if resolved is None:
            continue
        node, at = resolved.expression, resolved.at
        match node:
            case ast.Constant(value=None):
                return True
            case ast.Subscript(value=value) if facts.qualified(value, at) in _OPTIONAL:
                return True
            case _:
                pass
        pending.extend((member, at) for member in _nullable_members(node, at, facts))
    return False


def _nullable_members(node: ast.expr, at: ast.expr, facts: AnnotationOrigins) -> tuple[ast.expr, ...]:
    match node:
        case ast.BinOp(left=left, op=ast.BitOr(), right=right):
            return left, right
        case ast.Subscript(value=value, slice=inner):
            qualified = facts.qualified(value, at)
            members = tuple(inner.elts) if isinstance(inner, ast.Tuple) else (inner,)
            if qualified in _UNION:
                return members
            if qualified in _WRAPPERS:
                return members[:1]
        case _:
            pass
    return ()


def _boolean(annotation: ast.expr, facts: AnnotationOrigins) -> bool:
    resolved = facts.resolve_annotation(annotation)
    return resolved is not None and facts.builtin(resolved.expression, "bool", resolved.at)


def _single_literal(annotation: ast.expr, facts: AnnotationOrigins) -> bool:
    resolved = facts.resolve_annotation(annotation)
    return (
        resolved is not None
        and isinstance(node := resolved.expression, ast.Subscript)
        and facts.qualified(node.value, resolved.at) in _LITERAL
        and not isinstance(node.slice, ast.Tuple)
    )


def _outcome_tag(annotation: ast.expr, facts: AnnotationOrigins) -> bool:
    resolved = facts.resolve_annotation(annotation)
    if resolved is None or not isinstance(resolved.expression, ast.Subscript):
        return False
    node = resolved.expression
    if facts.qualified(node.value, resolved.at) not in _LITERAL:
        return False
    members = node.slice.elts if isinstance(node.slice, ast.Tuple) else [node.slice]
    values = {member.value for member in members if isinstance(member, ast.Constant) and isinstance(member.value, str)}
    return not values.isdisjoint(_SUCCESS_TAGS) and not values.isdisjoint(_ERROR_TAGS)


def _failure_field(name: str, annotation: ast.expr, facts: AnnotationOrigins) -> bool:
    return name in _ERROR_FIELDS and nullable_annotation(annotation, facts) and not _numeric_error(annotation, facts)


def _numeric_error(annotation: ast.expr, facts: AnnotationOrigins) -> bool:
    resolved = facts.resolve_annotation(annotation)
    if resolved is None:
        return False
    members = [
        member
        for member in facts.context.annotation_semantics.transparent_members(resolved.expression)
        if not (isinstance(member, ast.Constant) and member.value is None)
    ]
    return bool(members) and all(_numeric_member(member, resolved.at, facts) for member in members)


def _numeric_member(member: ast.expr, at: ast.expr, facts: AnnotationOrigins) -> bool:
    qualified = facts.qualified(member, at)
    if qualified is not None and qualified.startswith("pydantic.types."):
        qualified = "pydantic." + qualified.removeprefix("pydantic.types.")
    return any(facts.builtin(member, name, at) for name in _NUMERIC_PRIMITIVES) or qualified in _NUMERIC_DOMAINS
