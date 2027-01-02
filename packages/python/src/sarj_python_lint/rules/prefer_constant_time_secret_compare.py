from __future__ import annotations

import ast
from dataclasses import dataclass
from itertools import pairwise
from operator import attrgetter
import re
from typing import TYPE_CHECKING, ClassVar, NamedTuple, override

from sarj_python_lint._secret_names import identifier_tokens, is_secret_name, leading_word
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
from sarj_python_lint.rules._ast_index import children, nodes
from sarj_python_lint.rules._ast_names import (
    root_name as _root_name,
    terminal_name as _terminal_name,
)
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from collections.abc import Collection, Iterable, Iterator, Mapping, Sequence, Set as AbstractSet
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._ast_index import NodeIndex


_AUTH_WORDS = frozenset(
    {
        "apikey",
        "authorization",
        "bearer",
        "credential",
        "credentials",
        "hmac",
        "jwt",
        "passwd",
        "password",
        "passwords",
        "secret",
        "secrets",
        "signature",
        "signatures",
        "token",
    }
)
_CATEGORY_WORDS = frozenset({"kind", "kinds", "type", "types"})
_DESCRIPTOR_WORDS = frozenset(
    {"id", "ids", "kind", "kinds", "name", "names", "permission", "permissions", "scope", "scopes", "type", "types"}
)
_EXTERNAL_PREFIXES = frozenset(
    {"given", "incoming", "presented", "provided", "received", "request", "submitted", "supplied"}
)
_EXPECTED_PREFIXES = frozenset({"configured", "current", "expected", "known", "stored"})
_AUTH_MAPPING_WORDS = frozenset({"authorization", "cookies", "headers", "path_params", "query_params"})
_REQUEST_ROOTS = frozenset({"req", "request", "websocket", "ws"})
_STORED_OWNER_WORDS = frozenset({"config", "configuration", "self", "session", "settings"})
_STORED_OWNER_SUFFIXES = frozenset({"config", "configuration", "settings"})
_EXTERNAL_PARAM_MARKERS = frozenset({"Cookie", "Header", "Path", "Query"})
_HEADER_OR_COOKIE_MARKERS = frozenset({"Cookie", "Header"})
_PUBLIC_SENTINELS = frozenset({"", "MISSING", "NOT_CHANGED", "PLACEHOLDER", "UNSET", "WILDCARD"})
_PUBLIC_AUTH_SCHEMES = frozenset({"BASIC", "BEARER", "DIGEST"})
_ENV_CALLS = frozenset({"getenv"})
_ENV_MAPPINGS = frozenset({"environ"})
_FROM_GETENV_PREFIX = "from:getenv:"
_FROM_ENVIRON_PREFIX = "from:environ:"
_EQUALITY_DUNDERS = frozenset({"__eq__", "__ne__"})
_ZERO_ARG_NORMALIZERS = frozenset({"casefold", "get_secret_value", "lower", "upper"})
_STRIP_NORMALIZERS = frozenset({"lstrip", "rstrip", "strip"})
_AFFIX_NORMALIZERS = frozenset({"removeprefix", "removesuffix"})
_CODEC_NORMALIZERS = frozenset({"decode", "encode"})
_CODEC_KEYWORDS = frozenset({"encoding", "errors"})
_COLLECTION_CONSTRUCTORS = frozenset({"frozenset", "list", "set", "tuple"})
_PAIR_OPERAND_COUNT = 2
_ENCODE_ARGUMENT_LIMIT = 2
_IN_COLLECTION_RE = re.compile(r"\bin\s*(?:\{|\[|\(|(?:frozen)?set\(|tuple\(|list\()")
_AUTH_PREFILTER_RE = re.compile(
    r"token|secret|passw|api[^a-z0-9]*key|auth|bearer|cred|hmac|jwt|signat|header|cookie|query_params|path_params",
    re.IGNORECASE,
)


type _ScopeNode = ast.Module | ast.FunctionDef | ast.AsyncFunctionDef
type _AssignmentNode = ast.Assign | ast.AnnAssign | ast.NamedExpr


class _Role(NamedTuple):
    external: bool
    expected: bool
    password: bool = False


_NEUTRAL = _Role(external=False, expected=False)


@dataclass(frozen=True, order=True, slots=True)
class _Position:
    line: int
    col: int


@dataclass(frozen=True, slots=True)
class _TimedRole:
    position: _Position
    role: _Role


@dataclass(frozen=True, slots=True)
class _EvalContext:
    roles: _Roles
    position: _Position
    dominant_roles: Mapping[str, _Role] | None
    strict_env: bool


@dataclass(frozen=True, slots=True)
class _FlowState:
    env: Mapping[str, _Role]
    assigned: frozenset[str]
    exits: bool


@dataclass(frozen=True, slots=True)
class _ParamSpec:
    argument: ast.arg
    default: ast.expr | None


class _AssignmentParts(NamedTuple):
    target: str | None
    value: ast.expr | None


class _Roles:
    def __init__(self, environment_names: frozenset[str]) -> None:
        self.bindings: dict[str, list[_TimedRole]] = {}
        self.environment_names: frozenset[str] = environment_names
        self.compare_envs: dict[int, dict[str, _Role]] = {}
        self.credential_params: frozenset[str] = frozenset()
        self.final_env: Mapping[str, _Role] = {}

    def add(self, name: str, role: _Role, position: _Position) -> None:
        self.bindings.setdefault(name, []).append(_TimedRole(position=position, role=role))

    def role(self, name: str, position: _Position) -> _Role | None:
        candidates = (binding for binding in self.bindings.get(name, ()) if binding.position <= position)
        latest = max(candidates, default=None, key=attrgetter("position"))
        return latest.role if latest is not None else None


class PreferConstantTimeSecretCompare(Rule):
    id: str = "prefer-constant-time-secret-compare"
    code: str = "SARJ011"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Externally supplied authenticators are compared with timing-sensitive equality.",
        rationale=(
            "Ordinary equality may short-circuit based on matching content when attacker-controlled credentials are "
            "checked against configured secret state."
        ),
        remediation=(
            "For opaque tokens and MACs, normalize both operands to the same supported type and use "
            "`hmac.compare_digest`; for passwords, use the password-hashing library's verification API."
        ),
        category=RuleCategory.SECURITY,
        autofix=AutofixPolicy.SAFE,
        limitations=(
            "The diagnostic requires evidence of an externally supplied credential and configured or stored secret state.",
            "Containing callables must also be ordinary synchronous nongenerators with proven inert execution; unknown callouts, properties, overloads, reachable frame-exporting exceptions, and helper references crossing additional function, class, lambda, or comprehension scopes prevent fixes.",
            "Adjacent equality pairs, collection-literal membership (`in`/`not in`), SecretStr unwrapping, common string/bytes normalization, and dominating same-scope aliases across control-flow blocks from headers, cookies, settings, or environment are traced.",
            "Generated files, tests, test-support modules, equality methods, public sentinels, and type-like values are excluded.",
            "`compare_digest` requires compatible ASCII string or bytes-like operands and may still reveal type or length.",
            "Automatic fixes require a closed private nested synchronous helper whose two required local operands are forwarded directly from its containing function parameters. Three existing defaults must already capture canonical compare_digest, type and bytes; every closed call omits those defaults. Only captured exact-type guards, the equality return and False fallback are allowed; unknown calls, attribute/subscript reads, imports, mutations, frame escapes, comments and type-parameter shadows abstain. No bindings, captures or imports are added; the intended timing behavior changes.",
        ),
        examples={
            "request-api-key-equality": RuleExample(
                title="Request API key uses ordinary equality",
                outcome=ExampleOutcome.MATCH,
                files={
                    "auth.py": 'def authenticated(request, settings):\n    return request.headers["X-API-Key"] == settings.api_key\n'
                },
                focus_path="auth.py",
                expected_count=1,
                public=True,
            ),
            "guarded-bytes-autofix": RuleExample(
                title="Reuse a captured canonical comparison after exact bytes guards",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/auth.py": 'from hmac import compare_digest\ncompare_digest(b"a", b"b")\ndef authenticate(provided_token, expected_token):\n    def _check(provided_token, expected_token, _compare=compare_digest, _type=type, _bytes=bytes):\n        if _type(provided_token) is _bytes and _type(expected_token) is _bytes:\n            return provided_token == expected_token\n        return False\n    return _check(provided_token, expected_token)\n'
                },
                fixed_files={
                    "app/auth.py": 'from hmac import compare_digest\ncompare_digest(b"a", b"b")\ndef authenticate(provided_token, expected_token):\n    def _check(provided_token, expected_token, _compare=compare_digest, _type=type, _bytes=bytes):\n        if _type(provided_token) is _bytes and _type(expected_token) is _bytes:\n            return _compare(provided_token, expected_token)\n        return False\n    return _check(provided_token, expected_token)\n'
                },
                focus_path="app/auth.py",
                expected_count=1,
            ),
            "request-api-key-constant-time": RuleExample(
                title="Request API key uses constant-time comparison",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "auth.py": 'import hmac\n\ndef authenticated(request, settings):\n    provided = request.headers["X-API-Key"]\n    return hmac.compare_digest(provided.encode("utf-8"), settings.api_key.encode("utf-8"))\n'
                },
                focus_path="auth.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description: str = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if _skip_context(context) or context.tree is None:
            return []
        return _check_tree(context.path, context.source, context.tree, context, self.code)


def _skip_context(context: PythonFileContext) -> bool:
    source = context.source
    if context.generated or is_test_path(context.path) or is_test_support_path(context.path):
        return True
    has_operator = "==" in source or "!=" in source or _IN_COLLECTION_RE.search(source) is not None
    return not has_operator or _AUTH_PREFILTER_RE.search(source) is None


def _check_tree(
    path: Path,
    source: str,
    tree: ast.Module,
    context: PythonFileContext,
    code: str,
) -> list[Diagnostic]:
    parents = context.parents
    role_cache: dict[int, _Roles] = {}
    environment_names = _environment_names(tree)
    module_roles_cache: dict[str, _Role] | None = None
    dunder_compares = _equality_dunder_compares(tree, source, node_index=context.node_index)
    diagnostics: list[Diagnostic] = []
    for comparison in context.nodes(ast.Compare):
        if id(comparison) in dunder_compares or not _has_candidate_op(comparison):
            continue
        operands = [comparison.left, *comparison.comparators]
        if _is_password_confirmation_pair(operands):
            continue
        scope = _enclosing_scope(comparison, parents, tree)
        if id(scope) not in role_cache:
            role_cache[id(scope)] = _roles_for_scope(scope, environment_names)
        roles = role_cache[id(scope)]
        if scope is not tree and module_roles_cache is None:
            module_roles_cache = _module_final_roles(tree, environment_names)
        eval_ctx = _comparison_eval_context(
            comparison, parents, roles, module_roles_cache if scope is not tree else None
        )
        operand_roles = [_operand_role_ctx(operand, eval_ctx) for operand in operands]
        if (unsafe_pair := _unsafe_authentication_pair(comparison, operands, operand_roles, eval_ctx)) is None:
            continue
        diagnostics.append(
            Diagnostic(
                path=path,
                line=comparison.lineno,
                col=comparison.col_offset + 1,
                code=code,
                severity=Severity.ERROR,
                message=_message(unsafe_pair),
            )
        )
    return sorted(diagnostics, key=lambda item: (item.line, item.col))


def _comparison_eval_context(
    comparison: ast.Compare,
    parents: Mapping[ast.AST, ast.AST],
    roles: _Roles,
    module_roles: Mapping[str, _Role] | None,
) -> _EvalContext:
    position = _Position(comparison.lineno, comparison.col_offset)
    compare_env = roles.compare_envs.get(id(comparison))
    merged: dict[str, _Role] = {}
    if module_roles:
        merged.update(module_roles)
    if compare_env is not None:
        merged.update(compare_env)
    merged.update(_dominating_walrus_roles(comparison, parents, roles, position, merged))
    return _EvalContext(roles=roles, position=position, dominant_roles=merged, strict_env=compare_env is not None)


def _has_candidate_op(comparison: ast.Compare) -> bool:
    for index, operation in enumerate(comparison.ops):
        match operation:
            case ast.Eq() | ast.NotEq():
                return True
            case ast.In() | ast.NotIn() if _collection_literal_elements(comparison.comparators[index]) is not None:
                return True
            case _:
                pass
    return False


def _unsafe_authentication_pair(
    comparison: ast.Compare,
    operands: Sequence[ast.expr],
    operand_roles: list[_Role],
    eval_ctx: _EvalContext,
) -> list[_Role] | None:
    for index, operation in enumerate(comparison.ops):
        match operation:
            case ast.Eq() | ast.NotEq():
                pair = operand_roles[index : index + 2]
                if _has_authentication_pair(pair) and not _is_password_confirmation_pair(operands[index : index + 2]):
                    return pair
            case ast.In() | ast.NotIn():
                if (elements := _collection_literal_elements(operands[index + 1])) is None:
                    continue
                left_operand = operands[index]
                left_role = operand_roles[index]
                for element in elements:
                    pair = [left_role, _operand_role_ctx(element, eval_ctx)]
                    if _has_authentication_pair(pair) and not _is_password_confirmation_pair((left_operand, element)):
                        return pair
            case _:
                pass
    return None


def _collection_literal_elements(node: ast.expr) -> Sequence[ast.expr] | None:
    match node:
        case ast.Set(elts=elts) | ast.Tuple(elts=elts) | ast.List(elts=elts):
            return elts
        case ast.Call(
            func=ast.Name(id=name), args=[ast.Set(elts=elts) | ast.Tuple(elts=elts) | ast.List(elts=elts)], keywords=[]
        ) if name in _COLLECTION_CONSTRUCTORS:
            return elts
        case _:
            return None


def _message(roles: Sequence[_Role]) -> str:
    if any(role.password for role in roles):
        return "password equality may leak information; use the password-hashing library's verification API"
    return (
        "equality on an externally supplied authenticator may short-circuit; normalize both operands to the same "
        "supported type and use `hmac.compare_digest(a, b)`"
    )


def _has_authentication_pair(roles: Sequence[_Role]) -> bool:
    if len(roles) != _PAIR_OPERAND_COUNT:
        return False
    left, right = roles
    return (left.external and right.expected) or (right.external and left.expected)


def _roles_for_scope(
    scope: _ScopeNode,
    module_environment_names: frozenset[str],
) -> _Roles:
    shadowed: frozenset[str] = _bound_names(scope) if not isinstance(scope, ast.Module) else frozenset()
    roles = _Roles(_filter_shadowed_env(module_environment_names, shadowed))
    env: dict[str, _Role] = {}
    if isinstance(scope, (ast.FunctionDef, ast.AsyncFunctionDef)):
        cred_params: set[str] = set()
        for spec in _parameter_defaults(scope.args):
            role = _parameter_role(spec.argument, spec.default)
            roles.add(spec.argument.arg, role, _Position(scope.lineno, -1))
            env[spec.argument.arg] = role
            if _is_http_auth_credentials_annotation(spec.argument.annotation):
                cred_params.add(spec.argument.arg)
        roles.credential_params = frozenset(cred_params)
    roles.final_env = _walk_block(scope.body, env, frozenset(), roles).env
    return roles


def _module_final_roles(tree: ast.Module, environment_names: frozenset[str]) -> dict[str, _Role]:
    roles = _Roles(environment_names)
    state = _FlowState(env={}, assigned=frozenset(), exits=False)
    for statement in tree.body:
        match statement:
            case ast.Assign():
                state = _walk_assign(statement, state.env, state.assigned, roles)
            case ast.AnnAssign():
                state = _walk_ann_assign(statement, state.env, state.assigned, roles)
            case _:
                pass
    return {name: role for name, role in state.env.items() if role.external or role.expected}


def _filter_shadowed_env(environment_names: frozenset[str], shadowed: frozenset[str]) -> frozenset[str]:
    if not shadowed:
        return environment_names
    kept: set[str] = set()
    for entry in environment_names:
        if entry.startswith(_FROM_GETENV_PREFIX):
            name = entry[len(_FROM_GETENV_PREFIX) :]
        elif entry.startswith(_FROM_ENVIRON_PREFIX):
            name = entry[len(_FROM_ENVIRON_PREFIX) :]
        else:
            name = entry
        if name not in shadowed:
            kept.add(entry)
    return frozenset(kept)


def _parameter_defaults(args: ast.arguments) -> Iterator[_ParamSpec]:
    positional = [*args.posonlyargs, *args.args]
    offset = len(positional) - len(args.defaults)
    for idx, argument in enumerate(positional):
        default = args.defaults[idx - offset] if idx >= offset else None
        yield _ParamSpec(argument=argument, default=default)
    for argument, default in zip(args.kwonlyargs, args.kw_defaults, strict=True):
        yield _ParamSpec(argument=argument, default=default)


def _parameter_role(argument: ast.arg, default: ast.expr | None) -> _Role:
    if (marker_role := _external_param_marker_role(argument, default)) is not None:
        return marker_role
    if argument.arg.lower() in _AUTH_MAPPING_WORDS:
        return _Role(external=True, expected=False)
    return _name_role(argument.arg)


def _external_param_marker_role(argument: ast.arg, default: ast.expr | None) -> _Role | None:
    calls: list[ast.Call] = []
    if isinstance(default, ast.Call):
        calls.append(default)
    if argument.annotation is not None:
        calls.extend(_annotated_metadata_calls(argument.annotation))
    for call in calls:
        marker_name = _terminal_name(call.func)
        if marker_name not in _EXTERNAL_PARAM_MARKERS:
            continue
        if (alias_text := _marker_alias_literal(call)) is not None and _is_auth_key_text(alias_text):
            return _Role(
                external=True,
                expected=False,
                password=_node_name_is_password(argument.arg) or _node_name_is_password(alias_text),
            )
        if _is_authenticator_name(argument.arg) or (
            marker_name in _HEADER_OR_COOKIE_MARKERS and argument.arg.lower() == "token"
        ):
            return _Role(external=True, expected=False, password=_node_name_is_password(argument.arg))
    return None


def _annotated_metadata_calls(annotation: ast.expr) -> list[ast.Call]:
    if (
        not isinstance(annotation, ast.Subscript)
        or _terminal_name(annotation.value) != "Annotated"
        or not isinstance(annotation.slice, ast.Tuple)
        or len(annotation.slice.elts) < _PAIR_OPERAND_COUNT
    ):
        return []
    return [elt for elt in annotation.slice.elts[1:] if isinstance(elt, ast.Call)]


def _is_http_auth_credentials_annotation(annotation: ast.expr | None) -> bool:
    if annotation is None:
        return False
    inner = annotation
    if (
        isinstance(annotation, ast.Subscript)
        and _terminal_name(annotation.value) == "Annotated"
        and isinstance(annotation.slice, ast.Tuple)
        and annotation.slice.elts
    ):
        inner = annotation.slice.elts[0]
    return _annotation_mentions_name(inner, "HTTPAuthorizationCredentials")


def _annotation_mentions_name(node: ast.expr, target: str) -> bool:
    match node:
        case ast.Name(id=name):
            return name == target
        case ast.Attribute(attr=attr):
            return attr == target
        case ast.BinOp(op=ast.BitOr(), left=left, right=right):
            return _annotation_mentions_name(left, target) or _annotation_mentions_name(right, target)
        case ast.Subscript(value=value, slice=slice_expr) if _terminal_name(value) in {"Optional", "Union"}:
            elts = slice_expr.elts if isinstance(slice_expr, ast.Tuple) else [slice_expr]
            return any(_annotation_mentions_name(elt, target) for elt in elts)
        case _:
            return False


def _marker_alias_literal(call: ast.Call) -> str | None:
    for keyword in call.keywords:
        if (
            keyword.arg in {"alias", "validation_alias"}
            and isinstance(keyword.value, ast.Constant)
            and isinstance(keyword.value.value, str)
        ):
            return keyword.value.value
    return None


def _walk_block(
    statements: Sequence[ast.stmt],
    env: Mapping[str, _Role],
    assigned: Collection[str],
    roles: _Roles,
) -> _FlowState:
    current = _FlowState(env=dict(env), assigned=frozenset(assigned), exits=False)
    for statement in statements:
        next_state = _walk_statement(statement, current.env, current.assigned, roles)
        if not current.exits:
            current = next_state
    return current


def _walk_statement(
    statement: ast.stmt,
    env: Mapping[str, _Role],
    assigned: Collection[str],
    roles: _Roles,
) -> _FlowState:
    match statement:
        case ast.Assign():
            return _walk_assign(statement, env, assigned, roles)
        case ast.AnnAssign():
            return _walk_ann_assign(statement, env, assigned, roles)
        case ast.If():
            return _walk_if(statement, env, assigned, roles)
        case ast.Try() | ast.TryStar():
            return _walk_try(statement, env, assigned, roles)
        case ast.With() | ast.AsyncWith():
            return _walk_with(statement, env, assigned, roles)
        case ast.For() | ast.AsyncFor():
            return _walk_for(statement, env, assigned, roles)
        case ast.While():
            return _walk_while(statement, env, assigned, roles)
        case ast.Match():
            return _walk_match(statement, env, assigned, roles)
        case _:
            return _walk_simple_statement(statement, env, assigned, roles)


def _walk_simple_statement(
    statement: ast.stmt,
    env: Mapping[str, _Role],
    assigned: Collection[str],
    roles: _Roles,
) -> _FlowState:
    out_env = dict(env)
    out_assigned = set(assigned)
    match statement:
        case ast.AugAssign():
            _visit_expr(statement.value, out_env, roles)
            return _FlowState(out_env, frozenset(out_assigned), exits=False)
        case ast.Return() | ast.Raise() | ast.Break() | ast.Continue():
            _visit_child_exprs(statement, out_env, roles)
            return _FlowState(out_env, frozenset(out_assigned), exits=True)
        case ast.FunctionDef() | ast.AsyncFunctionDef():
            _visit_function_header(statement, out_env, roles)
            out_env[statement.name] = _NEUTRAL
            out_assigned.add(statement.name)
            return _FlowState(out_env, frozenset(out_assigned), exits=False)
        case ast.ClassDef():
            _visit_class_header(statement, out_env, roles)
            out_env[statement.name] = _NEUTRAL
            out_assigned.add(statement.name)
            return _FlowState(out_env, frozenset(out_assigned), exits=False)
        case ast.Delete():
            for target in statement.targets:
                _neutralize_target(target, out_env, out_assigned)
            return _FlowState(out_env, frozenset(out_assigned), exits=False)
        case ast.Import() | ast.ImportFrom():
            for alias in statement.names:
                bound = alias.asname or alias.name.split(".", 1)[0]
                out_env[bound] = _NEUTRAL
                out_assigned.add(bound)
            return _FlowState(out_env, frozenset(out_assigned), exits=False)
        case _:
            _visit_child_exprs(statement, out_env, roles)
            return _FlowState(out_env, frozenset(out_assigned), exits=False)


def _visit_child_exprs(node: ast.AST, env: dict[str, _Role], roles: _Roles) -> None:
    for child in children(node):
        if isinstance(child, ast.expr):
            _visit_expr(child, env, roles)


def _visit_function_header(
    statement: ast.FunctionDef | ast.AsyncFunctionDef, env: dict[str, _Role], roles: _Roles
) -> None:
    for expr in statement.decorator_list:
        _visit_expr(expr, env, roles)
    for expr in statement.args.defaults:
        _visit_expr(expr, env, roles)
    for expr in statement.args.kw_defaults:
        if expr is not None:
            _visit_expr(expr, env, roles)


def _visit_class_header(statement: ast.ClassDef, env: dict[str, _Role], roles: _Roles) -> None:
    for expr in (*statement.decorator_list, *statement.bases):
        _visit_expr(expr, env, roles)
    for keyword in statement.keywords:
        _visit_expr(keyword.value, env, roles)


def _walk_assign(
    statement: ast.Assign,
    env: Mapping[str, _Role],
    assigned: Collection[str],
    roles: _Roles,
) -> _FlowState:
    out_env = dict(env)
    out_assigned = set(assigned)
    _visit_expr(statement.value, out_env, roles)
    position = _Position(statement.lineno, statement.col_offset)
    value_role = _operand_role(statement.value, roles, position, out_env, strict_env=True)
    for target in statement.targets:
        if isinstance(target, ast.Name):
            role = value_role
            if not (role.external or role.expected) and target.id not in out_assigned:
                role = _name_role(target.id)
            out_env[target.id] = role
            roles.add(target.id, role, position)
            out_assigned.add(target.id)
        else:
            _neutralize_target(target, out_env, out_assigned)
    return _FlowState(out_env, frozenset(out_assigned), exits=False)


def _walk_ann_assign(
    statement: ast.AnnAssign,
    env: Mapping[str, _Role],
    assigned: Collection[str],
    roles: _Roles,
) -> _FlowState:
    out_env = dict(env)
    out_assigned = set(assigned)
    if statement.value is None:
        return _FlowState(out_env, frozenset(out_assigned), exits=False)
    _visit_expr(statement.value, out_env, roles)
    position = _Position(statement.lineno, statement.col_offset)
    if isinstance(statement.target, ast.Name):
        role = _operand_role(statement.value, roles, position, out_env, strict_env=True)
        if not (role.external or role.expected) and statement.target.id not in out_assigned:
            role = _name_role(statement.target.id)
        out_env[statement.target.id] = role
        roles.add(statement.target.id, role, position)
        out_assigned.add(statement.target.id)
    else:
        _neutralize_target(statement.target, out_env, out_assigned)
    return _FlowState(out_env, frozenset(out_assigned), exits=False)


def _walk_if(
    statement: ast.If,
    env: Mapping[str, _Role],
    assigned: Collection[str],
    roles: _Roles,
) -> _FlowState:
    test_env = dict(env)
    _visit_expr(statement.test, test_env, roles)
    else_entry_env = dict(env)
    _apply_unconditional_walruses(statement.test, else_entry_env, roles)
    body_state = _walk_block(statement.body, test_env, assigned, roles)
    else_state = _walk_block(statement.orelse, else_entry_env, assigned, roles)
    if body_state.exits and else_state.exits:
        return _FlowState(dict(env), frozenset(assigned), exits=True)
    if body_state.exits:
        return _FlowState(else_state.env, else_state.assigned, exits=False)
    if else_state.exits:
        return _FlowState(body_state.env, body_state.assigned, exits=False)
    return _FlowState(
        _merge_branch_envs(env, (body_state.env, else_state.env)),
        body_state.assigned | else_state.assigned,
        exits=False,
    )


def _walk_try(
    statement: ast.Try | ast.TryStar,
    env: Mapping[str, _Role],
    assigned: Collection[str],
    roles: _Roles,
) -> _FlowState:
    body_state = _walk_block(statement.body, env, assigned, roles)
    orelse_state = _walk_block(statement.orelse, body_state.env, body_state.assigned, roles)
    live_envs: list[Mapping[str, _Role]] = []
    live_assigned = set(assigned)
    if not body_state.exits and not orelse_state.exits:
        live_envs.append(orelse_state.env)
        live_assigned |= orelse_state.assigned
    for handler in statement.handlers:
        handler_state = _walk_handler(handler, env, assigned, roles)
        if not handler_state.exits:
            live_envs.append(handler_state.env)
            live_assigned |= handler_state.assigned
    after_try_env = _merge_branch_envs(env, live_envs) if live_envs else dict(env)
    if statement.finalbody:
        final_state = _walk_block(statement.finalbody, after_try_env, live_assigned, roles)
        return _FlowState(final_state.env, final_state.assigned, exits=(not live_envs) or final_state.exits)
    return _FlowState(after_try_env, frozenset(live_assigned), exits=not live_envs)


def _walk_handler(
    handler: ast.ExceptHandler,
    env: Mapping[str, _Role],
    assigned: Collection[str],
    roles: _Roles,
) -> _FlowState:
    handler_env = dict(env)
    handler_assigned = set(assigned)
    if handler.name is not None:
        handler_env[handler.name] = _NEUTRAL
        handler_assigned.add(handler.name)
    return _walk_block(handler.body, handler_env, handler_assigned, roles)


def _walk_with(
    statement: ast.With | ast.AsyncWith,
    env: Mapping[str, _Role],
    assigned: Collection[str],
    roles: _Roles,
) -> _FlowState:
    out_env = dict(env)
    out_assigned = set(assigned)
    for item in statement.items:
        _visit_expr(item.context_expr, out_env, roles)
        if item.optional_vars is not None:
            _neutralize_target(item.optional_vars, out_env, out_assigned)
    return _walk_block(statement.body, out_env, out_assigned, roles)


def _walk_for(
    statement: ast.For | ast.AsyncFor,
    env: Mapping[str, _Role],
    assigned: Collection[str],
    roles: _Roles,
) -> _FlowState:
    iter_env = dict(env)
    _visit_expr(statement.iter, iter_env, roles)
    body_entry = dict(iter_env)
    body_assigned = set(assigned)
    _neutralize_target(statement.target, body_entry, body_assigned)
    body_state = _walk_block(statement.body, body_entry, body_assigned, roles)
    else_state = _walk_block(statement.orelse, iter_env, assigned, roles)
    return _FlowState(_merge_branch_envs(env, (env, body_state.env, else_state.env)), frozenset(assigned), exits=False)


def _walk_while(
    statement: ast.While,
    env: Mapping[str, _Role],
    assigned: Collection[str],
    roles: _Roles,
) -> _FlowState:
    test_env = dict(env)
    _visit_expr(statement.test, test_env, roles)
    body_state = _walk_block(statement.body, test_env, assigned, roles)
    else_state = _walk_block(statement.orelse, env, assigned, roles)
    return _FlowState(_merge_branch_envs(env, (env, body_state.env, else_state.env)), frozenset(assigned), exits=False)


def _walk_match(
    statement: ast.Match,
    env: Mapping[str, _Role],
    assigned: Collection[str],
    roles: _Roles,
) -> _FlowState:
    subject_env = dict(env)
    _visit_expr(statement.subject, subject_env, roles)
    live_envs: list[Mapping[str, _Role]] = []
    has_irrefutable = False
    for case in statement.cases:
        case_env = dict(subject_env)
        case_assigned = set(assigned)
        _neutralize_pattern(case.pattern, case_env, case_assigned)
        if case.guard is not None:
            _visit_expr(case.guard, case_env, roles)
        elif _is_irrefutable_pattern(case.pattern):
            has_irrefutable = True
        case_state = _walk_block(case.body, case_env, case_assigned, roles)
        if not case_state.exits:
            live_envs.append(case_state.env)
    if not has_irrefutable:
        live_envs.append(env)
    if not live_envs:
        return _FlowState(dict(env), frozenset(assigned), exits=True)
    return _FlowState(_merge_branch_envs(env, live_envs), frozenset(assigned), exits=False)


def _is_irrefutable_pattern(pattern: ast.pattern) -> bool:
    return isinstance(pattern, ast.MatchAs) and pattern.pattern is None


def _merge_branch_envs(
    base: Mapping[str, _Role],
    branches: Sequence[Mapping[str, _Role]],
) -> dict[str, _Role]:
    if not branches:
        return dict(base)
    merged: dict[str, _Role] = {}
    all_names: set[str] = set(base)
    for branch in branches:
        all_names.update(branch)
    for name in all_names:
        if all(name in branch for branch in branches):
            values = {branch[name] for branch in branches}
            if len(values) == 1:
                merged[name] = next(iter(values))
            elif name in base:
                merged[name] = _NEUTRAL
        elif name in base:
            merged[name] = _NEUTRAL
    return merged


def _neutralize_target(target: ast.expr, env: dict[str, _Role], assigned: set[str]) -> None:
    match target:
        case ast.Name(id=name):
            env[name] = _NEUTRAL
            assigned.add(name)
        case ast.Tuple(elts=elts) | ast.List(elts=elts):
            for elt in elts:
                _neutralize_target(elt, env, assigned)
        case ast.Starred(value=value):
            _neutralize_target(value, env, assigned)
        case _:
            pass


def _neutralize_pattern(pattern: ast.pattern, env: dict[str, _Role], assigned: set[str]) -> None:
    stack: list[ast.AST] = [pattern]
    while stack:
        node = stack.pop()
        match node:
            case ast.MatchAs(name=str() as name) | ast.MatchStar(name=str() as name):
                env[name] = _NEUTRAL
                assigned.add(name)
            case ast.MatchMapping(rest=str() as rest):
                env[rest] = _NEUTRAL
                assigned.add(rest)
            case _:
                pass
        stack.extend(children(node))


def _visit_expr(node: ast.expr, env: dict[str, _Role], roles: _Roles) -> None:
    match node:
        case ast.Lambda():
            return
        case ast.NamedExpr(target=ast.Name(id=name), value=value):
            _visit_expr(value, env, roles)
            env[name] = _operand_role(value, roles, _Position(node.lineno, node.col_offset), env, strict_env=True)
        case ast.Compare():
            roles.compare_envs[id(node)] = dict(env)
            _visit_expr(node.left, env, roles)
            for comparator in node.comparators:
                _visit_expr(comparator, env, roles)
        case ast.BoolOp(op=ast.And(), values=values):
            for value in values:
                _visit_expr(value, env, roles)
        case ast.BoolOp(values=values):
            for value in values:
                _visit_expr(value, dict(env), roles)
        case ast.IfExp(test=test, body=body, orelse=orelse):
            test_env = dict(env)
            _visit_expr(test, test_env, roles)
            _visit_expr(body, test_env, roles)
            _visit_expr(orelse, dict(env), roles)
        case ast.ListComp() | ast.SetComp() | ast.GeneratorExp() | ast.DictComp():
            _visit_comprehension(node, env, roles)
        case _:
            _visit_child_exprs(node, env, roles)


def _visit_comprehension(
    node: ast.ListComp | ast.SetComp | ast.GeneratorExp | ast.DictComp,
    env: Mapping[str, _Role],
    roles: _Roles,
) -> None:
    comp_env = dict(env)
    comp_assigned: set[str] = set()
    for generator in node.generators:
        _visit_expr(generator.iter, comp_env, roles)
        _neutralize_target(generator.target, comp_env, comp_assigned)
        for if_expr in generator.ifs:
            _visit_expr(if_expr, comp_env, roles)
    if isinstance(node, ast.DictComp):
        _visit_expr(node.key, comp_env, roles)
        _visit_expr(node.value, comp_env, roles)
    else:
        _visit_expr(node.elt, comp_env, roles)


def _apply_unconditional_walruses(expr: ast.expr, env: dict[str, _Role], roles: _Roles) -> None:
    match expr:
        case ast.NamedExpr(target=ast.Name(id=name), value=value):
            _apply_unconditional_walruses(value, env, roles)
            env[name] = _operand_role(value, roles, _Position(expr.lineno, expr.col_offset), env, strict_env=True)
        case ast.UnaryOp(operand=operand):
            _apply_unconditional_walruses(operand, env, roles)
        case ast.Compare(left=left, comparators=comparators):
            _apply_unconditional_walruses(left, env, roles)
            if len(comparators) == 1:
                _apply_unconditional_walruses(comparators[0], env, roles)
        case ast.BoolOp(values=[first, *_]):
            _apply_unconditional_walruses(first, env, roles)
        case ast.Call(func=func, args=args, keywords=keywords):
            _apply_unconditional_walruses(func, env, roles)
            for arg in args:
                _apply_unconditional_walruses(arg, env, roles)
            for kw in keywords:
                _apply_unconditional_walruses(kw.value, env, roles)
        case _:
            pass


def _assignment_parts(node: _AssignmentNode) -> _AssignmentParts:
    if isinstance(node, ast.Assign):
        target = node.targets[0] if len(node.targets) == 1 else None
        value = node.value
    else:
        target = node.target
        value = node.value
    return _AssignmentParts(target.id if isinstance(target, ast.Name) else None, value)


def _operand_role_ctx(node: ast.expr, ctx: _EvalContext) -> _Role:
    return _operand_role(node, ctx.roles, ctx.position, ctx.dominant_roles, strict_env=ctx.strict_env)


def _operand_role(
    node: ast.expr,
    roles: _Roles,
    position: _Position,
    dominant_roles: Mapping[str, _Role] | None,
    *,
    strict_env: bool = False,
) -> _Role:
    if (compound := _compound_operand_role(node, roles, position, dominant_roles, strict_env=strict_env)) is not None:
        return compound
    if _is_external_lookup(node):
        return _Role(external=True, expected=False, password=_external_lookup_is_password(node))
    if _is_expected_source(node, roles.environment_names):
        return _Role(external=False, expected=True, password=_node_is_password(node))
    return _NEUTRAL


def _compound_operand_role(
    node: ast.expr,
    roles: _Roles,
    position: _Position,
    dominant_roles: Mapping[str, _Role] | None,
    *,
    strict_env: bool,
) -> _Role | None:
    match node:
        case ast.NamedExpr():
            return _operand_role(node.value, roles, position, dominant_roles, strict_env=strict_env)
        case ast.Name():
            return _name_operand_role(node.id, roles, position, dominant_roles, strict_env=strict_env)
        case ast.JoinedStr():
            return _combined_roles(
                _operand_role(value.value, roles, position, dominant_roles, strict_env=strict_env)
                for value in node.values
                if isinstance(value, ast.FormattedValue)
            )
        case ast.BinOp(op=ast.Add(), left=left, right=right):
            return _add_operand_role(left, right, roles, position, dominant_roles, strict_env=strict_env)
        case ast.IfExp(body=body, orelse=orelse):
            return _ifexp_operand_role(body, orelse, roles, position, dominant_roles, strict_env=strict_env)
        case ast.BoolOp(op=ast.Or(), values=values):
            return _or_operand_role(values, roles, position, dominant_roles, strict_env=strict_env)
        case ast.Call() as call if (unwrapped := _unwrap_normalizer_call(call)) is not None:
            return _operand_role(unwrapped, roles, position, dominant_roles, strict_env=strict_env)
        case ast.Attribute(value=ast.Name(id=owner), attr="credentials") if owner in roles.credential_params:
            return _Role(external=True, expected=False)
        case _:
            return None


def _name_operand_role(
    name: str,
    roles: _Roles,
    position: _Position,
    dominant_roles: Mapping[str, _Role] | None,
    *,
    strict_env: bool,
) -> _Role:
    if dominant_roles is not None:
        if (bound := dominant_roles.get(name)) is not None:
            return bound
        if strict_env:
            return _name_role(name)
    known = roles.role(name, position)
    return known if known is not None else _name_role(name)


def _add_operand_role(
    left: ast.expr,
    right: ast.expr,
    roles: _Roles,
    position: _Position,
    dominant_roles: Mapping[str, _Role] | None,
    *,
    strict_env: bool,
) -> _Role:
    parts = [part for part in _add_parts(left, right) if not _is_constant_literal(part)]
    if not parts:
        return _NEUTRAL
    return _combined_roles(
        _operand_role(part, roles, position, dominant_roles, strict_env=strict_env) for part in parts
    )


def _ifexp_operand_role(
    body: ast.expr,
    orelse: ast.expr,
    roles: _Roles,
    position: _Position,
    dominant_roles: Mapping[str, _Role] | None,
    *,
    strict_env: bool,
) -> _Role:
    if _is_empty_or_none(body):
        return _operand_role(orelse, roles, position, dominant_roles, strict_env=strict_env)
    if _is_empty_or_none(orelse):
        return _operand_role(body, roles, position, dominant_roles, strict_env=strict_env)
    if not _is_constant_literal(body) and not _is_constant_literal(orelse):
        return _combined_roles(
            (
                _operand_role(body, roles, position, dominant_roles, strict_env=strict_env),
                _operand_role(orelse, roles, position, dominant_roles, strict_env=strict_env),
            )
        )
    return _NEUTRAL


def _or_operand_role(
    values: Sequence[ast.expr],
    roles: _Roles,
    position: _Position,
    dominant_roles: Mapping[str, _Role] | None,
    *,
    strict_env: bool,
) -> _Role:
    non_empty = [value for value in values if not _is_empty_or_none(value)]
    if not non_empty or any(_is_constant_literal(value) for value in non_empty):
        return _NEUTRAL
    if len(non_empty) == 1:
        return _operand_role(non_empty[0], roles, position, dominant_roles, strict_env=strict_env)
    return _combined_roles(
        _operand_role(value, roles, position, dominant_roles, strict_env=strict_env) for value in non_empty
    )


def _add_parts(left: ast.expr, right: ast.expr) -> list[ast.expr]:
    parts: list[ast.expr] = []
    stack: list[ast.expr] = [right, left]
    while stack:
        current = stack.pop()
        if isinstance(current, ast.BinOp) and isinstance(current.op, ast.Add):
            stack.extend((current.right, current.left))
        else:
            parts.append(current)
    return parts


def _is_empty_or_none(node: ast.expr) -> bool:
    return isinstance(node, ast.Constant) and node.value in {None, "", b""}


def _is_constant_literal(node: ast.expr) -> bool:
    return isinstance(node, ast.Constant) and isinstance(node.value, (str, bytes))


def _unwrap_normalizer_call(call: ast.Call) -> ast.expr | None:
    func = call.func
    if not isinstance(func, ast.Attribute):
        return None
    attr = func.attr
    is_zero_arg = attr in _ZERO_ARG_NORMALIZERS and not call.args and not call.keywords
    is_strip = (
        attr in _STRIP_NORMALIZERS
        and not call.keywords
        and len(call.args) <= 1
        and (not call.args or _is_constant_literal(call.args[0]))
    )
    is_affix = (
        attr in _AFFIX_NORMALIZERS and not call.keywords and len(call.args) == 1 and _is_constant_literal(call.args[0])
    )
    if is_zero_arg or is_strip or is_affix:
        return func.value
    if attr in _CODEC_NORMALIZERS and len(call.args) <= _ENCODE_ARGUMENT_LIMIT:
        args_ok = all(isinstance(arg, ast.Constant) and isinstance(arg.value, str) for arg in call.args)
        kwargs_ok = all(
            kw.arg in _CODEC_KEYWORDS and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str)
            for kw in call.keywords
        )
        if args_ok and kwargs_ok:
            return func.value
    return None


def _combined_roles(roles: Iterable[_Role]) -> _Role:
    role_list = list(roles)
    return _Role(
        any(role.external for role in role_list),
        any(role.expected for role in role_list),
        any(role.password for role in role_list),
    )


def _name_role(identifier: str) -> _Role:
    tokens = identifier_tokens(identifier)
    if not _is_authenticator_name(identifier):
        return _NEUTRAL
    first = leading_word(identifier) or ""
    external = first in _EXTERNAL_PREFIXES or ("header" in tokens and not {"auth", "authorization"}.isdisjoint(tokens))
    expected = first in _EXPECTED_PREFIXES or identifier.isupper()
    return _Role(external=external, expected=expected, password=_node_name_is_password(identifier))


def _is_authenticator_name(identifier: str) -> bool:
    tokens = identifier_tokens(identifier)
    token_set = set(tokens)
    is_auth_header = "header" in token_set and not token_set.isdisjoint({"auth", "authorization"})
    if not tokens or _is_excluded_authenticator(identifier, tokens[-1], token_set, is_auth_header=is_auth_header):
        return False
    return (
        not token_set.isdisjoint(_AUTH_WORDS)
        or is_auth_header
        or any(left == "api" and right == "key" for left, right in pairwise(tokens))
    )


def _is_excluded_authenticator(
    identifier: str,
    last_token: str,
    token_set: AbstractSet[str],
    *,
    is_auth_header: bool,
) -> bool:
    if not is_secret_name(identifier) and not is_auth_header:
        return True
    return (
        (token_set == {"token"} and not identifier.isupper())
        or last_token in _DESCRIPTOR_WORDS
        or not token_set.isdisjoint(_CATEGORY_WORDS)
    )


def _is_external_lookup(node: ast.expr) -> bool:
    match node:
        case ast.Subscript():
            return _is_auth_mapping(node.value) and _is_auth_key(node.slice)
        case ast.Call() if isinstance(node.func, ast.Attribute) and node.func.attr == "get":
            return bool(node.args) and _is_auth_mapping(node.func.value) and _is_auth_key(node.args[0])
        case _:
            return False


def _external_lookup_is_password(node: ast.expr) -> bool:
    match node:
        case ast.Subscript():
            key = node.slice
        case ast.Call() if node.args:
            key = node.args[0]
        case _:
            return False
    return isinstance(key, ast.Constant) and isinstance(key.value, str) and _node_name_is_password(key.value)


def _is_auth_mapping(node: ast.expr) -> bool:
    match node:
        case ast.Name():
            return node.id.lower() in _AUTH_MAPPING_WORDS
        case ast.Attribute():
            root = _root_name(node)
            return node.attr.lower() in _AUTH_MAPPING_WORDS and root is not None and root.lower() in _REQUEST_ROOTS
        case _:
            return False


def _is_auth_key_text(text: str) -> bool:
    return text.lower() == "token" or _is_authenticator_name(text)


def _is_auth_key(node: ast.expr) -> bool:
    return isinstance(node, ast.Constant) and isinstance(node.value, str) and _is_auth_key_text(node.value)


def _is_expected_source(node: ast.expr, environment_names: frozenset[str]) -> bool:
    match node:
        case ast.Constant(value=str() | bytes() as value):
            return not _is_public_sentinel(value)
        case ast.Attribute() as attribute:
            return _is_stored_owner(attribute) and _is_authenticator_name(attribute.attr)
        case ast.Subscript(value=value, slice=index):
            return _is_environ_mapping(value, environment_names) and _is_auth_key(index)
        case ast.Call() as call:
            return _is_environment_call(call, environment_names)
        case _:
            return False


def _is_stored_owner(attribute: ast.Attribute) -> bool:
    if (owner := _root_name(attribute)) is not None:
        if owner.lower() in _STORED_OWNER_WORDS:
            return True
        tokens = identifier_tokens(owner)
        return bool(tokens) and tokens[-1] in _STORED_OWNER_SUFFIXES
    base: ast.expr = attribute.value
    while isinstance(base, ast.Attribute):
        base = base.value
    if isinstance(base, ast.Call) and (callee := _terminal_name(base.func)) is not None:
        tokens = identifier_tokens(callee)
        return bool(tokens) and tokens[-1] in _STORED_OWNER_SUFFIXES
    return False


def _is_environ_mapping(node: ast.expr, environment_names: frozenset[str]) -> bool:
    if isinstance(node, ast.Name):
        return f"{_FROM_ENVIRON_PREFIX}{node.id}" in environment_names
    return _root_name(node) in environment_names and _terminal_name(node) in _ENV_MAPPINGS


def _is_environment_call(node: ast.Call, environment_names: frozenset[str]) -> bool:
    func = node.func
    match func:
        case ast.Name(id=name) if f"{_FROM_GETENV_PREFIX}{name}" in environment_names:
            return bool(node.args) and _is_auth_key(node.args[0])
        case ast.Attribute() if func.attr in _ENV_CALLS:
            return _root_name(func.value) in environment_names and bool(node.args) and _is_auth_key(node.args[0])
        case ast.Attribute() if func.attr == "get":
            return _is_environ_mapping(func.value, environment_names) and bool(node.args) and _is_auth_key(node.args[0])
        case _:
            return False


def _is_public_sentinel(value: str | bytes) -> bool:
    text = value.decode(errors="ignore") if isinstance(value, bytes) else value
    normalized = text.strip().upper().replace("-", "_").replace(" ", "_")
    return normalized in _PUBLIC_SENTINELS or normalized in _PUBLIC_AUTH_SCHEMES


def _node_is_password(node: ast.expr) -> bool:
    name = _terminal_name(node)
    return name is not None and _node_name_is_password(name)


def _node_name_is_password(identifier: str) -> bool:
    return not {"passwd", "password", "passwords"}.isdisjoint(identifier_tokens(identifier))


def _environment_names(module: ast.Module) -> frozenset[str]:
    os_names: set[str] = set()
    getenv_names: set[str] = set()
    environ_names: set[str] = set()
    rebound: set[str] = set()
    for statement in module.body:
        _record_env_statement(statement, os_names, getenv_names, environ_names, rebound)
    result = set(os_names - rebound)
    result.update(f"{_FROM_GETENV_PREFIX}{name}" for name in getenv_names - rebound)
    result.update(f"{_FROM_ENVIRON_PREFIX}{name}" for name in environ_names - rebound)
    return frozenset(result)


def _record_env_statement(
    statement: ast.stmt,
    os_names: set[str],
    getenv_names: set[str],
    environ_names: set[str],
    rebound: set[str],
) -> None:
    match statement:
        case ast.Import():
            os_names.update(alias.asname or alias.name for alias in statement.names if alias.name == "os")
        case ast.ImportFrom(module="os", level=0):
            _record_from_os_aliases(statement.names, getenv_names, environ_names)
        case ast.Assign() | ast.AnnAssign():
            target, _ = _assignment_parts(statement)
            if target is not None:
                rebound.add(target)
        case _:
            pass


def _record_from_os_aliases(
    aliases: Sequence[ast.alias],
    getenv_names: set[str],
    environ_names: set[str],
) -> None:
    for alias in aliases:
        bound = alias.asname or alias.name
        if alias.name == "getenv":
            getenv_names.add(bound)
        elif alias.name == "environ":
            environ_names.add(bound)


def _bound_names(scope: ast.FunctionDef | ast.AsyncFunctionDef) -> frozenset[str]:
    names = {argument.arg for argument in (*scope.args.posonlyargs, *scope.args.args, *scope.args.kwonlyargs)}
    for assignment in _assignments(scope.body):
        target, _ = _assignment_parts(assignment)
        if target is not None:
            names.add(target)
    return frozenset(names)


def _assignments(statements: Iterable[ast.stmt]) -> Iterator[_AssignmentNode]:
    stack: list[ast.AST] = list(statements)
    while stack:
        node = stack.pop()
        match node:
            case ast.FunctionDef() | ast.AsyncFunctionDef() | ast.ClassDef() | ast.Lambda():
                continue
            case ast.Assign() | ast.AnnAssign():
                yield node
            case _:
                pass
        stack.extend(children(node))


def _dominating_walrus_roles(
    comparison: ast.Compare,
    parents: Mapping[ast.AST, ast.AST],
    roles: _Roles,
    position: _Position,
    base_env: Mapping[str, _Role],
) -> dict[str, _Role]:
    result: dict[str, _Role] = dict(base_env)
    current: ast.AST = comparison
    while (parent := parents.get(current)) is not None:
        if isinstance(parent, ast.If) and current in parent.body:
            for named in nodes(parent.test, ast.NamedExpr):
                result[named.target.id] = _operand_role(named.value, roles, position, result)
        if isinstance(parent, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Module)):
            break
        current = parent
    return result


def _enclosing_scope(
    node: ast.AST,
    parents: Mapping[ast.AST, ast.AST],
    module: ast.Module,
) -> _ScopeNode:
    current: ast.AST = node
    while (parent := parents.get(current)) is not None:
        if isinstance(parent, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef)):
            return parent
        current = parent
    return module


def _is_password_confirmation_pair(operands: Sequence[ast.expr]) -> bool:
    if len(operands) != _PAIR_OPERAND_COUNT:
        return False
    names = [_terminal_name(_strip_normalizers(operand)) for operand in operands]
    if any(name is None for name in names):
        return False
    tokens = [set(identifier_tokens(name or "")) for name in names]
    return all("password" in operand_tokens for operand_tokens in tokens) and any(
        "confirmation" in operand_tokens or "confirm" in operand_tokens for operand_tokens in tokens
    )


def _strip_normalizers(node: ast.expr) -> ast.expr:
    current = node
    while isinstance(current, ast.Call) and (unwrapped := _unwrap_normalizer_call(current)) is not None:
        current = unwrapped
    return current


def _equality_dunder_compares(tree: ast.AST, source: str, *, node_index: NodeIndex | None) -> frozenset[int]:
    if not any(dunder in source for dunder in _EQUALITY_DUNDERS):
        return frozenset()
    return frozenset(
        id(inner)
        for function in nodes(tree, ast.FunctionDef, ast.AsyncFunctionDef, index=node_index)
        if function.name in _EQUALITY_DUNDERS
        for inner in _same_scope_compares(function)
    )


def _same_scope_compares(function: ast.FunctionDef | ast.AsyncFunctionDef) -> Iterator[ast.Compare]:
    stack: list[ast.AST] = list(function.body)
    while stack:
        current = stack.pop()
        match current:
            case ast.FunctionDef() | ast.AsyncFunctionDef() | ast.Lambda():
                continue
            case ast.Compare():
                yield current
            case _:
                pass
        stack.extend(children(current))
