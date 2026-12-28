import ast
from dataclasses import dataclass
from typing import TYPE_CHECKING, final

from sarj_python_lint.rules._ast_names import root_name as _root_name
from sarj_python_lint.rules._declared_contracts import DeclaredContracts
from sarj_python_lint.rules._generic_payload import plain_parameters, record_parameters, specialized, uses_parameters
from sarj_python_lint.rules._imports import TYPING_SOURCES
from sarj_python_lint.rules._resource_provenance import import_name_for_binding


if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext


type _Tag = str | bool
_MAX_DEPTH = 16
_MIN_VARIANTS = 2


@dataclass(frozen=True, slots=True)
class Reference:
    context: PythonFileContext
    expression: ast.expr
    anchor: ast.AST | None = None
    parameters: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True)
class ClassSource:
    context: PythonFileContext
    node: ast.ClassDef


@dataclass(frozen=True, slots=True)
class OutcomeVariant:
    source: ClassSource
    tags: Mapping[str, frozenset[_Tag]]


@final
class TaggedOutcomes:
    def __init__(self, context: PythonFileContext) -> None:
        self.context = context
        self.contracts = DeclaredContracts(context)
        self.providers: dict[Path, PythonFileContext] = {context.path: context}

    def variants(self, annotation: Reference) -> tuple[OutcomeVariant, ...]:
        members = self._members(annotation, frozenset())
        if members is None or not _MIN_VARIANTS <= len(members) <= _MAX_DEPTH:
            return ()
        variants = tuple(variant for member in members if (variant := self._record(member)) is not None)
        if len(variants) != len(members):
            return ()
        common = set(variants[0].tags).intersection(*(variant.tags for variant in variants[1:]))
        tagged = any(_disjoint([variant.tags[field] for variant in variants]) for field in common)
        return variants if tagged else ()

    def declared_class(self, owner: PythonFileContext, expression: ast.expr) -> ClassSource | None:
        project = self.contracts.project
        if (unit := project.unit(owner.path)) is None or (summary := project.class_for(unit, expression)) is None:
            return None
        provider = self.provider(summary.symbol.module)
        if provider is None or provider.tree is None or not self.stable(provider, summary.symbol.name):
            return None
        return next(
            (
                ClassSource(provider, node)
                for node in provider.tree.body
                if isinstance(node, ast.ClassDef) and node.name == summary.symbol.name
            ),
            None,
        )

    def provider(self, module: str) -> PythonFileContext | None:
        if (unit := self.contracts.project.source_unit(module)) is None or unit.tree is None:
            return None
        if unit.path not in self.providers:
            from sarj_python_lint._file_context import PythonFileContext  # ruff: ignore[import-outside-top-level] -- facts only for a source-resolved provider.

            self.providers[unit.path] = PythonFileContext(unit.path, unit.source, self.context.session)
        owner = self.providers[unit.path]
        return None if owner.generated else owner

    @staticmethod
    def stable(owner: PythonFileContext, name: str) -> bool:
        provenance = owner.static_resource_provenance
        if provenance.dynamic_namespace or provenance.wildcard:
            return False
        return (
            name not in provenance.mutated
            and name not in provenance.external_bindings
            and len(provenance.bindings.get(owner.tree, {}).get(name, ())) == 1
        )

    def _members(
        self, reference: Reference, seen: frozenset[tuple[Path, str]], depth: int = 0
    ) -> list[Reference] | None:
        owner = reference.context
        semantics = owner.annotation_semantics
        node = semantics.parse(reference.expression)
        if node is None or depth >= _MAX_DEPTH:
            return None
        anchor = reference.anchor or reference.expression
        head = node.value if isinstance(node, ast.Subscript) else node
        if _root_name(head) in reference.parameters:
            return None
        match node:
            case ast.Name() if node.id in semantics.aliases:
                key = (owner.path, node.id)
                if key in seen or not _alias_identity(owner, node.id, semantics.aliases[node.id], anchor):
                    return None
                return self._members(Reference(owner, semantics.aliases[node.id]), seen | {key}, depth + 1)
            case ast.Name() | ast.Attribute() if reference_binding(owner, node, anchor) is None:
                return None
            case _:
                pass
        if (children := _union_children(node, owner)) is not None:
            return self._expanded_members(Reference(owner, node, anchor, reference.parameters), children, seen, depth)
        if (generic := self._generic_alias(Reference(owner, node, anchor))) is not None:
            key = (generic.context.path, ast.unparse(generic.expression))
            return None if key in seen else self._members(generic, seen | {key}, depth + 1)
        if (imported := self._imported_alias(Reference(owner, node, anchor))) is not None:
            key = (imported.context.path, ast.unparse(imported.expression))
            return None if key in seen else self._members(imported, seen | {key}, depth + 1)
        return [Reference(owner, node, anchor, reference.parameters)]

    def _expanded_members(
        self,
        reference: Reference,
        children: Sequence[ast.expr],
        seen: frozenset[tuple[Path, str]],
        depth: int,
    ) -> list[Reference] | None:
        result: list[Reference] = []
        for child in children:
            member = Reference(reference.context, child, reference.anchor, reference.parameters)
            if (expanded := self._members(member, seen, depth + 1)) is None:
                return None
            result.extend(expanded)
            if len(result) > _MAX_DEPTH:
                return None
        return result

    def _generic_alias(self, reference: Reference) -> Reference | None:
        owner, node = reference.context, reference.expression
        if not isinstance(node, ast.Subscript):
            return None
        binding = reference_binding(owner, node.value, reference.anchor or node)
        declaration = owner.parents.get(binding) if binding is not None else None
        if isinstance(binding, ast.alias):
            imported = self._imported_alias_name(Reference(owner, node.value, reference.anchor or node))
            if imported is None:
                return None
            owner = imported.context
            declaration = owner.parents.get(imported.expression)
        if (
            not isinstance(declaration, ast.TypeAlias)
            or not self.stable(owner, declaration.name.id)
            or not specialized(node, declaration.type_params)
        ):
            return None
        parameters = plain_parameters(declaration.type_params)
        return Reference(owner, declaration.value, parameters=parameters) if parameters is not None else None

    def _imported_alias_name(self, reference: Reference) -> Reference | None:
        project = self.contracts.project
        if (unit := project.unit(reference.context.path)) is None or (
            symbol := project.resolve(unit, reference.expression)
        ) is None:
            return None
        provider = self.provider(symbol.module)
        if provider is None or provider.tree is None or not self.stable(provider, symbol.name):
            return None
        for declaration in provider.tree.body:
            if isinstance(declaration, ast.TypeAlias) and declaration.name.id == symbol.name:
                return Reference(provider, declaration.name)
        return None

    def _imported_alias(self, reference: Reference) -> Reference | None:
        owner, node = reference.context, reference.expression
        if not isinstance(reference_binding(owner, node, reference.anchor or node), ast.alias):
            return None
        unit = self.contracts.project.unit(owner.path)
        symbol = self.contracts.project.resolve(unit, node) if unit is not None else None
        if symbol is None or symbol.module == (unit.module if unit is not None else None):
            return None
        provider = self.provider(symbol.module)
        if provider is None or not self.stable(provider, symbol.name):
            return None
        alias = provider.annotation_semantics.aliases.get(symbol.name)
        return Reference(provider, alias) if alias is not None else None

    def _record(self, reference: Reference) -> OutcomeVariant | None:
        owner = reference.context
        expression = reference.expression
        head = expression.value if isinstance(expression, ast.Subscript) else expression
        if (
            _root_name(head) in reference.parameters
            or reference_binding(owner, head, reference.anchor or expression) is None
            or (source := self.declared_class(owner, head)) is None
        ):
            return None
        well_formed = specialized(expression, source.node.type_params) and _record_shape(source.node, source.context)
        tags = _record_tags(source.node, source.context) if well_formed else None
        return OutcomeVariant(source, tags) if tags is not None else None


def _union_children(node: ast.expr, context: PythonFileContext) -> list[ast.expr] | None:
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        return [node.left, node.right]
    if not isinstance(node, ast.Subscript):
        return None
    qualified = typing_reference(context, node.value, node)
    symbol = qualified.rpartition(".")[2] if qualified is not None else None
    if symbol == "Union":
        return node.slice.elts if isinstance(node.slice, ast.Tuple) else [node.slice]
    if symbol == "Annotated" and isinstance(node.slice, ast.Tuple) and node.slice.elts:
        return [node.slice.elts[0]]
    return None


def _record_shape(node: ast.ClassDef, context: PythonFileContext) -> bool:
    if record_parameters(node) is None or any(
        keyword.arg != "total" or not isinstance(keyword.value, ast.Constant) or keyword.value.value is not True
        for keyword in node.keywords
    ):
        return False
    decorators = [item.func if isinstance(item, ast.Call) else item for item in node.decorator_list]
    dataclass = len(decorators) == 1 and _dataclass_decorator(node.decorator_list[0], context)
    model = len(node.bases) == 1 and context.static_resource_provenance.runtime_import_name(node.bases[0]) in {
        "pydantic.BaseModel",
        "pydantic.main.BaseModel",
        "typing.TypedDict",
        "typing_extensions.TypedDict",
    }
    if not ((dataclass and not node.bases and not node.keywords) or (model and not decorators)):
        return False
    return all(_record_member(member) for member in node.body)


def _dataclass_decorator(node: ast.expr, context: PythonFileContext) -> bool:
    target = node.func if isinstance(node, ast.Call) else node
    if context.static_resource_provenance.runtime_import_name(target) != "dataclasses.dataclass":
        return False
    if not isinstance(node, ast.Call):
        return True
    return not node.args and all(
        keyword.arg is not None and isinstance(keyword.value, ast.Constant) and isinstance(keyword.value.value, bool)
        for keyword in node.keywords
    )


def _record_member(node: ast.stmt) -> bool:
    match node:
        case ast.AnnAssign(target=ast.Name()) | ast.Pass() | ast.Expr(value=ast.Constant(value=str())):
            return True
        case _:
            return False


def _record_tags(declaration: ast.ClassDef, context: PythonFileContext) -> dict[str, frozenset[_Tag]] | None:
    fields = [
        node for node in declaration.body if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name)
    ]
    names = [node.target.id for node in fields if isinstance(node.target, ast.Name)]
    if len(names) != len(set(names)) or (parameters := plain_parameters(declaration.type_params)) is None:
        return None
    return {
        node.target.id: values
        for node in fields
        if isinstance(node.target, ast.Name)
        and not uses_parameters(node.annotation, parameters)
        and (values := _literal_strings(node.annotation, context)) is not None
    }


def _literal_strings(annotation: ast.expr, context: PythonFileContext) -> frozenset[_Tag] | None:
    reference = _literal_reference(Reference(context, annotation))
    if reference is None:
        return None
    node = reference.expression
    if not isinstance(node, ast.Subscript) or typing_reference(context, node.value, reference.anchor or node) not in {
        "typing.Literal",
        "typing_extensions.Literal",
    }:
        return None
    values = node.slice.elts if isinstance(node.slice, ast.Tuple) else [node.slice]
    if not values or any(
        not isinstance(value, ast.Constant) or not isinstance(value.value, str | bool) for value in values
    ):
        return None
    return frozenset(
        value.value for value in values if isinstance(value, ast.Constant) and isinstance(value.value, str | bool)
    )


def _literal_reference(reference: Reference) -> Reference | None:
    owner = reference.context
    seen: set[str] = set()
    while isinstance(reference.expression, ast.Name):
        name = reference.expression.id
        value = owner.annotation_semantics.aliases.get(name)
        if (
            value is None
            or name in seen
            or len(seen) >= _MAX_DEPTH
            or not _alias_identity(owner, name, value, reference.anchor or reference.expression)
        ):
            return None
        seen.add(name)
        reference = Reference(owner, value)
    return reference if not isinstance(reference.expression, ast.Constant) else None


def _alias_identity(context: PythonFileContext, name: str, value: ast.expr, anchor: ast.AST) -> bool:
    binding = reference_binding(context, ast.Name(id=name), anchor)
    declaration = context.parents.get(binding) if binding is not None else None
    return isinstance(declaration, ast.TypeAlias | ast.AnnAssign) and declaration.value is value


def typing_reference(context: PythonFileContext, expression: ast.expr, anchor: ast.AST) -> str | None:
    binding = reference_binding(context, expression, anchor)
    if not isinstance(binding, ast.alias):
        return None
    qualified = import_name_for_binding(expression, binding, context.parents.get(binding))
    if qualified is None or qualified.rpartition(".")[0] not in TYPING_SOURCES or expression not in context.parents:
        return None
    return qualified if context.static_resource_provenance.imported(expression, qualified) else None


def reference_binding(context: PythonFileContext, expression: ast.expr, anchor: ast.AST) -> ast.AST | None:
    root = expression
    while isinstance(root, ast.Attribute):
        root = root.value
    if not isinstance(root, ast.Name) or anchor not in context.parents:
        return None
    provenance = context.static_resource_provenance
    if (
        provenance.dynamic_namespace
        or provenance.wildcard
        or root.id in provenance.mutated
        or root.id in provenance.external_bindings
    ):
        return None
    binding = provenance.binding(root.id, anchor)
    return binding if isinstance(binding, ast.alias | ast.ClassDef | ast.Name) else None


def _disjoint(domains: Sequence[frozenset[_Tag]]) -> bool:
    seen: set[_Tag] = set()
    for domain in domains:
        if not seen.isdisjoint(domain):
            return False
        seen.update(domain)
    return True
