import ast
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, Literal, final, override

from sarj_python_lint._fixes import python_source_hash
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
from sarj_python_lint.rules._annotation_semantics import bit_or_members
from sarj_python_lint.rules._ast_index import children as child_nodes, walk as walk_ast
from sarj_python_lint.rules._ast_names import terminal_name
from sarj_python_lint.rules._checker_only_names import is_unshadowed
from sarj_python_lint.rules._class_uses import may_be_subclassed_elsewhere
from sarj_python_lint.rules._constant_uses import is_used_elsewhere
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules.no_discarded_tagged_outcome import (
    _Function,  # pyright: ignore[reportPrivateUsage] -- reuse the shared function AST alias.
)
from sarj_python_lint.rules.no_erased_enum_argument import (
    _ArgumentResolver,  # pyright: ignore[reportPrivateUsage] -- reuse the first-party resolver for annotation origins.
    _Slot,  # pyright: ignore[reportPrivateUsage] -- the return annotation is checked like an argument slot.
)
from sarj_python_lint.rules.no_erased_nominal_argument import (
    _guarded,  # pyright: ignore[reportPrivateUsage] -- same `if x` / `if x is not None` guard.
    _is_conversion,  # pyright: ignore[reportPrivateUsage] -- `str(x)` and `int(x)` are explicit conversions.
    _slot_carrier,  # pyright: ignore[reportPrivateUsage] -- same bare-carrier annotation test.
    _ValueSources,  # pyright: ignore[reportPrivateUsage] -- same NewType value resolver.
)
from sarj_python_lint.rules.no_nominal_rebrand import (
    _NominalBindings,  # pyright: ignore[reportPrivateUsage] -- reuse the scoped NewType resolver.
)
from sarj_python_lint.rules.prefer_read_only_container_parameter import (
    REFLECTION_QUALIFIED,
    _has_future_annotations,  # pyright: ignore[reportPrivateUsage] -- reuse future-annotations detector.
    _HeadImport,  # pyright: ignore[reportPrivateUsage] -- reuse retained-import record.
    _is_private_name,  # pyright: ignore[reportPrivateUsage] -- reuse private-name predicate.
    _project_class_not_subclassed,  # pyright: ignore[reportPrivateUsage] -- reuse project subclass check.
    _retained_import_use,  # pyright: ignore[reportPrivateUsage] -- reuse retained-import guard.
    _top_level_statement,  # pyright: ignore[reportPrivateUsage] -- reuse enclosing top-level statement lookup.
)
from sarj_python_lint.rules.prefer_read_only_mapping_constant import (
    _comment_inside_head,  # pyright: ignore[reportPrivateUsage] -- reuse AST-span comment guard.
    _comment_positions,  # pyright: ignore[reportPrivateUsage] -- reuse physical-line comment tokenizer.
    _expression_names,  # pyright: ignore[reportPrivateUsage] -- reuse class-base identifier extraction.
    _has_bom_on_head_line,  # pyright: ignore[reportPrivateUsage] -- reuse line-1 UTF-8 BOM guard.
)


if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._annotation_origins import AnnotationOrigins
    from sarj_python_lint.rules._resource_provenance import ResourceProvenance
    from sarj_python_lint.rules.no_erased_nominal_argument import (
        _Carrier,  # pyright: ignore[reportPrivateUsage] -- the shared bare-carrier record.
    )
    from sarj_python_lint.rules.no_nominal_rebrand import _Brand  # pyright: ignore[reportPrivateUsage] -- the value resolver returns the shared brand.
    from sarj_python_lint.rules.prefer_read_only_mapping_constant import (
        _CommentPosition,  # pyright: ignore[reportPrivateUsage] -- reuse physical-line comment coordinate record.
    )


type _BindingKind = Literal["runtime", "type_checking"]

_FINAL_DECORATORS: Final = frozenset({"typing.final", "typing_extensions.final"})
_PROTOCOL_TYPES: Final = frozenset({"typing.Protocol", "typing_extensions.Protocol"})
_OPTIONAL_TYPES: Final = frozenset({"typing.Optional", "typing_extensions.Optional"})
_UNION_TYPES: Final = frozenset({"typing.Union", "typing_extensions.Union"})
_TYPE_CHECKING_NAMES: Final = frozenset({"typing.TYPE_CHECKING", "typing_extensions.TYPE_CHECKING"})
_ALLOWED_BUILTIN_DECORATORS: Final = frozenset({"staticmethod", "classmethod", "property"})
_ALLOWED_QUALIFIED_DECORATORS: Final = frozenset(
    {
        "builtins.staticmethod",
        "builtins.classmethod",
        "builtins.property",
        "typing.final",
        "typing_extensions.final",
    }
)
_REFLECTION_NAMES: Final = frozenset(
    {"__annotations__", "__annotate__", "__annotate_func__", "get_type_hints", "get_annotations", "annotationlib"}
)

_PATH: Final = "app/shipments.py"
_BAD: Final = """\
from typing import NewType, final

from pydantic import BaseModel

CarrierId = NewType("CarrierId", str)


class Shipment(BaseModel):
    carrier_id: CarrierId | None = None


@final
class Booking(BaseModel):
    shipment: Shipment

    def carrier(self) -> str | None:
        return self.shipment.carrier_id

    def required_carrier(self) -> str:
        if self.shipment.carrier_id is not None:
            return self.shipment.carrier_id
        raise LookupError
"""
_GOOD: Final = _BAD.replace("-> str | None:", "-> CarrierId | None:").replace("-> str:", "-> CarrierId:")
_NEGATIVE: Final = """\
from typing import NewType

CarrierId = NewType("CarrierId", str)


def label(carrier_id: CarrierId, fallback: str) -> str:
    if carrier_id:
        return carrier_id
    return fallback


def text(carrier_id: CarrierId) -> str:
    return str(carrier_id)
"""

_COLLECTING: Final = (
    ast.Dict,
    ast.DictComp,
    ast.GeneratorExp,
    ast.List,
    ast.ListComp,
    ast.NamedExpr,
    ast.Set,
    ast.SetComp,
)


@dataclass(frozen=True, slots=True)
class _Returned:
    value: ast.expr
    brand: _Brand


def _declaration_key(brand: _Brand) -> str:
    declaration = brand.declaration
    return f"{brand.declaration_path}:{declaration.id}:{declaration.lineno}:{declaration.col_offset}"


@dataclass(frozen=True, slots=True)
class _Resolvers:
    sources: _ValueSources
    bindings: _NominalBindings
    calls: _ArgumentResolver

    def brand(self, value: ast.expr, carrier: _Carrier) -> _Brand | None:
        if not isinstance(value, ast.IfExp):
            return self._direct_brand(value, carrier)
        pending: list[ast.expr] = [value]
        first: _Brand | None = None
        while pending:
            branch = pending.pop()
            if isinstance(branch, ast.IfExp):
                pending.extend((branch.orelse, branch.body))
                continue
            if carrier.optional and isinstance(branch, ast.Constant) and branch.value is None:
                continue
            if (brand := self._direct_brand(branch, carrier)) is None:
                return None
            if first is None:
                first = brand
            elif _declaration_key(first) != _declaration_key(brand):
                return None
        return first

    def _direct_brand(self, value: ast.expr, carrier: _Carrier) -> _Brand | None:
        if not isinstance(value, ast.Name | ast.Attribute | ast.Call | ast.Await) or _is_conversion(value, self.calls):
            return None
        brand = _constructed(value, self.bindings)
        if brand is None and (found := self.sources.value_brand(value)) is not None:
            if found.optional and not carrier.optional and not _guarded(value, self.calls):
                return None
            brand = found.brand
        return brand if brand is not None and brand.carrier == carrier.qualified else None


@dataclass(frozen=True, slots=True)
class _FunctionFinding:
    function: _Function
    returns: ast.expr
    carrier: _Carrier
    returned: tuple[_Returned, ...]
    visible: tuple[_Returned, ...]


@dataclass(frozen=True, slots=True)
class _EligibleFix:
    finding: _FunctionFinding
    carrier_node: ast.Name | ast.Attribute
    nominal: str
    carrier_import: _HeadImport


@dataclass(frozen=True, slots=True)
class _BindingAvailability:
    kind: _BindingKind
    end_line: int


@dataclass(frozen=True, slots=True)
class _AvailabilityWindow:
    earliest_runtime_end: int | None
    has_type_checking: bool


@dataclass(frozen=True, slots=True)
class _FixEnvironment:
    context: PythonFileContext
    tree: ast.Module
    bindings: _NominalBindings
    origins: AnnotationOrigins
    provenance: ResourceProvenance
    has_future: bool
    local_bases: frozenset[str]
    comments: tuple[_CommentPosition, ...]


@final
class NoErasedNominalReturn(ProjectRule):
    id = "no-erased-nominal-return"
    code = "SARJ790"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Annotate a function that returns a NewType ID with that ID instead of the bare carrier.",
        rationale=(
            "A NewType ID is a subtype of its carrier, so `def carrier(self) -> str: return shipment.carrier_id` "
            "type-checks. Every caller then receives a plain string: it can pass the value where another ID is "
            "expected, and must re-wrap it to call a typed API. Name-based checks only see functions named `*_id`."
        ),
        remediation=(
            "Annotate the return with the NewType (or `NewType | None`) the function returns. Keep the bare carrier "
            "only when some return path really produces an unbranded value, and convert explicitly with `str(x)` "
            "where the function's contract is display text."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.SAFE,
        limitations=(
            (
                "The return annotation must be exactly the NewType's carrier (`str`, `int`, `uuid.UUID`) or that "
                "carrier `| None`. Every `return` with a value in the function must resolve, through parameters, "
                "locals and first-party fields, to the same NewType (a bare `return None` is allowed with an "
                "optional annotation); one raw, unresolved or different-ID return keeps the function silent."
            ),
            (
                "A conditional return expression qualifies when every alternative proves the same NewType. Under an "
                "optional annotation an alternative may also be `None` or an optional value of that NewType."
            ),
            (
                "An optional value returned under a non-optional annotation needs a presence guard: an enclosing "
                "`if x` / `if x is not None` test, an `assert`, or an earlier `if x is None` exit. `str(x)` and "
                "`int(x)` returns are conversions and are not reported. "
                "Overrides of a method a base class declares, generators, tests and generated files are skipped."
            ),
            (
                "Safe autofix replaces only the bare carrier node (`str`, `int`, `UUID`, or `uuid.UUID`) in the "
                "return annotation with the `NewType` name (preserving `| None`, `Optional[...]`, and "
                "`Union[..., None]`) when that `NewType` is already bound at module scope (at runtime before the "
                "declaration, or under `if TYPE_CHECKING:` with `from __future__ import annotations`), resolves to "
                "the same declaration, and is unshadowed in the function scope, enclosing class, and PEP 695 type "
                "parameters. It applies only to module-level functions, `@staticmethod` methods, private methods, "
                "or methods on `@final`, private, or non-subclassed non-Protocol classes, and only when decorators "
                "are limited to `@staticmethod`, `@classmethod`, `@property`, or `@final`. Functions with any "
                "suppressed return, stringized or aliased return annotations, `Annotated[...]` wrappers, single-use "
                "`UUID`/`uuid` imports that would become unused, comments inside the return annotation, or modules "
                "inspecting `__annotations__`, `get_type_hints`, `get_annotations`, or `inspect.signature` remain "
                "manual. So do functions that another file uses, that are passed on, whose result goes into an "
                "unannotated name, an unannotated return or a collection, or whose class is subclassed."
            ),
        ),
        examples={
            "erased-carrier-return": RuleExample(
                title="Methods return a carrier ID as `str`",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _BAD},
                focus_path=_PATH,
                expected_count=2,
                public=True,
                fixed_files={_PATH: _GOOD},
            ),
            "typed-carrier-return": RuleExample(
                title="The return annotations declare the NewType",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _GOOD},
                focus_path=_PATH,
                expected_count=0,
                public=True,
            ),
            "mixed-or-converted-return": RuleExample(
                title="A raw fallback or an explicit conversion keeps the carrier",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _NEGATIVE},
                focus_path=_PATH,
                expected_count=0,
                public=False,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            (tree := context.tree) is None
            or context.generated
            or context.has_wildcard_import
            or context.dynamic_namespace
            or is_test_path(context.path)
        ):
            return []
        bindings = _NominalBindings(context, tree)
        resolvers = _Resolvers(_ValueSources(context, bindings), bindings, _ArgumentResolver(context))
        groups = _collect_function_findings(context, resolvers, self.code)
        if not groups:
            return []
        planned = _plan_fixes(groups, context, tree, bindings)
        findings: list[Diagnostic] = []
        for group in groups:
            group_fixes = planned.get(id(group.function), ())
            findings.extend(
                self._diagnostic(context, group.function, item, group_fixes if index == 0 else ())
                for index, item in enumerate(group.visible)
            )
        return findings

    def _diagnostic(
        self, context: PythonFileContext, function: _Function, item: _Returned, fixes: tuple[Fix, ...] = ()
    ) -> Diagnostic:
        nominal = item.brand.declaration.id
        return Diagnostic(
            path=context.path,
            line=item.value.lineno,
            col=item.value.col_offset + 1,
            code=self.code,
            severity=Severity.ERROR,
            message=(
                f"`{function.name}` returns `{nominal}` here but its return annotation erases it to the bare "
                f"carrier; annotate the return `{nominal}` so callers keep the ID type."
            ),
            fixes=fixes,
        )


def _collect_function_findings(context: PythonFileContext, resolvers: _Resolvers, code: str) -> list[_FunctionFinding]:
    return [
        finding
        for function in (*context.nodes(ast.FunctionDef), *context.nodes(ast.AsyncFunctionDef))
        if (finding := _function_finding(function, context, resolvers, code)) is not None
    ]


def _function_finding(
    function: _Function, context: PythonFileContext, resolvers: _Resolvers, code: str
) -> _FunctionFinding | None:
    if (returns := function.returns) is None or _is_override(function, resolvers.calls):
        return None
    carrier = _slot_carrier(_Slot(function.name, "return", returns, resolvers.calls.local, function))
    if carrier is None:
        return None
    returned = _erased_returns(function, carrier, resolvers)
    if not returned:
        return None
    visible = tuple(item for item in returned if not context.suppressions.is_suppressed(item.value.lineno, code))
    return _FunctionFinding(function, returns, carrier, tuple(returned), visible) if visible else None


def _erased_returns(function: _Function, carrier: _Carrier, resolvers: _Resolvers) -> list[_Returned]:
    found: list[_Returned] = []
    for statement in _own_returns(function):
        value = statement.value
        if value is None or (isinstance(value, ast.Constant) and value.value is None):
            if not carrier.optional:
                return []
            continue
        if (brand := resolvers.brand(value, carrier)) is None:
            return []
        found.append(_Returned(value, brand))
    return found if len({_declaration_key(item.brand) for item in found}) == 1 else []


def _constructed(value: ast.expr, bindings: _NominalBindings) -> _Brand | None:
    match value:
        case ast.Call(func=constructor, args=[_], keywords=[]):
            return bindings.brand(constructor, constructor, runtime=True)
        case _:
            return None


def _own_returns(function: _Function) -> list[ast.Return]:
    returns: list[ast.Return] = []
    pending: list[ast.AST] = list(function.body)
    while pending:
        node = pending.pop()
        match node:
            case ast.FunctionDef() | ast.AsyncFunctionDef() | ast.Lambda() | ast.ClassDef():
                continue
            case ast.Yield() | ast.YieldFrom():
                return []
            case ast.Return():
                returns.append(node)
            case _:
                pass
        pending.extend(child_nodes(node))
    return returns


def _is_override(function: _Function, resolver: _ArgumentResolver) -> bool:
    owner = resolver.local.context.parents.get(function)
    if not isinstance(owner, ast.ClassDef):
        return False
    return bool(owner.bases) and any(
        isinstance(decorator, ast.Name | ast.Attribute) and ast.unparse(decorator).endswith("override")
        for decorator in function.decorator_list
    )


def _plan_fixes(
    groups: Sequence[_FunctionFinding],
    context: PythonFileContext,
    tree: ast.Module,
    bindings: _NominalBindings,
) -> Mapping[int, tuple[Fix, ...]]:
    origins = bindings.origins
    if _has_annotation_reflection(context, origins) or (comments := _comment_positions(context.source)) is None:
        return {}
    env = _FixEnvironment(
        context=context,
        tree=tree,
        bindings=bindings,
        origins=origins,
        provenance=origins.provenance,
        has_future=_has_future_annotations(tree),
        local_bases=_local_base_names(tree),
        comments=comments,
    )
    eligible = [candidate for group in groups if (candidate := _eligible_fix(group, env)) is not None]
    if not eligible:
        return {}
    rewritten_roots = frozenset(
        id(item.carrier_import.root) for item in eligible if item.carrier_import.root is not None
    )
    digest = python_source_hash(context.source)
    planned: dict[int, tuple[Fix, ...]] = {}
    for item in eligible:
        if item.carrier_import.root is not None and not _retained_import_use(
            item.carrier_import, context, env.provenance, rewritten_roots
        ):
            continue
        node = item.carrier_node
        if node.end_lineno is None or node.end_col_offset is None:
            continue
        edit = TextEdit(node.lineno, node.col_offset + 1, node.end_lineno, node.end_col_offset + 1, item.nominal)
        planned[id(item.finding.function)] = (
            Fix(f"Annotate return as `{item.nominal}`", AutofixPolicy.SAFE, digest, (edit,)),
        )
    return planned


def _eligible_fix(group: _FunctionFinding, env: _FixEnvironment) -> _EligibleFix | None:
    if (
        len(group.visible) != len(group.returned)
        or not _allowed_decorators(group.function, env.origins)
        or not _allows_autofix_owner(group.function, env)
        or _comment_inside_head(group.returns, env.comments)
        or _is_relied_on(group.function, env.context)
    ):
        return None
    carrier_node = _carrier_node(group.returns, group.returns, group.carrier, env.origins)
    if (
        carrier_node is None
        or carrier_node.end_lineno is None
        or carrier_node.end_col_offset is None
        or _has_bom_on_head_line(carrier_node, env.context.source)
    ):
        return None
    brand = group.returned[0].brand
    if not _nominal_available(brand, group.function, group.returns, env):
        return None
    carrier_import = _carrier_import_binding(carrier_node, group.carrier, group.returns, env)
    if carrier_import is None:
        return None
    return _EligibleFix(group, carrier_node, brand.declaration.id, carrier_import)


def _is_relied_on(function: _Function, context: PythonFileContext) -> bool:
    fields_read = {
        id(node)
        for node in walk_ast(function)
        if isinstance(node, ast.Attribute) and terminal_name(node.value) not in {"self", "cls"}
    }
    return is_used_elsewhere(function.name, context) or any(
        _is_collected_or_passed_on(node, context)
        for node in context.nodes(ast.Name, ast.Attribute)
        if terminal_name(node) == function.name and id(node) not in fields_read
    )


def _is_collected_or_passed_on(use: ast.Name | ast.Attribute, context: PythonFileContext) -> bool:
    node = context.parents.get(use)
    if not isinstance(node, ast.Call) or node.func is not use:
        return True
    parent: ast.AST | None = node
    while isinstance(parent := context.parents.get(parent), ast.expr | ast.keyword | ast.comprehension):
        if isinstance(parent, _COLLECTING):
            return True
    return isinstance(parent, ast.Assign | ast.For | ast.AsyncFor | ast.Match) or (
        isinstance(parent, ast.Return) and _has_no_declared_return(parent, context)
    )


def _has_no_declared_return(statement: ast.Return, context: PythonFileContext) -> bool:
    scope: ast.AST | None = statement
    while scope is not None and not isinstance(scope, ast.FunctionDef | ast.AsyncFunctionDef):
        scope = context.parents.get(scope)
    return scope is None or scope.returns is None


def _carrier_node(
    node: ast.expr, returns: ast.expr, carrier: _Carrier, origins: AnnotationOrigins
) -> ast.Name | ast.Attribute | None:
    match node:
        case ast.Name(id="str" | "int") if carrier.qualified == f"builtins.{node.id}" and origins.builtin(
            node, node.id, returns
        ):
            return node
        case ast.Name() | ast.Attribute() if (
            carrier.qualified == "uuid.UUID" and origins.qualified(node, returns) == "uuid.UUID"
        ):
            return node
        case ast.BinOp(op=ast.BitOr()):
            present = [
                member
                for member in bit_or_members(node)
                if not (isinstance(member, ast.Constant) and member.value is None)
            ]
            return _carrier_node(present[0], returns, carrier, origins) if len(present) == 1 else None
        case ast.Subscript(value=wrapper, slice=inner):
            return _subscript_carrier_node(wrapper, inner, returns, carrier, origins)
        case _:
            return None


def _subscript_carrier_node(
    wrapper: ast.expr,
    inner: ast.expr,
    returns: ast.expr,
    carrier: _Carrier,
    origins: AnnotationOrigins,
) -> ast.Name | ast.Attribute | None:
    qualified = origins.qualified(wrapper, returns)
    if qualified in _OPTIONAL_TYPES and not isinstance(inner, ast.Tuple):
        return _carrier_node(inner, returns, carrier, origins)
    if qualified in _UNION_TYPES:
        elements = inner.elts if isinstance(inner, ast.Tuple) else [inner]
        present = [member for member in elements if not (isinstance(member, ast.Constant) and member.value is None)]
        return _carrier_node(present[0], returns, carrier, origins) if len(present) == 1 else None
    return None


def _allowed_decorators(function: _Function, origins: AnnotationOrigins) -> bool:
    return all(_is_allowed_decorator(decorator, function, origins) for decorator in function.decorator_list)


def _is_allowed_decorator(decorator: ast.expr, function: _Function, origins: AnnotationOrigins) -> bool:
    if isinstance(decorator, ast.Name) and decorator.id in _ALLOWED_BUILTIN_DECORATORS:
        return origins.builtin(decorator, decorator.id, function)
    return origins.qualified(decorator, function) in _ALLOWED_QUALIFIED_DECORATORS


def _allows_autofix_owner(function: _Function, env: _FixEnvironment) -> bool:
    owner = env.context.parents.get(function)
    if owner is env.tree:
        return True
    if not isinstance(owner, ast.ClassDef) or _is_protocol_class(owner, env.origins) or owner.name in env.local_bases:
        return False
    if any(env.origins.qualified(decorator, owner) in _FINAL_DECORATORS for decorator in owner.decorator_list):
        return True
    if _has_staticmethod_decorator(function, env.origins) or _is_private_name(function.name):
        return not may_be_subclassed_elsewhere(owner.name, env.context)
    project = env.context.session.project
    if _is_private_name(owner.name):
        if project is None:
            return not may_be_subclassed_elsewhere(owner.name, env.context)
        return env.context.parents.get(owner) is env.tree and _project_class_not_subclassed(
            env.context, project, owner.name
        )
    return (
        project is not None
        and env.context.parents.get(owner) is env.tree
        and _project_class_not_subclassed(env.context, project, owner.name)
    )


def _is_protocol_class(owner: ast.ClassDef, origins: AnnotationOrigins) -> bool:
    for base in owner.bases:
        target = base.value if isinstance(base, ast.Subscript) else base
        if origins.qualified(target, owner) in _PROTOCOL_TYPES:
            return True
    return False


def _has_staticmethod_decorator(function: _Function, origins: AnnotationOrigins) -> bool:
    return any(
        (isinstance(decorator, ast.Name) and origins.builtin(decorator, "staticmethod", function))
        or origins.qualified(decorator, function) == "builtins.staticmethod"
        for decorator in function.decorator_list
    )


def _nominal_available(brand: _Brand, function: _Function, returns: ast.expr, env: _FixEnvironment) -> bool:
    nominal = brand.declaration.id
    if nominal in env.provenance.external_bindings or nominal in env.provenance.mutated:
        return False
    module_bindings = env.context.binding_inventory.bindings.get(env.tree, {}).get(nominal, ())
    if not module_bindings or not is_unshadowed(nominal, function, env.context, env.tree):
        return False
    window = _binding_availability(module_bindings, nominal, brand, env)
    if window is None or not _is_available_at(window, function, env):
        return False
    resolved = env.bindings.brand(ast.Name(id=nominal, ctx=ast.Load()), returns)
    return resolved is not None and _same_brand(resolved, brand)


def _binding_availability(
    module_bindings: Sequence[ast.AST], nominal: str, brand: _Brand, env: _FixEnvironment
) -> _AvailabilityWindow | None:
    earliest_runtime_end: int | None = None
    has_type_checking = False
    for binding in module_bindings:
        if (availability := _module_nominal_binding(binding, nominal, brand, env)) is None:
            return None
        if availability.kind == "runtime":
            earliest_runtime_end = (
                availability.end_line
                if earliest_runtime_end is None
                else min(earliest_runtime_end, availability.end_line)
            )
        else:
            has_type_checking = True
    return _AvailabilityWindow(earliest_runtime_end, has_type_checking)


def _is_available_at(window: _AvailabilityWindow, function: _Function, env: _FixEnvironment) -> bool:
    if env.has_future:
        return window.earliest_runtime_end is not None or window.has_type_checking
    top_level = _top_level_statement(function, env.context, env.tree)
    return (
        window.earliest_runtime_end is not None
        and top_level is not None
        and window.earliest_runtime_end < top_level.lineno
    )


def _module_nominal_binding(
    binding: ast.AST, nominal: str, brand: _Brand, env: _FixEnvironment
) -> _BindingAvailability | None:
    if isinstance(binding, ast.Name):
        declaration = env.context.parents.get(binding)
        if (
            isinstance(declaration, ast.stmt)
            and env.context.parents.get(declaration) is env.tree
            and binding is brand.declaration
            and brand.declaration_path.resolve() == env.context.path.resolve()
        ):
            return _BindingAvailability("runtime", declaration.end_lineno or declaration.lineno)
        return None
    if not isinstance(binding, ast.alias) or binding.name == "*" or (binding.asname or binding.name) != nominal:
        return None
    statement = env.context.parents.get(binding)
    if not isinstance(statement, ast.ImportFrom):
        return None
    owner = env.context.parents.get(statement)
    end_line = statement.end_lineno or statement.lineno
    if owner is env.tree:
        return _BindingAvailability("runtime", end_line)
    if (
        isinstance(owner, ast.If)
        and env.context.parents.get(owner) is env.tree
        and statement in owner.body
        and env.origins.qualified(owner.test, owner) in _TYPE_CHECKING_NAMES
    ):
        return _BindingAvailability("type_checking", end_line)
    return None


def _same_brand(first: _Brand, second: _Brand) -> bool:
    return (
        first.declaration_path.resolve() == second.declaration_path.resolve()
        and first.declaration.id == second.declaration.id
        and first.declaration.lineno == second.declaration.lineno
        and first.declaration.col_offset == second.declaration.col_offset
    )


def _carrier_import_binding(
    carrier_node: ast.Name | ast.Attribute,
    carrier: _Carrier,
    returns: ast.expr,
    env: _FixEnvironment,
) -> _HeadImport | None:
    if carrier.qualified != "uuid.UUID":
        return _HeadImport(root=None, alias=None)
    root: ast.expr = carrier_node
    while isinstance(root, ast.Attribute):
        root = root.value
    if not isinstance(root, ast.Name):
        return None
    binding = env.origins.binding(root.id, returns)
    if not isinstance(binding, ast.alias) or not isinstance(
        env.context.parents.get(binding), ast.Import | ast.ImportFrom
    ):
        return None
    return _HeadImport(root=root, alias=binding)


def _local_base_names(tree: ast.Module) -> frozenset[str]:
    names: set[str] = set()
    for node in walk_ast(tree):
        match node:
            case ast.ClassDef(bases=bases):
                for base in bases:
                    names.update(_expression_names(base))
            case ast.Call(func=ast.Name(id="type"), args=[_, bases_arg, _]):
                names.update(_expression_names(bases_arg))
            case _:
                pass
    return frozenset(names)


def _has_annotation_reflection(context: PythonFileContext, origins: AnnotationOrigins) -> bool:
    return any(
        _is_annotation_reflection_node(node, origins)
        for node in context.nodes(ast.Name, ast.Attribute, ast.Constant, ast.Import, ast.ImportFrom)
    )


def _is_annotation_reflection_node(
    node: ast.Name | ast.Attribute | ast.Constant | ast.Import | ast.ImportFrom,
    origins: AnnotationOrigins,
) -> bool:
    match node:
        case ast.Name(id=name):
            return name in _REFLECTION_NAMES or origins.qualified(node, node) in REFLECTION_QUALIFIED
        case ast.Attribute(attr=attr):
            if attr in _REFLECTION_NAMES or origins.qualified(node, node) in REFLECTION_QUALIFIED:
                return True
            return attr == "signature" and isinstance(node.value, ast.Name) and node.value.id == "inspect"
        case ast.Constant(value=str() as text):
            return text in _REFLECTION_NAMES
        case ast.Import(names=aliases):
            return any(
                alias.name.partition(".")[0] in _REFLECTION_NAMES or alias.asname in _REFLECTION_NAMES
                for alias in aliases
            )
        case ast.ImportFrom(module=module, names=aliases):
            return (module is not None and module.partition(".")[0] in _REFLECTION_NAMES) or any(
                alias.name in _REFLECTION_NAMES
                or alias.asname in _REFLECTION_NAMES
                or (module == "inspect" and alias.name == "signature")
                for alias in aliases
            )
        case _:
            return False
