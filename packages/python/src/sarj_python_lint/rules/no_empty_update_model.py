import ast
from typing import TYPE_CHECKING, Final, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    ExampleOutcome,
    ProjectRule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._ast_index import nodes, walk as walk_ast
from sarj_python_lint.rules._ast_names import terminal_name
from sarj_python_lint.rules._declared_contracts import MODEL_BASES, DeclaredClass, DeclaredContracts
from sarj_python_lint.rules._model_scope import field_default, field_statements, parse_annotation
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path
from sarj_python_lint.rules._store_writes import Function, own_nodes
from sarj_python_lint.rules._validator_hook_shapes import MISSING_SENTINELS, tested_for_emptiness
from sarj_python_lint.rules._warning_sites import warning_diagnostics


if TYPE_CHECKING:
    from collections.abc import Sequence

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rule_base import Diagnostic
    from sarj_python_lint.rules._project_index import SourceUnit


_UPDATE_VERBS: Final = frozenset({"edit", "modify", "patch", "update"})
_FORMAT_OPTIONS: Final = frozenset({"by_alias", "mode"})
_CONSTRUCTION_HOOKS: Final = frozenset({"__init__", "__new__", "model_post_init"})
_MODEL_VALIDATORS: Final = frozenset({"model_validator", "root_validator"})
_MODEL_MESSAGE: Final = (
    "Every field of `{name}` defaults to MISSING, so `{name}()` is a valid update that changes nothing. "
    'Reject it with an `@model_validator(mode="after")`, for example from a shared `NonEmptyUpdate` base.'
)
_GUARD_MESSAGE: Final = (
    "`{name}` can be built empty, so every function that receives it must repeat this check. "
    'Reject the empty update with an `@model_validator(mode="after")` on its Pydantic model, then delete this check.'
)
_EXAMPLE_PATH: Final = "app/projects.py"
_BAD: Final = """\
from pydantic import MISSING, BaseModel, ConfigDict


class UpdateProject(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str | MISSING = MISSING
    description: str | MISSING | None = MISSING


class ProjectStore:
    async def update(self, project_id: str, changes: UpdateProject) -> None: ...
"""
_GOOD: Final = """\
from typing import Self

from pydantic import MISSING, BaseModel, ConfigDict, model_validator


class NonEmptyUpdate(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", json_schema_extra={"minProperties": 1})

    @model_validator(mode="after")
    def _require_change(self) -> Self:
        if all(value is MISSING for value in dict[str, object](self).values()):
            raise ValueError("Set at least one field")
        return self


class UpdateProject(NonEmptyUpdate):
    name: str | MISSING = MISSING
    description: str | MISSING | None = MISSING


class ProjectStore:
    async def update(self, project_id: str, changes: UpdateProject) -> None: ...
"""
_GUARDED_HANDLER: Final = """\
from typing import Annotated

from fastapi import APIRouter, Body, HTTPException, Path

from app.projects import ProjectStore, UpdateProject


class ProjectRouter:
    def __init__(self, store: ProjectStore) -> None:
        self.store = store

    def build(self) -> APIRouter:
        router = APIRouter()

        @router.patch("/projects/{project_id}", status_code=204)
        async def update_project(
            project_id: Annotated[str, Path()], changes: Annotated[UpdateProject, Body()]
        ) -> None:
            if not changes.model_fields_set:
                raise HTTPException(status_code=422, detail="empty_update")
            await self.store.update(project_id, changes)

        return router
"""
_PLAIN_HANDLER: Final = _GUARDED_HANDLER.replace("Body, HTTPException, Path", "Body, Path").replace(
    """\
            if not changes.model_fields_set:
                raise HTTPException(status_code=422, detail="empty_update")
""",
    "",
)
_FILTER: Final = """\
from pydantic import MISSING, BaseModel


class ProjectFilter(BaseModel):
    owner_id: str | MISSING | None = MISSING


class ProjectStore:
    async def list(self, matching: ProjectFilter) -> list[str]: ...
"""


@final
class NoEmptyUpdateModel(ProjectRule):
    id = "no-empty-update-model"
    code = "SARJ828"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Reject an empty partial update when its Pydantic model is built.",
        rationale=(
            "When every field of an update model can be omitted, the model has a valid value that means nothing. Each "
            "handler, store and fake must then remember to refuse it or handle it, and the OpenAPI contract tells "
            "clients that `{}` is accepted."
        ),
        remediation=(
            "Give update models a shared base with an after validator that raises when every value is `MISSING`, and "
            '`json_schema_extra={"minProperties": 1}` so OpenAPI states the rule. FastAPI then returns 422 without '
            "handler code. Compare values instead of testing `model_fields_set`, which counts a field passed as "
            "`MISSING`. An explicit null still counts as a change. For a model whose omitted fields default to None, "
            "test `model_fields_set` in the validator."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Reports a model when every field, inherited ones included, defaults to Pydantic's `MISSING` and a "
                "FastAPI-style `.patch(...)` handler or a function whose name starts with update, patch, edit or "
                "modify takes it as a parameter. The name of the model is not evidence, so filters, settings and "
                "event payloads stay quiet."
            ),
            (
                "Skips models with a model validator, a construction hook, a class decorator or a base class that "
                "cannot be resolved, and parameters whose `Annotated` metadata adds a validator. It does not check "
                "what a model validator rejects."
            ),
            (
                "Reports a check that raises when a parameter's `model_fields_set` or `model_dump(exclude_unset=True)` "
                "is empty, whatever the field defaults are. A check that returns early is not reported, because an "
                "empty value may be valid there; nor is a function that returns the parameter, which is how a "
                "reusable validator is written."
            ),
            "Update models with a required field, or whose fields default to None, are reported only through such a check.",
            "`model_construct` and `model_copy` skip validation, so they can still build an empty update.",
            "In a published API, rejecting `{}` changes the contract for clients that send it today.",
            "Tests, test support and generated files are excluded.",
        ),
        examples={
            "update-model-accepts-nothing": RuleExample(
                title="An update that changes nothing is a valid value",
                outcome=ExampleOutcome.MATCH,
                files={_EXAMPLE_PATH: _BAD},
                focus_path=_EXAMPLE_PATH,
                expected_count=1,
                public=True,
            ),
            "update-model-requires-a-change": RuleExample(
                title="A shared base rejects the empty update once",
                outcome=ExampleOutcome.NO_MATCH,
                files={_EXAMPLE_PATH: _GOOD},
                focus_path=_EXAMPLE_PATH,
                expected_count=0,
                public=True,
            ),
            "handler-refuses-empty-update": RuleExample(
                title="A handler repeats the check its model should make",
                outcome=ExampleOutcome.MATCH,
                files={"app/routes.py": _GUARDED_HANDLER, _EXAMPLE_PATH: _BAD},
                focus_path="app/routes.py",
                expected_count=1,
                public=True,
                scenario="handler",
            ),
            "handler-receives-a-change": RuleExample(
                title="The handler receives an update that changes something",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/routes.py": _PLAIN_HANDLER, _EXAMPLE_PATH: _GOOD},
                focus_path="app/routes.py",
                expected_count=0,
                public=True,
                scenario="handler",
            ),
            "empty-filter-matches-everything": RuleExample(
                title="An empty filter is meaningful",
                outcome=ExampleOutcome.NO_MATCH,
                files={_EXAMPLE_PATH: _FILTER},
                focus_path=_EXAMPLE_PATH,
                expected_count=0,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            not any(token in context.symbol_source for token in ("MISSING", "model_fields_set", "exclude_unset"))
            or context.tree is None
            or context.generated
            or is_test_path(context.path)
            or is_test_support_path(context.path)
        ):
            return []
        messages: dict[ast.stmt, str] = {
            guard: _GUARD_MESSAGE.format(name=parameter) for guard, parameter in _empty_update_refusals(context).items()
        }
        if "MISSING" in context.symbol_source:
            messages |= {model: _MODEL_MESSAGE.format(name=model.name) for model in _empty_update_models(context)}
        findings = (
            finding
            for site, message in messages.items()
            for finding in warning_diagnostics(context, self.code, message, (site,))
        )
        return sorted(findings, key=lambda finding: finding.line)


def _empty_update_refusals(context: PythonFileContext) -> dict[ast.If, str]:
    return {
        node: parameter.arg
        for function in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef)
        for node in own_nodes(function)
        if isinstance(node, ast.If)
        and isinstance(node.body[-1], ast.Raise)
        and (tested := tested_for_emptiness(node.test)) is not None
        and (parameter := _update_parameter(tested, context)) is not None
        and not _returns(function, parameter.arg)
    }


def _update_parameter(tested: ast.expr, context: PythonFileContext) -> ast.arg | None:
    provenance = context.static_resource_provenance
    if isinstance(tested, ast.Name):
        binding = provenance.binding(tested.id, tested)
        value = provenance.assignment_value(binding, tested) if isinstance(binding, ast.Name) else None
        if value is None:
            return None
        tested = value
    match tested:
        case ast.Attribute(value=ast.Name() as receiver, attr="model_fields_set"):
            pass
        case ast.Call(
            func=ast.Attribute(value=ast.Name() as receiver, attr="model_dump"), args=[], keywords=options
        ) if _dumps_every_set_field(options):
            pass
        case _:
            return None
    parameter = provenance.binding(receiver.id, receiver)
    return parameter if isinstance(parameter, ast.arg) and parameter.annotation is not None else None


def _dumps_every_set_field(options: Sequence[ast.keyword]) -> bool:
    values = {option.arg: option.value for option in options}
    excludes_unset = values.pop("exclude_unset", None)
    return (
        isinstance(excludes_unset, ast.Constant) and excludes_unset.value is True and values.keys() <= _FORMAT_OPTIONS
    )


def _returns(function: Function, name: str) -> bool:
    return any(
        isinstance(node, ast.Return) and isinstance(node.value, ast.Name) and node.value.id == name
        for node in own_nodes(function)
    )


def _empty_update_models(context: PythonFileContext) -> list[ast.ClassDef]:
    candidates = {node.name for node in context.nodes(ast.ClassDef) if _has_missing_default(node)}
    if not candidates:
        return []
    contracts = DeclaredContracts(context)
    return [
        model.declaration
        for name in candidates
        if (model := contracts.class_type(ast.Name(name, ast.Load()))) is not None
        and (fields := _omittable_fields(model, contracts, frozenset()))
        and all(fields.values())
        and _is_received_as_update(model, contracts)
    ]


def _has_missing_default(node: ast.ClassDef) -> bool:
    return any(
        (default := field_default(field.value)) is not None and terminal_name(default) == "MISSING"
        for field in field_statements(node)
    )


def _omittable_fields(
    model: DeclaredClass, contracts: DeclaredContracts, seen: frozenset[ast.ClassDef]
) -> dict[str, bool] | None:
    declaration = model.declaration
    if declaration in seen or not declaration.bases or _constrains_construction(declaration):
        return None
    imports = contracts.imports_for(model.unit)
    fields: dict[str, bool] = {}
    for base in reversed(declaration.bases):
        if imports.resolved_qualified_name(base) in MODEL_BASES:
            continue
        parent = contracts.class_type(base, model.unit)
        inherited = _omittable_fields(parent, contracts, seen | {declaration}) if parent is not None else None
        if inherited is None:
            return None
        fields |= inherited
    for field in field_statements(declaration):
        default = field_default(field.value)
        fields[ast.unparse(field.target)] = (
            default is not None and imports.resolved_qualified_name(default) in MISSING_SENTINELS
        )
    return fields


def _constrains_construction(declaration: ast.ClassDef) -> bool:
    return any(
        isinstance(member, ast.FunctionDef | ast.AsyncFunctionDef)
        and (
            member.name in _CONSTRUCTION_HOOKS
            or any(_called_name(decorator) in _MODEL_VALIDATORS for decorator in member.decorator_list)
        )
        for member in declaration.body
    )


def _is_received_as_update(model: DeclaredClass, contracts: DeclaredContracts) -> bool:
    name = model.declaration.name
    for unit in contracts.project.source_units:
        if (
            not contracts.project.unit_may_contain_all(unit, (name,))
            or is_test_path(unit.path)
            or is_test_support_path(unit.path)
            or unit.tree is None
        ):
            continue
        for function in nodes(unit.tree, ast.FunctionDef, ast.AsyncFunctionDef):
            if _updates(function) and any(
                _accepts_model(parameter.annotation, model, unit, contracts)
                for parameter in walk_ast(function.args)
                if isinstance(parameter, ast.arg) and parameter.annotation is not None
            ):
                return True
    return False


def _updates(function: Function) -> bool:
    return function.name.lstrip("_").split("_", 1)[0] in _UPDATE_VERBS or any(
        isinstance(decorator, ast.Call) and isinstance(decorator.func, ast.Attribute) and decorator.func.attr == "patch"
        for decorator in function.decorator_list
    )


def _accepts_model(annotation: ast.expr, model: DeclaredClass, unit: SourceUnit, contracts: DeclaredContracts) -> bool:
    if (parsed := parse_annotation(annotation)) is None:
        return False
    parts = list(walk_ast(parsed))
    if any(isinstance(part, ast.Call) and (_called_name(part) or "").endswith("Validator") for part in parts):
        return False
    return any(
        isinstance(part, ast.Name | ast.Attribute)
        and terminal_name(part) == model.declaration.name
        and (received := contracts.class_type(part, unit)) is not None
        and received.declaration is model.declaration
        for part in parts
    )


def _called_name(node: ast.expr) -> str | None:
    return terminal_name(node.func if isinstance(node, ast.Call) else node)
