from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleFile,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._annotation_origins import AnnotationOrigins
from sarj_python_lint.rules._annotation_semantics import union_members
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules._pydantic_field_contract import direct_models, unique_members


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


_MEDIA_TYPE = "application/merge-patch+json"
_BODY = frozenset({"fastapi.Body", "fastapi.param_functions.Body"})
_DEPENDS = frozenset({"fastapi.Depends", "fastapi.param_functions.Depends"})
_ANNOTATED = frozenset({"typing.Annotated", "typing_extensions.Annotated"})
_CONFIG_SOURCES = frozenset({"pydantic", "pydantic.config"})
_EXAMPLE_PATH = PurePosixPath("app/templates.py")
_BAD = """\
from typing import Annotated

from fastapi import APIRouter, Body, Depends
from pydantic import BaseModel


class Template(BaseModel):
    label: str | None = None


def read_template() -> Template:
    return Template(label="old")


router = APIRouter()


@router.patch("/template", response_model=Template, response_model_exclude_none=True)
def patch_template(
    body: Annotated[Template, Body(media_type="application/merge-patch+json")],
    current: Annotated[Template, Depends(read_template)],
) -> Template:
    return current.model_copy(update=body.model_dump(exclude_unset=True, exclude_none=True))
"""
_GOOD = _BAD.replace(", exclude_none=True", "")


@dataclass(frozen=True, slots=True)
class _ModelParameter:
    model: ast.ClassDef
    marker: ast.Call
    binding: ast.arg


@final
class PreserveJsonMergePatchNulls(Rule):
    id = "preserve-json-merge-patch-nulls"
    code = "SARJ631"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Preserve explicit nulls when applying a Pydantic JSON Merge Patch.",
        rationale=(
            "JSON Merge Patch leaves omitted members untouched and clears members sent as null. "
            "Dropping explicit nulls from the model update makes the clear request a no-op."
        ),
        remediation=(
            "Dump the request with `exclude_unset=True` and preserve explicit nulls in the update mapping. "
            "Keep response serialization separate from the update."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Requires a FastAPI PATCH with a literal JSON Merge Patch body media type and plain local Pydantic models.",
            (
                "Tracks a direct request dump to `model_copy(update=...)` on a typed dependency, returned inline or via "
                "one local assignment. Imported models, intermediate mappings, and bodies used elsewhere are excluded."
            ),
            (
                "Checks literal `exclude_none=True` on plain nullable fields with default field names. "
                "Other serializers and dump options are excluded."
            ),
        ),
        examples=(
            RuleExample(
                example_id="lost-explicit-merge-patch-null",
                title="A model update drops an explicit clear",
                outcome=ExampleOutcome.MATCH,
                files=(ExampleFile.python(_EXAMPLE_PATH, _BAD),),
                focus_path=_EXAMPLE_PATH,
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="preserved-explicit-merge-patch-null",
                title="A model update preserves an explicit clear",
                outcome=ExampleOutcome.NO_MATCH,
                files=(ExampleFile.python(_EXAMPLE_PATH, _GOOD),),
                focus_path=_EXAMPLE_PATH,
                expected_count=0,
                public=True,
            ),
        ),
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            is_test_path(context.path)
            or _MEDIA_TYPE not in context.source
            or not all(symbol in context.symbol_source for symbol in ("model_dump", "model_copy", "exclude_none"))
        ):
            return []
        models = frozenset(direct_models(context))
        if not models:
            return []
        origins = AnnotationOrigins(context)
        findings: list[Diagnostic] = []
        for function in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef):
            if not any(route.method == "patch" for route in context.fastapi.routes(function)):
                continue
            if (dump := _lossy_update(function, models, origins)) is not None:
                findings.append(
                    Diagnostic(
                        context.path,
                        dump.lineno,
                        dump.col_offset + 1,
                        self.code,
                        "JSON Merge Patch uses explicit null to clear a field. "
                        "Use `exclude_unset=True` without `exclude_none=True` for this update.",
                        severity=Severity.WARNING,
                    )
                )
        return findings


def _lossy_update(
    function: ast.FunctionDef | ast.AsyncFunctionDef,
    models: frozenset[ast.ClassDef],
    origins: AnnotationOrigins,
) -> ast.Call | None:
    match _returned_expression(function, origins.context):
        case ast.Call(
            func=ast.Attribute(value=ast.Name() as current, attr="model_copy"),
            args=[],
            keywords=[
                ast.keyword(
                    arg="update",
                    value=ast.Call(func=ast.Attribute(value=ast.Name() as body, attr="model_dump")) as dump,
                )
            ],
        ) if _drops_nulls(dump):
            return dump if _loses_nullable_field(body, current, models, origins) else None
        case _:
            return None


def _returned_expression(
    function: ast.FunctionDef | ast.AsyncFunctionDef, context: PythonFileContext
) -> ast.expr | None:
    if not isinstance(last := function.body[-1], ast.Return):
        return None
    value = last.value
    if not isinstance(value, ast.Name):
        return value
    provenance = context.static_resource_provenance
    if value.id in provenance.mutated or value.id in provenance.external_bindings:
        return None
    binding = provenance.binding(value.id, value)
    if not isinstance(binding, ast.Name) or context.binding_inventory.scope(binding) is not function:
        return None
    return provenance.assignment_value(binding, last)


def _drops_nulls(dump: ast.Call) -> bool:
    if dump.args or any(keyword.arg not in {"exclude_none", "exclude_unset"} for keyword in dump.keywords):
        return False
    return any(
        keyword.arg == "exclude_none" and isinstance(keyword.value, ast.Constant) and keyword.value.value is True
        for keyword in dump.keywords
    )


def _loses_nullable_field(
    body: ast.Name, current: ast.Name, models: frozenset[ast.ClassDef], origins: AnnotationOrigins
) -> bool:
    context = origins.context
    incoming = _parameter_model(body, models, origins)
    stored = _parameter_model(current, models, origins)
    if incoming is None or stored is None:
        return False
    provenance = context.static_resource_provenance
    dependency = stored.marker.func
    if (
        provenance.binding_reads(body.id, incoming.binding) != [body]
        or not _is_merge_patch_body(incoming.marker, origins)
        or origins.qualified(dependency, dependency) not in _DEPENDS
    ):
        return False
    return not _nullable_fields(incoming.model, context, omittable=True).isdisjoint(
        _nullable_fields(stored.model, context, omittable=False)
    )


def _parameter_model(
    value: ast.Name, models: frozenset[ast.ClassDef], origins: AnnotationOrigins
) -> _ModelParameter | None:
    context = origins.context
    provenance = context.static_resource_provenance
    binding = provenance.binding(value.id, value)
    if not isinstance(binding, ast.arg) or value.id in provenance.external_bindings:
        return None
    annotation = binding.annotation
    if (
        not isinstance(annotation, ast.Subscript)
        or origins.qualified(annotation.value, annotation.value) not in _ANNOTATED
        or (parts := context.fastapi.annotated_parts(annotation)) is None
    ):
        return None
    match parts.value, parts.metadata:
        case ast.Name(id=name) as reference, (ast.Call() as marker,):
            match origins.binding(name, reference):
                case ast.ClassDef() as model if model in models and _plain_model_api(model, context):
                    return _ModelParameter(model, marker, binding)
                case _:
                    return None
        case _:
            return None


def _plain_model_api(model: ast.ClassDef, context: PythonFileContext) -> bool:
    bindings = context.binding_inventory.bindings.get(model, {})
    if model.name in context.binding_inventory.mutated or not {"model_copy", "model_dump"}.isdisjoint(bindings):
        return False
    options = bindings.get("model_config", ())
    if not options:
        return True
    if len(options) != 1:
        return False
    match context.parents.get(options[0]):
        case ast.Assign(value=ast.Call(func=func, args=[], keywords=keywords)) if context.module_imports.resolves(
            func, sources=_CONFIG_SOURCES, symbol="ConfigDict"
        ):
            return all(keyword.arg not in {None, "alias_generator"} for keyword in keywords)
        case _:
            return False


def _is_merge_patch_body(marker: ast.Call, origins: AnnotationOrigins) -> bool:
    if origins.qualified(marker.func, marker.func) not in _BODY or marker.args:
        return False
    options = {keyword.arg: keyword.value for keyword in marker.keywords}
    match options.get("media_type"), options.get("embed"):
        case ast.Constant(value=str() as media_type), None | ast.Constant(value=False | None):
            return media_type == _MEDIA_TYPE and None not in options
        case _:
            return False


def _nullable_fields(model: ast.ClassDef, context: PythonFileContext, *, omittable: bool) -> set[str]:
    fields = unique_members(model)
    names: set[str] = set()
    for statement in model.body:
        match statement:
            case ast.AnnAssign(target=ast.Name(id=name), annotation=annotation, value=None | ast.Constant() as value):
                if name not in fields or name.startswith("_") or (omittable and not _is_none(value)):
                    continue
                members = union_members(annotation, context.module_imports)
                if members is not None and any(_is_none(member) for member in members):
                    names.add(name)
            case _:
                continue
    return names


def _is_none(node: ast.expr | None) -> bool:
    match node:
        case ast.Constant(value=None):
            return True
        case _:
            return False
