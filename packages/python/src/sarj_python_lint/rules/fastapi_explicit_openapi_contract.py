from __future__ import annotations

import ast
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from http import HTTPStatus
import re
from types import MappingProxyType
from typing import TYPE_CHECKING, ClassVar, NamedTuple, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    DiagnosticSubject,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._ast_index import children
from sarj_python_lint.rules._ast_names import unqualified_name as flat_name
from sarj_python_lint.rules._fastapi import (
    NO_BODY_STATUSES,
    SCHEMA_MARKERS,
    FastapiIndex,
    Route,
    path_parameters,
)
from sarj_python_lint.rules._fastapi_parameter_fix import ParameterFixes
from sarj_python_lint.rules._fixed_record import builds_fixed_record
from sarj_python_lint.rules._paths import is_test_path


_HTTP_STATUS_CLASS_WIDTH = 100


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rule_base import DiagnosticSeverity, Fix


class _FunctionParameter(NamedTuple):
    parameter: ast.arg
    default: ast.expr | None


_STATUS_RE = re.compile(r"HTTP_(\d{3})_[A-Z0-9_]+")
_RAW_MAPPINGS = frozenset({"dict", "Dict", "Mapping", "MutableMapping"})
_CONTAINERS = frozenset({"list", "List", "set", "Set", "tuple", "Tuple", "Sequence"})
_BODY_MARKERS = frozenset({"Body", "Form", "File"})
_NO_CONTENT_STATUSES = frozenset({204, 304})
_SELF_DOCUMENTING_RESPONSE_CLASSES = frozenset(
    {"FileResponse", "HTMLResponse", "PlainTextResponse", "RedirectResponse", "StreamingResponse"}
)
_STATUS_CODE_DIGITS = 3
_MIN_HTTP_STATUS = 100
_MAX_HTTP_STATUS = 599
_DOCUMENTATION_EXAMPLE_DIR_NAMES = frozenset({"docs_src"})
_ONBOARDING_SCENARIO_EXAMPLE = """\
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

class OnboardingScenarioResponse(BaseModel):
    scenario_id: str | None

router = APIRouter()

@router.get(
    "/onboarding-scenario",
    status_code=200,
    response_model=OnboardingScenarioResponse,
{responses})
async def get_onboarding_scenario_id(request: Request) -> OnboardingScenarioResponse:
    if not getattr(request.state, "home_organization_id", None):
        raise HTTPException(status_code=400, detail="No organization")
    return OnboardingScenarioResponse(scenario_id=None)
"""
_PARAMETER_EXAMPLE = """\
from typing import Annotated

from fastapi import APIRouter, Header

router = APIRouter()


@router.get("/calls/{call_id}", status_code=200)
async def read_call(call_id: str, locale: str | None = Header(default=None, max_length=8)) -> CallResponse: ...
"""
_FIXED_PARAMETER_EXAMPLE = """\
from typing import Annotated

from fastapi import APIRouter, Header, Path

router = APIRouter()


@router.get("/calls/{call_id}", status_code=200)
async def read_call(call_id: Annotated[str, Path()], locale: Annotated[str | None, Header(max_length=8)] = None) -> CallResponse: ...
"""
_CONVERTER_PATTERNS = MappingProxyType(
    {
        "str": r"[^/]+",
        "path": r".+",
        "int": r"[0-9]+",
        "float": r"[0-9]+(?:\.[0-9]+)?",
        "uuid": r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}",
    }
)


@dataclass(frozen=True, slots=True)
class _Finding:
    node: ast.expr | ast.stmt | ast.arg
    message: str
    subject: DiagnosticSubject | None = None
    severity: DiagnosticSeverity = Severity.WARNING
    fixes: tuple[Fix, ...] = ()


class FastapiExplicitOpenapiContract(Rule):
    id: str = "fastapi-explicit-openapi-contract"
    code: str = "SARJ094"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Visible FastAPI operations pin locally reviewable metadata and avoid statically provable OpenAPI gaps.",
        rationale=(
            "FastAPI can infer valid schemas and default statuses. This stricter organizational policy pins locally "
            "reviewable metadata while also detecting response, status, and routing mismatches that inference cannot fix."
        ),
        remediation=(
            "Follow the diagnostic family: pin operation metadata, annotate parameter locations, preserve concrete schemas, "
            "document escaping alternate statuses, or correct a statically proven route conflict."
        ),
        category=RuleCategory.CORRECTNESS,
        aliases=("fastapi-openapi-contract",),
        autofix=AutofixPolicy.SAFE,
        limitations=(
            "Hidden routes, WebSocket handlers, tests, generated files, documentation-source examples, and unrelated decorators are excluded.",
            "Dynamic response mappings are accepted when their contents cannot be resolved statically.",
            "Response-body/model inference abstains for unresolved status/class metadata, direct native-provider writes/escapes, and opaque unpacked defaults; no-body JSON metadata includes 205.",
            "Direct-status alias/callee/catch recognition retains its existing limits; broader coverage requires separate reachability and runtime-dispatch evidence.",
            "Route conflicts require unconditional registrations on the same local router; conditional composition requires trusted route/schema validation.",
            "Operation ID conflicts require unconditional registrations with literal IDs and paths on the same local router; conditional registrations, dynamic IDs, OpenAPI overrides, and cross-router composition require generated-schema validation.",
            "Explicit status and parameter-location findings are organizational policy even when FastAPI inference would generate valid OpenAPI.",
            (
                "Fixed-record return inference is local and conservative: dynamic keys, opaque escapes, and ambiguous "
                "control flow are accepted when a closed response shape cannot be proven."
            ),
            "Imported dependency aliases are followed only through unique, nonsymlinked relative or same-package modules inside the detected checkout; traversal is bounded and ambiguity remains diagnostic.",
            (
                "The autofix covers parameter locations only. It moves a marker from the default into `Annotated`, and adds "
                "`Path()` when the literal route path names the parameter, or `Body()` when the type is a first-party "
                "pydantic model and no route is a GET or HEAD. Other inferred parameters, comments inside "
                "the parameter, other types that are imported or aliased (except with `Depends`), defaults of another type, "
                "a function that is used elsewhere in its file or has other decorators, and a required "
                "parameter after an optional one are left for review."
            ),
        ),
        examples={
            "undocumented-raised-status": RuleExample(
                title="Onboarding operation raises an undocumented 400",
                outcome=ExampleOutcome.MATCH,
                files={"api.py": _ONBOARDING_SCENARIO_EXAMPLE.format(responses="")},
                focus_path="api.py",
                expected_count=1,
                scenario="raised-status",
                public=True,
            ),
            "documented-raised-status": RuleExample(
                title="Onboarding operation documents its 400 response",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "api.py": _ONBOARDING_SCENARIO_EXAMPLE.format(
                        responses='    responses={400: {"description": "No home organization"}},\n',
                    )
                },
                focus_path="api.py",
                expected_count=0,
                scenario="raised-status",
                public=True,
            ),
            "parameter-locations": RuleExample(
                title="Parameter locations move into Annotated",
                outcome=ExampleOutcome.MATCH,
                files={"api.py": _PARAMETER_EXAMPLE},
                focus_path="api.py",
                expected_count=2,
                fixed_files={"api.py": _FIXED_PARAMETER_EXAMPLE},
            ),
            "missing-operation-metadata": RuleExample(
                title="Visible operation without an explicit success status",
                outcome=ExampleOutcome.MATCH,
                files={
                    "api.py": "from fastapi import APIRouter\n\nrouter = APIRouter()\n\n@router.get('/users')\nasync def users() -> list[UserResponse]:\n    return []\n"
                },
                focus_path="api.py",
                expected_count=1,
                public=True,
            ),
            "documented-operation": RuleExample(
                title="Operation with an explicit OpenAPI contract",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "api.py": "from fastapi import APIRouter\n\nrouter = APIRouter()\n\n@router.get('/users', status_code=200)\nasync def read_users() -> list[UserResponse]:\n    return []\n"
                },
                focus_path="api.py",
                expected_count=0,
                public=True,
            ),
            "schema-erasing-response": RuleExample(
                title="A bare mapping erases the generated response schema",
                outcome=ExampleOutcome.MATCH,
                files={
                    "api.py": "from fastapi import APIRouter\n\nrouter = APIRouter()\n\n"
                    "@router.get('/users', status_code=200)\n"
                    "async def read_users() -> dict:\n    return {}\n"
                },
                focus_path="api.py",
                expected_count=1,
                scenario="schema-integrity",
                public=True,
            ),
            "typed-response-model": RuleExample(
                title="A named response type preserves a concrete schema",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "api.py": "from fastapi import APIRouter\n\nrouter = APIRouter()\n\n"
                    "@router.get('/users', status_code=200)\n"
                    "async def read_users() -> list[UserResponse]:\n    return []\n"
                },
                focus_path="api.py",
                expected_count=0,
                scenario="schema-integrity",
                public=True,
            ),
            "unannotated-record-response": RuleExample(
                title="Unnamed record leaves the response schema implicit",
                outcome=ExampleOutcome.MATCH,
                files={
                    "api.py": "from fastapi import APIRouter\n\nrouter = APIRouter()\n\n"
                    "@router.get('/health', status_code=200)\n"
                    "async def health():\n    return {'status': 'ok'}\n"
                },
                focus_path="api.py",
                expected_count=1,
                scenario="unannotated-record",
                public=True,
            ),
            "named-record-response": RuleExample(
                title="Named response type documents the record",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "api.py": "from fastapi import APIRouter\nfrom pydantic import BaseModel\n\n"
                    "class HealthResponse(BaseModel):\n    status: str\n\n"
                    "router = APIRouter()\n\n@router.get('/health', status_code=200)\n"
                    "async def health() -> HealthResponse:\n"
                    "    return HealthResponse(status='ok')\n"
                },
                focus_path="api.py",
                expected_count=0,
                scenario="unannotated-record",
                public=True,
            ),
            "duplicate-operation-id": RuleExample(
                title="Two operations reuse one client method identifier",
                outcome=ExampleOutcome.MATCH,
                files={
                    "api.py": "from fastapi import APIRouter\n\nrouter = APIRouter()\n\n"
                    "@router.get('/items', status_code=200, operation_id='items')\n"
                    "async def read_items() -> ItemsResponse: ...\n\n"
                    "@router.post('/items', status_code=201, operation_id='items')\n"
                    "async def create_item() -> ItemResponse: ...\n"
                },
                focus_path="api.py",
                expected_count=1,
                scenario="operation-id",
                public=True,
            ),
            "unique-operation-ids": RuleExample(
                title="Each operation has a distinct client method identifier",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "api.py": "from fastapi import APIRouter\n\nrouter = APIRouter()\n\n"
                    "@router.get('/items', status_code=200, operation_id='read_items')\n"
                    "async def read_items() -> ItemsResponse: ...\n\n"
                    "@router.post('/items', status_code=201, operation_id='create_item')\n"
                    "async def create_item() -> ItemResponse: ...\n"
                },
                focus_path="api.py",
                expected_count=0,
                scenario="operation-id",
                public=True,
            ),
        },
    )
    description: str = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        path = context.path
        if (
            is_test_path(path)
            or context.generated
            or any(part.lower() in _DOCUMENTATION_EXAMPLE_DIR_NAMES for part in path.parts)
        ):
            return []
        tree = context.tree
        if tree is None:
            return []
        functions = context.nodes(ast.FunctionDef, ast.AsyncFunctionDef)
        if not any(function.decorator_list for function in functions):
            return []
        index = context.fastapi
        scopes = _function_scopes(tree)
        findings: list[_Finding] = []
        declared: list[tuple[int, Route]] = []
        for function in functions:
            all_routes = index.routes(function)
            declared.extend((scopes[id(function)], route) for route in all_routes)
            routes = tuple(route for route in all_routes if not route.is_hidden)
            if not routes:
                continue
            findings.extend(_check_parameters(function, routes, index, context))
            findings.extend(_check_return(function, routes, index))
            findings.extend(_check_raw_request(function, routes, index))
            findings.extend(_check_direct_responses(function, routes, index))
            for route in _operations(routes):
                findings.extend(_check_metadata(route, index))
                findings.extend(_check_projection(route))
                findings.extend(_check_response_statuses(route, index))
        findings.extend(_check_route_conflicts(declared, context.parents))
        findings.extend(_check_operation_ids(declared, context.parents))
        return [
            Diagnostic(
                path=path,
                line=finding.node.lineno,
                col=finding.node.col_offset + 1,
                code=self.code,
                message=finding.message,
                severity=finding.severity,
                subject=finding.subject,
                fixes=finding.fixes,
            )
            for finding in sorted(
                findings, key=lambda finding: (finding.node.lineno, finding.node.col_offset, finding.message)
            )
        ]


def _operations(routes: tuple[Route, ...]) -> tuple[Route, ...]:
    return tuple({id(route.decorator): route for route in routes}.values())


def _check_metadata(route: Route, index: FastapiIndex) -> list[_Finding]:
    keywords = route.keywords
    status_node = keywords.get("status_code")
    if status_node is not None and not _literal_none(status_node):
        status = _status_code(status_node, index)
        if status is not None and not _valid_http_status(status):
            return [_Finding(status_node, f"[status] {status} is outside the HTTP status range 100..599.")]
        return []
    if route.has_unpack:
        return []
    return [_Finding(route.decorator, "[metadata] operation requires explicit status_code.")]


def _literal_none(node: ast.expr) -> bool:
    return isinstance(node, ast.Constant) and node.value is None


def _function_parameters(function: ast.FunctionDef | ast.AsyncFunctionDef) -> list[_FunctionParameter]:
    positional = [*function.args.posonlyargs, *function.args.args]
    padded_defaults = [None] * (len(positional) - len(function.args.defaults)) + list(function.args.defaults)
    parameters = list(map(_FunctionParameter, positional, padded_defaults, strict=True))
    parameters.extend(map(_FunctionParameter, function.args.kwonlyargs, function.args.kw_defaults, strict=True))
    if function.args.vararg is not None:
        parameters.append(_FunctionParameter(function.args.vararg, None))
    if function.args.kwarg is not None:
        parameters.append(_FunctionParameter(function.args.kwarg, None))
    return parameters


def _check_parameters(
    function: ast.FunctionDef | ast.AsyncFunctionDef,
    routes: tuple[Route, ...],
    index: FastapiIndex,
    context: PythonFileContext,
) -> list[_Finding]:
    contract = _ParameterContract(routes, index, ParameterFixes(context, function, routes))
    for parameter, default in _function_parameters(function):
        contract.read(parameter, default)
    if not contract.has_dynamic_alias:
        contract.check_missing_paths(function)
    return contract.findings


class _ParameterContract:
    def __init__(self, routes: tuple[Route, ...], index: FastapiIndex, fixes: ParameterFixes) -> None:
        self.fixes: ParameterFixes = fixes
        self.routes: tuple[Route, ...] = routes
        self.index: FastapiIndex = index
        self.findings: list[_Finding] = []
        self.contract_markers: dict[str, tuple[str | None, ast.arg]] = {}
        self.has_dynamic_alias: bool = False

    def read(self, parameter: ast.arg, default: ast.expr | None) -> None:
        if parameter.arg in {"self", "cls"} or parameter.annotation is None:
            return
        if self.index.is_injection(parameter.annotation) or self.index.is_imported_dependency_alias(
            parameter.annotation
        ):
            return
        parts = self.index.annotated_parts(parameter.annotation)
        if parts is None:
            self.findings.append(
                _Finding(
                    parameter,
                    f"[parameter] `{parameter.arg}` requires explicit Annotated metadata.",
                    fixes=self.fixes.of(parameter, default),
                )
            )
            self.contract_markers[parameter.arg] = (None, parameter)
            return
        value_type, metadata = parts
        markers = [resolved for item in metadata if (resolved := self.index.marker(item)) is not None]
        if len(markers) != 1:
            self.findings.append(
                _Finding(parameter, f"[parameter] `{parameter.arg}` requires exactly one FastAPI parameter marker.")
            )
            self.contract_markers[parameter.arg] = (None, parameter)
            return
        self.read_marker(parameter, default, value_type, markers[0])

    def read_marker(
        self, parameter: ast.arg, default: ast.expr | None, value_type: ast.expr, marker: tuple[str, ast.Call]
    ) -> None:
        marker_name, marker_call = marker
        alias = _keyword(marker_call, "alias")
        if alias is None:
            self.contract_markers[parameter.arg] = (marker_name, parameter)
        elif isinstance(alias, ast.Constant) and isinstance(alias.value, str):
            self.contract_markers[alias.value] = (marker_name, parameter)
        else:
            self.has_dynamic_alias = True
        if _has_embedded_default(marker_name, marker_call):
            self.findings.append(
                _Finding(parameter, f"[parameter] `{parameter.arg}` default belongs after `=`, not inside Annotated.")
            )
        if isinstance(default, ast.Call) and self.index.marker(default) is not None:
            self.findings.append(
                _Finding(parameter, f"[parameter] `{parameter.arg}` must not duplicate FastAPI marker metadata.")
            )
        if marker_name in SCHEMA_MARKERS and _schema_erasing(value_type, self.index):
            self.findings.append(
                _Finding(
                    parameter, f"[parameter] `{parameter.arg}` uses a schema-erasing request type; define a model."
                )
            )
        if marker_name == "Path":
            self.check_path(parameter, default, value_type, alias)
        if marker_name in _BODY_MARKERS and any(route.method in {"get", "head"} for route in self.routes):
            bodyless_method = next(route.method for route in self.routes if route.method in {"get", "head"})
            self.findings.append(
                _Finding(
                    parameter, f"[parameter] {bodyless_method.upper()} operations must not declare a request body."
                )
            )

    def check_path(
        self, parameter: ast.arg, default: ast.expr | None, value_type: ast.expr, alias: ast.expr | None
    ) -> None:
        if default is not None or _contains_none(value_type, self.index):
            self.findings.append(
                _Finding(parameter, f"[parameter] Path `{parameter.arg}` must be required and non-nullable.")
            )
        contract_name = alias.value if isinstance(alias, ast.Constant) and isinstance(alias.value, str) else None
        if alias is None:
            contract_name = parameter.arg
        if contract_name is not None and any(_path_excludes_parameter(route, contract_name) for route in self.routes):
            self.findings.append(
                _Finding(parameter, f"[parameter] Path `{contract_name}` is not present in route path.")
            )

    def check_missing_paths(self, function: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        for route in self.routes:
            if route.path is None:
                continue
            for path_name in sorted(path_parameters(route.path)):
                marker = self.contract_markers.get(path_name)
                if marker is not None and marker[0] is None:
                    continue
                if marker is None or marker[0] != "Path":
                    node = marker[1] if marker is not None else function
                    self.findings.append(
                        _Finding(node, f"[parameter] route path `{path_name}` requires a Path marker.")
                    )


def _path_excludes_parameter(route: Route, name: str) -> bool:
    if route.path is None or name in path_parameters(route.path):
        return False
    prefix = route.inherited_prefix
    if isinstance(prefix, ast.Constant) and isinstance(prefix.value, str):
        return name not in path_parameters(prefix.value)
    return prefix is None and not route.inherited_has_unpack


def _keyword(call: ast.Call, name: str) -> ast.expr | None:
    return next((keyword.value for keyword in call.keywords if keyword.arg == name), None)


def _has_embedded_default(marker_name: str, marker_call: ast.Call) -> bool:
    marker_default = _keyword(marker_call, "default")
    positional_default = marker_call.args[0] if marker_call.args else None
    return marker_name in SCHEMA_MARKERS and (
        (marker_default is not None and not _ellipsis(marker_default))
        or (positional_default is not None and not _ellipsis(positional_default))
    )


def _ellipsis(node: ast.expr) -> bool:
    return isinstance(node, ast.Constant) and node.value is Ellipsis


def _contains_none(node: ast.expr, index: FastapiIndex) -> bool:
    resolved = index.resolve_annotation(node)
    match resolved:
        case ast.Constant(value=None) | ast.Name(id="None" | "NoneType"):
            return True
        case ast.BinOp(left=left, op=ast.BitOr(), right=right):
            return _contains_none(left, index) or _contains_none(right, index)
        case ast.Subscript(value=value, slice=annotation) if flat_name(value) in {"Optional", "Union"}:
            return any(_contains_none(item, index) for item in _slice_items(annotation))
        case _:
            return False


def _schema_erasing(node: ast.expr, index: FastapiIndex) -> bool:
    resolved = index.resolve_annotation(node)
    if resolved is None:
        return False
    parts = index.annotated_parts(resolved)
    if parts is not None:
        return _schema_erasing(parts[0], index)
    if isinstance(resolved, ast.BinOp) and isinstance(resolved.op, ast.BitOr):
        return _schema_erasing(resolved.left, index) or _schema_erasing(resolved.right, index)
    target = resolved.value if isinstance(resolved, ast.Subscript) else resolved
    if _is_typing_type(target, index, "Any") or _is_builtin_type(target, index, "object"):
        return True
    if index.imports.resolves(target, sources=frozenset({"pydantic"}), symbol="JsonValue"):
        return True
    if _is_container_type(target, index, _RAW_MAPPINGS | _CONTAINERS):
        if not isinstance(resolved, ast.Subscript):
            return True
        return any(_schema_erasing(item, index) for item in _slice_items(resolved.slice))
    if isinstance(resolved, ast.Subscript) and any(
        _is_typing_type(target, index, wrapper) for wrapper in ("Optional", "Union")
    ):
        return any(_schema_erasing(item, index) for item in _slice_items(resolved.slice))
    return False


def _is_builtin_type(node: ast.expr, index: FastapiIndex, name: str) -> bool:
    return (
        isinstance(node, ast.Name) and node.id == name and index.imports.builtin_is_unshadowed(name)
    ) or index.imports.resolves(node, sources=frozenset({"builtins"}), symbol=name)


def _is_typing_type(node: ast.expr, index: FastapiIndex, name: str) -> bool:
    return index.imports.resolves(node, sources=frozenset({"typing", "typing_extensions"}), symbol=name)


def _is_container_type(node: ast.expr, index: FastapiIndex, names: frozenset[str]) -> bool:
    builtin_names = {"dict", "list", "set", "tuple"}
    return any(
        (name in builtin_names and _is_builtin_type(node, index, name))
        or index.imports.resolves(node, sources=frozenset({"collections.abc", "typing"}), symbol=name)
        for name in names
    )


def _slice_items(node: ast.expr) -> tuple[ast.expr, ...]:
    return tuple(node.elts) if isinstance(node, ast.Tuple) else (node,)


@dataclass(frozen=True, slots=True)
class _ReturnContract:
    function: ast.FunctionDef | ast.AsyncFunctionDef
    annotation: ast.expr
    erases_schema: bool
    is_response: bool
    is_none: bool


def _check_return(
    function: ast.FunctionDef | ast.AsyncFunctionDef,
    routes: tuple[Route, ...],
    index: FastapiIndex,
) -> list[_Finding]:
    annotation = index.resolve_annotation(function.returns)
    if annotation is None:
        return _check_inferred_return(function, routes, index)
    problems: set[str] = set()
    contract = _ReturnContract(
        function,
        annotation,
        _schema_erasing(annotation, index),
        index.is_response(annotation),
        _is_none_annotation(annotation, index),
    )
    for route in _operations(routes):
        if not route.has_unpack:
            _check_return_route(route, contract, index, problems)
    if not problems:
        return []
    return [_Finding(function, f"[return] {'; '.join(sorted(problems))}.", subject=DiagnosticSubject.RETURN)]


def _check_inferred_return(
    function: ast.FunctionDef | ast.AsyncFunctionDef, routes: tuple[Route, ...], index: FastapiIndex
) -> list[_Finding]:
    if not builds_fixed_record(function, imports=index.imports):
        return []
    for route in _operations(routes):
        if route.inherited_has_unpack and route.inherited_responses is None:
            continue
        if not index.can_infer_json_response(route):
            continue
        response_model = route.keywords.get("response_model")
        status = _status_code(route.keywords.get("status_code"), index) or HTTPStatus.OK
        if _concrete_response_model(response_model, index) or any(
            _documents_response_model(node, status, index) for node in _route_response_nodes(route)
        ):
            continue
        return [
            _Finding(
                function,
                "[return] fixed-shape dictionary requires a named return type or concrete response_model.",
                subject=DiagnosticSubject.RETURN,
            )
        ]
    return []


def _check_return_route(route: Route, contract: _ReturnContract, index: FastapiIndex, problems: set[str]) -> None:
    keywords = route.keywords
    response_model = keywords.get("response_model")
    response_model_none = response_model is not None and _literal_none(response_model)
    if contract.erases_schema and not _concrete_response_model(response_model, index):
        problems.add("response annotation erases its OpenAPI schema; define an output model")
    status = _status_code(keywords.get("status_code"), index)
    proven_status = index.operation_status_code(route)
    body_status_is_known = proven_status is not None and proven_status not in NO_BODY_STATUSES
    response_class = keywords.get("response_class") or route.inherited_response_class
    default_class_is_known = not route.inherited_has_unpack and index.response_classes_are_stable
    if (
        contract.is_response
        and status not in _NO_CONTENT_STATUSES
        and body_status_is_known
        and response_class is None
        and default_class_is_known
    ):
        problems.add("direct Response return requires response_class= for accurate OpenAPI")
    _check_response_body(route, contract, index, problems)
    if response_model is not None and not response_model_none and _schema_erasing(response_model, index):
        problems.add("response_model erases its OpenAPI schema; define an output model")
    if status in _NO_CONTENT_STATUSES and status == proven_status:
        if response_model is not None and not response_model_none:
            problems.add(f"status {status} must not declare a response model")
        if not (contract.is_none or contract.is_response):
            problems.add(f"status {status} requires -> None/Response")


def _check_response_body(route: Route, contract: _ReturnContract, index: FastapiIndex, problems: set[str]) -> None:
    response_model = route.keywords.get("response_model")
    response_model_none = response_model is not None and _literal_none(response_model)
    status = _status_code(route.keywords.get("status_code"), index)
    proven_status = index.operation_status_code(route)
    response_class = route.keywords.get("response_class") or route.inherited_response_class
    response_name = index.response_name(contract.annotation)
    class_name = index.response_name(response_class)
    proven_class_name = index.response_class_name(response_class) if response_class is not None else None
    response_class_is_unresolved = (response_class is not None and (not class_name or proven_class_name is None)) or (
        response_class is None and (route.inherited_has_unpack or not index.response_classes_are_stable)
    )
    response_body_is_accounted_for = (
        _concrete_response_model(response_model, index)
        or any(_documents_response_content(node, status, index) for node in _route_response_nodes(route))
        or class_name in _SELF_DOCUMENTING_RESPONSE_CLASSES
        or proven_class_name in _SELF_DOCUMENTING_RESPONSE_CLASSES
        or response_class_is_unresolved
        or (
            proven_class_name == "Response"
            and proven_status is not None
            and _returns_empty_native_response(contract.function, proven_status, index)
        )
    )
    if (
        response_name not in {"", "Response"}
        and class_name
        and proven_class_name is not None
        and response_name != class_name
    ):
        problems.add(f"return type {response_name} conflicts with response_class={class_name}")
    body_status_is_known = proven_status is not None and proven_status not in NO_BODY_STATUSES
    if (
        contract.is_response
        and status not in _NO_CONTENT_STATUSES
        and body_status_is_known
        and not response_body_is_accounted_for
    ):
        problems.add("direct Response return requires a concrete response_model or responses content schema")
    elif not contract.is_response and not contract.is_none and response_model_none:
        problems.add("response_model=None suppresses the declared response schema")


def _returns_empty_native_response(
    function: ast.FunctionDef | ast.AsyncFunctionDef, status: int, index: FastapiIndex
) -> bool:
    has_return = False
    pending: list[ast.AST] = list(function.body)
    while pending:
        node = pending.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            continue
        if isinstance(node, ast.Return):
            if not _is_empty_native_response(node.value, status, index):
                return False
            has_return = True
        elif isinstance(node, ast.Raise) and any(
            code == status for _, code in _direct_statuses(node, index, catches_http_exception=False)
        ):
            return False
        pending.extend(children(node))
    return has_return


def _is_empty_native_response(value: ast.expr | None, status: int, index: FastapiIndex) -> bool:
    if not isinstance(value, ast.Call) or value.args or index.response_class_name(value.func) != "Response":
        return False
    return (
        all(keyword.arg in {"status_code", "headers", "background"} for keyword in value.keywords)
        and index.status_code(_keyword(value, "status_code")) == status
    )


def _is_none_annotation(node: ast.expr, index: FastapiIndex) -> bool:
    resolved = index.resolve_annotation(node)
    return (isinstance(resolved, ast.Constant) and resolved.value is None) or (
        isinstance(resolved, ast.Name) and resolved.id in {"None", "NoneType"}
    )


def _concrete_response_model(node: ast.expr | None, index: FastapiIndex) -> bool:
    return node is not None and not _literal_none(node) and not _schema_erasing(node, index)


def _documents_response_content(node: ast.expr | None, status: int | None, index: FastapiIndex) -> bool:
    if node is None:
        return False
    if not isinstance(node, ast.Dict):
        return True
    for key, value in zip(node.keys, node.values, strict=True):
        if key is None:
            return True
        if status is not None and status not in _response_codes(ast.Dict(keys=[key], values=[value]), index):
            continue
        if not isinstance(value, ast.Dict):
            return True
        for entry_key, entry_value in zip(value.keys, value.values, strict=True):
            if isinstance(entry_key, ast.Constant) and entry_key.value == "content":
                return True
            if (
                isinstance(entry_key, ast.Constant)
                and entry_key.value == "model"
                and _concrete_response_model(entry_value, index)
            ):
                return True
    return False


def _documents_response_model(node: ast.expr | None, status: int | None, index: FastapiIndex) -> bool:
    if not isinstance(node, ast.Dict):
        return False
    for key, value in zip(node.keys, node.values, strict=True):
        if key is None or not isinstance(value, ast.Dict):
            continue
        if status is not None and status not in _response_codes(ast.Dict(keys=[key], values=[value]), index):
            continue
        for entry_key, entry_value in zip(value.keys, value.values, strict=True):
            if (
                isinstance(entry_key, ast.Constant)
                and entry_key.value == "model"
                and _concrete_response_model(entry_value, index)
            ):
                return True
    return False


def _route_response_nodes(route: Route) -> tuple[ast.expr, ...]:
    return tuple(node for node in (route.inherited_responses, route.keywords.get("responses")) if node is not None)


def _check_projection(route: Route) -> list[_Finding]:
    projected = sorted(name for name in ("response_model_include", "response_model_exclude") if name in route.keywords)
    if not projected:
        return []
    return [
        _Finding(
            route.decorator,
            f"[return] {', '.join(projected)} leaves OpenAPI inaccurate; define a dedicated output model.",
            subject=DiagnosticSubject.RETURN,
        )
    ]


def _check_raw_request(
    function: ast.FunctionDef | ast.AsyncFunctionDef,
    routes: tuple[Route, ...],
    index: FastapiIndex,
) -> list[_Finding]:
    request_names: set[str] = set()
    for parameter, _default in _function_parameters(function):
        resolved = index.resolve_annotation(parameter.annotation)
        if resolved is not None and index.is_injection(resolved) and index.canonical(resolved) == "Request":
            request_names.add(parameter.arg)
    if not request_names or any("openapi_extra" in route.keywords for route in routes):
        return []
    stack: list[ast.AST] = list(function.body)
    while stack:
        current = stack.pop()
        if current is not function and isinstance(
            current, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)
        ):
            continue
        if (
            isinstance(current, ast.Call)
            and isinstance(current.func, ast.Attribute)
            and current.func.attr in {"body", "json", "form"}
            and isinstance(current.func.value, ast.Name)
            and current.func.value.id in request_names
        ):
            return [
                _Finding(
                    current,
                    "[parameter] direct Request body access requires openapi_extra.requestBody or a typed Body parameter.",
                )
            ]
        stack.extend(children(current))
    return []


def _check_direct_responses(
    function: ast.FunctionDef | ast.AsyncFunctionDef,
    routes: tuple[Route, ...],
    index: FastapiIndex,
) -> list[_Finding]:
    direct = _direct_response_statuses(function, index)
    findings = [
        _Finding(node, f"[status] {status} is outside the HTTP status range 100..599.")
        for status, node in direct.invalid.items()
    ]
    if not direct.statuses:
        return findings
    for route in _operations(routes):
        missing = _undocumented_direct_statuses(route, direct.statuses, index)
        if missing:
            findings.append(
                _Finding(
                    route.decorator,
                    f"[responses] document directly raised status codes: {', '.join(map(str, missing))}.",
                    severity=Severity.ERROR,
                )
            )
    return findings


def _undocumented_direct_statuses(route: Route, statuses: frozenset[int], index: FastapiIndex) -> list[int]:
    if route.has_unpack or (route.inherited_has_unpack and route.inherited_responses is None):
        return []
    proven_primary = index.operation_status_code(route)
    if proven_primary is None:
        return []
    responses = _route_response_nodes(route)
    if any(not isinstance(node, ast.Dict) for node in responses):
        return []
    documented = {status for node in responses if isinstance(node, ast.Dict) for status in _response_codes(node, index)}
    primary = _status_code(route.keywords.get("status_code"), index)
    primary_statuses = {proven_primary}
    if primary is not None:
        primary_statuses.add(primary)
    return sorted(statuses - documented - primary_statuses)


@dataclass(frozen=True, slots=True)
class _DirectResponseStatuses:
    statuses: frozenset[int]
    invalid: Mapping[int, ast.Call]


def _direct_response_statuses(
    function: ast.FunctionDef | ast.AsyncFunctionDef, index: FastapiIndex
) -> _DirectResponseStatuses:
    statuses: set[int] = set()
    invalid: dict[int, ast.Call] = {}
    stack: list[tuple[ast.AST, bool]] = [(node, False) for node in function.body]
    while stack:
        current, catches_http_exception = stack.pop()
        if current is not function and isinstance(
            current, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)
        ):
            continue
        if isinstance(current, (ast.Try, ast.TryStar)):
            _extend_response_try(stack, current, index, catches_http_exception=catches_http_exception)
            continue
        for call, status in _direct_statuses(current, index, catches_http_exception=catches_http_exception):
            if _valid_http_status(status):
                statuses.add(status)
            else:
                invalid.setdefault(status, call)
        stack.extend((child, catches_http_exception) for child in children(current))
    return _DirectResponseStatuses(statuses=frozenset(statuses), invalid=invalid)


def _extend_response_try(
    stack: list[tuple[ast.AST, bool]],
    current: ast.Try | ast.TryStar,
    index: FastapiIndex,
    *,
    catches_http_exception: bool,
) -> None:
    catches_here = any(_catches_http_exception(handler, index) for handler in current.handlers)
    stack.extend((node, catches_http_exception or catches_here) for node in current.body)
    stack.extend((node, catches_http_exception) for node in current.orelse)
    stack.extend((node, catches_http_exception) for node in current.finalbody)
    for handler in current.handlers:
        stack.extend((node, catches_http_exception) for node in handler.body)


def _direct_statuses(
    current: ast.AST, index: FastapiIndex, *, catches_http_exception: bool
) -> list[tuple[ast.Call, int]]:
    statuses: list[tuple[ast.Call, int]] = []
    call = current.exc if isinstance(current, ast.Raise) else None
    if isinstance(call, ast.Call) and index.is_http_exception(call.func) and not catches_http_exception:
        status_node = _keyword(call, "status_code") or (call.args[0] if call.args else None)
        status = _status_code(status_node, index)
        if status is not None and index.status_code(status_node) == status:
            statuses.append((call, status))
    returned = current.value if isinstance(current, ast.Return) else None
    if isinstance(returned, ast.Call) and index.is_response(returned.func):
        status_node = _keyword(returned, "status_code")
        status = _status_code(status_node, index)
        if status is not None and index.status_code(status_node) == status:
            statuses.append((returned, status))
    return statuses


def _catches_http_exception(handler: ast.ExceptHandler, index: FastapiIndex) -> bool:
    if handler.type is None:
        return True
    caught = handler.type.elts if isinstance(handler.type, ast.Tuple) else (handler.type,)
    return any(
        isinstance(exception, (ast.Name, ast.Attribute))
        and (index.canonical(exception) == "HTTPException" or flat_name(exception) in {"Exception", "BaseException"})
        for exception in caught
    )


def _check_response_statuses(route: Route, index: FastapiIndex) -> list[_Finding]:
    responses = route.keywords.get("responses")
    if not isinstance(responses, ast.Dict):
        return []
    findings: list[_Finding] = []
    for key in responses.keys:
        status = _status_code(key, index)
        if key is not None and status is not None and not _valid_http_status(status):
            findings.append(_Finding(key, f"[status] {status} is outside the HTTP status range 100..599."))
    return findings


def _valid_http_status(status: int) -> bool:
    return _MIN_HTTP_STATUS <= status <= _MAX_HTTP_STATUS


def _status_code(node: ast.expr | None, index: FastapiIndex) -> int | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, int):
        return node.value
    if isinstance(node, ast.Name) and (match := _STATUS_RE.fullmatch(index.canonical(node))):
        return int(match.group(1))
    if isinstance(node, ast.Attribute):
        if (match := _STATUS_RE.fullmatch(node.attr)) and index.canonical(node.value) == "status":
            return int(match.group(1))
        if index.canonical(node.value) == "HTTPStatus":
            member = HTTPStatus.__members__.get(node.attr)
            return member.value if member is not None else None
    return None


def _response_codes(node: ast.Dict, index: FastapiIndex) -> set[int]:
    if any(key is None for key in node.keys):
        return set(range(_MIN_HTTP_STATUS, _MAX_HTTP_STATUS + 1))
    codes: set[int] = set()
    for key in node.keys:
        if key is None:
            return set(range(_MIN_HTTP_STATUS, _MAX_HTTP_STATUS + 1))
        code = _status_code(key, index)
        if code is not None:
            codes.add(code)
            continue
        if isinstance(key, ast.Constant) and isinstance(key.value, str):
            normalized = key.value.upper()
            if normalized == "DEFAULT":
                return set(range(_MIN_HTTP_STATUS, _MAX_HTTP_STATUS + 1))
            if normalized.isdecimal() and len(normalized) == _STATUS_CODE_DIGITS:
                codes.add(int(normalized))
                continue
            if re.fullmatch(r"[1-5]XX", normalized):
                start = int(normalized[0]) * _HTTP_STATUS_CLASS_WIDTH
                codes.update(range(start, start + 100))
                continue
        return set(range(_MIN_HTTP_STATUS, _MAX_HTTP_STATUS + 1))
    return codes


def _function_scopes(tree: ast.Module) -> dict[int, int]:
    scopes: dict[int, int] = {}
    stack: list[tuple[ast.AST, int]] = [(tree, 0)]
    while stack:
        current, owner = stack.pop()
        for child in children(current):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                scopes[id(child)] = owner
                stack.append((child, child.lineno))
            else:
                stack.append((child, owner))
    return scopes


def _check_route_conflicts(routes: Sequence[tuple[int, Route]], parents: Mapping[ast.AST, ast.AST]) -> list[_Finding]:
    findings: list[_Finding] = []
    seen: dict[tuple[int, str, str, str], Route] = {}
    dynamic: dict[tuple[int, str, str], list[tuple[Route, re.Pattern[str]]]] = {}
    for scope, route in sorted(routes, key=lambda item: item[1].decorator.lineno):
        if route.path is None or route.method == "*" or _conditional_registration(route.decorator, parents):
            continue
        key = scope, route.receiver, route.method, route.path
        if key in seen:
            findings.append(
                _Finding(route.decorator, f"[routing] duplicate {route.method.upper()} {route.path} route.")
            )
        else:
            seen[key] = route
        bucket = dynamic.setdefault((scope, route.receiver, route.method), [])
        if not path_parameters(route.path):
            for earlier, pattern in bucket:
                if pattern.fullmatch(route.path) is not None:
                    findings.append(
                        _Finding(
                            route.decorator,
                            f"[routing] static route {route.path} is shadowed by earlier {earlier.path}.",
                        )
                    )
                    break
        else:
            pattern = _path_pattern(route.path)
            if pattern is not None:
                bucket.append((route, pattern))
    return findings


def _check_operation_ids(routes: Sequence[tuple[int, Route]], parents: Mapping[ast.AST, ast.AST]) -> list[_Finding]:
    findings: list[_Finding] = []
    seen: dict[tuple[int, str, str], Route] = {}
    reported: set[int] = set()
    for scope, route in sorted(routes, key=lambda item: item[1].decorator.lineno):
        schema_override = route.has_unpack or "openapi_extra" in route.keywords
        if (
            route.is_hidden
            or route.path is None
            or route.method == "*"
            or schema_override
            or _conditional_registration(route.decorator, parents)
        ):
            continue
        operation_id = route.keywords.get("operation_id")
        if (
            not isinstance(operation_id, ast.Constant)
            or not isinstance(operation_id.value, str)
            or not operation_id.value
        ):
            continue
        key = scope, route.receiver, operation_id.value
        earlier = seen.get(key)
        if earlier is None:
            seen[key] = route
        elif (earlier.path, earlier.method) != (route.path, route.method) and id(route.decorator) not in reported:
            findings.append(
                _Finding(
                    operation_id,
                    f"[operation-id] duplicate operation_id `{operation_id.value}`; use a unique ID for each operation.",
                )
            )
            reported.add(id(route.decorator))
    return findings


def _conditional_registration(decorator: ast.Call, parents: Mapping[ast.AST, ast.AST]) -> bool:
    owner = parents.get(decorator)
    while owner is not None:
        if isinstance(owner, (ast.If, ast.Match, ast.Try, ast.TryStar, ast.For, ast.AsyncFor, ast.While)):
            return True
        owner = parents.get(owner)
    return False


def _path_pattern(path: str) -> re.Pattern[str] | None:
    parts: list[str] = []
    position = 0
    for match in re.finditer(r"\{[A-Za-z_][A-Za-z0-9_]*(?::([^}]+))?\}", path):
        parts.append(re.escape(path[position : match.start()]))
        converter = match.group(1) or "str"
        pattern = _CONVERTER_PATTERNS.get(converter)
        if pattern is None:
            return None
        parts.append(pattern)
        position = match.end()
    parts.append(re.escape(path[position:]))
    return re.compile("".join(parts))
