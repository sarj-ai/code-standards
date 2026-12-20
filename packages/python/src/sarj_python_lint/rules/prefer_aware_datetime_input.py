import ast
from typing import TYPE_CHECKING, Final, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    ProjectRule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._ast_names import terminal_name
from sarj_python_lint.rules._declared_contracts import MODEL_BASES, DeclaredClass, DeclaredContracts
from sarj_python_lint.rules._model_scope import parse_annotation, union_members
from sarj_python_lint.rules._paths import is_test_path


if TYPE_CHECKING:
    from collections.abc import Iterator

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._imports import ImportIndex
    from sarj_python_lint.rules._project_index import SourceUnit


_PATH = "app/routes.py"
_BAD = """from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Query
from pydantic import BaseModel

router = APIRouter()


class RescheduleRequest(BaseModel):
    run_at: datetime


@router.post("/jobs/{job_id}/reschedule")
async def reschedule(job_id: str, body: RescheduleRequest) -> None: ...


@router.get("/jobs")
async def list_jobs(cursor: Annotated[datetime | None, Query()] = None) -> None: ...
"""
_GOOD = """from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import AwareDatetime, BaseModel

from app.clock import current_time

router = APIRouter()


class RescheduleRequest(BaseModel):
    run_at: AwareDatetime


@router.post("/jobs/{job_id}/reschedule")
async def reschedule(job_id: str, body: RescheduleRequest) -> None: ...


@router.get("/jobs")
async def list_jobs(
    cursor: Annotated[AwareDatetime | None, Query()] = None,
    now: Annotated[object, Depends(current_time)] = None,
) -> None: ...
"""
_ROUTE_METHODS: Final = frozenset({"get", "post", "put", "patch", "delete", "head", "options", "api_route"})
_FASTAPI_SOURCES: Final = frozenset({"fastapi", "fastapi.params"})
_INJECTORS: Final = frozenset({"Depends", "Security"})
_DATETIME: Final = frozenset({"datetime"})
_PYDANTIC: Final = frozenset({"pydantic", "pydantic.functional_validators"})
_RAW_INPUT_MODES: Final = frozenset({"before", "wrap", "plain"})
_RAW_INPUT_VALIDATORS: Final = frozenset({"BeforeValidator", "WrapValidator", "PlainValidator"})
_MAX_ALIAS_DEPTH: Final = 4
_MAX_NESTING: Final = 3
_COLLECTIONS: Final = frozenset({"list", "List", "Sequence", "tuple", "Tuple", "set", "Set", "frozenset", "FrozenSet"})
_REASON = (
    "accepts a timestamp without an offset; declare it `AwareDatetime` so a naive value is rejected with 422 "
    "instead of being compared or stored as an unknown local time."
)


@final
class PreferAwareDatetimeInput(ProjectRule):
    id = "prefer-aware-datetime-input"
    code = "SARJ734"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Declare instants that a route parses from the client as AwareDatetime instead of datetime.",
        rationale=(
            "Pydantic parses an ISO timestamp without an offset into a naive `datetime`. A naive request value "
            "raises when compared with aware rows, never equals an aware `updated_at`, and binds to the database "
            "as the server's local time, so a client mistake becomes a 500, a spurious conflict or a shifted "
            "window instead of a 422."
        ),
        remediation=(
            "Annotate the route parameter or request model field with Pydantic `AwareDatetime` (keep `| None` "
            "when optional). The JSON schema stays `string` / `date-time`. Use `NaiveDatetime` only for a "
            "deliberate wall-clock value paired with a separate time zone."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Checks functions decorated with `<router>.get/post/put/patch/delete/head/options/api_route` "
                "called with a path. Reports a parameter whose annotation (through Optional, unions, `Annotated` "
                "and type aliases) includes `datetime.datetime`, and the fields of a Pydantic model the route "
                "takes as a body or query model, recursing up to three levels into fields typed as a first-party "
                "model or a list, tuple, set or Sequence of one. A field is reported at its deepest declaration "
                "in the route module, or at the route parameter, with its path in the message."
            ),
            "Parameters injected with `Depends` or `Security`, tests and generated files are skipped.",
            (
                "A model field named by a Pydantic `field_validator` in `before`, `wrap` or `plain` mode on the same "
                "class, or annotated with `BeforeValidator`, `WrapValidator` or `PlainValidator`, is skipped, since "
                "that validator may attach or require a time zone before parsing."
            ),
        ),
        examples={
            "naive-route-input": RuleExample(
                title="A route accepts request instants without an offset",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _BAD},
                focus_path=_PATH,
                expected_count=2,
                public=True,
            ),
            "aware-route-input": RuleExample(
                title="Route instants are declared AwareDatetime",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _GOOD, "app/clock.py": "def current_time() -> object: ...\n"},
                focus_path=_PATH,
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
        routes = [
            function
            for function in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef)
            if any(_route_decorator(decorator) for decorator in function.decorator_list)
        ]
        if not routes:
            return []
        contracts = DeclaredContracts(context)
        unit = contracts.unit
        if unit is None:
            return []
        findings: dict[ast.arg | ast.AnnAssign, str] = {}
        for function in routes:
            for parameter in _client_parameters(function.args, context.imports):
                findings.update(_parameter_findings(contracts, unit, context.tree, parameter))
        ordered = sorted(findings, key=lambda node: (node.lineno, node.col_offset))
        return [
            Diagnostic(
                context.path, node.lineno, node.col_offset + 1, self.code, findings[node], severity=Severity.ERROR
            )
            for node in ordered
            if not context.suppressions.is_suppressed(node.lineno, self.code)
        ]


def _route_decorator(decorator: ast.expr) -> bool:
    match decorator:
        case ast.Call(func=ast.Attribute(attr=method), args=args, keywords=keywords) if method in _ROUTE_METHODS:
            return bool(args) or any(keyword.arg == "path" for keyword in keywords)
        case _:
            return False


def _client_parameters(arguments: ast.arguments, imports: ImportIndex | None = None) -> list[ast.arg]:
    positional = [*arguments.posonlyargs, *arguments.args]
    first_default = len(positional) - len(arguments.defaults)
    defaults = {
        parameter.arg: arguments.defaults[index - first_default]
        for index, parameter in enumerate(positional)
        if index >= first_default
    }
    defaults.update(
        {
            parameter.arg: default
            for parameter, default in zip(arguments.kwonlyargs, arguments.kw_defaults, strict=True)
            if default is not None
        }
    )
    return [
        parameter
        for parameter in (*positional, *arguments.kwonlyargs)
        if parameter.annotation is not None
        and not _injected(parameter.annotation, defaults.get(parameter.arg), imports)
    ]


def _injected(annotation: ast.expr, default: ast.expr | None, imports: ImportIndex | None = None) -> bool:
    if default is not None and _is_injector_call(default, imports):
        return True
    pending: list[ast.expr] = [annotation]
    while pending:
        current = parse_annotation(pending.pop())
        match current:
            case ast.BinOp(op=ast.BitOr()):
                pending.extend(union_members(current))
            case ast.Subscript(value=wrapper, slice=inner):
                name = terminal_name(wrapper)
                if name in {"Optional", "Union"}:
                    pending.extend(union_members(current))
                elif name == "Annotated" and isinstance(inner, ast.Tuple) and inner.elts:
                    if any(_is_injector_call(item, imports) for item in inner.elts[1:]):
                        return True
                    pending.append(inner.elts[0])
            case _:
                continue
    return False


def _is_injector_call(node: ast.expr, imports: ImportIndex | None) -> bool:
    if not isinstance(node, ast.Call):
        return False
    if terminal_name(node.func) in _INJECTORS:
        return True
    return imports is not None and imports.resolved_symbol(node.func, sources=_FASTAPI_SOURCES) in _INJECTORS


def _parameter_findings(
    contracts: DeclaredContracts, unit: SourceUnit, tree: ast.Module, parameter: ast.arg
) -> dict[ast.arg | ast.AnnAssign, str]:
    annotation = parameter.annotation
    if annotation is None:
        return {}
    if _naive(contracts, annotation, unit, 0):
        return {parameter: f"Route parameter `{parameter.arg}` {_REASON}"}
    model = contracts.annotation(annotation)
    if model is None or not contracts.inherits(model, MODEL_BASES):
        return {}
    paths: dict[ast.arg | ast.AnnAssign, list[str]] = {}
    for path, anchor in _naive_fields(
        contracts, model, tree, path=model.declaration.name, anchor=None, seen=frozenset({model.declaration})
    ):
        paths.setdefault(anchor or parameter, []).append(path)
    return {
        node: f"Request field {', '.join(f'`{path}`' for path in names)} {_REASON}" for node, names in paths.items()
    }


def _naive_fields(
    contracts: DeclaredContracts,
    model: DeclaredClass,
    tree: ast.Module,
    *,
    path: str,
    anchor: ast.AnnAssign | None,
    seen: frozenset[ast.ClassDef],
) -> Iterator[tuple[str, ast.AnnAssign | None]]:
    rewritten = _raw_input_validated_fields(contracts, model)
    if "*" in rewritten:
        return
    for name, field in contracts.model_fields(model, inherited=True).items():
        if name in rewritten:
            continue
        here = field if model.unit.tree is tree else anchor
        if _naive(contracts, field.annotation, model.unit, 0):
            yield f"{path}.{name}", here
        elif len(seen) <= _MAX_NESTING:
            for nested in _nested_models(contracts, field.annotation, model.unit):
                if nested.declaration not in seen:
                    yield from _naive_fields(
                        contracts, nested, tree, path=f"{path}.{name}", anchor=here, seen=seen | {nested.declaration}
                    )


def _nested_models(contracts: DeclaredContracts, annotation: ast.expr, unit: SourceUnit) -> list[DeclaredClass]:
    semantics = contracts.semantics_for(unit)
    pending = list(semantics.transparent_members(annotation))
    models: list[DeclaredClass] = []
    while pending:
        member = pending.pop()
        if isinstance(member, ast.Subscript) and terminal_name(member.value) in _COLLECTIONS:
            items = member.slice.elts if isinstance(member.slice, ast.Tuple) else [member.slice]
            pending.extend(nested for item in items for nested in semantics.transparent_members(item))
        elif (nested := contracts.class_type(member, unit)) is not None and contracts.inherits(nested, MODEL_BASES):
            models.append(nested)
    return models


def _raw_input_validated_fields(contracts: DeclaredContracts, model: DeclaredClass) -> frozenset[str]:
    imports = contracts.semantics_for(model.unit).imports
    decorators = [
        decorator
        for method in model.declaration.body
        if isinstance(method, ast.FunctionDef | ast.AsyncFunctionDef)
        for decorator in method.decorator_list
    ]
    return frozenset[str]().union(*(_raw_input_targets(imports, decorator) for decorator in decorators))


def _raw_input_targets(imports: ImportIndex, decorator: ast.expr) -> frozenset[str]:
    match decorator:
        case ast.Call(func=func, args=args, keywords=keywords) if imports.resolves(
            func, sources=_PYDANTIC, symbol="field_validator"
        ) and any(_raw_input_mode(keyword) for keyword in keywords):
            return frozenset(
                argument.value
                for argument in args
                if isinstance(argument, ast.Constant) and isinstance(argument.value, str)
            )
        case _:
            return frozenset()


def _raw_input_mode(keyword: ast.keyword) -> bool:
    return keyword.arg == "mode" and isinstance(keyword.value, ast.Constant) and keyword.value.value in _RAW_INPUT_MODES


def _naive(contracts: DeclaredContracts, annotation: ast.expr, unit: SourceUnit, depth: int) -> bool:
    if depth > _MAX_ALIAS_DEPTH:
        return False
    semantics = contracts.semantics_for(unit)
    metadata: list[ast.expr] = []
    members = semantics.transparent_members(annotation, annotated_metadata=metadata)
    if any(
        isinstance(item, ast.Call)
        and semantics.imports.resolved_symbol(item.func, sources=_PYDANTIC) in _RAW_INPUT_VALIDATORS
        for item in metadata
    ):
        return False
    for member in members:
        if semantics.imports.resolves(member, sources=_DATETIME, symbol="datetime"):
            return True
        if not isinstance(member, ast.Name | ast.Attribute):
            continue
        alias = contracts.alias_value(member, unit)
        if alias is not None and _naive(contracts, alias.expression, alias.unit, depth + 1):
            return True
    return False
