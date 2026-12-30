from __future__ import annotations

import ast
from collections.abc import Sequence
from enum import Enum, auto
from functools import cached_property
from typing import TYPE_CHECKING, NamedTuple, final, override

from sarj_python_lint._file_context import PythonFileContext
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
from sarj_python_lint.rules._annotation_semantics import union_members
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._ast_names import root_node
from sarj_python_lint.rules._declared_contracts import MODEL_BASES, DeclaredContracts
from sarj_python_lint.rules._imports import TYPING_SOURCES
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path
from sarj_python_lint.rules._scalar_aliases import module_alias
from sarj_python_lint.rules.no_nominal_rebrand import (
    _NominalBindings,  # pyright: ignore[reportPrivateUsage] -- reuse the scoped NewType resolver.
)


if TYPE_CHECKING:
    from pathlib import Path

    from sarj_python_lint.rules.no_nominal_rebrand import _Brand  # pyright: ignore[reportPrivateUsage] -- the field resolver returns the shared brand.


_MAX_DEPTH = 12
_ROW_LISTS = frozenset({"fetchall", "fetchmany"})
_ITERABLES = frozenset(
    f"{module}.{name}"
    for module in ("collections.abc", "typing")
    for name in ("Collection", "Iterable", "Iterator", "MutableSequence", "Sequence")
) | {"collections.abc.Set", "typing.AbstractSet"}
_MAPPINGS = frozenset(
    f"{module}.{name}" for module in ("collections.abc", "typing") for name in ("Mapping", "MutableMapping")
) | {"typing.Dict"}
_COMPREHENSIONS = (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)
type _Comprehension = ast.ListComp | ast.SetComp | ast.DictComp | ast.GeneratorExp
_PATH = "app/transfer.py"
_CONTEXT = """from typing import NewType

from pydantic import BaseModel

SipAccountId = NewType("SipAccountId", int)


class TransferExecutionContext(BaseModel):
    sip_account_id: int | None


def account_for_transfer(ctx: TransferExecutionContext) -> SipAccountId | None:
    return SipAccountId(ctx.sip_account_id) if ctx.sip_account_id is not None else None
"""


class _WrapMatch(NamedTuple):
    constructor: ast.expr
    value: ast.expr
    truthiness: bool


@final
class NoOptionalNominalRewrap(ProjectRule):
    id = "no-optional-nominal-rewrap"
    code = "SARJ782"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Carry optional nominal IDs from their source instead of wrapping each use.",
        rationale="Carrying a raw ID through the code erases its domain and repeats the same conversion at each use.",
        remediation=(
            "Carry `NominalId | None` on the first-party source and pass it through. "
            "Normalize absent values at the source when the old expression used a truth test."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "The wrapped value must be a name or attribute chain and must match the test operand. "
                "Its type must come from a first-party parameter or field, directly or through a local alias, "
                "or from a first-party callable already annotated with the same nominal ID."
            ),
            (
                "Truthiness guards require an optional source annotation. Raw lookups and unresolved "
                "call results do not provide a source annotation."
            ),
            (
                "The constructor must resolve to a supported NewType declaration in available first-party source. "
                "Unresolved or ambiguous constructors are skipped."
            ),
        ),
        examples={
            "optional-sip-account-rewrap": RuleExample(
                title="A transfer context carries an unbranded SIP account ID",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _CONTEXT},
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "optional-sip-account-pass-through": RuleExample(
                title="The transfer context carries the optional SIP account ID",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    _PATH: _CONTEXT.replace("sip_account_id: int", "sip_account_id: SipAccountId").replace(
                        "SipAccountId(ctx.sip_account_id) if ctx.sip_account_id is not None else None",
                        "ctx.sip_account_id",
                    )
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
        if (tree := context.tree) is None or context.generated:
            return []
        bindings = _NominalBindings(context, tree)
        sources = _AnnotatedSources(context, bindings)
        findings: list[Diagnostic] = []
        for expression in context.nodes(ast.IfExp):
            if (
                (wrap := _matching_wrap(expression)) is None
                or context.suppressions.is_suppressed(expression.lineno, self.code)
                or (brand := bindings.brand(wrap.constructor, wrap.constructor, runtime=True)) is None
                or not sources.matches(wrap.value, brand.declaration, brand.carrier, truthiness=wrap.truthiness)
            ):
                continue
            nominal = brand.declaration.id
            findings.append(
                Diagnostic(
                    context.path,
                    expression.lineno,
                    expression.col_offset + 1,
                    self.code,
                    f"Type the source of `{ast.unparse(wrap.value)}` as `{nominal} | None` and pass through the optional ID.",
                    severity=Severity.ERROR,
                )
            )
        return findings


def _production(context: PythonFileContext) -> bool:
    return not (context.generated or is_test_path(context.path) or is_test_support_path(context.path))


def _matching_wrap(expression: ast.IfExp) -> _WrapMatch | None:
    truthiness = False
    match expression:
        case ast.IfExp(body=ast.Call(args=[value], keywords=[]) as call, orelse=ast.Constant(value=None)):
            tested = _none_guard_operand(expression.test, ast.IsNot)
            if tested is None:
                tested = expression.test
                truthiness = True
        case ast.IfExp(body=ast.Constant(value=None), orelse=ast.Call(args=[value], keywords=[]) as call):
            tested = _none_guard_operand(expression.test, ast.Is)
            if tested is None and isinstance(expression.test, ast.UnaryOp) and isinstance(expression.test.op, ast.Not):
                tested = expression.test.operand
                truthiness = True
        case _:
            return None
    if root_node(value) is not None and tested is not None and ast.compare(value, tested):
        return _WrapMatch(call.func, value, truthiness)
    return None


def _none_guard_operand(test: ast.expr, operator: type[ast.Is | ast.IsNot]) -> ast.expr | None:
    match test:
        case ast.Compare(left=operand, ops=[comparison], comparators=[ast.Constant(value=None)]) if isinstance(
            comparison, operator
        ):
            return operand
        case ast.Compare(left=ast.Constant(value=None), ops=[comparison], comparators=[operand]) if isinstance(
            comparison, operator
        ):
            return operand
        case _:
            return None


class _ElementKind(Enum):
    ITEM = auto()
    VALUE = auto()


class _Reference(NamedTuple):
    owner: PythonFileContext
    expression: ast.expr
    at: ast.expr | None = None


class _Contract(NamedTuple):
    reference: _Reference
    optional: bool


class _Source(NamedTuple):
    reference: _Reference
    returned: bool = False


class _Model(NamedTuple):
    owner: PythonFileContext
    declaration: ast.ClassDef


class _AnnotatedSources:
    def __init__(self, context: PythonFileContext, bindings: _NominalBindings) -> None:
        self.context = context
        self.typed_list_rows = False
        self.container_rows = False
        self._providers: dict[Path, PythonFileContext] = {}
        self._nominals = {context.path: bindings}

    @cached_property
    def contracts(self) -> DeclaredContracts:
        return DeclaredContracts(self.context)

    def matches(self, value: ast.expr, nominal: ast.Name, carrier: str | ast.ClassDef, *, truthiness: bool) -> bool:
        source = self._value(value, _MAX_DEPTH)
        contract = self._contract(source.reference, _MAX_DEPTH) if source is not None else None
        if source is None or contract is None or (truthiness and not contract.optional):
            return False
        owner, member, at = contract.reference
        at = at or member
        if (bindings := self._bindings(owner)) is None:
            return False
        if (annotation_brand := bindings.brand(member, at)) is not None:
            return annotation_brand.declaration is nominal
        if source.returned:
            return False
        if isinstance(carrier, ast.ClassDef):
            model = self._model(source.reference, _MAX_DEPTH)
            return model is not None and model.declaration is carrier
        origins = bindings.origins
        if origins.qualified(member, at) == carrier:
            return True
        return (
            isinstance(member, ast.Name)
            and carrier == f"builtins.{member.id}"
            and origins.builtin(member, member.id, at)
        )

    def carries(self, value: ast.expr, nominal: ast.Name) -> bool:
        contract = self._declared_contract(value)
        if contract is None or contract.optional or (brand := self._contract_brand(contract)) is None:
            return False
        declaration = brand.declaration
        return (declaration.id, declaration.lineno, declaration.col_offset) == (
            nominal.id,
            nominal.lineno,
            nominal.col_offset,
        )

    def possible_brand(self, value: ast.expr) -> _Brand | None:
        contract = self._declared_contract(value)
        return self._contract_brand(contract) if contract is not None else None

    def _declared_contract(self, value: ast.expr) -> _Contract | None:
        source = self._value(value, _MAX_DEPTH)
        return self._contract(source.reference, _MAX_DEPTH) if source is not None else None

    def _contract_brand(self, contract: _Contract) -> _Brand | None:
        owner, member, at = contract.reference
        bindings = self._bindings(owner)
        return bindings.brand(member, at or member) if bindings is not None else None

    def raw_field(
        self, value: ast.Attribute, carrier: str | ast.ClassDef, *, list_at: ast.expr | None = None
    ) -> ast.ClassDef | None:
        source = self._value(value, _MAX_DEPTH, at=list_at)
        if source is None or source.returned:
            return None
        contract = self._contract(
            source.reference, _MAX_DEPTH, element=_ElementKind.ITEM if list_at is not None else None
        )
        if contract is None:
            return None
        owner, member, at = contract.reference
        at = at or member
        declared = source.reference.owner
        if (
            contract.optional
            or not _production(declared)
            or (bindings := self._bindings(owner)) is None
            or bindings.brand(member, at) is not None
        ):
            return None
        origins = bindings.origins
        bare = origins.qualified(member, at) == carrier or (
            isinstance(member, ast.Name)
            and carrier == f"builtins.{member.id}"
            and origins.builtin(member, member.id, at)
        )
        field = declared.parents.get(source.reference.expression)
        record = declared.parents.get(field) if isinstance(field, ast.AnnAssign) else None
        return record if bare and isinstance(record, ast.ClassDef) else None

    def field_brand(self, annotation: ast.expr, path: tuple[str, ...], location: ast.expr) -> _Brand | None:
        model = self._model(_Reference(self.context, annotation, location), _MAX_DEPTH)
        reference: _Reference | None = None
        for index, name in enumerate(path):
            if model is None or (reference := self._field(model, name, _MAX_DEPTH)) is None:
                return None
            if index < len(path) - 1:
                model = self._model(reference, _MAX_DEPTH)
        contract = self._contract(reference, _MAX_DEPTH) if reference is not None else None
        if contract is None or contract.optional or (bindings := self._bindings(contract.reference.owner)) is None:
            return None
        _, member, at = contract.reference
        return bindings.brand(member, at or member)

    def _bindings(self, owner: PythonFileContext) -> _NominalBindings | None:
        if owner.path not in self._nominals:
            if owner.tree is None:
                return None
            self._nominals[owner.path] = _NominalBindings(owner, owner.tree)
        return self._nominals[owner.path]

    def _value(self, expression: ast.expr, remaining: int, *, at: ast.expr | None = None) -> _Source | None:
        if remaining <= 0:
            return None
        match expression:
            case ast.Name():
                return self._name_value(expression, at or expression, remaining - 1)
            case ast.Attribute(value=receiver, attr=name):
                model = self._receiver(receiver, remaining - 1, at=at)
                field = self._field(model, name, remaining - 1) if model is not None else None
                return _Source(field) if field is not None else None
            case (
                ast.Call(func=ast.Attribute(value=mapping, attr="get"), args=[_], keywords=[])
                | ast.Subscript(value=mapping, slice=ast.Name() | ast.Attribute() | ast.Constant())
            ) if (
                self.container_rows
                and not (isinstance(expression, ast.Call) and isinstance(expression.args[0], ast.Starred))
                and (value := self._element_model(mapping, _ElementKind.VALUE, remaining - 1, at=at)) is not None
            ):
                return value
            case ast.Call() | ast.Await():
                if (row := self._fetched_row(expression, remaining - 1)) is not None:
                    return row
                reference = self._call_annotation(expression, remaining - 1)
                return _Source(reference, returned=True) if reference is not None else None
            case ast.BoolOp(op=ast.Or(), values=[left, right]):
                return self._record_fallback(left, right, remaining - 1)
            case ast.Subscript(value=rows, slice=ast.Slice()) if self.typed_list_rows:
                return self._value(rows, remaining - 1, at=at)
            case _:
                return None

    def _name_value(self, expression: ast.Name, at: ast.expr, remaining: int) -> _Source | None:
        owner = self.context
        provenance = owner.static_resource_provenance
        scope = provenance.scope(at)
        if isinstance(scope, _COMPREHENSIONS):
            return self._comprehension_row(scope, expression, remaining)
        if not isinstance(scope, ast.FunctionDef | ast.AsyncFunctionDef):
            return None
        if expression.id in provenance.external_bindings:
            return None
        binding = provenance.runtime_binding(expression.id, at)
        if isinstance(binding, ast.arg) and binding.annotation is not None:
            parameters = (*scope.args.posonlyargs, *scope.args.args, *scope.args.kwonlyargs)
            return _Source(_Reference(owner, binding.annotation)) if binding in parameters else None
        if not isinstance(binding, ast.Name) or provenance.scope(binding) is not scope:
            return None
        if (row := self._bound_row(binding, expression, scope, remaining)) is not None:
            return row
        assigned = provenance.assignment_value(binding, expression)
        parent = owner.parents.get(binding)
        if assigned is None and isinstance(parent, ast.NamedExpr) and parent.lineno < expression.lineno:
            assigned = parent.value
        return self._value(assigned, remaining) if assigned is not None else None

    def _comprehension_row(self, scope: _Comprehension, expression: ast.Name, remaining: int) -> _Source | None:
        generators = [
            generator
            for generator in scope.generators
            if isinstance(generator.target, ast.Name) and generator.target.id == expression.id
        ]
        bound = [
            target
            for generator in scope.generators
            for target in walk_ast(generator.target)
            if isinstance(target, ast.Name) and target.id == expression.id
        ]
        if len(generators) != 1 or len(bound) != 1 or generators[0] is not scope.generators[0]:
            return None
        return self._iterated_row(generators[0].iter, scope, remaining)

    def _bound_row(
        self, binding: ast.Name, expression: ast.Name, scope: ast.FunctionDef | ast.AsyncFunctionDef, remaining: int
    ) -> _Source | None:
        parents = self.context.parents
        match statement := parents.get(binding):
            case ast.For(target=target, iter=rows) | ast.AsyncFor(target=target, iter=rows) if target is binding:
                return self._iterated_row(rows, statement, remaining)
            case (
                ast.Assign(targets=[target], value=value) | ast.AnnAssign(target=target, value=ast.expr() as value)
            ) if target is binding and statement.lineno < expression.lineno:
                node: ast.AST = statement
                while isinstance(parent := parents.get(node), ast.With | ast.AsyncWith) and node in parent.body:
                    node = parent
                return self._fetched_row(value, remaining) if parent is scope else None
            case _:
                return None

    def _fetched_row(self, expression: ast.expr, remaining: int) -> _Source | None:
        if remaining <= 0:
            return None
        match expression:
            case ast.Await(value=ast.Call() as call) | (ast.Call() as call):
                pass
            case _:
                return None
        match call:
            case ast.Call(func=ast.Attribute(value=ast.Name() as cursor, attr="fetchone"), args=[], keywords=[]):
                return self._cursor_row(cursor, cursor)
            case ast.Call(func=function, args=[argument], keywords=[]) if expression is call and self._unwraps(
                function
            ):
                return self._fetched_row(argument, remaining - 1)
            case _:
                return None

    def _iterated_row(self, rows: ast.expr, at: ast.AST, remaining: int) -> _Source | None:
        match rows:
            case ast.Name() as cursor if (row := self._cursor_row(cursor, at)) is not None:
                return row
            case (
                ast.Await(value=ast.Call(func=ast.Attribute(value=ast.Name() as cursor, attr=method)))
                | ast.Call(func=ast.Attribute(value=ast.Name() as cursor, attr=method))
            ) if method in _ROW_LISTS:
                return self._cursor_row(cursor, at)
            case ast.Call(func=function, args=[argument], keywords=[]) if remaining > 0 and self._unwraps(function):
                return self._iterated_row(argument, at, remaining - 1)
            case ast.Call(func=ast.Attribute(value=mapping, attr="values"), args=[], keywords=[]) if (
                self.container_rows
            ):
                return self._element_model(
                    mapping, _ElementKind.VALUE, remaining, at=at if isinstance(at, _COMPREHENSIONS) else None
                )
            case _:
                pass
        return self._typed_list_row(rows, at, remaining) if self.typed_list_rows else None

    def _typed_list_row(self, rows: ast.expr, at: ast.AST, remaining: int) -> _Source | None:
        return self._element_model(
            rows, _ElementKind.ITEM, remaining, at=at if isinstance(at, _COMPREHENSIONS) else None
        )

    def _element_model(
        self, container: ast.expr, kind: _ElementKind, remaining: int, *, at: ast.expr | None
    ) -> _Source | None:
        if (source := self._value(container, remaining, at=at)) is None:
            return None
        element = self._contract(source.reference, remaining, element=kind)
        if element is None or element.optional or self._declared_model(element.reference) is None:
            return None
        return _Source(element.reference)

    def _cursor_row(self, cursor: ast.Name, at: ast.AST) -> _Source | None:
        owner = self.context
        provenance = owner.static_resource_provenance
        item = (
            None if cursor.id in provenance.mutated | provenance.external_bindings else self._cursor_item(cursor.id, at)
        )
        match item.context_expr if item is not None else None:
            case ast.Call(func=ast.Attribute(attr="cursor"), keywords=keywords):
                factories = [keyword.value for keyword in keywords if keyword.arg == "row_factory"]
            case _:
                return None
        match factories:
            case [ast.Call(func=factory, args=[ast.Name() | ast.Attribute() as model], keywords=[])] if (
                owner.module_imports.resolved_qualified_name(factory) == "psycopg.rows.class_row"
            ):
                return _Source(_Reference(owner, model))
            case _:
                return None

    def _cursor_item(self, name: str, at: ast.AST) -> ast.withitem | None:
        owner = self.context
        scope = owner.static_resource_provenance.scope(at)
        if (statement := self._cursor_statement(name, at, scope)) is None:
            return None
        items = [item for item in statement.items if _binds(item, name)]
        bindings = owner.static_resource_provenance.bindings.get(scope, {}).get(name, ())
        rebound = any(
            binding is not items[0].optional_vars and _encloses(owner, statement, binding) for binding in bindings
        )
        return items[0] if len(items) == 1 and not rebound else None

    def _cursor_statement(self, name: str, at: ast.AST, scope: ast.AST | None) -> ast.With | ast.AsyncWith | None:
        node = at
        while (statement := self.context.parents.get(node)) is not None and statement is not scope:
            if (
                isinstance(statement, ast.With | ast.AsyncWith)
                and node in statement.body
                and any(_binds(item, name) for item in statement.items)
            ):
                return statement
            node = statement
        return None

    def _unwraps(self, function: ast.expr) -> bool:
        definition = self._definition(_Reference(self.context, function))
        if definition is None:
            return False
        owner, declaration = definition
        match declaration:
            case ast.FunctionDef(
                args=ast.arguments(
                    posonlyargs=[], args=[ast.arg(annotation=ast.expr() as parameter)], vararg=None, defaults=[]
                ),
                returns=ast.Name(id=name),
                decorator_list=[],
                type_params=[ast.TypeVar(name=variable)],
            ) if name == variable and not declaration.args.kwonlyargs and declaration.args.kwarg is None:
                members = union_members(parameter, owner.module_imports) or []
                values = [member for member in members if not _is_none(member)]
                return len(values) == 1 < len(members) and isinstance(values[0], ast.Name) and values[0].id == name
            case _:
                return False

    def _record_fallback(self, left: ast.expr, right: ast.expr, remaining: int) -> _Source | None:
        first = self._value(left, remaining)
        second_model = self._receiver(right, remaining)
        return (
            first
            if first is not None
            and second_model is not None
            and (self._model(first.reference, remaining) == second_model)
            else None
        )

    def _receiver(self, expression: ast.expr, remaining: int, *, at: ast.expr | None = None) -> _Model | None:
        if (source := self._value(expression, remaining, at=at)) is not None:
            return self._model(source.reference, remaining)
        if isinstance(expression, ast.Name) and remaining > 0:
            return self._method_receiver(expression, at or expression)
        return None

    def _method_receiver(self, expression: ast.Name, at: ast.expr) -> _Model | None:
        owner = self.context
        provenance = owner.static_resource_provenance
        binding = provenance.runtime_binding(expression.id, at)
        scope = provenance.scope(at)
        if not isinstance(binding, ast.arg) or not isinstance(scope, ast.FunctionDef | ast.AsyncFunctionDef):
            return None
        positional = (*scope.args.posonlyargs, *scope.args.args)
        parent = owner.parents.get(scope)
        if (
            not positional
            or positional[0] is not binding
            or not isinstance(parent, ast.ClassDef)
            or any(not _instance_method_decorator(decorator, owner) for decorator in scope.decorator_list)
        ):
            return None
        return _Model(owner, parent)

    def _contract(
        self, reference: _Reference, remaining: int, *, element: _ElementKind | None = None
    ) -> _Contract | None:
        owner, annotation, at = reference
        at = at or annotation
        if remaining <= 0 or (node := owner.annotation_semantics.parse(annotation)) is None:
            return None
        if (members := union_members(node, owner.module_imports)) is not None:
            return None if element is not None else self._union_contract(owner, members, at, remaining - 1)
        if (
            isinstance(node, ast.Subscript)
            and owner.module_imports.resolves(node.value, sources=TYPING_SOURCES, symbol="Annotated")
            and isinstance(node.slice, ast.Tuple)
            and node.slice.elts
        ):
            return self._contract(_Reference(owner, node.slice.elts[0], at), remaining - 1, element=element)
        if element is not None and isinstance(node, ast.Subscript):
            item = self._element_annotation(owner, node, at, element)
            return self._contract(_Reference(owner, item, at), remaining - 1) if item is not None else None
        if not isinstance(node, ast.Name | ast.Attribute):
            return None
        if (alias := self._alias(_Reference(owner, node, at))) is not None:
            return self._contract(alias, remaining - 1, element=element)
        return None if element is not None else _Contract(_Reference(owner, node, at), optional=False)

    def _element_annotation(
        self, owner: PythonFileContext, node: ast.Subscript, at: ast.expr, kind: _ElementKind
    ) -> ast.expr | None:
        if (bindings := self._bindings(owner)) is None:
            return None
        origins = bindings.origins
        qualified = origins.qualified(node.value, at)
        if kind is _ElementKind.ITEM and (origins.builtin(node.value, "list", at) or qualified == "typing.List"):
            return node.slice
        if not self.container_rows:
            return None
        match kind, node.slice:
            case _ElementKind.ITEM, ast.Tuple(elts=[item, ast.Constant(value=value)]) if value is ... and (
                origins.builtin(node.value, "tuple", at) or qualified == "typing.Tuple"
            ):
                return item
            case _ElementKind.ITEM, item if (
                any(origins.builtin(node.value, name, at) for name in ("set", "frozenset")) or qualified in _ITERABLES
            ):
                return item
            case _ElementKind.VALUE, ast.Tuple(elts=[_, value]) if (
                origins.builtin(node.value, "dict", at) or qualified in _MAPPINGS
            ):
                return value
            case _:
                return None

    def _union_contract(
        self, owner: PythonFileContext, members: Sequence[ast.expr], at: ast.expr, remaining: int
    ) -> _Contract | None:
        non_none = [member for member in members if not _is_none(member)]
        if len(non_none) != 1 or (contract := self._contract(_Reference(owner, non_none[0], at), remaining)) is None:
            return None
        return _Contract(contract.reference, contract.optional or len(non_none) < len(members))

    def _alias(self, reference: _Reference) -> _Reference | None:
        if (definition := self._definition(reference, annotation=True)) is None:
            return None
        owner, binding = definition
        if owner.tree is None or not isinstance(binding, ast.Name):
            return None
        alias = module_alias(owner.tree, binding.id)
        return _Reference(owner, alias) if alias is not None else None

    def _definition(
        self, reference: _Reference, *, annotation: bool = False
    ) -> tuple[PythonFileContext, ast.AST] | None:
        owner, expression, at = reference
        root = root_node(expression)
        bindings = self._bindings(owner)
        if root is None or bindings is None:
            return None
        provenance = owner.static_resource_provenance
        if root.id in provenance.mutated | provenance.external_bindings:
            return None
        binding = (
            bindings.origins.binding(root.id, at or expression)
            if annotation
            else provenance.runtime_binding(root.id, expression)
        )
        if isinstance(binding, ast.alias) and provenance.scope(binding) is owner.tree:
            return self._imported_definition(reference)
        if isinstance(expression, ast.Name) and binding is not None:
            return owner, binding
        return None

    def _imported_definition(self, reference: _Reference) -> tuple[PythonFileContext, ast.AST] | None:
        owner, expression, _ = reference
        unit = self.contracts.unit if owner is self.context else self.contracts.project.unit(owner.path)
        symbol = self.contracts.project.resolve(unit, expression) if unit is not None else None
        if symbol is None or (source := self.contracts.project.source_unit(symbol.module)) is None:
            return None
        if source.path not in self._providers:
            self._providers[source.path] = PythonFileContext(source.path, source.source, self.context.session)
        provider = self._providers[source.path]
        provenance = provider.static_resource_provenance
        if provider.generated or provenance.wildcard or provenance.dynamic_namespace:
            return None
        bindings = provenance.bindings.get(provider.tree, {}).get(symbol.name, ()) if provider.tree is not None else ()
        if len(bindings) != 1 or symbol.name in provenance.mutated | provenance.external_bindings:
            return None
        return provider, bindings[0]

    def _model(self, reference: _Reference, remaining: int) -> _Model | None:
        contract = self._contract(reference, remaining)
        return self._declared_model(contract.reference) if contract is not None else None

    def _declared_model(self, reference: _Reference) -> _Model | None:
        if (definition := self._definition(reference, annotation=True)) is None:
            return None
        owner, declaration = definition
        if not isinstance(declaration, ast.ClassDef) or owner.parents.get(declaration) is not owner.tree:
            return None
        if declaration.keywords or any(
            not _class_decorator(decorator, owner) for decorator in declaration.decorator_list
        ):
            return None
        return _Model(owner, declaration)

    def _field(self, model: _Model, name: str, remaining: int) -> _Reference | None:
        if remaining <= 0:
            return None
        owner, declaration = model
        members = owner.static_resource_provenance.bindings.get(declaration, {}).get(name, ())
        if len(members) == 1 and isinstance(annotation := owner.parents.get(members[0]), ast.AnnAssign):
            return _Reference(owner, annotation.annotation)
        if members:
            return None
        if (annotation := _initializer_field(model, name)) is not None:
            return _Reference(owner, annotation)
        if len(declaration.bases) == 1 and (base := self._declared_model(_Reference(owner, declaration.bases[0]))):
            return self._field(base, name, remaining - 1)
        return None

    def _call_annotation(self, expression: ast.Call | ast.Await, remaining: int) -> _Reference | None:
        awaited = isinstance(expression, ast.Await)
        call = expression.value if awaited else expression
        if not isinstance(call, ast.Call):
            return None
        if not awaited and (model := self._constructed_model(call)) is not None:
            return model
        if (definition := self._call_definition(call.func, remaining)) is None:
            return None
        owner, function = definition
        if awaited != isinstance(function, ast.AsyncFunctionDef) or function.returns is None:
            return None
        return _Reference(owner, function.returns)

    def _constructed_model(self, call: ast.Call) -> _Reference | None:
        owner = self.context
        target = call.func
        if isinstance(target, ast.Attribute) and target.attr in {
            "model_validate",
            "model_validate_json",
            "model_validate_strings",
            "model_construct",
        }:
            reference = _Reference(owner, target.value)
            unit = self.contracts.unit
            model = self._declared_model(reference)
            if model is not None:
                model_unit = unit if model.owner is owner else self.contracts.project.unit(model.owner.path)
                if model_unit is not None and self.contracts.project.class_inherits_from(
                    model_unit, model.declaration.name, MODEL_BASES
                ):
                    return reference
            return None
        reference = _Reference(owner, target)
        return reference if self._declared_model(reference) is not None else None

    def _call_definition(
        self, target: ast.expr, remaining: int
    ) -> tuple[PythonFileContext, ast.FunctionDef | ast.AsyncFunctionDef] | None:
        definition = self._definition(_Reference(self.context, target))
        if definition is None and isinstance(target, ast.Attribute):
            model = self._receiver(target.value, remaining)
            if model is not None:
                owner, declaration = model
                bindings = owner.static_resource_provenance.bindings.get(declaration, {}).get(target.attr, ())
                if len(bindings) == 1:
                    definition = owner, bindings[0]
        if definition is None:
            return None
        owner, function = definition
        if isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef) and all(
            owner.module_imports.resolved_qualified_name(decorator)
            in {
                "abc.abstractmethod",
                "typing.override",
                "typing_extensions.override",
                "typing.final",
                "typing_extensions.final",
            }
            for decorator in function.decorator_list
        ):
            return owner, function
        return None


def _class_decorator(decorator: ast.expr, owner: PythonFileContext) -> bool:
    target = decorator.func if isinstance(decorator, ast.Call) else decorator
    return owner.module_imports.resolved_qualified_name(target) in {
        "dataclasses.dataclass",
        "typing.final",
        "typing_extensions.final",
    }


def _instance_method_decorator(decorator: ast.expr, owner: PythonFileContext) -> bool:
    if isinstance(decorator, ast.Name) and decorator.id == "property":
        return owner.module_imports.builtin_is_unshadowed("property")
    return owner.module_imports.resolved_qualified_name(decorator) in {
        "functools.cached_property",
        "typing.final",
        "typing_extensions.final",
        "typing.override",
        "typing_extensions.override",
    }


def _initializer_field(model: _Model, name: str) -> ast.expr | None:
    owner, declaration = model
    initializers = owner.static_resource_provenance.bindings.get(declaration, {}).get("__init__", ())
    if len(initializers) != 1 or not isinstance(initializers[0], ast.FunctionDef):
        return None
    initializer = initializers[0]
    positional = (*initializer.args.posonlyargs, *initializer.args.args)
    if not positional or initializer.decorator_list:
        return None
    fields = [
        statement.annotation
        for statement in initializer.body
        if isinstance(statement, ast.AnnAssign)
        and isinstance(statement.target, ast.Attribute)
        and statement.target.attr == name
        and isinstance(statement.target.value, ast.Name)
        and statement.target.value.id == positional[0].arg
    ]
    return fields[0] if len(fields) == 1 else None


def _binds(item: ast.withitem, name: str) -> bool:
    return isinstance(item.optional_vars, ast.Name) and item.optional_vars.id == name


def _encloses(owner: PythonFileContext, ancestor: ast.AST, node: ast.AST) -> bool:
    current: ast.AST | None = node
    while current is not None and current is not ancestor:
        current = owner.parents.get(current)
    return current is ancestor


def _is_none(expression: ast.expr) -> bool:
    return isinstance(expression, ast.Constant) and expression.value is None
