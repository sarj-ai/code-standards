from __future__ import annotations

import ast
from collections import Counter
from dataclasses import dataclass
from typing import TYPE_CHECKING, final, override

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
from sarj_python_lint.rules._ast_index import children as ast_children, has_own_yield
from sarj_python_lint.rules._ast_names import expression_root
from sarj_python_lint.rules._declared_contracts import SETTINGS_BASES, DeclaredContracts
from sarj_python_lint.rules._nonempty_guards import module_constant_value
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules._scope_constants import parameter_names


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence

    from sarj_python_lint._file_context import PythonFileContext


_VALIDATION_ERRORS = frozenset({"pydantic", "pydantic_core", "pydantic.error_wrappers"})
_VALIDATION_ERROR_BASES = frozenset({"ValueError", "Exception", "BaseException"})
_BUILTINS_SOURCES = frozenset({"builtins"})
_FIELD_SOURCES = frozenset({"pydantic", "pydantic.fields"})
_TYPING_SOURCES = frozenset({"typing", "typing_extensions"})
_BUILTIN_COLLECTIONS = frozenset({"frozenset", "set", "list", "tuple"})
_MODEL_VALIDATE_METHODS = frozenset({"model_validate", "model_validate_json", "model_validate_strings"})
_SCOPE_BOUNDARY_NODES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)
_PATH = "app/settings.py"
_SETTINGS = "from pydantic import Field, ValidationError\nfrom pydantic_settings import BaseSettings\n\n\nclass CrmSettings(BaseSettings):\n    client_secret: str = Field(alias='CRM_CLIENT_SECRET')\n"
_SWALLOWED = (
    _SETTINGS
    + "\n\ndef load_crm() -> CrmSettings | None:\n    try:\n        return CrmSettings()\n    except ValidationError:\n        return None\n"
)
_RAISED = _SETTINGS + "\n\ndef load_crm() -> CrmSettings:\n    return CrmSettings()\n"
_SWALLOW_MESSAGE = "This settings load turns a ValidationError into None, so a missing variable silently disables the feature; let it fail startup, or model the disabled state with an explicit setting."
_WILDCARD_MESSAGE = "This settings default allows every value when the variable is unset; remove the default so each deployment states its allow-list."


@dataclass(frozen=True, slots=True)
class _FlowOutcome:
    returns_none: bool
    falls_through: bool
    falls_through_with_none: bool
    broke: bool = False
    broke_with_none: bool = False
    continued_with_none: bool = False


@dataclass(frozen=True, slots=True)
class _FieldDefault:
    expression: ast.expr
    is_factory: bool
    anchor: ast.AST


@dataclass(frozen=True, slots=True)
class _LocalScope:
    consts: Mapping[str, ast.expr]
    shadowed: frozenset[str]


@dataclass(frozen=True, slots=True)
class _EvalContext:
    context: PythonFileContext
    anchor: ast.AST
    seen: frozenset[str] = frozenset()
    local_consts: Mapping[str, ast.expr] | None = None
    local_shadowed: frozenset[str] = frozenset()

    def with_seen(self, name: str) -> _EvalContext:
        return _EvalContext(
            context=self.context,
            anchor=self.anchor,
            seen=self.seen | {name},
            local_consts=self.local_consts,
            local_shadowed=self.local_shadowed,
        )

    def at_module_scope(self, name: str) -> _EvalContext:
        return _EvalContext(
            context=self.context,
            anchor=self.anchor,
            seen=self.seen | {name},
        )

    def lookup_anchor(self, node: ast.AST) -> ast.AST:
        return node if node in self.context.parents else self.anchor


@final
class NoFailOpenSettings(ProjectRule):
    id = "no-fail-open-settings"
    code = "SARJ705"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="A settings fallback must not fail open.",
        rationale="A deployment that forgets a variable should fail at startup. Settings loads that return None on a ValidationError, and wildcard allow-list defaults, instead start the service with a feature silently off or every origin allowed.",
        remediation="Let the settings ValidationError stop startup, or add an explicit enabled setting with a validator; declare allow-lists without a default.",
        category=RuleCategory.SECURITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Reports a try or try-except* statement that constructs or validates a source-resolved BaseSettings subclass and whose first handler for ValidationError returns None or completes normally after assigning None, including inside nested control-flow branches. ValueError, Exception, BaseException and bare handlers catch ValidationError too. Paths that unconditionally raise without returning None are not reported.",
            "Reports a BaseSettings field whose effective default, Field default, Annotated Field metadata, or default_factory (lambda, collection .copy, or module-level helper function that always returns a wildcard) evaluates to a list, tuple, set or frozenset containing '*', written in place or through module constants in the same file.",
            "Production host or URL defaults and permissive boolean defaults are not reported: proving which value is permissive needs deployment and reader analysis.",
            "Tests and generated files are excluded.",
        ),
        examples={
            "swallowed-settings-error": RuleExample(
                scenario="swallowed-load",
                title="A missing variable disables the integration silently",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _SWALLOWED},
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "raised-settings-error": RuleExample(
                scenario="swallowed-load",
                title="A missing variable stops startup",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _RAISED},
                focus_path=_PATH,
                expected_count=0,
                public=True,
            ),
            "wildcard-default": RuleExample(
                scenario="wildcard-default",
                title="An unset allow-list admits every origin",
                outcome=ExampleOutcome.MATCH,
                files={
                    _PATH: "from pydantic_settings import BaseSettings\n\n\nclass Settings(BaseSettings):\n    allowed_origins: list[str] = ['*']\n"
                },
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "required-allow-list": RuleExample(
                scenario="wildcard-default",
                title="Each deployment states its allow-list",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    _PATH: "from pydantic_settings import BaseSettings\n\n\nclass Settings(BaseSettings):\n    allowed_origins: list[str]\n"
                },
                focus_path=_PATH,
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (tree := context.tree) is None or context.generated or is_test_path(context.path):
            return []
        swallowing_tries = [
            node
            for node in (*context.nodes(ast.Try), *context.nodes(ast.TryStar))
            if _first_validation_handler_yields_none(node, context)
        ]
        has_wildcard_class = _has_wildcard_class_candidate(tree, context)
        if not swallowing_tries and not has_wildcard_class:
            return []
        contracts = DeclaredContracts(context)
        findings = [
            Diagnostic(
                context.path, node.lineno, node.col_offset + 1, self.code, _SWALLOW_MESSAGE, severity=Severity.ERROR
            )
            for node in swallowing_tries
            if _body_loads_settings(node.body, contracts)
        ]
        if has_wildcard_class:
            findings.extend(
                Diagnostic(
                    context.path,
                    field.lineno,
                    field.col_offset + 1,
                    self.code,
                    _WILDCARD_MESSAGE,
                    severity=Severity.ERROR,
                )
                for field in _wildcard_defaults(tree, contracts)
            )
        return [finding for finding in findings if not context.suppressions.is_suppressed(finding.line, self.code)]


def _has_wildcard_class_candidate(tree: ast.Module, context: PythonFileContext) -> bool:
    return "*" in context.source and any(isinstance(node, ast.ClassDef) and node.bases for node in tree.body)


def _first_validation_handler_yields_none(statement: ast.Try | ast.TryStar, context: PythonFileContext) -> bool:
    handler = next((item for item in statement.handlers if _catches_validation_error(item, context)), None)
    return handler is not None and _yields_none(handler)


def _body_loads_settings(statements: Sequence[ast.stmt], contracts: DeclaredContracts) -> bool:
    stack: list[ast.AST] = list(statements)
    while stack:
        node = stack.pop()
        if isinstance(node, _SCOPE_BOUNDARY_NODES):
            continue
        if _settings_call(node, contracts):
            return True
        stack.extend(ast_children(node))
    return False


def _settings_call(node: ast.AST, contracts: DeclaredContracts) -> bool:
    match node:
        case ast.Call(func=ast.Attribute(value=receiver, attr=attr)) if attr in _MODEL_VALIDATE_METHODS:
            model = contracts.class_type(receiver, at=node)
            return model is not None and contracts.inherits(model, SETTINGS_BASES)
        case ast.Call(func=func):
            model = contracts.class_type(func, at=node)
            return model is not None and contracts.inherits(model, SETTINGS_BASES)
        case _:
            return False


def _catches_validation_error(handler: ast.ExceptHandler, context: PythonFileContext) -> bool:
    match handler.type:
        case ast.Tuple(elts=caught):
            pass
        case None:
            return True
        case single:
            caught = [single]
    return any(_is_validation_error_type(node, context) for node in caught)


def _is_validation_error_type(node: ast.expr, context: PythonFileContext) -> bool:
    return (
        context.module_imports.resolves(node, sources=_VALIDATION_ERRORS, symbol="ValidationError")
        or (
            isinstance(node, ast.Name)
            and node.id in _VALIDATION_ERROR_BASES
            and context.module_imports.builtin_is_unshadowed(node.id)
        )
        or context.module_imports.resolved_symbol(node, sources=_BUILTINS_SOURCES) in _VALIDATION_ERROR_BASES
    )


def _yields_none(handler: ast.ExceptHandler) -> bool:
    outcome = _analyze_block(handler.body, assigned_none=False)
    return outcome.returns_none or outcome.falls_through_with_none


def _analyze_block(statements: Sequence[ast.stmt], *, assigned_none: bool) -> _FlowOutcome:
    live = True
    has_none = assigned_none
    broke = False
    broke_with_none = False
    continued_with_none = False
    for statement in statements:
        if not live:
            break
        outcome = _analyze_statement(statement, assigned_none=has_none)
        if outcome.returns_none:
            return outcome
        broke = broke or outcome.broke
        broke_with_none = broke_with_none or outcome.broke_with_none
        continued_with_none = continued_with_none or outcome.continued_with_none
        live = outcome.falls_through
        has_none = outcome.falls_through_with_none
    return _FlowOutcome(
        returns_none=False,
        falls_through=live,
        falls_through_with_none=live and has_none,
        broke=broke,
        broke_with_none=broke_with_none,
        continued_with_none=continued_with_none,
    )


def _analyze_statement(statement: ast.stmt, *, assigned_none: bool) -> _FlowOutcome:
    match statement:
        case ast.Raise():
            return _FlowOutcome(returns_none=False, falls_through=False, falls_through_with_none=False)
        case ast.Break():
            return _FlowOutcome(
                returns_none=False,
                falls_through=False,
                falls_through_with_none=False,
                broke=True,
                broke_with_none=assigned_none,
            )
        case ast.Continue():
            return _FlowOutcome(
                returns_none=False,
                falls_through=False,
                falls_through_with_none=False,
                continued_with_none=assigned_none,
            )
        case ast.Return(value=None | ast.Constant(value=None)):
            return _FlowOutcome(returns_none=True, falls_through=False, falls_through_with_none=False)
        case ast.Return():
            return _FlowOutcome(returns_none=False, falls_through=False, falls_through_with_none=False)
        case ast.Assign(value=ast.Constant(value=None)) | ast.AnnAssign(value=ast.Constant(value=None)):
            return _FlowOutcome(returns_none=False, falls_through=True, falls_through_with_none=True)
        case ast.If(body=body, orelse=orelse):
            return _analyze_if(body, orelse, assigned_none=assigned_none)
        case ast.With(body=body) | ast.AsyncWith(body=body):
            return _analyze_block(body, assigned_none=assigned_none)
        case ast.Match(cases=cases):
            return _analyze_match(cases, assigned_none=assigned_none)
        case ast.Try() | ast.TryStar():
            return _analyze_try(statement, assigned_none=assigned_none)
        case (
            ast.For(body=body, orelse=orelse)
            | ast.AsyncFor(body=body, orelse=orelse)
            | ast.While(body=body, orelse=orelse)
        ):
            return _analyze_loop(body, orelse, assigned_none=assigned_none)
        case _:
            return _FlowOutcome(returns_none=False, falls_through=True, falls_through_with_none=assigned_none)


def _merge_outcomes(outcomes: Sequence[_FlowOutcome]) -> _FlowOutcome:
    return _FlowOutcome(
        returns_none=False,
        falls_through=any(outcome.falls_through for outcome in outcomes),
        falls_through_with_none=any(outcome.falls_through_with_none for outcome in outcomes),
        broke=any(outcome.broke for outcome in outcomes),
        broke_with_none=any(outcome.broke_with_none for outcome in outcomes),
        continued_with_none=any(outcome.continued_with_none for outcome in outcomes),
    )


def _analyze_if(body: Sequence[ast.stmt], orelse: Sequence[ast.stmt], *, assigned_none: bool) -> _FlowOutcome:
    then_out = _analyze_block(body, assigned_none=assigned_none)
    if then_out.returns_none:
        return then_out
    else_out = (
        _analyze_block(orelse, assigned_none=assigned_none)
        if orelse
        else _FlowOutcome(returns_none=False, falls_through=True, falls_through_with_none=assigned_none)
    )
    if else_out.returns_none:
        return else_out
    return _merge_outcomes((then_out, else_out))


def _analyze_match(cases: Sequence[ast.match_case], *, assigned_none: bool) -> _FlowOutcome:
    outcomes: list[_FlowOutcome] = []
    exhaustive = False
    for case in cases:
        outcome = _analyze_block(case.body, assigned_none=assigned_none)
        if outcome.returns_none:
            return outcome
        outcomes.append(outcome)
        if case.guard is None and _is_irrefutable_pattern(case.pattern):
            exhaustive = True
    if not exhaustive:
        outcomes.append(_FlowOutcome(returns_none=False, falls_through=True, falls_through_with_none=assigned_none))
    return _merge_outcomes(outcomes)


def _is_irrefutable_pattern(pattern: ast.pattern) -> bool:
    match pattern:
        case ast.MatchAs(pattern=None):
            return True
        case ast.MatchAs(pattern=ast.pattern() as inner):
            return _is_irrefutable_pattern(inner)
        case ast.MatchOr(patterns=patterns):
            return any(_is_irrefutable_pattern(item) for item in patterns)
        case _:
            return False


def _analyze_try(statement: ast.Try | ast.TryStar, *, assigned_none: bool) -> _FlowOutcome:
    final_out = (
        _analyze_block(statement.finalbody, assigned_none=False)
        if statement.finalbody
        else _FlowOutcome(returns_none=False, falls_through=True, falls_through_with_none=False)
    )
    if final_out.returns_none or not final_out.falls_through:
        return final_out
    body_out = _analyze_block(statement.body, assigned_none=assigned_none)
    if body_out.returns_none:
        return body_out
    normal_out = (
        _analyze_block(statement.orelse, assigned_none=body_out.falls_through_with_none)
        if statement.orelse and body_out.falls_through
        else body_out
    )
    if normal_out.returns_none:
        return normal_out
    outcomes = [normal_out]
    for handler in statement.handlers:
        handler_out = _analyze_block(handler.body, assigned_none=assigned_none)
        if handler_out.returns_none:
            return handler_out
        outcomes.append(handler_out)
    merged = _merge_outcomes(outcomes)
    return _FlowOutcome(
        returns_none=False,
        falls_through=merged.falls_through,
        falls_through_with_none=merged.falls_through
        and (final_out.falls_through_with_none or merged.falls_through_with_none),
        broke=merged.broke or final_out.broke,
        broke_with_none=merged.broke_with_none or final_out.broke_with_none,
        continued_with_none=merged.continued_with_none or final_out.continued_with_none,
    )


def _analyze_loop(body: Sequence[ast.stmt], orelse: Sequence[ast.stmt], *, assigned_none: bool) -> _FlowOutcome:
    body_out = _analyze_block(body, assigned_none=assigned_none)
    if body_out.returns_none:
        return body_out
    after_iter_none = assigned_none or body_out.falls_through_with_none or body_out.continued_with_none
    orelse_out = (
        _analyze_block(orelse, assigned_none=after_iter_none)
        if orelse
        else _FlowOutcome(returns_none=False, falls_through=True, falls_through_with_none=after_iter_none)
    )
    if orelse_out.returns_none:
        return orelse_out
    return _FlowOutcome(
        returns_none=False,
        falls_through=body_out.broke or orelse_out.falls_through,
        falls_through_with_none=body_out.broke_with_none or orelse_out.falls_through_with_none,
        broke=orelse_out.broke,
        broke_with_none=orelse_out.broke_with_none,
        continued_with_none=orelse_out.continued_with_none,
    )


def _wildcard_defaults(tree: ast.Module, contracts: DeclaredContracts) -> Iterator[ast.AnnAssign]:
    for declaration in tree.body:
        match declaration:
            case ast.ClassDef(name=name):
                model = contracts.class_type(ast.Name(id=name))
            case _:
                continue
        if model is not None and contracts.inherits(model, SETTINGS_BASES):
            for field in contracts.model_fields(model).values():
                default = _effective_field_default(field, contracts)
                if default is not None and _is_wildcard_default(default, contracts.context):
                    yield field


def _effective_field_default(field: ast.AnnAssign, contracts: DeclaredContracts) -> _FieldDefault | None:
    match field.value:
        case ast.Constant(value=value) if value is Ellipsis:
            return None
        case ast.Call(func=func) as call if contracts.context.module_imports.resolves(
            func, sources=_FIELD_SOURCES, symbol="Field"
        ):
            if (explicit := _extract_field_call_default(call, anchor=call)) is not None:
                return explicit
        case None:
            pass
        case expr:
            return _FieldDefault(expr, is_factory=False, anchor=expr)
    return _annotated_field_default(field.annotation, contracts.context, anchor=field.annotation)


def _extract_field_call_default(call: ast.Call, *, anchor: ast.AST) -> _FieldDefault | None:
    for keyword in call.keywords:
        match keyword:
            case ast.keyword(arg="default", value=default):
                if isinstance(default, ast.Constant) and default.value is Ellipsis:
                    return None
                return _FieldDefault(default, is_factory=False, anchor=anchor)
            case ast.keyword(arg="default_factory", value=factory):
                return _FieldDefault(factory, is_factory=True, anchor=anchor)
            case _:
                continue
    if call.args and not (isinstance(call.args[0], ast.Constant) and call.args[0].value is Ellipsis):
        return _FieldDefault(call.args[0], is_factory=False, anchor=anchor)
    return None


def _annotated_field_default(
    annotation: ast.expr, context: PythonFileContext, *, anchor: ast.AST
) -> _FieldDefault | None:
    semantics = context.annotation_semantics
    seen: set[str] = set()
    node = semantics.parse(annotation)
    while node is not None:
        if isinstance(node, ast.Name) and node.id not in seen:
            alias_target = semantics.aliases.get(node.id) or module_constant_value(node.id, anchor, context)
            if alias_target is not None:
                seen.add(node.id)
                node = semantics.parse(alias_target)
                continue
        if (
            isinstance(node, ast.Subscript)
            and semantics.imports.resolved_symbol(node.value, sources=_TYPING_SOURCES) == "Annotated"
            and isinstance(node.slice, ast.Tuple)
            and len(node.slice.elts) > 1
        ):
            for meta in reversed(node.slice.elts[1:]):
                if (
                    isinstance(meta, ast.Call)
                    and semantics.imports.resolves(meta.func, sources=_FIELD_SOURCES, symbol="Field")
                    and (found := _extract_field_call_default(meta, anchor=anchor)) is not None
                ):
                    return found
            node = semantics.parse(node.slice.elts[0])
            continue
        break
    return None


def _is_wildcard_default(default: _FieldDefault, context: PythonFileContext) -> bool:
    eval_ctx = _EvalContext(context=context, anchor=default.anchor)
    if not default.is_factory:
        return _is_wildcard_collection(default.expression, eval_ctx)
    match default.expression:
        case ast.Lambda(body=body):
            return _is_wildcard_collection(body, eval_ctx)
        case ast.Attribute(value=receiver, attr="copy"):
            return _is_wildcard_collection(receiver, eval_ctx)
        case ast.Name(id=name):
            return _factory_function_returns_wildcard(name, eval_ctx.lookup_anchor(default.expression), context)
        case _:
            return False


def _factory_function_returns_wildcard(name: str, at: ast.AST, context: PythonFileContext) -> bool:
    binding = context.static_resource_provenance.binding(name, at)
    if (
        not isinstance(binding, ast.FunctionDef)
        or binding.decorator_list
        or has_own_yield(binding)
        or context.static_resource_provenance.scope(binding) is not context.tree
        or name in context.static_resource_provenance.mutated
    ):
        return False
    returns = _own_scope_returns(binding.body)
    if not returns or not _block_always_returns(binding.body):
        return False
    local_scope = _simple_local_constants(binding)
    eval_ctx = _EvalContext(
        context=context,
        anchor=binding,
        local_consts=local_scope.consts,
        local_shadowed=local_scope.shadowed,
    )
    return all(_is_wildcard_collection(ret.value, eval_ctx) for ret in returns)


def _own_scope_returns(statements: Sequence[ast.stmt]) -> list[ast.Return]:
    returns: list[ast.Return] = []
    stack: list[ast.AST] = list(statements)
    while stack:
        node = stack.pop()
        if isinstance(node, _SCOPE_BOUNDARY_NODES):
            continue
        if isinstance(node, ast.Return):
            returns.append(node)
        stack.extend(ast_children(node))
    return returns


def _block_always_returns(statements: Sequence[ast.stmt]) -> bool:
    for statement in statements:
        match statement:
            case ast.Return():
                return True
            case ast.Raise():
                return False
            case ast.If(body=body, orelse=orelse) if orelse:
                if _block_always_returns(body) and _block_always_returns(orelse):
                    return True
            case ast.With(body=body) | ast.AsyncWith(body=body):
                if _block_always_returns(body):
                    return True
            case _:
                continue
    return False


def _simple_local_constants(function: ast.FunctionDef) -> _LocalScope:
    writes: Counter[str] = Counter()
    values: dict[str, ast.expr] = {}
    mutated: set[str] = set()
    shadowed: set[str] = set(parameter_names(function.args))
    stack: list[ast.AST] = list(function.body)
    while stack:
        node = stack.pop()
        match node:
            case ast.FunctionDef(name=name) | ast.AsyncFunctionDef(name=name) | ast.ClassDef(name=name):
                writes[name] += 2
                shadowed.add(name)
                continue
            case ast.Lambda():
                continue
            case ast.Assign(targets=[ast.Name(id=name)], value=value):
                writes[name] += 1
                values[name] = value
                shadowed.add(name)
                stack.append(value)
                continue
            case ast.AnnAssign(target=ast.Name(id=name), value=value) if value is not None:
                writes[name] += 1
                values[name] = value
                shadowed.add(name)
                stack.append(value)
                continue
            case _:
                _record_local_effect(node, writes, mutated, shadowed)
        stack.extend(ast_children(node))
    local_consts = {name: value for name, value in values.items() if writes[name] == 1 and name not in mutated}
    return _LocalScope(consts=local_consts, shadowed=frozenset(shadowed))


def _record_local_effect(
    node: ast.AST,
    writes: Counter[str],
    mutated: set[str],
    shadowed: set[str],
) -> None:
    match node:
        case ast.Name(id=name, ctx=ast.Store() | ast.Del()):
            writes[name] += 2
            shadowed.add(name)
        case (
            ast.Subscript(value=target, ctx=ast.Store() | ast.Del())
            | ast.Attribute(value=target, ctx=ast.Store() | ast.Del())
        ):
            if (root := expression_root(target)) is not None:
                mutated.add(root)
        case ast.Call(func=ast.Attribute(value=target)):
            if (root := expression_root(target)) is not None:
                mutated.add(root)
        case (
            ast.MatchAs(name=str() as name)
            | ast.MatchStar(name=str() as name)
            | ast.MatchMapping(rest=str() as name)
            | ast.ExceptHandler(name=str() as name)
        ):
            writes[name] += 2
            shadowed.add(name)
        case ast.Import(names=aliases) | ast.ImportFrom(names=aliases):
            for alias in aliases:
                bound = alias.asname or alias.name.split(".", 1)[0]
                writes[bound] += 2
                shadowed.add(bound)
        case _:
            pass


def _is_wildcard_collection(value: ast.expr | None, eval_ctx: _EvalContext) -> bool:
    if value is None:
        return False
    match value:
        case ast.Name(id=name):
            if name in eval_ctx.seen:
                return False
            if eval_ctx.local_consts is not None and name in eval_ctx.local_consts:
                return _is_wildcard_collection(eval_ctx.local_consts[name], eval_ctx.with_seen(name))
            if name in eval_ctx.local_shadowed:
                return False
            resolved = module_constant_value(name, eval_ctx.lookup_anchor(value), eval_ctx.context)
            return _is_wildcard_collection(resolved, eval_ctx.at_module_scope(name))
        case ast.List(elts=items) | ast.Tuple(elts=items) | ast.Set(elts=items):
            return any(_is_wildcard_element(item, eval_ctx) for item in items)
        case ast.Call(func=func, args=[arg], keywords=[]) if _is_builtin_collection(func, eval_ctx):
            return _is_wildcard_string(arg, eval_ctx) or _is_wildcard_collection(arg, eval_ctx)
        case ast.Call(func=ast.Attribute(value=receiver, attr="copy"), args=[], keywords=[]):
            return _is_wildcard_collection(receiver, eval_ctx)
        case _:
            return False


def _is_wildcard_element(item: ast.expr, eval_ctx: _EvalContext) -> bool:
    if isinstance(item, ast.Starred):
        return _is_wildcard_collection(item.value, eval_ctx)
    return _is_wildcard_string(item, eval_ctx)


def _is_wildcard_string(value: ast.expr | None, eval_ctx: _EvalContext) -> bool:
    match value:
        case ast.Constant(value="*"):
            return True
        case ast.Name(id=name) if name not in eval_ctx.seen:
            if eval_ctx.local_consts is not None and name in eval_ctx.local_consts:
                return _is_wildcard_string(eval_ctx.local_consts[name], eval_ctx.with_seen(name))
            if name in eval_ctx.local_shadowed:
                return False
            resolved = module_constant_value(name, eval_ctx.lookup_anchor(value), eval_ctx.context)
            return _is_wildcard_string(resolved, eval_ctx.at_module_scope(name))
        case _:
            return False


def _is_builtin_collection(func: ast.expr, eval_ctx: _EvalContext) -> bool:
    if (
        isinstance(func, ast.Name)
        and func.id in _BUILTIN_COLLECTIONS
        and func.id not in eval_ctx.local_shadowed
        and eval_ctx.context.module_imports.builtin_is_unshadowed(func.id)
    ):
        return True
    return eval_ctx.context.module_imports.resolved_symbol(func, sources=_BUILTINS_SOURCES) in _BUILTIN_COLLECTIONS
