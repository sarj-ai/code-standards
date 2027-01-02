from __future__ import annotations

import ast
from collections import Counter
from dataclasses import dataclass
from types import MappingProxyType
from typing import TYPE_CHECKING, Final, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
)
from sarj_python_lint.rules._ast_index import children as child_nodes, walk as walk_ast
from sarj_python_lint.rules._ast_names import root_name
from sarj_python_lint.rules._scope_constants import (
    function_header_exprs as _function_header_exprs,
    parameter_names as _parameter_names,
    record_binding_or_mutation as _record_scope_binding,
)


if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._imports import ImportIndex


_CORS_MODULES: Final = frozenset({"fastapi.middleware.cors", "starlette.middleware.cors"})
_MIDDLEWARE_MODULES: Final = frozenset({"fastapi.middleware", "starlette.middleware"})
_RE_MODULES: Final = frozenset({"re"})
_COLLECTION_BUILTINS: Final = frozenset({"frozenset", "list", "set", "tuple"})
_MUTATING_METHODS: Final = frozenset(
    {
        "add",
        "append",
        "clear",
        "difference_update",
        "discard",
        "extend",
        "insert",
        "intersection_update",
        "pop",
        "popitem",
        "remove",
        "setdefault",
        "symmetric_difference_update",
        "update",
    }
)
_POSITIONAL_CORS_PARAMS: Final[Mapping[int, str]] = MappingProxyType(
    {
        0: "allow_origins",
        3: "allow_credentials",
        4: "allow_origin_regex",
    }
)
_MAX_RESOLVE_DEPTH: Final = 6
_MAX_REGEX_NORMALIZE_STEPS: Final = 8
_INLINE_FLAG_PREFIX: Final = "(?"
_MIN_GROUP_LENGTH: Final = 2
_REGEX_FLAG_CHARS: Final = frozenset("aiLmsux")
_UNIVERSAL_ANY_STRING_CORES: Final = frozenset({".*", ".+"})
_UNIVERSAL_HOST_CORES: Final = frozenset({".*", ".+", "[^/]+", "[^/]*"})
_UNIVERSAL_ORIGIN_SCHEME_PREFIXES: Final = (
    "https?://",
    "https://",
    "(?:http|https)://",
    "(?:https|http)://",
    "(http|https)://",
    "(https|http)://",
)
_MESSAGE: Final = (
    "CORS accepts every Origin while "
    "`allow_credentials=True` — any site can read authenticated "
    "responses. Enumerate explicit trusted origins instead."
)


@dataclass(frozen=True, slots=True)
class _ScopeEnv:
    constants: Mapping[str, ast.expr]
    local_bindings: frozenset[str]
    all_bindings: frozenset[str]


_EMPTY_ENV: Final = _ScopeEnv(MappingProxyType({}), frozenset(), frozenset())


@final
class NoCorsWildcardWithCredentials(Rule):
    id: str = "no-cors-wildcard-with-credentials"
    code: str = "SARJ028"
    documentation = RuleDocumentation(
        summary="Credentialed CORS must not allow a wildcard origin.",
        rationale="Reflecting any origin while allowing credentials lets an untrusted site read authenticated responses.",
        remediation="Replace the wildcard with an explicit list of trusted origins.",
        category=RuleCategory.SECURITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "The rule inspects `CORSMiddleware(...)`, `*.add_middleware(CORSMiddleware, ...)`, and "
                "`Middleware(CORSMiddleware, ...)` (positional or keyword) and requires `allow_credentials` to resolve "
                'to literal `True` alongside either a `"*"` origin or a universal `allow_origin_regex` pattern.'
            ),
            (
                "Single-assigned, unmutated local and module constants, literal or `dict(...)` keyword unpacks, "
                "sequence/set unions, `re.compile(...)`, and conditional branches are resolved within the same file. "
                "Imported constants, comprehensions, dynamic keyword unpacks, and runtime configuration calls are not resolved."
            ),
        ),
        examples={
            "credentialed-wildcard-origin": RuleExample(
                title="Credentials allowed for every origin",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/main.py": "from fastapi.middleware.cors import CORSMiddleware\n"
                    'app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_credentials=True)\n'
                },
                focus_path="app/main.py",
                expected_count=1,
                public=True,
                scenario="primary",
            ),
            "credentialed-trusted-origin": RuleExample(
                title="Credentials restricted to a trusted origin",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/main.py": "from fastapi.middleware.cors import CORSMiddleware\n"
                    'app.add_middleware(\n    CORSMiddleware,\n    allow_origins=["https://app.example.com"],\n    allow_credentials=True,\n)\n'
                },
                focus_path="app/main.py",
                expected_count=0,
                public=True,
                scenario="primary",
            ),
            "middleware-wrapper-wildcard-origin": RuleExample(
                title="Starlette Middleware wrapper allows every origin with credentials",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/main.py": (
                        "from starlette.applications import Starlette\n"
                        "from starlette.middleware import Middleware\n"
                        "from starlette.middleware.cors import CORSMiddleware\n\n"
                        'app = Starlette(middleware=[Middleware(CORSMiddleware, allow_origins=["*"], allow_credentials=True)])\n'
                    )
                },
                focus_path="app/main.py",
                expected_count=1,
                public=True,
                scenario="middleware-wrapper",
            ),
            "middleware-wrapper-trusted-origin": RuleExample(
                title="Starlette Middleware wrapper restricts credentials to a trusted origin",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/main.py": (
                        "from starlette.applications import Starlette\n"
                        "from starlette.middleware import Middleware\n"
                        "from starlette.middleware.cors import CORSMiddleware\n\n"
                        "app = Starlette(\n"
                        '    middleware=[Middleware(CORSMiddleware, allow_origins=["https://app.example.com"], allow_credentials=True)]\n'
                        ")\n"
                    )
                },
                focus_path="app/main.py",
                expected_count=0,
                public=True,
                scenario="middleware-wrapper",
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.tree is None or "CORSMiddleware" not in context.symbol_source:
            return []
        diags: list[Diagnostic] = []
        _check_scope(context.tree.body, _EMPTY_ENV, context.imports, context, diags, is_module=True)
        diags.sort(key=lambda d: (d.line, d.col))
        return diags


def _check_scope(
    statements: Sequence[ast.stmt],
    outer: _ScopeEnv,
    imports: ImportIndex,
    context: PythonFileContext,
    diagnostics: list[Diagnostic],
    *,
    is_module: bool = False,
    shadowed_params: frozenset[str] = frozenset(),
) -> None:
    env = _build_scope_env(statements, outer, is_module=is_module, shadowed_params=shadowed_params)
    for stmt in statements:
        _walk_scope_node(stmt, env, imports, context, diagnostics)


def _walk_scope_node(
    node: ast.AST,
    env: _ScopeEnv,
    imports: ImportIndex,
    context: PythonFileContext,
    diagnostics: list[Diagnostic],
) -> None:
    match node:
        case ast.FunctionDef() | ast.AsyncFunctionDef():
            for expr in _function_header_exprs(node.decorator_list, node.args):
                _walk_scope_node(expr, env, imports, context, diagnostics)
            _check_scope(node.body, env, imports, context, diagnostics, shadowed_params=_parameter_names(node.args))
            return
        case ast.ClassDef():
            for expr in (*node.decorator_list, *node.bases, *(kw.value for kw in node.keywords)):
                _walk_scope_node(expr, env, imports, context, diagnostics)
            _check_scope(node.body, env, imports, context, diagnostics)
            return
        case ast.Lambda():
            for expr in _function_header_exprs((), node.args):
                _walk_scope_node(expr, env, imports, context, diagnostics)
            params = _parameter_names(node.args)
            inner_env = _ScopeEnv(
                MappingProxyType({name: expr for name, expr in env.constants.items() if name not in params}),
                env.local_bindings | params,
                env.all_bindings | params,
            )
            _walk_scope_node(node.body, inner_env, imports, context, diagnostics)
            return
        case ast.Call():
            _check_cors_call(node, env, imports, context, diagnostics)
        case _:
            pass
    for child in child_nodes(node):
        _walk_scope_node(child, env, imports, context, diagnostics)


def _build_scope_env(
    statements: Sequence[ast.stmt],
    outer: _ScopeEnv,
    *,
    is_module: bool,
    shadowed_params: frozenset[str],
) -> _ScopeEnv:
    writes: Counter[str] = Counter()
    mutated: set[str] = set()
    assigned_values: dict[str, ast.expr] = {}
    for stmt in statements:
        _collect_scope_bindings(stmt, writes, mutated, assigned_values)

    bound_here = frozenset(writes) | shadowed_params
    constants: dict[str, ast.expr] = {
        name: expr for name, expr in outer.constants.items() if name not in bound_here and name not in mutated
    }
    constants.update(
        {
            name: value
            for name, value in assigned_values.items()
            if writes[name] == 1 and name not in mutated and name not in shadowed_params
        }
    )

    local_bindings = outer.local_bindings if is_module else outer.local_bindings | bound_here
    return _ScopeEnv(MappingProxyType(constants), local_bindings, outer.all_bindings | bound_here)


def _collect_scope_bindings(
    node: ast.AST,
    writes: Counter[str],
    mutated: set[str],
    assigned_values: dict[str, ast.expr],
) -> None:
    match node:
        case ast.FunctionDef(name=name) | ast.AsyncFunctionDef(name=name) | ast.ClassDef(name=name):
            writes[name] += 1
            _collect_nested_mutations(node, mutated)
            return
        case ast.Lambda():
            _collect_nested_mutations(node, mutated)
            return
        case _:
            _record_scope_binding(
                node,
                writes,
                mutated,
                assigned_values,
                record_target_writes=_record_target_writes,
                record_mutating_call=_record_mutating_call,
            )
    for child in child_nodes(node):
        _collect_scope_bindings(child, writes, mutated, assigned_values)


def _collect_nested_mutations(node: ast.AST, mutated: set[str]) -> None:
    for sub in walk_ast(node):
        match sub:
            case ast.Global(names=names) | ast.Nonlocal(names=names):
                mutated.update(names)
            case ast.Call():
                _record_mutating_call(sub, mutated)
            case ast.Assign(targets=targets) | ast.Delete(targets=targets):
                for target in targets:
                    _record_target_mutations(target, mutated)
            case ast.AnnAssign(target=target) | ast.AugAssign(target=target):
                _record_target_mutations(target, mutated)
            case _:
                pass


def _record_mutating_call(call: ast.Call, mutated: set[str]) -> None:
    if (
        isinstance(call.func, ast.Attribute)
        and isinstance(call.func.value, ast.Name)
        and call.func.attr in _MUTATING_METHODS
    ):
        mutated.add(call.func.value.id)


def _record_target_writes(target: ast.expr, writes: Counter[str], mutated: set[str]) -> None:
    for sub in walk_ast(target):
        match sub:
            case ast.Name(id=name, ctx=ast.Store() | ast.Del()):
                writes[name] += 1
            case ast.Subscript(value=ast.Name(id=name), ctx=ast.Store() | ast.Del()):
                mutated.add(name)
            case _:
                pass


def _record_target_mutations(target: ast.expr, mutated: set[str]) -> None:
    for sub in walk_ast(target):
        if (
            isinstance(sub, ast.Subscript)
            and isinstance(sub.value, ast.Name)
            and isinstance(sub.ctx, (ast.Store, ast.Del))
        ):
            mutated.add(sub.value.id)


def _check_cors_call(
    node: ast.Call,
    env: _ScopeEnv,
    imports: ImportIndex,
    context: PythonFileContext,
    diagnostics: list[Diagnostic],
) -> None:
    if (options := _extract_cors_options(node, env, imports)) is None:
        return
    credentials = options.get("allow_credentials")
    origins = options.get("allow_origins")
    origin_regex = options.get("allow_origin_regex")
    if (
        credentials is None
        or (origins is None and origin_regex is None)
        or not _is_true_literal(credentials, env)
        or not (
            (origins is not None and _contains_star_literal(origins, env))
            or (origin_regex is not None and _is_universal_origin_regex(origin_regex, env, imports))
        )
    ):
        return
    diagnostics.append(
        Diagnostic(
            path=context.path,
            line=node.lineno,
            col=node.col_offset + 1,
            code=NoCorsWildcardWithCredentials.code,
            message=_MESSAGE,
        )
    )


def _extract_cors_options(
    node: ast.Call,
    env: _ScopeEnv,
    imports: ImportIndex,
) -> dict[str, ast.expr] | None:
    if _resolves_import(node.func, _CORS_MODULES, "CORSMiddleware", env, imports):
        positional = () if node.args and isinstance(node.args[0], ast.Starred) else tuple(node.args[1:])
        return _merge_cors_options(positional, _effective_keywords(node, env))

    if isinstance(node.func, ast.Attribute) and node.func.attr == "add_middleware":
        if (
            node.args
            and not isinstance(node.args[0], ast.Starred)
            and _resolves_import(node.args[0], _CORS_MODULES, "CORSMiddleware", env, imports)
        ):
            return _merge_cors_options(tuple(node.args[1:]), _effective_keywords(node, env))
        keywords = _effective_keywords(node, env)
        middleware_class = keywords.get("middleware_class")
        if (
            not node.args
            and middleware_class is not None
            and _resolves_import(middleware_class, _CORS_MODULES, "CORSMiddleware", env, imports)
        ):
            return keywords
        return None

    if _resolves_import(node.func, _MIDDLEWARE_MODULES, "Middleware", env, imports):
        if (
            node.args
            and not isinstance(node.args[0], ast.Starred)
            and _resolves_import(node.args[0], _CORS_MODULES, "CORSMiddleware", env, imports)
        ):
            return _merge_cors_options(tuple(node.args[1:]), _effective_keywords(node, env))
        keywords = _effective_keywords(node, env)
        cls_expr = keywords.get("cls")
        if (
            not node.args
            and cls_expr is not None
            and _resolves_import(cls_expr, _CORS_MODULES, "CORSMiddleware", env, imports)
        ):
            return keywords
        return None

    return None


def _merge_cors_options(
    positional: tuple[ast.expr, ...],
    keywords: Mapping[str, ast.expr],
) -> dict[str, ast.expr]:
    options = dict(keywords)
    prefix: list[ast.expr] = []
    for arg in positional:
        if isinstance(arg, ast.Starred):
            break
        prefix.append(arg)
    for index, name in _POSITIONAL_CORS_PARAMS.items():
        if index < len(prefix) and name not in options:
            options[name] = prefix[index]
    return options


def _resolves_import(
    expr: ast.expr,
    sources: frozenset[str],
    symbol: str,
    env: _ScopeEnv,
    imports: ImportIndex,
) -> bool:
    resolved = _resolve_constant_expr(expr, env)
    root = root_name(resolved)
    if root is not None and root in env.local_bindings:
        return False
    return imports.resolves(resolved, sources=sources, symbol=symbol)


def _resolve_constant_expr(node: ast.expr, env: _ScopeEnv, *, depth: int = 0) -> ast.expr:
    current = node
    for _ in range(_MAX_RESOLVE_DEPTH - depth):
        if not isinstance(current, ast.Name) or (target := env.constants.get(current.id)) is None:
            return current
        current = target
    return current


def _is_true_literal(node: ast.expr, env: _ScopeEnv) -> bool:
    resolved = _resolve_constant_expr(node, env)
    return isinstance(resolved, ast.Constant) and resolved.value is True


def _contains_star_literal(
    node: ast.expr,
    env: _ScopeEnv,
    *,
    depth: int = 0,
    allow_bare_string: bool = True,
) -> bool:
    if depth >= _MAX_RESOLVE_DEPTH:
        return False
    match _resolve_constant_expr(node, env, depth=depth):
        case ast.Constant(value="*"):
            return allow_bare_string
        case ast.List(elts=elements) | ast.Tuple(elts=elements) | ast.Set(elts=elements):
            return any(_element_is_star(element, env, depth=depth + 1) for element in elements)
        case ast.Call(func=ast.Name(id=name), args=[arg], keywords=[]) if (
            name in _COLLECTION_BUILTINS and name not in env.all_bindings and not isinstance(arg, ast.Starred)
        ):
            return _contains_star_literal(arg, env, depth=depth + 1, allow_bare_string=allow_bare_string)
        case ast.BinOp(op=ast.Add() | ast.BitOr(), left=left, right=right):
            return _contains_star_literal(
                left, env, depth=depth + 1, allow_bare_string=False
            ) or _contains_star_literal(right, env, depth=depth + 1, allow_bare_string=False)
        case ast.IfExp(body=body, orelse=orelse):
            return _contains_star_literal(
                body, env, depth=depth + 1, allow_bare_string=allow_bare_string
            ) or _contains_star_literal(orelse, env, depth=depth + 1, allow_bare_string=allow_bare_string)
        case ast.BoolOp(values=values):
            return any(
                _contains_star_literal(value, env, depth=depth + 1, allow_bare_string=allow_bare_string)
                for value in values
            )
        case _:
            return False


def _element_is_star(element: ast.expr, env: _ScopeEnv, *, depth: int) -> bool:
    if isinstance(element, ast.Starred):
        return _contains_star_literal(element.value, env, depth=depth)
    item = _resolve_constant_expr(element, env, depth=depth)
    return isinstance(item, ast.Constant) and item.value == "*"


def _effective_keywords(node: ast.Call, env: _ScopeEnv) -> dict[str, ast.expr]:
    values: dict[str, ast.expr] = {}
    for keyword in node.keywords:
        if keyword.arg is not None:
            values[keyword.arg] = keyword.value
        else:
            mapping_values = _resolve_mapping_values(keyword.value, env)
            if mapping_values is None:
                values.clear()
            else:
                values.update(mapping_values)
    return values


def _resolve_mapping_values(node: ast.expr, env: _ScopeEnv, *, depth: int = 0) -> dict[str, ast.expr] | None:
    if depth >= _MAX_RESOLVE_DEPTH:
        return None
    match _resolve_constant_expr(node, env, depth=depth):
        case ast.Dict() as mapping:
            return _literal_dictionary_values(mapping, env, depth=depth + 1)
        case ast.Call(func=ast.Name(id="dict")) as call if "dict" not in env.all_bindings:
            return _dict_call_values(call, env, depth=depth + 1)
        case _:
            return None


def _literal_dictionary_values(node: ast.Dict, env: _ScopeEnv, *, depth: int) -> dict[str, ast.expr] | None:
    values: dict[str, ast.expr] = {}
    for key, value in zip(node.keys, node.values, strict=True):
        match key:
            case ast.Constant(value=str() as key_name):
                values[key_name] = value
            case None:
                if (nested_values := _resolve_mapping_values(value, env, depth=depth)) is None:
                    return None
                values.update(nested_values)
            case _:
                return None
    return values


def _dict_call_values(node: ast.Call, env: _ScopeEnv, *, depth: int) -> dict[str, ast.expr] | None:
    if len(node.args) > 1:
        return None
    values: dict[str, ast.expr] = {}
    if node.args:
        if (
            isinstance(node.args[0], ast.Starred)
            or (base_values := _resolve_mapping_values(node.args[0], env, depth=depth)) is None
        ):
            return None
        values.update(base_values)
    for keyword in node.keywords:
        if keyword.arg is not None:
            values[keyword.arg] = keyword.value
        else:
            if (nested_values := _resolve_mapping_values(keyword.value, env, depth=depth)) is None:
                return None
            values.update(nested_values)
    return values


def _is_universal_origin_regex(
    node: ast.expr,
    env: _ScopeEnv,
    imports: ImportIndex,
    *,
    depth: int = 0,
) -> bool:
    if depth >= _MAX_RESOLVE_DEPTH:
        return False
    match _resolve_constant_expr(node, env, depth=depth):
        case ast.Constant(value=str() as pattern):
            return _is_universal_origin_regex_str(pattern)
        case ast.Call() as call if _resolves_import(call.func, _RE_MODULES, "compile", env, imports):
            pattern_arg = _re_compile_pattern_arg(call)
            return pattern_arg is not None and _is_universal_origin_regex(pattern_arg, env, imports, depth=depth + 1)
        case ast.IfExp(body=body, orelse=orelse):
            return _is_universal_origin_regex(body, env, imports, depth=depth + 1) or _is_universal_origin_regex(
                orelse, env, imports, depth=depth + 1
            )
        case ast.BoolOp(values=values):
            return any(_is_universal_origin_regex(value, env, imports, depth=depth + 1) for value in values)
        case _:
            return False


def _re_compile_pattern_arg(call: ast.Call) -> ast.expr | None:
    if call.args:
        return None if isinstance(call.args[0], ast.Starred) else call.args[0]
    return next((keyword.value for keyword in call.keywords if keyword.arg == "pattern"), None)


def _is_universal_origin_regex_str(pattern: str) -> bool:
    core = _normalize_regex_core(pattern)
    if core in _UNIVERSAL_ANY_STRING_CORES:
        return True
    return any(
        core.startswith(prefix) and _normalize_regex_core(core[len(prefix) :]) in _UNIVERSAL_HOST_CORES
        for prefix in _UNIVERSAL_ORIGIN_SCHEME_PREFIXES
    )


def _normalize_regex_core(pattern: str) -> str:
    current = pattern
    for _ in range(_MAX_REGEX_NORMALIZE_STEPS):
        next_pattern = _strip_leading_inline_flags(current)
        next_pattern = _strip_outer_anchors(next_pattern)
        next_pattern = _unwrap_outer_group(next_pattern)
        if next_pattern == current:
            return current
        current = next_pattern
    return current


def _strip_leading_inline_flags(pattern: str) -> str:
    prefix_len = len(_INLINE_FLAG_PREFIX)
    if not pattern.startswith(_INLINE_FLAG_PREFIX):
        return pattern
    close = pattern.find(")", prefix_len)
    if close <= prefix_len:
        return pattern
    flags = pattern[prefix_len:close]
    if all(ch in _REGEX_FLAG_CHARS for ch in flags):
        return pattern[close + 1 :]
    return pattern


def _strip_outer_anchors(pattern: str) -> str:
    stripped = pattern
    if stripped.startswith(r"\A"):
        stripped = stripped[2:]
    elif stripped.startswith("^"):
        stripped = stripped[1:]
    if stripped.endswith(r"\Z") and not _has_odd_trailing_backslashes(stripped[:-2]):
        stripped = stripped[:-2]
    elif stripped.endswith("$") and not _has_odd_trailing_backslashes(stripped[:-1]):
        stripped = stripped[:-1]
    return stripped


def _has_odd_trailing_backslashes(text: str) -> bool:
    count = 0
    index = len(text) - 1
    while index >= 0 and text[index] == "\\":
        count += 1
        index -= 1
    return count % 2 == 1


def _unwrap_outer_group(pattern: str) -> str:
    if (
        len(pattern) < _MIN_GROUP_LENGTH
        or pattern[0] != "("
        or pattern[-1] != ")"
        or _matching_close_paren(pattern) != len(pattern) - 1
    ):
        return pattern
    inner = pattern[1:-1]
    if not inner.startswith("?"):
        return inner
    if inner.startswith("?:"):
        return inner[2:]
    colon = inner.find(":", 1)
    if colon > 1 and all(ch in _REGEX_FLAG_CHARS for ch in inner[1:colon]):
        return inner[colon + 1 :]
    return pattern


def _matching_close_paren(pattern: str) -> int:
    depth = 0
    in_char_class = False
    index = 0
    length = len(pattern)
    while index < length:
        ch = pattern[index]
        if ch == "\\":
            index += 2
            continue
        if in_char_class:
            if ch == "]":
                in_char_class = False
        elif ch == "[":
            in_char_class = True
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return index
        index += 1
    return -1
