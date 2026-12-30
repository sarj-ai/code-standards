from __future__ import annotations

import ast
from typing import TYPE_CHECKING, NamedTuple, final, override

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
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._ast_names import dotted_parts
from sarj_python_lint.rules._declared_contracts import DeclaredClass, DeclaredContracts
from sarj_python_lint.rules._enum_declarations import class_enum_members, stdlib_enum_base
from sarj_python_lint.rules._imports import TYPING_SOURCES
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules._project_index import SymbolRef


if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._imports import ImportIndex
    from sarj_python_lint.rules._project_index import SourceUnit
    from sarj_python_lint.rules._resource_provenance import ResourceProvenance


_PYDANTIC = frozenset({"pydantic", "pydantic.functional_validators", "pydantic.class_validators", "pydantic.v1"})
_FUNCTIONAL_VALIDATORS = frozenset({"AfterValidator", "BeforeValidator", "WrapValidator", "PlainValidator"})
_FUNCTOOLS_SOURCES = frozenset({"functools"})
_NON_OVERRIDE_METHODS = frozenset({"__init__", "__new__"})
_MAX_BASE_DEPTH = 16
_ENUM_BASES = frozenset({"Enum", "StrEnum", "IntEnum"})
_MIXIN_BASES = frozenset({"str", "int", "object"})
_SET_CONSTRUCTORS = frozenset({"frozenset", "set"})
_VALIDATION_HTTP_CODES = frozenset({400, 422})
_VALIDATION_HTTP_NAMES = frozenset(
    {
        "BAD_REQUEST",
        "UNPROCESSABLE_ENTITY",
        "UNPROCESSABLE_CONTENT",
        "HTTP_400_BAD_REQUEST",
        "HTTP_422_UNPROCESSABLE_ENTITY",
        "HTTP_422_UNPROCESSABLE_CONTENT",
    }
)
_SELF_PARAMS = frozenset({"self", "cls"})

_ENUM = """\
from enum import StrEnum


class Provider(StrEnum):
    ZOHO = "zoho"
    HUBSPOT = "hubspot"
    SALLA = "salla"
"""

_MATCH = (
    _ENUM
    + """

def delete_token(provider: Provider) -> str:
    if provider is Provider.SALLA:
        raise ValueError("Salla tokens are removed by uninstalling the app")
    return provider.value
"""
)

_NO_MATCH = (
    _ENUM
    + """
from typing import Literal

DeletableProvider = Literal[Provider.ZOHO, Provider.HUBSPOT]


def delete_token(provider: DeletableProvider) -> str:
    return provider.value
"""
)


class _EnumSubsetCheck(NamedTuple):
    target: str
    enum_name: str
    members: str


class _Rejection(NamedTuple):
    node: ast.If
    check: _EnumSubsetCheck


class _ResolvedMember(NamedTuple):
    enum_name: str
    member_name: str
    all_members: frozenset[str]


class _TargetMembers(NamedTuple):
    target: ast.expr
    members: tuple[ast.expr, ...]
    positive: bool


class _AtomicSubsetCheck(NamedTuple):
    target: str
    enum_name: str
    all_members: frozenset[str]
    member_names: frozenset[str]
    member_nodes: tuple[ast.expr, ...]
    positive: bool


@final
class NoImperativeEnumSubsetRejection(ProjectRule):
    id = "no-imperative-enum-subset-rejection"
    code = "SARJ698"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Narrow the input contract instead of rejecting specific enum members imperatively.",
        rationale=(
            "Accepting a broad `Enum`/`StrEnum` parameter or request model field and immediately rejecting specific "
            "members with `ValueError` or HTTP 400/422 means the declared type admits values the boundary does not "
            "support. Callers and generated OpenAPI/Zod schemas cannot see the narrowed domain until runtime."
        ),
        remediation=(
            "Declare a dedicated subset `StrEnum`, `Literal[...]` alias, or discriminated union on the parameter or "
            "Pydantic input model so forbidden variants are rejected declaratively at parse and type-check time."
        ),
        category=RuleCategory.ARCHITECTURE,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Only inspects entry-guard `if` statements (before subsequent handler logic) on annotated parameters other than `self` and `cls` whose body ends in `raise ValueError(...)` or `raise HTTPException(status_code=400|422, ...)`.",
            "Compares `<param>` or `<param>.<field>` against resolved first-party `Enum`/`StrEnum`/`IntEnum` members forming a proper subset of the enum, spelled inline or as a tuple or `frozenset` assigned once earlier in the same file.",
            "Dedicated single-guard validation helpers without subsequent logic, `409 Conflict` runtime state rejections, Pydantic validator methods and validator-only functional validator callbacks (`AfterValidator`, `BeforeValidator`, `WrapValidator`, `PlainValidator`, including simple module-level callback aliases and `functools.partial` wrappers, provided the callback is not also invoked directly), `@override` methods and overrides of same-project base-class methods, tests, and generated files are skipped.",
        ),
        examples={
            "imperative-enum-rejection": RuleExample(
                scenario="enum-subset-rejection",
                title="A handler accepts the full enum and rejects one member imperatively",
                outcome=ExampleOutcome.MATCH,
                files={"app/tokens.py": _MATCH},
                focus_path="app/tokens.py",
                expected_count=1,
                public=True,
            ),
            "narrowed-input-contract": RuleExample(
                scenario="enum-subset-rejection",
                title="The parameter type narrows to the supported enum subset",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/tokens.py": _NO_MATCH},
                focus_path="app/tokens.py",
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
        contracts = DeclaredContracts(context)
        diagnostics: list[Diagnostic] = []
        for function in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef):
            if (
                _is_validator(function, context)
                or _is_functional_validator_callback(function, context)
                or _is_override_method(function, context, contracts)
            ):
                continue
            for rejection in _function_rejections(function, contracts):
                if context.suppressions.is_suppressed(rejection.node.lineno, self.code):
                    continue
                check = rejection.check
                diagnostics.append(
                    Diagnostic(
                        context.path,
                        rejection.node.lineno,
                        rejection.node.col_offset + 1,
                        self.code,
                        f"`{check.target}` rejects `{check.enum_name}` members ({check.members}) imperatively at "
                        "runtime instead of narrowing the input contract. Declare a subset `StrEnum`, `Literal[...]`, "
                        "or discriminated union on the parameter or input model so forbidden variants fail "
                        "declaratively at parse time.",
                        severity=Severity.ERROR,
                    )
                )
        return diagnostics


def _is_validator(function: ast.FunctionDef | ast.AsyncFunctionDef, context: PythonFileContext) -> bool:
    for item in function.decorator_list:
        match item:
            case ast.Call(func=target):
                pass
            case _:
                target = item
        if context.module_imports.resolved_symbol(target, sources=_PYDANTIC):
            return True
    return False


def _is_functional_validator_callback(
    function: ast.FunctionDef | ast.AsyncFunctionDef, context: PythonFileContext
) -> bool:
    provenance = context.static_resource_provenance
    owner = context.parents.get(function)
    match owner:
        case ast.Module():
            if (
                function.decorator_list
                or function.name in provenance.mutated | provenance.external_bindings
                or provenance.binding(function.name, function) is not function
            ):
                return False
            initial_reads: list[ast.expr] = list(provenance.binding_reads(function.name, function))
        case ast.ClassDef() if isinstance(context.parents.get(owner), ast.Module):
            initial_reads = _class_method_reads(owner, function, context, provenance)
        case _:
            return False
    return _validator_only_uses(initial_reads, context, provenance)


def _class_method_reads(
    owner: ast.ClassDef,
    function: ast.FunctionDef | ast.AsyncFunctionDef,
    context: PythonFileContext,
    provenance: ResourceProvenance,
) -> list[ast.expr]:
    if (
        owner.name in provenance.mutated | provenance.external_bindings
        or provenance.binding(owner.name, owner) is not owner
        or provenance.binding(function.name, function) is not function
        or any(not (isinstance(dec, ast.Name) and dec.id == "staticmethod") for dec in function.decorator_list)
        or _has_receiver_method_read(owner, function.name)
    ):
        return []
    method_reads: list[ast.expr] = []
    for cls_read in provenance.binding_reads(owner.name, owner):
        parent = context.parents.get(cls_read)
        if isinstance(parent, ast.Attribute) and parent.value is cls_read:
            if parent.attr == function.name:
                method_reads.append(parent)
            continue
        if _is_annotation_read(cls_read, context):
            continue
        return []
    method_reads.extend(provenance.binding_reads(function.name, function))
    return method_reads


def _is_annotation_read(node: ast.AST, context: PythonFileContext) -> bool:
    current = node
    while (parent := context.parents.get(current)) is not None:
        match parent:
            case ast.AnnAssign(annotation=annotation) if annotation is current:
                return True
            case ast.arg(annotation=annotation) if annotation is current:
                return True
            case ast.FunctionDef(returns=returns) | ast.AsyncFunctionDef(returns=returns) if returns is current:
                return True
            case ast.TypeAlias(value=value) if value is current:
                return True
            case ast.Subscript() | ast.BinOp(op=ast.BitOr()) | ast.Tuple() | ast.List():
                current = parent
            case _:
                return False
    return False


def _has_receiver_method_read(owner: ast.ClassDef, method_name: str) -> bool:
    return any(
        isinstance(node, ast.Attribute)
        and node.attr == method_name
        and isinstance(node.value, ast.Name)
        and node.value.id in _SELF_PARAMS
        for node in walk_ast(owner)
    )


def _validator_only_uses(
    initial_reads: Sequence[ast.expr],
    context: PythonFileContext,
    provenance: ResourceProvenance,
) -> bool:
    if not initial_reads:
        return False
    pending_reads: list[Sequence[ast.expr]] = [initial_reads]
    seen_aliases: set[ast.Name] = set()
    registered = False
    while pending_reads:
        for read in pending_reads.pop():
            effective = _unwrap_partial(read, context)
            if _is_validator_registration(effective, context):
                registered = True
                continue
            alias = _callback_alias(effective, context, provenance)
            if alias is None or not _enqueue_alias_reads(alias, seen_aliases, pending_reads, provenance):
                return False
    return registered


def _enqueue_alias_reads(
    alias: ast.Name,
    seen_aliases: set[ast.Name],
    pending_reads: list[Sequence[ast.expr]],
    provenance: ResourceProvenance,
) -> bool:
    if alias in seen_aliases:
        return True
    if len(seen_aliases) >= _MAX_BASE_DEPTH:
        return False
    seen_aliases.add(alias)
    alias_reads = provenance.binding_reads(alias.id, alias)
    if not alias_reads:
        return False
    pending_reads.append(alias_reads)
    return True


def _unwrap_partial(expr: ast.expr, context: PythonFileContext) -> ast.expr:
    parent = context.parents.get(expr)
    if (
        isinstance(parent, ast.Call)
        and parent.args
        and parent.args[0] is expr
        and context.module_imports.resolves(parent.func, sources=_FUNCTOOLS_SOURCES, symbol="partial")
    ):
        return parent
    return expr


def _is_validator_registration(expr: ast.expr, context: PythonFileContext) -> bool:
    parent = context.parents.get(expr)
    call = context.parents.get(parent) if isinstance(parent, ast.keyword) else parent
    if (
        not isinstance(call, ast.Call)
        or context.module_imports.resolved_symbol(call.func, sources=_PYDANTIC) not in _FUNCTIONAL_VALIDATORS
    ):
        return False
    if call.args:
        return call.args[0] is expr and not any(keyword.arg == "func" for keyword in call.keywords)
    return isinstance(parent, ast.keyword) and parent.arg == "func" and parent.value is expr


def _callback_alias(expr: ast.expr, context: PythonFileContext, provenance: ResourceProvenance) -> ast.Name | None:
    statement = context.parents.get(expr)
    if statement is None or not isinstance(context.parents.get(statement), ast.Module):
        return None
    match statement:
        case ast.Assign(targets=[ast.Name() as target], value=value) if value is expr:
            pass
        case ast.AnnAssign(target=ast.Name() as target, value=value) if value is expr:
            pass
        case _:
            return None
    if (
        target.id in provenance.mutated | provenance.external_bindings
        or provenance.binding(target.id, target) is not target
    ):
        return None
    return target


def _is_override_method(
    function: ast.FunctionDef | ast.AsyncFunctionDef,
    context: PythonFileContext,
    contracts: DeclaredContracts,
) -> bool:
    if any(
        context.module_imports.resolves(decorator, sources=TYPING_SOURCES, symbol="override")
        for decorator in function.decorator_list
    ):
        return True
    owner = context.parents.get(function)
    if (
        not isinstance(owner, ast.ClassDef)
        or context.parents.get(owner) is not context.tree
        or not owner.bases
        or function.name in _NON_OVERRIDE_METHODS
    ):
        return False
    return _overrides_base_method(owner, function.name, contracts)


def _overrides_base_method(owner: ast.ClassDef, method_name: str, contracts: DeclaredContracts) -> bool:
    if contracts.unit is None:
        return False
    pending = _resolved_bases(owner, contracts.unit, contracts)
    seen: set[SymbolRef] = set()
    while pending and len(seen) < _MAX_BASE_DEPTH:
        current = pending.pop()
        key = SymbolRef(current.unit.module or "", current.declaration.name)
        if key in seen:
            continue
        seen.add(key)
        if _defines_method(current.declaration, method_name):
            return True
        pending.extend(_resolved_bases(current.declaration, current.unit, contracts))
    return False


def _resolved_bases(owner: ast.ClassDef, unit: SourceUnit, contracts: DeclaredContracts) -> list[DeclaredClass]:
    return [resolved for base in owner.bases if (resolved := _resolve_class_def(contracts, base, unit)) is not None]


def _defines_method(declaration: ast.ClassDef, method_name: str) -> bool:
    return any(
        isinstance(stmt, ast.FunctionDef | ast.AsyncFunctionDef) and stmt.name == method_name
        for stmt in declaration.body
    )


def _resolve_class_def(contracts: DeclaredContracts, expression: ast.expr, unit: SourceUnit) -> DeclaredClass | None:
    base_expr = expression.value if isinstance(expression, ast.Subscript) else expression
    if (symbol := _resolve_symbol_ref(contracts, base_expr, unit)) is None:
        return None
    seen: set[SymbolRef] = set()
    current = symbol
    for _ in range(_MAX_BASE_DEPTH):
        if current in seen:
            return None
        seen.add(current)
        if (provider := contracts.project.source_unit(current.module)) is None or provider.tree is None:
            return None
        if (found := _last_class_def(provider.tree, current.name)) is not None:
            return DeclaredClass(provider, found)
        if current.name in _local_names(provider.tree):
            return None
        reexported = provider.imports.get(current.name)
        if reexported is None or not reexported.name:
            return None
        current = reexported
    return None


def _last_class_def(tree: ast.Module, name: str) -> ast.ClassDef | None:
    found: ast.ClassDef | None = None
    for stmt in tree.body:
        if isinstance(stmt, ast.ClassDef) and stmt.name == name:
            found = stmt
    return found


def _resolve_symbol_ref(contracts: DeclaredContracts, expression: ast.expr, unit: SourceUnit) -> SymbolRef | None:
    if isinstance(expression, ast.Name) and expression.id in _local_names(unit.tree):
        return SymbolRef(unit.module, expression.id) if unit.module is not None else None
    if (symbol := contracts.project.resolve(unit, expression)) is not None:
        return symbol
    if (
        isinstance(expression, ast.Attribute)
        and (parts := dotted_parts(expression)) is not None
        and (root := unit.imports.get(parts[0])) is not None
    ):
        module_parts = (
            *(root.module.split(".") if root.module else ()),
            *((root.name,) if root.name else ()),
            *parts[1:-1],
        )
        if module_parts:
            return SymbolRef(".".join(module_parts), parts[-1])
    qualified = contracts.imports_for(unit).resolved_qualified_name(expression)
    if qualified is None or "." not in qualified:
        return None
    module, _, name = qualified.rpartition(".")
    return SymbolRef(module, name)


def _local_names(tree: ast.Module | None) -> frozenset[str]:
    if tree is None:
        return frozenset()
    names: set[str] = set()
    for node in tree.body:
        match node:
            case ast.ClassDef(name=name) | ast.FunctionDef(name=name) | ast.AsyncFunctionDef(name=name):
                names.add(name)
            case ast.TypeAlias(name=ast.Name(id=name)):
                names.add(name)
            case ast.Assign(targets=targets):
                names.update(target.id for target in targets if isinstance(target, ast.Name))
            case ast.AnnAssign(target=ast.Name(id=name)):
                names.add(name)
            case _:
                continue
    return frozenset(names)


def _function_rejections(
    function: ast.FunctionDef | ast.AsyncFunctionDef, contracts: DeclaredContracts
) -> Iterator[_Rejection]:
    typed_params = _typed_boundary_params(function)
    if not typed_params:
        return
    body = _strip_leading_docstring(function.body)
    prefix_guards: list[ast.If] = []
    index = 0
    while index < len(body):
        statement = body[index]
        match statement:
            case ast.If(body=inner, orelse=[]) if bool(inner) and isinstance(inner[-1], ast.Raise):
                prefix_guards.append(statement)
                index += 1
            case _:
                break
    if index >= len(body):
        return
    for guard in prefix_guards:
        if not _raises_validation_error(guard.body[-1]):
            continue
        check = _enum_subset_comparison(guard.test, typed_params, contracts)
        if check is not None:
            yield _Rejection(guard, check)


def _typed_boundary_params(function: ast.FunctionDef | ast.AsyncFunctionDef) -> frozenset[str]:
    all_args = (*function.args.posonlyargs, *function.args.args, *function.args.kwonlyargs)
    return frozenset(arg.arg for arg in all_args if arg.annotation is not None and arg.arg not in _SELF_PARAMS)


def _strip_leading_docstring(body: list[ast.stmt]) -> list[ast.stmt]:
    if not body:
        return body
    match body[0]:
        case ast.Expr(value=ast.Constant(value=str())):
            return body[1:]
        case _:
            return body


def _raises_validation_error(statement: ast.stmt) -> bool:
    match statement:
        case ast.Raise(exc=exc) if exc is not None:
            return _is_validation_exception(exc)
        case _:
            return False


def _is_validation_exception(exc: ast.expr) -> bool:
    match exc:
        case ast.Name(id="ValueError") | ast.Call(func=ast.Name(id="ValueError")):
            return True
        case ast.Call(func=func, args=args, keywords=keywords) if _is_http_exception(func):
            return _has_validation_status_code(args, keywords)
        case _:
            return False


def _is_http_exception(func: ast.expr) -> bool:
    match func:
        case ast.Name(id="HTTPException") | ast.Attribute(attr="HTTPException"):
            return True
        case _:
            return False


def _has_validation_status_code(args: Sequence[ast.expr], keywords: Sequence[ast.keyword]) -> bool:
    status_expr: ast.expr | None = None
    for kw in keywords:
        if kw.arg == "status_code":
            status_expr = kw.value
            break
    if status_expr is None and args:
        status_expr = args[0]
    if status_expr is None:
        return False
    match status_expr:
        case ast.Constant(value=int() as code):
            return code in _VALIDATION_HTTP_CODES
        case ast.Attribute(attr=name) | ast.Name(id=name):
            return name in _VALIDATION_HTTP_NAMES
        case _:
            return False


def _enum_subset_comparison(
    test: ast.expr, typed_params: frozenset[str], contracts: DeclaredContracts
) -> _EnumSubsetCheck | None:
    match test:
        case ast.Compare():
            atomic = _atomic_subset_comparison(test, typed_params, contracts)
            if atomic is None or len(atomic.member_names) >= len(atomic.all_members):
                return None
            spelled = ", ".join(f"`{ast.unparse(member)}`" for member in atomic.member_nodes)
            return _EnumSubsetCheck(atomic.target, atomic.enum_name, spelled)
        case ast.BoolOp(op=ast.Or() | ast.And() as op, values=values) if values:
            return _chained_subset_comparison(op, values, typed_params, contracts)
        case _:
            return None


def _chained_subset_comparison(
    op: ast.Or | ast.And,
    values: Sequence[ast.expr],
    typed_params: frozenset[str],
    contracts: DeclaredContracts,
) -> _EnumSubsetCheck | None:
    want_positive = isinstance(op, ast.Or)
    atomics: list[_AtomicSubsetCheck] = []
    for value in values:
        atomic = _atomic_subset_comparison(value, typed_params, contracts)
        if atomic is None or atomic.positive is not want_positive:
            return None
        atomics.append(atomic)
    first = atomics[0]
    if any(item.target != first.target or item.enum_name != first.enum_name for item in atomics[1:]):
        return None
    unique_members = frozenset[str]().union(*(item.member_names for item in atomics))
    if len(unique_members) >= len(first.all_members):
        return None
    spelled = ", ".join(f"`{ast.unparse(member)}`" for item in atomics for member in item.member_nodes)
    return _EnumSubsetCheck(first.target, first.enum_name, spelled)


def _atomic_subset_comparison(
    node: ast.expr, typed_params: frozenset[str], contracts: DeclaredContracts
) -> _AtomicSubsetCheck | None:
    match node:
        case ast.Compare(left=left, ops=[operator], comparators=[right]):
            pass
        case _:
            return None
    if (extracted := _extract_target_and_members(left, operator, right, typed_params, contracts)) is None:
        return None
    resolved = [_resolve_enum_member(member, contracts) for member in extracted.members]
    if any(item is None for item in resolved):
        return None
    valid = [item for item in resolved if item is not None]
    enum_names = {item.enum_name for item in valid}
    if len(enum_names) != 1:
        return None
    unique_members = frozenset(item.member_name for item in valid)
    return _AtomicSubsetCheck(
        ast.unparse(extracted.target),
        valid[0].enum_name,
        valid[0].all_members,
        unique_members,
        extracted.members,
        extracted.positive,
    )


def _extract_target_and_members(
    left: ast.expr,
    operator: ast.cmpop,
    right: ast.expr,
    typed_params: frozenset[str],
    contracts: DeclaredContracts,
) -> _TargetMembers | None:
    if _is_boundary_target(left, typed_params):
        members = _compared_member_nodes(operator, _constant_value(right, contracts))
        if members:
            return _TargetMembers(left, tuple(members), isinstance(operator, ast.Is | ast.Eq | ast.In))
    if _is_boundary_target(right, typed_params) and isinstance(operator, ast.Is | ast.Eq | ast.IsNot | ast.NotEq):
        return _TargetMembers(right, (left,), isinstance(operator, ast.Is | ast.Eq))
    return None


def _is_boundary_target(node: ast.expr, typed_params: frozenset[str]) -> bool:
    match node:
        case ast.Name(id=name):
            return name in typed_params
        case ast.Attribute(value=ast.Name(id=name)):
            return name in typed_params
        case _:
            return False


def _constant_value(node: ast.expr, contracts: DeclaredContracts) -> ast.expr:
    if not isinstance(node, ast.Name):
        return node
    provenance = contracts.context.static_resource_provenance
    binding = provenance.binding(node.id, node)
    if node.id in provenance.external_bindings or not isinstance(binding, ast.Name):
        return node
    match provenance.assignment_value(binding, node):
        case (ast.Tuple() | ast.Call(func=ast.Name(id="frozenset"))) as value:
            return value
        case _:
            return node


def _compared_member_nodes(operator: ast.cmpop, right: ast.expr) -> list[ast.expr]:
    match operator, right:
        case (ast.Is() | ast.Eq() | ast.IsNot() | ast.NotEq(), _):
            return [right]
        case (ast.In() | ast.NotIn(), ast.Set(elts=elts) | ast.Tuple(elts=elts) | ast.List(elts=elts)) if elts:
            return elts
        case (
            ast.In() | ast.NotIn(),
            ast.Call(
                func=ast.Name(id=ctor),
                args=[ast.Set(elts=elts) | ast.Tuple(elts=elts) | ast.List(elts=elts)],
                keywords=[],
            ),
        ) if ctor in _SET_CONSTRUCTORS and elts:
            return elts
        case _:
            return []


def _resolve_enum_member(node: ast.expr, contracts: DeclaredContracts) -> _ResolvedMember | None:
    match node:
        case ast.Attribute(value=ast.Name() | ast.Attribute() as owner, attr=member):
            pass
        case _:
            return None
    declared = contracts.class_type(owner)
    if declared is None or not _is_stdlib_enum_declaration(declared.declaration, contracts.imports_for(declared.unit)):
        return None
    all_members = frozenset(class_enum_members(declared.declaration))
    if member not in all_members:
        return None
    return _ResolvedMember(declared.declaration.name, member, all_members)


def _is_stdlib_enum_declaration(declaration: ast.ClassDef, imports: ImportIndex) -> bool:
    enum_bases = [base for base in declaration.bases if stdlib_enum_base(base, imports) in _ENUM_BASES]
    if len(enum_bases) != 1:
        return False
    return all(
        base is enum_bases[0] or (isinstance(base, ast.Name) and base.id in _MIXIN_BASES) for base in declaration.bases
    )
