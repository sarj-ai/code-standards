from __future__ import annotations

import ast
from collections import Counter
from dataclasses import dataclass
from typing import TYPE_CHECKING, final, override

from sarj_python_lint._secret_names import identifier_tokens, is_secret_name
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
from sarj_python_lint.rules._ast_index import children as child_nodes, object_list, walk as walk_ast
from sarj_python_lint.rules._ast_names import expression_root as _root_name
from sarj_python_lint.rules._logging import LOG_METHODS, is_logger_expr


if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext


_PAYLOAD_TERMINALS = frozenset({"body", "bodies", "content", "data", "json", "payload", "payloads", "text"})
_REQUEST_RESPONSE = frozenset({"request", "requests", "response", "responses"})
_SAFE_METADATA = frozenset(
    {"count", "id", "ids", "length", "metadata", "redact", "redacted", "sanitized", "status", "summary"}
)
_SERIALIZERS = frozenset({"dict", "json", "model_dump", "model_dump_json"})
_SANITIZERS = frozenset({"redact", "sanitize", "summarize"})
_MUTATING_METHODS = frozenset(
    {"append", "clear", "extend", "insert", "pop", "popitem", "remove", "reverse", "setdefault", "sort", "update"}
)


_Position = tuple[int, int]


@dataclass(frozen=True, slots=True)
class _Binding:
    value: ast.expr
    position: _Position


@dataclass(frozen=True, slots=True)
class _SuiteFacts:
    bindings: Mapping[str, _Binding]
    statement_positions: Mapping[int, int]


@dataclass(frozen=True, slots=True)
class _AnalysisFacts:
    suites: Mapping[int, _SuiteFacts]
    statement_suites: Mapping[int, int]
    parents: Mapping[ast.AST, ast.AST]


def _reference_tokens(value: ast.expr) -> tuple[str, ...]:
    match value:
        case ast.Name(id=name):
            return tuple(identifier_tokens(name))
        case ast.Attribute(value=receiver, attr=attribute):
            return (*_reference_tokens(receiver), *identifier_tokens(attribute))
        case ast.Subscript(value=receiver, slice=ast.Constant(value=str() as key)):
            metadata = tuple(word for word in identifier_tokens(key) if word in _SAFE_METADATA or word == "not")
            return (*_reference_tokens(receiver), *metadata)
        case ast.Subscript(value=receiver):
            return _reference_tokens(receiver)
        case ast.Await(value=awaited):
            return _reference_tokens(awaited)
        case ast.Call(func=ast.Attribute(value=receiver, attr=method), args=[], keywords=keywords) if (
            method in _SERIALIZERS and all(keyword.arg == "mode" for keyword in keywords)
        ):
            return (*_reference_tokens(receiver), *identifier_tokens(method))
        case _:
            return ()


def _is_body_reference(value: ast.expr, bodies: frozenset[str]) -> bool:
    match value:
        case ast.Name(id=name):
            return name in bodies
        case ast.Call(func=ast.Attribute(value=ast.Name(id=name), attr=method), args=[], keywords=keywords):
            return name in bodies and method in _SERIALIZERS and all(keyword.arg == "mode" for keyword in keywords)
        case _:
            return False


def _is_safe_transform(value: ast.expr) -> bool:
    if _is_bounded_view(value):
        return True
    if not isinstance(value, ast.Call):
        return False
    function = value.func
    function_name = (
        function.id if isinstance(function, ast.Name) else function.attr if isinstance(function, ast.Attribute) else ""
    )
    if function_name in _SANITIZERS:
        return True
    return (
        isinstance(function, ast.Attribute)
        and function.attr in _SERIALIZERS
        and any(keyword.arg in {"include", "exclude"} for keyword in value.keywords)
    )


def _is_bounded_view(value: ast.expr) -> bool:
    match value:
        case (
            ast.Subscript(slice=ast.Slice(upper=ast.expr()))
            | ast.Call(func=ast.Attribute(attr="keys"), args=[], keywords=[])
        ):
            return True
        case ast.Call(func=ast.Name(id="list"), args=[inner], keywords=[]):
            return _is_bounded_view(inner)
        case _:
            return False


def _is_secret_reference(value: ast.expr) -> bool:
    return any(is_secret_name(token) for token in _reference_tokens(value))


def _logging_payloads(
    node: ast.Call, facts: _SuiteFacts | None, *, statement_index: int, bodies: frozenset[str]
) -> list[ast.expr]:
    sink_position = statement_index, node.col_offset
    values: list[ast.expr] = []
    for argument in node.args:
        values.extend(_resolved_payloads(argument, facts, sink_position=sink_position, bodies=bodies))
    for keyword in node.keywords:
        values.extend(_resolved_keyword_payloads(keyword, facts, sink_position=sink_position, bodies=bodies))
    return list({(value.lineno, value.col_offset): value for value in values}.values())


@final
class NoWholeRequestResponsePayloadInLog(Rule):
    id: str = "no-whole-request-response-payload-in-log"
    code: str = "SARJ436"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Whole request or response payloads passed to logging calls require review.",
        rationale=(
            "Request and response bodies often contain personal, financial, or echoed authentication data, while "
            "log sinks commonly have broader readership and longer retention."
        ),
        remediation=(
            "Log explicit non-sensitive metadata such as request IDs, response status, counts, or a deliberately "
            "sanitized summary. Suppress with a rationale when the payload type is proven public and bounded."
        ),
        category=RuleCategory.SECURITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Detection follows direct request/response body, content, data, JSON, payload, and text references through stable same-block aliases, interpolation, and immutable literal logging mappings.",
            "Inside a FastAPI route, a parameter declared with an explicit `Body()` marker is a request payload whatever its name, when logged bare, through a whole-model serializer, or by interpolation; its attributes and counts are not.",
            "Generic request or response objects, unrelated body/payload values, explicitly sanitized summaries, mutated or branch-dependent aliases, dynamic containers, route bodies FastAPI infers without a `Body()` marker, and interprocedural flows are excluded.",
            "Slices with an upper bound and key-name listings such as `list(body.keys())` are treated as bounded summaries, even when the bound is computed; open-ended slices such as `body[-500:]` still report.",
        ),
        examples={
            "response-payload-logged": RuleExample(
                title="Whole response payload passed to a logger",
                outcome=ExampleOutcome.MATCH,
                files={
                    "service.py": "response_body = response.json()\nlogger.error('provider failed', response_body=response_body)\n"
                },
                focus_path="service.py",
                expected_count=1,
                public=True,
            ),
            "response-metadata-logged": RuleExample(
                title="Only explicit response metadata is logged",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "service.py": "logger.error('provider failed', request_id=request.id, response_status=response.status_code)\n"
                },
                focus_path="service.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        path = context.path
        if context.tree is None:
            return []
        calls = [node for node in context.nodes(ast.Call) if _is_logging_call(node)]
        if not calls:
            return []
        facts = _analysis_facts(context, calls)
        route_bodies: dict[int, frozenset[str]] = {}
        diagnostics: list[Diagnostic] = []
        for node in calls:
            statement = _containing_statement(node, facts.parents)
            suite_id = facts.statement_suites.get(id(statement)) if statement is not None else None
            suite = facts.suites.get(suite_id) if suite_id is not None else None
            statement_index = suite.statement_positions.get(id(statement), -1) if suite is not None else -1
            function = _enclosing_function(node, facts.parents)
            if function is None:
                bodies: frozenset[str] = frozenset()
            elif id(function) in route_bodies:
                bodies = route_bodies[id(function)]
            else:
                bodies = route_bodies[id(function)] = _explicit_body_parameters(context, function)
            values = _logging_payloads(node, suite, statement_index=statement_index, bodies=bodies)
            diagnostics.extend(_diagnostic(path, value) for value in values)
        return diagnostics


def _is_logging_call(node: ast.Call) -> bool:
    return isinstance(node.func, ast.Attribute) and node.func.attr in LOG_METHODS and is_logger_expr(node.func.value)


def _resolved_keyword_payloads(
    keyword: ast.keyword,
    facts: _SuiteFacts | None,
    *,
    sink_position: _Position,
    bodies: frozenset[str],
) -> tuple[ast.expr, ...]:
    if keyword.arg is None or keyword.arg == "extra":
        return _resolved_payloads(keyword.value, facts, sink_position=sink_position, bodies=bodies, mapping_only=True)
    return _resolved_payloads(keyword.value, facts, sink_position=sink_position, bodies=bodies, label=keyword.arg)


def _resolved_payloads(
    value: ast.expr,
    facts: _SuiteFacts | None,
    *,
    sink_position: _Position,
    bodies: frozenset[str],
    label: str | None = None,
    mapping_only: bool = False,
    resolving: frozenset[str] = frozenset(),
) -> tuple[ast.expr, ...]:
    if _is_safe_transform(value) or _is_secret_reference(value):
        return ()
    alias = _resolved_alias(value, facts, sink_position=sink_position, resolving=resolving)
    if alias is not None:
        alias_name, alias_value = alias
        return _resolved_payloads(
            alias_value,
            facts,
            sink_position=sink_position,
            bodies=bodies,
            label=label,
            mapping_only=mapping_only,
            resolving=resolving | {alias_name},
        )
    if not mapping_only and (_is_body_reference(value, bodies) or _is_payload_reference(value, label=label)):
        return (value,)
    if isinstance(value, ast.Dict):
        return _mapping_payloads(value, facts, sink_position=sink_position, bodies=bodies, resolving=resolving)
    if mapping_only:
        return ()
    return tuple(
        payload
        for candidate in _interpolation_values(value)
        for payload in _resolved_payloads(
            candidate, facts, sink_position=sink_position, bodies=bodies, resolving=resolving
        )
    )


def _resolved_alias(
    value: ast.expr,
    facts: _SuiteFacts | None,
    *,
    sink_position: _Position,
    resolving: frozenset[str],
) -> tuple[str, ast.expr] | None:
    if not isinstance(value, ast.Name) or facts is None or value.id in resolving:
        return None
    binding = facts.bindings.get(value.id)
    if binding is None or binding.position >= sink_position:
        return None
    return value.id, binding.value


def _mapping_payloads(
    value: ast.Dict,
    facts: _SuiteFacts | None,
    *,
    sink_position: _Position,
    bodies: frozenset[str],
    resolving: frozenset[str],
) -> tuple[ast.expr, ...]:
    payloads: list[ast.expr] = []
    for key, item in zip(value.keys, value.values, strict=True):
        item_label = key.value if isinstance(key, ast.Constant) and isinstance(key.value, str) else None
        payloads.extend(
            _resolved_payloads(
                item,
                facts,
                sink_position=sink_position,
                bodies=bodies,
                label=item_label,
                resolving=resolving,
            )
        )
    return tuple(payloads)


def _interpolation_values(value: ast.expr) -> tuple[ast.expr, ...]:
    match value:
        case ast.JoinedStr(values=parts):
            return tuple(part.value for part in parts if isinstance(part, ast.FormattedValue))
        case ast.BinOp(op=ast.Mod(), right=right):
            return tuple(right.elts) if isinstance(right, (ast.Tuple, ast.List)) else (right,)
        case ast.BinOp(op=ast.Add(), left=left, right=right):
            return left, right
        case ast.Call(func=ast.Attribute(value=ast.Constant(value=str()), attr="format"), args=args, keywords=words):
            return *args, *(keyword.value for keyword in words)
        case _:
            return ()


def _is_payload_reference(value: ast.expr, *, label: str | None = None) -> bool:
    if _is_safe_transform(value) or _is_secret_reference(value):
        return False
    tokens = (*identifier_tokens(label or ""), *_reference_tokens(value))
    if not tokens or ("not" not in tokens and any(token in _SAFE_METADATA for token in tokens)):
        return False
    return bool(_REQUEST_RESPONSE.intersection(tokens) and _PAYLOAD_TERMINALS.intersection(tokens))


def _analysis_facts(context: PythonFileContext, calls: Sequence[ast.Call]) -> _AnalysisFacts:
    suites: dict[int, _SuiteFacts] = {}
    statement_suites: dict[int, int] = {}
    parents = context.parents
    owners: set[ast.AST] = set()
    for call in calls:
        statement = _containing_statement(call, parents)
        owner = parents.get(statement) if statement is not None else None
        if owner is not None:
            owners.add(owner)
    for owner in owners:
        for field_name in owner._fields:
            statements = _statement_list(
                getattr(  # sarj-noqa: SARJ557 -- Inspect parser-declared fields across heterogeneous AST node types.
                    owner, field_name, None
                )
            )
            if statements is None:
                continue
            suite_id = len(suites)
            suites[suite_id] = _facts_for_statements(statements)
            statement_suites.update((id(statement), suite_id) for statement in statements)
    return _AnalysisFacts(suites, statement_suites, parents)


def _statement_list(value: object) -> list[ast.stmt] | None:
    if not object_list(value):
        return None
    ast_items: list[ast.AST] = [item for item in value if isinstance(item, ast.AST)]
    if not ast_items or not all(isinstance(item, ast.stmt) for item in ast_items):
        return None
    return [item for item in ast_items if isinstance(item, ast.stmt)]


def _facts_for_statements(statements: Sequence[ast.stmt]) -> _SuiteFacts:
    counts: Counter[str] = Counter()
    candidates: dict[str, _Binding] = {}
    mutated: set[str] = set()
    positions = {id(statement): index for index, statement in enumerate(statements)}
    for index, statement in enumerate(statements):
        bound_names = _bound_names(statement)
        counts.update(bound_names)
        binding = _direct_binding(statement)
        if binding is not None:
            candidates[binding[0]] = _Binding(binding[1], (index, 0))
        mutated.update(_mutated_names(statement))
    return _SuiteFacts(
        {name: binding for name, binding in candidates.items() if counts[name] == 1 and name not in mutated},
        positions,
    )


def _direct_binding(statement: ast.stmt) -> tuple[str, ast.expr] | None:
    match statement:
        case ast.Assign() if len(statement.targets) == 1 and isinstance(statement.targets[0], ast.Name):
            return statement.targets[0].id, statement.value
        case ast.AnnAssign() if isinstance(statement.target, ast.Name) and statement.value is not None:
            return statement.target.id, statement.value
        case _:
            pass
    return None


def _bound_names(statement: ast.stmt) -> tuple[str, ...]:
    names: list[str] = []
    stack: list[ast.AST] = [statement]
    while stack:
        node = stack.pop()
        if node is not statement and isinstance(
            node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)
        ):
            continue
        match node:
            case ast.Name() if isinstance(node.ctx, (ast.Store, ast.Del)):
                names.append(node.id)
            case ast.ExceptHandler() if node.name is not None:
                names.append(node.name)
            case _:
                pass
        stack.extend(child_nodes(node))
    return tuple(names)


def _mutated_names(statement: ast.stmt) -> frozenset[str]:
    names: set[str] = set()
    for node in walk_ast(statement):
        if isinstance(node, (ast.Subscript, ast.Attribute)) and isinstance(node.ctx, (ast.Store, ast.Del)):
            root = _root_name(node)
            if root is not None:
                names.add(root)
        elif (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in _MUTATING_METHODS
            and (root := _root_name(node.func.value)) is not None
        ):
            names.add(root)
    return frozenset(names)


def _enclosing_function(
    node: ast.AST, parents: Mapping[ast.AST, ast.AST]
) -> ast.FunctionDef | ast.AsyncFunctionDef | None:
    current = parents.get(node)
    while current is not None and not isinstance(
        current, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)
    ):
        current = parents.get(current)
    return current if isinstance(current, (ast.FunctionDef, ast.AsyncFunctionDef)) else None


def _explicit_body_parameters(
    context: PythonFileContext, function: ast.FunctionDef | ast.AsyncFunctionDef
) -> frozenset[str]:
    if not function.decorator_list or "fastapi" not in context.source or not context.fastapi.routes(function):
        return frozenset()
    fastapi = context.fastapi
    arguments = function.args
    positional = [*arguments.posonlyargs, *arguments.args]
    defaults = {
        **dict(zip(positional[len(positional) - len(arguments.defaults) :], arguments.defaults, strict=True)),
        **dict(zip(arguments.kwonlyargs, arguments.kw_defaults, strict=True)),
    }
    rebound = {name for statement in function.body for name in _bound_names(statement)}
    bodies: set[str] = set()
    for parameter in (*positional, *arguments.kwonlyargs):
        parts = fastapi.annotated_parts(parameter.annotation)
        candidates = (*(parts.metadata if parts is not None else ()), defaults.get(parameter))
        markers = [marker.name for node in candidates if node is not None and (marker := fastapi.marker(node))]
        if markers and all(name == "Body" for name in markers) and parameter.arg not in rebound:
            bodies.add(parameter.arg)
    return frozenset(bodies)


def _containing_statement(node: ast.AST, parents: Mapping[ast.AST, ast.AST]) -> ast.stmt | None:
    current: ast.AST | None = node
    while current is not None and not isinstance(current, ast.stmt):
        current = parents.get(current)
    return current


def _diagnostic(path: Path, value: ast.expr) -> Diagnostic:
    return Diagnostic(
        path=path,
        line=value.lineno,
        col=value.col_offset + 1,
        code="SARJ436",
        message=(
            "Whole request or response payload may expose sensitive data to log readers — log explicit metadata "
            "or a sanitized summary instead."
        ),
        severity=Severity.ERROR,
    )
