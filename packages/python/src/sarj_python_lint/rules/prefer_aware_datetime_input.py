import ast
from collections import deque
from typing import TYPE_CHECKING, Final, NamedTuple, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    Fix,
    ProjectRule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
    TextEdit,
)
from sarj_python_lint.rules import _annotation_semantics
from sarj_python_lint.rules._abc_import_edit import missing_from_import
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._ast_names import terminal_name
from sarj_python_lint.rules._declared_contracts import (
    MODEL_BASES,
    DeclaredAnnotation,
    DeclaredClass,
    DeclaredContracts,
)
from sarj_python_lint.rules._model_scope import parse_annotation, union_members
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules._scalar_rewrites import annotation_fix


if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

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
_MAX_ANNOTATION_TYPES: Final = 200
_MAX_NESTING: Final = 3
_COLLECTIONS: Final = frozenset(
    {
        "list",
        "List",
        "Sequence",
        "tuple",
        "Tuple",
        "set",
        "Set",
        "frozenset",
        "FrozenSet",
        "dict",
        "Dict",
        "Mapping",
    }
)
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
        autofix=AutofixPolicy.SUGGESTION,
        limitations=(
            (
                "Checks functions decorated with `<router>.get/post/put/patch/delete/head/options/api_route` "
                "called with a path, and functions or methods of the same module registered by name through "
                "`add_api_route`. Reports a parameter whose annotation (through Optional, unions, `Annotated`, "
                "type aliases and list, tuple, set, Sequence, dict or Mapping items) includes `datetime.datetime`, "
                "and the fields of each Pydantic model the route takes, alone or in such a collection, recursing "
                "up to three levels into fields typed the same way. A field is reported at its deepest declaration "
                "in the route module, or at the route parameter, with its path in the message."
            ),
            (
                "Parameters injected with `Depends` or `Security`, OpenAPI webhook descriptions (a literal path "
                "that starts with a letter or digit), tests and generated files are skipped."
            ),
            (
                "A model field named by a Pydantic `field_validator` in `before`, `wrap` or `plain` mode on the same "
                "class, or a datetime annotated with `BeforeValidator`, `WrapValidator` or `PlainValidator`, is skipped, since "
                "that validator may attach or require a time zone before parsing. An `after` validator is trusted "
                "only when its first-party function calls `.replace(tzinfo=...)` with a zone."
            ),
            (
                "A suggestion, never applied by a bulk fix, writes `AwareDatetime` where the reported annotation names "
                "`datetime` once and carries no validator. The module must already import from Pydantic. Check first "
                "that every client sends an offset."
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
        registered = _registered_endpoints(context)
        routes = [
            function
            for function in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef)
            if function.name in registered or any(_route_decorator(decorator) for decorator in function.decorator_list)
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
                context.path,
                node.lineno,
                node.col_offset + 1,
                self.code,
                findings[node],
                severity=Severity.ERROR,
                fixes=_aware_fix(node, context),
            )
            for node in ordered
            if not context.suppressions.is_suppressed(node.lineno, self.code)
        ]


def _aware_fix(node: ast.arg | ast.AnnAssign, context: PythonFileContext) -> tuple[Fix, ...]:
    if node.annotation is None or (name := _aware_name(node, context)) is None:
        return ()
    nodes = list(walk_ast(node.annotation))
    naive = [
        item
        for item in nodes
        if isinstance(item, ast.Name | ast.Attribute)
        and context.imports.resolves(item, sources=_DATETIME, symbol="datetime")
    ]
    if len(naive) != 1 or any(
        isinstance(item, ast.Call) and (terminal_name(item.func) or "").endswith("Validator") for item in nodes
    ):
        return ()
    title = "Use AwareDatetime once you have confirmed every client sends an offset"
    return annotation_fix(naive[0], name.text, name.imports, context, title)


class _AwareName(NamedTuple):
    text: str
    imports: tuple[TextEdit, ...] = ()


def _aware_name(node: ast.arg | ast.AnnAssign, context: PythonFileContext) -> _AwareName | None:
    for statement in () if context.tree is None else context.tree.body:
        if not isinstance(statement, ast.Import | ast.ImportFrom) or statement.lineno >= node.lineno:
            continue
        for alias in statement.names:
            text = alias.asname or alias.name
            if isinstance(statement, ast.Import):
                text = f"{text}.AwareDatetime"
            if context.imports.resolves(
                ast.parse(text, mode="eval").body, sources=frozenset({"pydantic"}), symbol="AwareDatetime"
            ):
                return _AwareName(text)
    edit = missing_from_import("pydantic", "AwareDatetime", context, before_line=node.lineno)
    return None if edit is None else _AwareName("AwareDatetime", (edit,))


def _registered_endpoints(context: PythonFileContext) -> frozenset[str]:
    endpoints: set[str] = set()
    for call in context.nodes(ast.Call):
        if not isinstance(call.func, ast.Attribute) or call.func.attr != "add_api_route":
            continue
        for endpoint in (*call.args[1:2], *(item.value for item in call.keywords if item.arg == "endpoint")):
            match endpoint:
                case ast.Name(id=name) | ast.Attribute(value=ast.Name(id="self"), attr=name):
                    endpoints.add(name)
                case _:
                    continue
    return frozenset(endpoints)


def _route_decorator(decorator: ast.expr) -> bool:
    match decorator:
        case ast.Call(func=ast.Attribute(attr=method), args=args, keywords=keywords) if method in _ROUTE_METHODS:
            paths = [*args[:1], *(keyword.value for keyword in keywords if keyword.arg == "path")]
            return bool(paths) and not _webhook_name(paths[0])
        case _:
            return False


def _webhook_name(path: ast.expr) -> bool:
    match path:
        case ast.Constant(value=str(name)):
            return name[:1].isalnum()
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


def _injected(annotation: ast.expr, default: ast.expr | None, imports: ImportIndex | None) -> bool:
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
    accepted = list(_accepted_types(contracts, annotation, unit))
    if _accepts_naive(contracts, accepted):
        return {parameter: f"Route parameter `{parameter.arg}` {_REASON}"}
    paths: dict[ast.arg | ast.AnnAssign, list[str]] = {}
    for model in _models(contracts, accepted):
        for path, anchor in _naive_fields(
            contracts, model, tree, path=model.declaration.name, anchor=None, seen=frozenset({model.declaration})
        ):
            paths.setdefault(anchor or parameter, []).append(path)
    return {
        node: f"Request field {', '.join(f'`{path}`' for path in dict.fromkeys(names))} {_REASON}"
        for node, names in paths.items()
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
    handled = _offset_handled_fields(contracts, model)
    if "*" in handled:
        return
    for name, field in contracts.model_fields(model, inherited=True).items():
        if name in handled:
            continue
        here = field if model.unit.tree is tree else anchor
        accepted = list(_accepted_types(contracts, field.annotation, model.unit))
        if _accepts_naive(contracts, accepted):
            yield f"{path}.{name}", here
        elif len(seen) <= _MAX_NESTING:
            for nested in _models(contracts, accepted):
                if nested.declaration not in seen:
                    yield from _naive_fields(
                        contracts, nested, tree, path=f"{path}.{name}", anchor=here, seen=seen | {nested.declaration}
                    )


def _models(contracts: DeclaredContracts, accepted: Sequence[DeclaredAnnotation]) -> list[DeclaredClass]:
    models = (contracts.class_type(item.expression, item.unit) for item in accepted)
    distinct = {model.declaration: model for model in models if model is not None}
    return [model for model in distinct.values() if contracts.inherits(model, MODEL_BASES)]


def _offset_handled_fields(contracts: DeclaredContracts, model: DeclaredClass) -> frozenset[str]:
    imports = contracts.semantics_for(model.unit).imports
    return frozenset[str]().union(
        *(
            _validated_fields(imports, decorator, attaches_zone=_attaches_zone(method))
            for method in model.declaration.body
            if isinstance(method, ast.FunctionDef | ast.AsyncFunctionDef)
            for decorator in method.decorator_list
        )
    )


def _validated_fields(imports: ImportIndex, decorator: ast.expr, *, attaches_zone: bool) -> frozenset[str]:
    match decorator:
        case ast.Call(func=func, args=args, keywords=keywords) if imports.resolves(
            func, sources=_PYDANTIC, symbol="field_validator"
        ) and (attaches_zone or any(_raw_input_mode(keyword) for keyword in keywords)):
            return frozenset(
                argument.value
                for argument in args
                if isinstance(argument, ast.Constant) and isinstance(argument.value, str)
            )
        case _:
            return frozenset()


def _attaches_zone(function: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    return any(
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "replace"
        and any(
            keyword.arg == "tzinfo" and not (isinstance(keyword.value, ast.Constant) and keyword.value.value is None)
            for keyword in node.keywords
        )
        for node in walk_ast(function)
    )


def _raw_input_mode(keyword: ast.keyword) -> bool:
    return keyword.arg == "mode" and isinstance(keyword.value, ast.Constant) and keyword.value.value in _RAW_INPUT_MODES


def _accepts_naive(contracts: DeclaredContracts, accepted: Sequence[DeclaredAnnotation]) -> bool:
    return any(_is_datetime(contracts, item.expression, item.unit) for item in accepted)


def _is_datetime(contracts: DeclaredContracts, annotation: ast.expr, unit: SourceUnit) -> bool:
    return contracts.imports_for(unit).resolves(annotation, sources=_DATETIME, symbol="datetime")


class _PendingType(NamedTuple):
    annotation: ast.expr
    unit: SourceUnit
    offset_handled: bool = False


def _accepted_types(
    contracts: DeclaredContracts, annotation: ast.expr, unit: SourceUnit
) -> Iterator[DeclaredAnnotation]:
    pending = deque([_PendingType(annotation, unit)])
    for _ in range(_MAX_ANNOTATION_TYPES):
        if not pending:
            return
        for member in _members(contracts, pending.popleft()):
            if inner := _inner_types(contracts, member):
                pending.extend(inner)
            elif not (member.offset_handled and _is_datetime(contracts, member.annotation, member.unit)):
                yield DeclaredAnnotation(member.unit, member.annotation)


def _members(contracts: DeclaredContracts, current: _PendingType) -> list[_PendingType]:
    semantics = contracts.semantics_for(current.unit)
    resolved = semantics.resolve_alias(current.annotation)
    choices = _annotation_semantics.union_members(resolved, semantics.imports) if resolved is not None else None
    members: list[_PendingType] = []
    for choice in choices or [resolved]:
        metadata: list[ast.expr] = []
        nodes = semantics.transparent_members(choice, annotated_metadata=metadata)
        if any(_is_injector_call(item, semantics.imports) for item in metadata):
            continue
        handled = current.offset_handled or any(_handles_offset(contracts, item, current.unit) for item in metadata)
        members.extend(_PendingType(node, current.unit, handled) for node in nodes)
    return members


def _inner_types(contracts: DeclaredContracts, member: _PendingType) -> list[_PendingType]:
    match member.annotation:
        case ast.Subscript(value=container, slice=ast.Tuple(elts=items)) if terminal_name(container) in _COLLECTIONS:
            return [member._replace(annotation=item) for item in items]
        case ast.Subscript(value=container, slice=item) if terminal_name(container) in _COLLECTIONS:
            return [member._replace(annotation=item)]
        case ast.Name() | ast.Attribute():
            alias = contracts.alias_value(member.annotation, member.unit)
            return [member._replace(annotation=alias.expression, unit=alias.unit)] if alias is not None else []
        case _:
            return []


def _handles_offset(contracts: DeclaredContracts, metadata: ast.expr, unit: SourceUnit) -> bool:
    match metadata:
        case ast.Call(func=func, args=args):
            validator = contracts.imports_for(unit).resolved_symbol(func, sources=_PYDANTIC)
        case _:
            return False
    if validator != "AfterValidator":
        return validator in _RAW_INPUT_VALIDATORS
    symbol = contracts.project.resolve(unit, args[0]) if args else None
    provider = contracts.project.source_unit(symbol.module) if symbol is not None else None
    if symbol is None or provider is None or provider.tree is None:
        return False
    return any(
        isinstance(statement, ast.FunctionDef) and statement.name == symbol.name and _attaches_zone(statement)
        for statement in provider.tree.body
    )
