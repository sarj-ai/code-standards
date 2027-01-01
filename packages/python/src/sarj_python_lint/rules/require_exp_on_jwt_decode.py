from __future__ import annotations

import ast
from collections import Counter
from dataclasses import dataclass
from enum import Enum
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
    Severity,
)
from sarj_python_lint.rules._ast_index import children as child_nodes, walk as walk_ast
from sarj_python_lint.rules._paths import is_test_path


if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._imports import ImportIndex


_PYJWT_MODULES: Final = frozenset({"jwt", "jwt.api_jwt"})
_DECODERS: Final = frozenset({"decode", "decode_complete"})
_DECODE_OPTIONS_POSITION: Final = 3
_MAX_RESOLVE_DEPTH: Final = 6
_MUTATING_DICT_METHODS: Final = frozenset({"clear", "pop", "popitem", "setdefault", "update"})
_MUTATING_SEQ_METHODS: Final = frozenset({"append", "clear", "extend", "insert", "pop", "remove"})
_MESSAGE = (
    "PyJWT accepts a token without an exp claim unless it is required, so this decode can honor a credential that "
    'never expires. Pass options={"require": ["exp"]} (and enforce a maximum lifetime in the verifier).'
)
_DISABLED_EXP_MESSAGE = (
    "PyJWT skips expiration checking when verify_exp is false, so this decode accepts expired tokens even when exp is "
    'listed in require. Keep verify_exp enabled and pass options={"require": ["exp"]}.'
)


@dataclass(frozen=True, slots=True)
class _ParsedOptions:
    entries: Mapping[str, ast.expr]
    complete: bool


_EMPTY_OPTIONS: Final = _ParsedOptions(MappingProxyType({}), complete=True)
_OPAQUE_OPTIONS: Final = _ParsedOptions(MappingProxyType({}), complete=False)


@dataclass(frozen=True, slots=True)
class _ScopeEnv:
    constants: Mapping[str, ast.expr]
    pyjwt_instances: Mapping[str, _ParsedOptions]


@final
class RequireExpOnJwtDecode(Rule):
    id = "require-exp-on-jwt-decode"
    code = "SARJ504"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="PyJWT decode calls require and verify the exp claim.",
        rationale=(
            "PyJWT validates `exp` only when the claim is present and `verify_exp` is enabled. A token minted without "
            "`exp` (for example by a helper whose lifetime defaults to None) passes verification forever, and passing "
            "`verify_exp=False` accepts already-expired tokens even when `exp` is listed in `require`. RFC 8725 tells "
            "verifiers to enforce the claims they rely on rather than trust the minter."
        ),
        remediation=(
            'Pass `options={"require": ["exp"]}` to `jwt.decode` (or `PyJWT(options={"require": ["exp"]})`), keep '
            "`verify_exp` enabled, and bound the accepted lifetime."
        ),
        category=RuleCategory.SECURITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "The option is not added automatically, because the verifier then refuses every token without `exp`. First check that each issuer sets it.",
            (
                "Checks PyJWT module-level `jwt.decode`/`jwt.decode_complete`, direct `PyJWT(...).decode`/`decode_complete`, "
                "and single-assigned local or module `PyJWT` instances. Subclasses, attributes, and reassigned instances are not tracked."
            ),
            (
                "Checks literal mappings, `dict(...)` calls, and single-assigned local or module constant option dicts passed "
                "by keyword or positionally. Unresolved options, `**kwargs` unpacking on the decode call, and decode calls "
                "whose own options disable `verify_signature` are accepted."
            ),
            "A verifier that enforces its own lifetime from `iat` instead still needs an exact suppression with that reason.",
            "Tests and generated files are excluded.",
        ),
        examples={
            "exp-optional": RuleExample(
                title="A token without exp is accepted",
                outcome=ExampleOutcome.MATCH,
                files={
                    "auth.py": "import jwt\n\n\ndef claims(token: str, key: str) -> dict[str, object]:\n"
                    "    return jwt.decode(token, key, algorithms=['HS256'])\n"
                },
                focus_path="auth.py",
                expected_count=1,
                public=True,
                scenario="primary",
            ),
            "exp-required": RuleExample(
                title="The verifier requires exp",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "auth.py": "import jwt\n\n\ndef claims(token: str, key: str) -> dict[str, object]:\n"
                    "    return jwt.decode(token, key, algorithms=['HS256'], options={'require': ['exp']})\n"
                },
                focus_path="auth.py",
                expected_count=0,
                public=True,
                scenario="primary",
            ),
            "verify-exp-disabled": RuleExample(
                title="verify_exp=False accepts expired tokens even when exp is required",
                outcome=ExampleOutcome.MATCH,
                files={
                    "auth.py": "import jwt\n\n\ndef claims(token: str, key: str) -> dict[str, object]:\n"
                    "    return jwt.decode(\n"
                    "        token, key, algorithms=['HS256'], options={'require': ['exp'], 'verify_exp': False}\n"
                    "    )\n"
                },
                focus_path="auth.py",
                expected_count=1,
                public=True,
                scenario="verify-exp-disabled",
            ),
            "pyjwt-instance-required": RuleExample(
                title="A PyJWT instance configured with require=['exp'] enforces expiration",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "auth.py": "from jwt import PyJWT\n\n\ndef claims(token: str, key: str) -> dict[str, object]:\n"
                    "    decoder = PyJWT(options={'require': ['exp']})\n"
                    "    return decoder.decode(token, key, algorithms=['HS256'])\n"
                },
                focus_path="auth.py",
                expected_count=0,
                public=True,
                scenario="verify-exp-disabled",
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.tree is None or context.generated or is_test_path(context.path):
            return []
        if "jwt" not in context.symbol_source:
            return []
        imports = context.imports
        diagnostics: list[Diagnostic] = []
        _check_scope(
            context.tree.body, _ScopeEnv(MappingProxyType({}), MappingProxyType({})), imports, context, diagnostics
        )
        diagnostics.sort(key=lambda finding: (finding.line, finding.col))
        return diagnostics


def _check_scope(
    statements: Sequence[ast.stmt],
    outer: _ScopeEnv,
    imports: ImportIndex,
    context: PythonFileContext,
    diagnostics: list[Diagnostic],
    *,
    shadowed_params: frozenset[str] = frozenset(),
) -> None:
    env = _build_scope_env(statements, outer, imports, shadowed_params=shadowed_params)
    for stmt in statements:
        _check_stmt(stmt, env, imports, context, diagnostics)


def _check_stmt(
    stmt: ast.stmt,
    env: _ScopeEnv,
    imports: ImportIndex,
    context: PythonFileContext,
    diagnostics: list[Diagnostic],
) -> None:
    match stmt:
        case ast.FunctionDef() | ast.AsyncFunctionDef():
            for expr in _function_header_exprs(stmt.decorator_list, stmt.args):
                _check_expr(expr, env, imports, context, diagnostics)
            _check_scope(stmt.body, env, imports, context, diagnostics, shadowed_params=_parameter_names(stmt.args))
        case ast.ClassDef():
            for expr in (*stmt.decorator_list, *stmt.bases, *(kw.value for kw in stmt.keywords)):
                _check_expr(expr, env, imports, context, diagnostics)
            _check_scope(stmt.body, env, imports, context, diagnostics)
        case _:
            for child in child_nodes(stmt):
                match child:
                    case ast.stmt():
                        _check_stmt(child, env, imports, context, diagnostics)
                    case ast.expr():
                        _check_expr(child, env, imports, context, diagnostics)
                    case _:
                        pass


def _function_header_exprs(decorators: Sequence[ast.expr], args: ast.arguments) -> tuple[ast.expr, ...]:
    kw_defaults = tuple(default for default in args.kw_defaults if default is not None)
    return (*decorators, *args.defaults, *kw_defaults)


def _check_expr(
    node: ast.expr,
    env: _ScopeEnv,
    imports: ImportIndex,
    context: PythonFileContext,
    diagnostics: list[Diagnostic],
) -> None:
    match node:
        case ast.Lambda():
            _check_lambda(node, env, imports, context, diagnostics)
            return
        case ast.Call():
            _check_decode_call(node, env, imports, context, diagnostics)
        case _:
            pass
    for child in child_nodes(node):
        if isinstance(child, ast.expr):
            _check_expr(child, env, imports, context, diagnostics)


def _check_lambda(
    node: ast.Lambda,
    env: _ScopeEnv,
    imports: ImportIndex,
    context: PythonFileContext,
    diagnostics: list[Diagnostic],
) -> None:
    for expr in _function_header_exprs((), node.args):
        _check_expr(expr, env, imports, context, diagnostics)
    params = _parameter_names(node.args)
    inner_env = _ScopeEnv(
        MappingProxyType({k: v for k, v in env.constants.items() if k not in params}),
        MappingProxyType({k: v for k, v in env.pyjwt_instances.items() if k not in params}),
    )
    _check_expr(node.body, inner_env, imports, context, diagnostics)


def _check_decode_call(
    call: ast.Call,
    env: _ScopeEnv,
    imports: ImportIndex,
    context: PythonFileContext,
    diagnostics: list[Diagnostic],
) -> None:
    if (instance_options := _resolve_decoder_instance_options(call, env, imports)) is None:
        return
    if (message := _diagnose_decode_call(call, instance_options, env, imports)) is not None:
        diagnostics.append(
            Diagnostic(
                context.path,
                call.lineno,
                call.col_offset + 1,
                RequireExpOnJwtDecode.code,
                message,
                severity=Severity.ERROR,
            )
        )


def _parameter_names(args: ast.arguments) -> frozenset[str]:
    all_args = (*args.posonlyargs, *args.args, *args.kwonlyargs, args.vararg, args.kwarg)
    return frozenset(arg.arg for arg in all_args if arg is not None)


def _build_scope_env(
    statements: Sequence[ast.stmt],
    outer: _ScopeEnv,
    imports: ImportIndex,
    *,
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
    pyjwt_instances: dict[str, _ParsedOptions] = {
        name: opts for name, opts in outer.pyjwt_instances.items() if name not in bound_here and name not in mutated
    }

    single_assigned = {
        name: value
        for name, value in assigned_values.items()
        if writes[name] == 1 and name not in mutated and name not in shadowed_params
    }
    constants.update(single_assigned)

    env_for_init = _ScopeEnv(MappingProxyType(constants), MappingProxyType(pyjwt_instances))
    for name, value in single_assigned.items():
        if isinstance(value, ast.Call) and imports.resolves(value.func, sources=_PYJWT_MODULES, symbol="PyJWT"):
            pyjwt_instances[name] = _constructor_options(value, env_for_init, imports)
    return _ScopeEnv(MappingProxyType(constants), MappingProxyType(pyjwt_instances))


def _collect_scope_bindings(
    node: ast.AST,
    writes: Counter[str],
    mutated: set[str],
    assigned_values: dict[str, ast.expr],
) -> None:
    match node:
        case ast.FunctionDef(name=name) | ast.AsyncFunctionDef(name=name) | ast.ClassDef(name=name):
            writes[name] += 1
            return
        case ast.Lambda():
            return
        case _:
            _record_binding_or_mutation(node, writes, mutated, assigned_values)
    for child in child_nodes(node):
        _collect_scope_bindings(child, writes, mutated, assigned_values)


def _record_binding_or_mutation(
    node: ast.AST,
    writes: Counter[str],
    mutated: set[str],
    assigned_values: dict[str, ast.expr],
) -> None:
    match node:
        case ast.Assign(targets=[ast.Name(id=name)], value=value):
            writes[name] += 1
            assigned_values[name] = value
        case ast.AnnAssign(target=ast.Name(id=name), value=value) if value is not None:
            writes[name] += 1
            assigned_values[name] = value
        case ast.Assign(targets=targets) | ast.Delete(targets=targets):
            for target in targets:
                _record_target_writes(target, writes, mutated)
        case (
            ast.AnnAssign(target=target)
            | ast.AugAssign(target=target)
            | ast.For(target=target)
            | ast.AsyncFor(target=target)
        ):
            _record_target_writes(target, writes, mutated)
        case ast.With(items=items) | ast.AsyncWith(items=items):
            for item in items:
                if item.optional_vars is not None:
                    _record_target_writes(item.optional_vars, writes, mutated)
        case ast.ExceptHandler(name=name) if name is not None:
            writes[name] += 1
        case ast.NamedExpr(target=ast.Name(id=name)):
            writes[name] += 1
        case ast.Global(names=names) | ast.Nonlocal(names=names):
            for name in names:
                writes[name] += 2
        case ast.Import(names=aliases) | ast.ImportFrom(names=aliases):
            for alias in aliases:
                writes[alias.asname or alias.name.split(".", 1)[0]] += 1
        case ast.Call():
            _record_mutating_call(node, mutated)
        case _:
            pass


def _record_mutating_call(call: ast.Call, mutated: set[str]) -> None:
    match call.func:
        case ast.Attribute(value=ast.Name(id=name), attr=attr) if (
            attr in _MUTATING_DICT_METHODS or attr in _MUTATING_SEQ_METHODS
        ):
            mutated.add(name)
        case ast.Attribute(value=ast.Attribute(value=ast.Name(id=name), attr="options"), attr=attr) if (
            attr in _MUTATING_DICT_METHODS
        ):
            mutated.add(name)
        case _:
            pass


def _record_target_writes(target: ast.expr, writes: Counter[str], mutated: set[str]) -> None:
    for sub in walk_ast(target):
        match sub:
            case ast.Name(id=name, ctx=ast.Store() | ast.Del()):
                writes[name] += 1
            case ast.Subscript(value=ast.Name(id=name), ctx=ast.Store() | ast.Del()):
                mutated.add(name)
            case ast.Subscript(
                value=ast.Attribute(value=ast.Name(id=name), attr="options"), ctx=ast.Store() | ast.Del()
            ):
                mutated.add(name)
            case ast.Attribute(value=ast.Name(id=name), attr="options", ctx=ast.Store() | ast.Del()):
                mutated.add(name)
            case _:
                pass


def _resolve_decoder_instance_options(
    call: ast.Call,
    env: _ScopeEnv,
    imports: ImportIndex,
) -> _ParsedOptions | None:
    if imports.resolved_symbol(call.func, sources=_PYJWT_MODULES) in _DECODERS:
        return _EMPTY_OPTIONS
    if not isinstance(call.func, ast.Attribute) or call.func.attr not in _DECODERS:
        return None
    match call.func.value:
        case ast.Call() as receiver if imports.resolves(receiver.func, sources=_PYJWT_MODULES, symbol="PyJWT"):
            return _constructor_options(receiver, env, imports)
        case ast.Name(id=name):
            return env.pyjwt_instances.get(name)
        case _:
            return None


def _constructor_options(call: ast.Call, env: _ScopeEnv, imports: ImportIndex) -> _ParsedOptions:
    if any(keyword.arg is None for keyword in call.keywords):
        return _OPAQUE_OPTIONS
    options_expr = next((keyword.value for keyword in call.keywords if keyword.arg == "options"), None)
    if options_expr is None and call.args:
        if isinstance(call.args[0], ast.Starred):
            return _OPAQUE_OPTIONS
        options_expr = call.args[0]
    if options_expr is None or (isinstance(options_expr, ast.Constant) and options_expr.value is None):
        return _EMPTY_OPTIONS
    return _apply_instance_verify_signature_defaults(_parse_options_expr(options_expr, env, imports, depth=0), env)


def _apply_instance_verify_signature_defaults(parsed: _ParsedOptions, env: _ScopeEnv) -> _ParsedOptions:
    if (signature := parsed.entries.get("verify_signature")) is None:
        return parsed
    resolved = _resolve_constant_expr(signature, env)
    if _is_falsy_literal(resolved):
        entries = dict(parsed.entries)
        entries.setdefault("verify_exp", ast.Constant(value=False))
        return _ParsedOptions(MappingProxyType(entries), complete=parsed.complete)
    if not _is_truthy_literal(resolved):
        return _OPAQUE_OPTIONS
    return parsed


class _Unresolvable(Enum):
    ARG = "arg"


def _diagnose_decode_call(
    call: ast.Call,
    instance_options: _ParsedOptions,
    env: _ScopeEnv,
    imports: ImportIndex,
) -> str | None:
    if any(keyword.arg is None for keyword in call.keywords):
        return None
    call_options_expr = _extract_call_options_expr(call)
    if call_options_expr is _Unresolvable.ARG:
        return None
    if call_options_expr is None or (isinstance(call_options_expr, ast.Constant) and call_options_expr.value is None):
        call_options = _EMPTY_OPTIONS
    else:
        call_options = _parse_options_expr(call_options_expr, env, imports, depth=0)

    call_signature = call_options.entries.get("verify_signature")
    if call_signature is not None and not _is_truthy_literal(_resolve_constant_expr(call_signature, env)):
        return None

    merged = _merge_parsed_options(instance_options, call_options)

    verify_exp = merged.entries.get("verify_exp")
    if verify_exp is not None and _is_falsy_literal(_resolve_constant_expr(verify_exp, env)):
        return _DISABLED_EXP_MESSAGE

    if not merged.complete:
        return None
    if (required := merged.entries.get("require")) is None:
        return _MESSAGE
    return _MESSAGE if _require_omits_exp(required, env, depth=0) else None


def _extract_call_options_expr(call: ast.Call) -> ast.expr | _Unresolvable | None:
    keyword_options = next((keyword.value for keyword in call.keywords if keyword.arg == "options"), None)
    if keyword_options is not None:
        return keyword_options
    if any(isinstance(arg, ast.Starred) for arg in call.args[: _DECODE_OPTIONS_POSITION + 1]):
        return _Unresolvable.ARG
    if len(call.args) > _DECODE_OPTIONS_POSITION:
        return call.args[_DECODE_OPTIONS_POSITION]
    return None


def _merge_parsed_options(instance_options: _ParsedOptions, call_options: _ParsedOptions) -> _ParsedOptions:
    if call_options.complete:
        entries = {**instance_options.entries, **call_options.entries}
        return _ParsedOptions(MappingProxyType(entries), complete=instance_options.complete)
    return _ParsedOptions(MappingProxyType(dict(call_options.entries)), complete=False)


def _parse_options_expr(
    expr: ast.expr,
    env: _ScopeEnv,
    imports: ImportIndex,
    *,
    depth: int,
) -> _ParsedOptions:
    if depth >= _MAX_RESOLVE_DEPTH:
        return _OPAQUE_OPTIONS
    match expr:
        case ast.Dict(keys=keys, values=values):
            entries: dict[str, ast.expr] = {}
            complete = True
            for key, value in zip(keys, values, strict=True):
                match key:
                    case ast.Constant(value=str() as key_name):
                        entries[key_name] = value
                    case None:
                        nested = _parse_options_expr(value, env, imports, depth=depth + 1)
                        if nested.complete:
                            entries.update(nested.entries)
                        else:
                            entries = dict(nested.entries)
                            complete = False
                    case _:
                        entries.clear()
                        complete = False
            return _ParsedOptions(MappingProxyType(entries), complete=complete)
        case ast.Call(func=ast.Name(id="dict")) if imports.builtin_is_unshadowed("dict"):
            return _parse_dict_call(expr, env, imports, depth=depth)
        case ast.Name(id=name):
            if (target := env.constants.get(name)) is None:
                return _OPAQUE_OPTIONS
            return _parse_options_expr(target, env, imports, depth=depth + 1)
        case _:
            return _OPAQUE_OPTIONS


def _parse_dict_call(
    call: ast.Call,
    env: _ScopeEnv,
    imports: ImportIndex,
    *,
    depth: int,
) -> _ParsedOptions:
    entries: dict[str, ast.expr] = {}
    complete = True
    if len(call.args) > 1 or any(isinstance(arg, ast.Starred) for arg in call.args):
        return _OPAQUE_OPTIONS
    if len(call.args) == 1:
        base = _parse_options_expr(call.args[0], env, imports, depth=depth + 1)
        entries.update(base.entries)
        complete = base.complete
    for keyword in call.keywords:
        if keyword.arg is None:
            nested = _parse_options_expr(keyword.value, env, imports, depth=depth + 1)
            if nested.complete:
                entries.update(nested.entries)
            else:
                entries = dict(nested.entries)
                complete = False
        else:
            entries[keyword.arg] = keyword.value
    return _ParsedOptions(MappingProxyType(entries), complete=complete)


def _require_omits_exp(node: ast.expr, env: _ScopeEnv, *, depth: int) -> bool:
    if depth >= _MAX_RESOLVE_DEPTH:
        return False
    if isinstance(node, ast.Name):
        if (target := env.constants.get(node.id)) is None:
            return False
        return _require_omits_exp(target, env, depth=depth + 1)
    if not isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        return False
    for item in node.elts:
        match item:
            case ast.Constant(value="exp"):
                return False
            case ast.Constant():
                continue
            case ast.Name(id=name):
                target = env.constants.get(name)
                if isinstance(target, ast.Constant) and isinstance(target.value, str):
                    if target.value == "exp":
                        return False
                    continue
                return False
            case ast.Starred(value=starred_value):
                if not _require_omits_exp(starred_value, env, depth=depth + 1):
                    return False
            case _:
                return False
    return True


def _resolve_constant_expr(node: ast.expr, env: _ScopeEnv) -> ast.expr:
    current = node
    for _ in range(_MAX_RESOLVE_DEPTH):
        if not isinstance(current, ast.Name) or (target := env.constants.get(current.id)) is None:
            return current
        current = target
    return current


def _is_falsy_literal(node: ast.expr) -> bool:
    match node:
        case ast.Constant(value=value):
            return not value
        case ast.List(elts=[]) | ast.Tuple(elts=[]) | ast.Set(elts=[]) | ast.Dict(keys=[]):
            return True
        case ast.UnaryOp(op=ast.Not(), operand=ast.Constant(value=value)):
            return bool(value)
        case _:
            return False


def _is_truthy_literal(node: ast.expr) -> bool:
    match node:
        case ast.Constant(value=value):
            return bool(value)
        case ast.UnaryOp(op=ast.Not(), operand=ast.Constant(value=value)):
            return not value
        case _:
            return False
