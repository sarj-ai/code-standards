import ast
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Final, final, override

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
from sarj_python_lint.rules._nullable_outcome import nullable_annotation
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path
from sarj_python_lint.rules._runtime_names import RuntimeNames
from sarj_python_lint.rules.no_erased_enum_argument import (
    _ArgumentResolver,  # pyright: ignore[reportPrivateUsage] -- reuse the first-party call slot resolver.
    _Slot,  # pyright: ignore[reportPrivateUsage] -- same slot record.
)


if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._annotation_origins import AnnotationOrigins
    from sarj_python_lint.rules._enum_resolver import ResolvedClass


class _ReadOnlyType(StrEnum):
    SEQUENCE = "Sequence"
    MAPPING = "Mapping"
    COLLECTION = "Collection"


@dataclass(frozen=True, slots=True)
class _Candidate:
    parameter: ast.arg
    kind: _ReadOnlyType


_READ_ONLY_TYPE: Final[Mapping[str, _ReadOnlyType]] = {
    "builtins.list": _ReadOnlyType.SEQUENCE,
    "typing.List": _ReadOnlyType.SEQUENCE,
    "builtins.dict": _ReadOnlyType.MAPPING,
    "typing.Dict": _ReadOnlyType.MAPPING,
    "builtins.set": _ReadOnlyType.COLLECTION,
    "typing.Set": _ReadOnlyType.COLLECTION,
}
_READ_METHODS: Final[Mapping[_ReadOnlyType, frozenset[str]]] = {
    _ReadOnlyType.SEQUENCE: frozenset({"count", "index"}),
    _ReadOnlyType.MAPPING: frozenset({"get", "items", "keys", "values"}),
    _ReadOnlyType.COLLECTION: frozenset(),
}
_READING_CALLS: Final = frozenset(
    {
        "builtins.all",
        "builtins.any",
        "builtins.bool",
        "builtins.dict",
        "builtins.enumerate",
        "builtins.filter",
        "builtins.frozenset",
        "builtins.iter",
        "builtins.len",
        "builtins.list",
        "builtins.map",
        "builtins.max",
        "builtins.min",
        "builtins.set",
        "builtins.sorted",
        "builtins.sum",
        "builtins.tuple",
        "builtins.zip",
    }
)
_SET_READ_METHODS: Final = frozenset(
    {"difference", "intersection", "isdisjoint", "issubset", "issuperset", "symmetric_difference", "union"}
)
_SET_BUILTINS: Final = ("frozenset", "set")
_SET_TYPES: Final = frozenset(
    f"{module}.{name}"
    for module, names in (
        ("collections.abc", ("MutableSet", "Set")),
        ("typing", ("AbstractSet", "FrozenSet", "MutableSet", "Set")),
        ("typing_extensions", ("AbstractSet", "FrozenSet", "MutableSet", "Set")),
    )
    for name in names
)
_SIGNATURE_KEEPING_DECORATORS: Final = frozenset(
    {
        "builtins.classmethod",
        "builtins.staticmethod",
        "typing.final",
        "typing.override",
        "typing_extensions.final",
        "typing_extensions.override",
    }
)
_PROTOCOLS: Final = frozenset({"typing.Protocol", "typing_extensions.Protocol"})
_OPTIONAL: Final = frozenset({"typing.Optional", "typing_extensions.Optional"})
_READ_ONLY_SLOTS: Final[Mapping[_ReadOnlyType, frozenset[str]]] = {
    kind: frozenset(
        f"{module}.{name}"
        for module in ("collections.abc", "typing", "typing_extensions")
        for name in ("Collection", "Iterable", kind.value)
    )
    for kind in _ReadOnlyType
}
_AST_NULLABLE_FIELDS: Final[Mapping[str, frozenset[str]]] = {
    "ast.AnnAssign": frozenset({"value"}),
    "ast.Assert": frozenset({"msg"}),
    "ast.AsyncFunctionDef": frozenset({"returns"}),
    "ast.ExceptHandler": frozenset({"name", "type"}),
    "ast.FunctionDef": frozenset({"returns"}),
    "ast.ImportFrom": frozenset({"module"}),
    "ast.MatchAs": frozenset({"name", "pattern"}),
    "ast.MatchMapping": frozenset({"rest"}),
    "ast.MatchStar": frozenset({"name"}),
    "ast.Raise": frozenset({"cause", "exc"}),
    "ast.Return": frozenset({"value"}),
    "ast.Slice": frozenset({"lower", "step", "upper"}),
    "ast.Yield": frozenset({"value"}),
    "ast.alias": frozenset({"asname"}),
    "ast.arg": frozenset({"annotation"}),
    "ast.arguments": frozenset({"kwarg", "vararg"}),
    "ast.keyword": frozenset({"arg"}),
    "ast.match_case": frozenset({"guard"}),
    "ast.withitem": frozenset({"optional_vars"}),
}

_MAX_REFERENCE: Final = 8

_BAD = """\
def last_caller_turn(turns: list[str]) -> str | None:
    return turns[-1] if turns else None
"""
_GOOD = """\
from collections.abc import Sequence


def last_caller_turn(turns: Sequence[str]) -> str | None:
    return turns[-1] if turns else None
"""


@final
class PreferReadOnlyContainerParameter(ProjectRule):
    id = "prefer-read-only-container-parameter"
    code = "SARJ738"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Annotate a list, dict or set parameter that the function only reads as Sequence, Mapping or Collection.",
        rationale=(
            "A `list`, `dict` or `set` parameter tells callers the function may change the container they pass and "
            "lets a later edit append to, update or clear it without any type error. When the body only reads it, "
            "`Sequence`, `Mapping` or `Collection` states that contract: the type checker rejects writes and callers "
            "can pass tuples, read-only mappings or frozensets without copying."
        ),
        remediation=(
            "Annotate the parameter `Sequence[T]`, `Mapping[K, V]` or `Collection[T]` from `collections.abc`. Keep "
            "the concrete type when the function needs the mutable API or passes the container to code that does."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Reports a parameter annotated `list[...]`, `dict[...]` or `set[...]` (or `typing.List`/`Dict`/`Set`, "
                "optionally `| None` or `Optional[...]`) in production code when every load of it in the function, "
                "nested scopes included, is a read: iteration, an index or slice that is itself only read, a "
                "membership or identity test, truthiness, `*`/`**` unpacking, a read-only method "
                "(`get`/`items`/`keys`/`values`, "
                "`index`/`count`), an argument to a reading builtin (`bool`, `len`, `sorted`, `any`, `tuple`, ...) or to "
                "`str.join`, an argument to a read-only set method (`isdisjoint`, `issubset`, `issuperset`, `union`, "
                "`intersection`, `difference`, `symmetric_difference`) called on a known set, or an argument to a "
                "source-resolved first-party function whose matching parameter accepts the suggested interface. A "
                "set is known when it is a set literal or comprehension, a `set(...)`/`frozenset(...)` call, a set "
                "operator whose left side is known, or a name or attribute declared as `set`, `frozenset` or "
                "`AbstractSet` (`| None` allowed) or assigned once from a known set; mutating methods such as "
                "`update` keep the rule silent. The builtin `reversed` requires the suggested interface to be "
                "`Sequence`."
            ),
            (
                "Forwarding counts as a read only for an undecorated module-level function in the same module or "
                "imported from first-party source, a class constructor with an undecorated `__init__`, or an "
                "undecorated method called as `self.method(...)` inside its own class."
            ),
            (
                "Any other use keeps the rule silent: passing it to any other function, returning or storing it, "
                "equality tests (a tuple never equals a list), formatting it, rebinding it, or an unused parameter. "
                "Functions with other decorators (routes, validators, tool registrations that read annotations), "
                "Protocol members, stubs, and parameters with a non-None default are skipped."
            ),
            (
                "A membership test that narrows a nullable left operand also keeps it silent, because the type "
                "checker narrows `x in container` from `T | None` to `T` only for a concrete `dict` or `set`. It "
                "counts when no earlier `and`/`or` operand already checks the same name or attribute for `None` "
                "(`x is not None`, `isinstance(x, ...)`, `x`, `not x`) and the function uses it again outside a "
                "comparison or truth test. The operand "
                "counts as nullable when it is a name annotated, assigned or walrus-bound with `None` in its type "
                "(a `None` constant or branch, one-argument `.get(...)`, or a same-module function returning "
                "`... | None`), or an attribute declared `| None` on a source-resolved class (also for a loop "
                "variable over a `Sequence[Model]`-style parameter) or on a standard-library `ast` node."
            ),
            (
                "A subclass override that needs the mutable type is not seen; widening the base parameter then "
                "makes the type checker report that override. Tests, test support and generated files are not "
                "reported. No autofix: the import must be added."
            ),
        ),
        examples={
            "read-only-list-parameter": RuleExample(
                title="A list parameter is only indexed and tested",
                outcome=ExampleOutcome.MATCH,
                files={"turns.py": _BAD},
                focus_path="turns.py",
                expected_count=1,
                public=True,
            ),
            "sequence-parameter": RuleExample(
                title="The parameter is declared as a read-only Sequence",
                outcome=ExampleOutcome.NO_MATCH,
                files={"turns.py": _GOOD},
                focus_path="turns.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            context.tree is None
            or context.generated
            or context.path.suffix == ".pyi"
            or is_test_path(context.path)
            or is_test_support_path(context.path)
        ):
            return []
        names = RuntimeNames(context)
        parents = context.parents
        reader = _Reader(context, names)
        findings: list[Diagnostic] = []
        for function in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef):
            if (
                not _plain_body(function)
                or _protocol_member(function, parents, names)
                or not all(_keeps_signature(item, names) for item in function.decorator_list)
            ):
                continue
            for candidate in _container_parameters(function, names):
                parameter, kind = candidate.parameter, candidate.kind
                if not _only_read(function, parameter.arg, kind, reader) or context.suppressions.is_suppressed(
                    parameter.lineno, self.code
                ):
                    continue
                findings.append(
                    Diagnostic(
                        path=context.path,
                        line=parameter.lineno,
                        col=parameter.col_offset + 1,
                        code=self.code,
                        severity=Severity.ERROR,
                        message=(
                            f"`{function.name}` only reads `{parameter.arg}`; annotate it `{kind}[...]` instead of a "
                            "mutable container so the type checker rejects writes and callers can pass any "
                            f"{kind.lower()}."
                        ),
                    )
                )
        return findings


@final
class _Reader:
    def __init__(self, context: PythonFileContext, names: RuntimeNames) -> None:
        self.parents = context.parents
        self.names = names
        self._context = context
        self._resolver: _ArgumentResolver | None = None

    def forwarded(self, call: ast.Call, value: ast.expr, kind: _ReadOnlyType) -> bool:
        resolver = self._resolve()
        return resolver is not None and any(
            found.value is value and _read_only_slot(found.slot, kind) for found in resolver.slots(call)
        )

    def set_valued(self, node: ast.expr, depth: int = 0) -> bool:
        if depth >= _MAX_REFERENCE:
            return False
        match node:
            case ast.Set() | ast.SetComp():
                return True
            case ast.BinOp(op=ast.BitOr() | ast.BitAnd() | ast.BitXor() | ast.Sub(), left=left):
                return self.set_valued(left, depth + 1)
            case ast.Call(func=ast.Name(id=builtin) as callee) if builtin in _SET_BUILTINS:
                return self.names.builtin(callee)
            case ast.Name() | ast.Attribute():
                pass
            case _:
                return False
        resolver = self._resolve()
        if resolver is not None and (declared := resolver.declared(node)) is not None and _set_annotation(*declared):
            return True
        match self._bindings(node):
            case [ast.Name() as binding]:
                statement = self.parents.get(binding)
                return (
                    isinstance(statement, ast.Assign | ast.AnnAssign)
                    and statement.value is not None
                    and self.set_valued(statement.value, depth + 1)
                )
            case _:
                return False

    def narrows_nullable(self, compare: ast.Compare, node: ast.expr) -> bool:
        operands = [compare.left, *compare.comparators]
        for index, (operand, operator) in enumerate(zip(compare.comparators, compare.ops, strict=True)):
            if operand is not node or not isinstance(operator, ast.In | ast.NotIn):
                continue
            tested = operands[index]
            reference = tested.target if isinstance(tested, ast.NamedExpr) else tested
            if self._nullable(tested) and not self._guarded(compare, reference) and self._reused(compare, reference):
                return True
        return False

    def _guarded(self, compare: ast.Compare, reference: ast.expr) -> bool:
        current: ast.AST = compare
        for _ in range(_MAX_REFERENCE):
            parent = self.parents.get(current)
            if not isinstance(parent, ast.BoolOp):
                return False
            for value in parent.values:
                if value is current:
                    break
                if _none_check(value, reference):
                    return True
            current = parent
        return False

    def _reused(self, compare: ast.Compare, reference: ast.expr) -> bool:
        function: ast.AST | None = compare
        while function is not None and not isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef):
            function = self.parents.get(function)
        return function is not None and any(
            isinstance(node, ast.Name | ast.Attribute)
            and isinstance(node.ctx, ast.Load)
            and _same_reference(node, reference)
            and not isinstance(self.parents.get(node), ast.Compare)
            and not _truth_test(node, self.parents)
            for node in ast.walk(function)
        )

    def _resolve(self) -> _ArgumentResolver | None:
        context = self._context
        if context.has_wildcard_import or context.dynamic_namespace:
            return None
        if self._resolver is None:
            self._resolver = _ArgumentResolver(context)
        return self._resolver

    def _nullable(self, value: ast.expr) -> bool:
        match value:
            case ast.NamedExpr(value=assigned):
                return self._nullable_value(assigned)
            case ast.Name():
                return any(self._nullable_binding(binding) for binding in self._bindings(value))
            case ast.Attribute(value=receiver, attr=field):
                return self._nullable_field(receiver, field)
            case _:
                return False

    def _nullable_binding(self, binding: ast.AST) -> bool:
        resolver = self._resolve()
        match binding, self.parents.get(binding):
            case ast.arg(annotation=ast.expr() as annotation), _ if resolver is not None:
                return nullable_annotation(annotation, resolver.local)
            case ast.Name(), ast.AnnAssign(target=target, annotation=annotation) if (
                target is binding and resolver is not None
            ):
                return nullable_annotation(annotation, resolver.local)
            case ast.Name(), ast.Assign(targets=[target], value=assigned) | ast.NamedExpr(
                target=target, value=assigned
            ) if target is binding:
                return self._nullable_value(assigned)
            case _:
                return False

    def _nullable_value(self, value: ast.expr) -> bool:
        resolver = self._resolve()
        call = value.value if isinstance(value, ast.Await) else value
        match call:
            case ast.Constant(value=None):
                return True
            case ast.IfExp(body=body, orelse=orelse):
                return any(isinstance(branch, ast.Constant) and branch.value is None for branch in (body, orelse))
            case ast.Call(func=ast.Attribute(attr="get"), args=[_], keywords=[]):
                return True
            case ast.Call(func=ast.Name() as callee) if resolver is not None:
                match self._bindings(callee):
                    case [
                        ast.FunctionDef(returns=ast.expr() as returns)
                        | ast.AsyncFunctionDef(returns=ast.expr() as returns)
                    ]:
                        return nullable_annotation(returns, resolver.local)
                    case _:
                        return False
            case _:
                return False

    def _nullable_field(self, receiver: ast.expr, field: str) -> bool:
        if (resolver := self._resolve()) is None:
            return False
        declared = self._declared_class(receiver, resolver.local)
        if declared is not None and field in _AST_NULLABLE_FIELDS.get(declared, frozenset()):
            return True
        model = resolver.value_type(receiver) or self._element_class(receiver, resolver)
        if model is None:
            return False
        return any(
            isinstance(statement, ast.AnnAssign)
            and isinstance(statement.target, ast.Name)
            and statement.target.id == field
            and nullable_annotation(statement.annotation, model.facts)
            for statement in model.node.body
        )

    def _declared_class(self, receiver: ast.expr, facts: AnnotationOrigins) -> str | None:
        if (annotation := self._declared(receiver)) is None:
            return None
        members = [
            member
            for member in self._context.annotation_semantics.transparent_members(annotation)
            if not (isinstance(member, ast.Constant) and member.value is None)
        ]
        return facts.qualified(members[0], annotation) if len(members) == 1 else None

    def _declared(self, receiver: ast.expr) -> ast.expr | None:
        match self._bindings(receiver):
            case [binding]:
                pass
            case _:
                return None
        match binding, self.parents.get(binding):
            case ast.arg(annotation=ast.expr() as annotation), _:
                return annotation
            case ast.Name(), ast.AnnAssign(target=target, annotation=annotation) if target is binding:
                return annotation
            case _:
                return None

    def _bindings(self, node: ast.expr) -> Sequence[ast.AST]:
        if not isinstance(node, ast.Name):
            return ()
        provenance = self._context.static_resource_provenance
        scope = provenance.scope(node)
        while scope is not None:
            if found := provenance.bindings.get(scope, {}).get(node.id):
                return found
            scope = provenance.scope(scope)
        return ()

    def _element_class(self, receiver: ast.expr, resolver: _ArgumentResolver) -> ResolvedClass | None:
        match self._bindings(receiver):
            case [binding]:
                pass
            case _:
                return None
        loop = self.parents.get(binding)
        if not isinstance(loop, ast.For | ast.AsyncFor | ast.comprehension) or loop.target is not binding:
            return None
        iterable = self._declared(loop.iter)
        if not isinstance(iterable, ast.Subscript) or isinstance(iterable.slice, ast.Tuple):
            return None
        return resolver.reference(iterable.slice, resolver.local, iterable)


def _read_only_slot(slot: _Slot, kind: _ReadOnlyType) -> bool:
    declaration = slot.declaration
    if not isinstance(declaration, ast.FunctionDef | ast.AsyncFunctionDef) or declaration.decorator_list:
        return False
    annotation = slot.annotation
    match annotation:
        case (
            ast.BinOp(op=ast.BitOr(), left=member, right=ast.Constant(value=None))
            | ast.BinOp(op=ast.BitOr(), left=ast.Constant(value=None), right=member)
        ):
            annotation = member
        case _:
            pass
    head = annotation.value if isinstance(annotation, ast.Subscript) else annotation
    qualified = slot.facts.qualified(head, slot.annotation)
    if qualified in _OPTIONAL and isinstance(annotation, ast.Subscript):
        inner = annotation.slice
        head = inner.value if isinstance(inner, ast.Subscript) else inner
        qualified = slot.facts.qualified(head, slot.annotation)
    return qualified in _READ_ONLY_SLOTS[kind]


def _set_annotation(annotation: ast.expr, facts: AnnotationOrigins) -> bool:
    members = [
        member
        for member in facts.context.annotation_semantics.transparent_members(annotation)
        if not (isinstance(member, ast.Constant) and member.value is None)
    ]
    match members:
        case [member]:
            head = member.value if isinstance(member, ast.Subscript) else member
            return any(facts.builtin(head, name, annotation) for name in _SET_BUILTINS) or (
                facts.qualified(head, annotation) in _SET_TYPES
            )
        case _:
            return False


def _none_check(value: ast.expr, reference: ast.expr) -> bool:
    match value:
        case (
            ast.UnaryOp(op=ast.Not(), operand=checked)
            | ast.Compare(left=checked, ops=[ast.Is() | ast.IsNot()], comparators=[ast.Constant(value=None)])
        ):
            pass
        case ast.Call(func=ast.Name(id="isinstance"), args=[checked, _]):
            pass
        case _:
            checked = value
    if isinstance(checked, ast.NamedExpr):
        checked = checked.target
    return _same_reference(checked, reference)


def _same_reference(left: ast.expr, right: ast.expr) -> bool:
    for _ in range(_MAX_REFERENCE):
        match left, right:
            case ast.Name(id=left_name), ast.Name(id=right_name):
                return left_name == right_name
            case ast.Attribute(value=left_value, attr=left_attr), ast.Attribute(value=right_value, attr=right_attr) if (
                left_attr == right_attr
            ):
                left, right = left_value, right_value
            case _:
                return False
    return False


def _keeps_signature(decorator: ast.expr, names: RuntimeNames) -> bool:
    if isinstance(decorator, ast.Name) and names.builtin(decorator):
        return f"builtins.{decorator.id}" in _SIGNATURE_KEEPING_DECORATORS
    return names.qualified(decorator) in _SIGNATURE_KEEPING_DECORATORS


def _plain_body(function: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    return any(
        not isinstance(statement, ast.Pass | ast.Raise)
        and not (isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Constant))
        for statement in function.body
    )


def _protocol_member(
    function: ast.FunctionDef | ast.AsyncFunctionDef, parents: Mapping[ast.AST, ast.AST], names: RuntimeNames
) -> bool:
    owner = parents.get(function)
    if not isinstance(owner, ast.ClassDef):
        return False
    return any(
        names.qualified(base.value if isinstance(base, ast.Subscript) else base) in _PROTOCOLS for base in owner.bases
    )


def _container_parameters(function: ast.FunctionDef | ast.AsyncFunctionDef, names: RuntimeNames) -> list[_Candidate]:
    arguments = function.args
    positional = [*arguments.posonlyargs, *arguments.args]
    defaults = {
        parameter.arg: value
        for parameter, value in (
            *zip(positional[len(positional) - len(arguments.defaults) :], arguments.defaults, strict=True),
            *zip(arguments.kwonlyargs, arguments.kw_defaults, strict=True),
        )
        if value is not None
    }
    found: list[_Candidate] = []
    for parameter in (*positional, *arguments.kwonlyargs):
        default = defaults.get(parameter.arg)
        if default is not None and not (isinstance(default, ast.Constant) and default.value is None):
            continue
        kind = _container_kind(parameter.annotation, names) if parameter.annotation is not None else None
        if kind is not None:
            found.append(_Candidate(parameter, kind))
    return found


def _container_kind(annotation: ast.expr, names: RuntimeNames) -> _ReadOnlyType | None:
    match annotation:
        case (
            ast.BinOp(op=ast.BitOr(), left=left, right=ast.Constant(value=None))
            | ast.BinOp(op=ast.BitOr(), left=ast.Constant(value=None), right=left)
        ):
            return _container_kind(left, names)
        case ast.Subscript(value=head, slice=inner) if names.qualified(head) in _OPTIONAL:
            return _container_kind(inner, names)
        case ast.Subscript(value=head):
            qualified = names.qualified(head)
            return None if qualified is None else _READ_ONLY_TYPE.get(qualified)
        case _:
            return None


def _only_read(
    function: ast.FunctionDef | ast.AsyncFunctionDef,
    name: str,
    kind: _ReadOnlyType,
    reader: _Reader,
) -> bool:
    loads = 0
    for node in ast.walk(function):
        match node:
            case ast.FunctionDef() | ast.AsyncFunctionDef() | ast.Lambda() if node is not function and _binds(
                node.args, name
            ):
                return False
            case ast.Global(names=declared) | ast.Nonlocal(names=declared) if name in declared:
                return False
            case ast.Name(id=found, ctx=ast.Load()) if found == name:
                if not _read(node, kind, reader):
                    return False
                loads += 1
            case ast.Name(id=found) if found == name:
                return False
            case _:
                pass
    return loads > 0


def _binds(arguments: ast.arguments, name: str) -> bool:
    every = [*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs, arguments.vararg, arguments.kwarg]
    return any(parameter is not None and parameter.arg == name for parameter in every)


def _read(node: ast.expr, kind: _ReadOnlyType, reader: _Reader) -> bool:
    parent = reader.parents.get(node)
    match parent:
        case ast.Attribute(value=value) if value is node:
            return _read_method(parent, kind, reader.parents)
        case ast.Subscript(value=value, slice=index, ctx=ast.Load()) if value is node:
            return not isinstance(index, ast.Slice) or _read(parent, kind, reader)
        case ast.For(iter=iterable) | ast.AsyncFor(iter=iterable) | ast.comprehension(iter=iterable) if (
            iterable is node
        ):
            return True
        case ast.Compare():
            return _membership_or_identity(node, parent) and not reader.narrows_nullable(parent, node)
        case ast.Call(args=arguments) if any(argument is node for argument in arguments):
            return _reading_call(parent, node, kind, reader)
        case ast.Starred() | ast.keyword(arg=None):
            return True
        case ast.keyword():
            call = reader.parents.get(parent)
            return isinstance(call, ast.Call) and reader.forwarded(call, node, kind)
        case ast.Dict(keys=keys, values=values):
            return any(key is None and value is node for key, value in zip(keys, values, strict=True))
        case _:
            return _truth_test(node, reader.parents)


def _read_method(attribute: ast.Attribute, kind: _ReadOnlyType, parents: Mapping[ast.AST, ast.AST]) -> bool:
    call = parents.get(attribute)
    return attribute.attr in _READ_METHODS[kind] and isinstance(call, ast.Call) and call.func is attribute


def _membership_or_identity(node: ast.expr, compare: ast.Compare) -> bool:
    if compare.left is node:
        return isinstance(compare.ops[0], ast.Is | ast.IsNot)
    for index, operand in enumerate(compare.comparators):
        if operand is node:
            return isinstance(compare.ops[index], ast.In | ast.NotIn | ast.Is | ast.IsNot) and (
                index + 1 == len(compare.ops) or isinstance(compare.ops[index + 1], ast.Is | ast.IsNot)
            )
    return False


def _reading_call(call: ast.Call, value: ast.expr, kind: _ReadOnlyType, reader: _Reader) -> bool:
    names = reader.names
    callee = call.func
    match callee:
        case ast.Name(id=builtin) if names.builtin(callee):
            qualified = f"builtins.{builtin}"
        case ast.Attribute(value=ast.Constant(value=str()), attr="join"):
            return True
        case ast.Attribute(value=receiver, attr=method) if method in _SET_READ_METHODS and reader.set_valued(receiver):
            return True
        case _:
            qualified = names.qualified(callee)
    if qualified == "builtins.reversed":
        return kind is _ReadOnlyType.SEQUENCE
    return qualified in _READING_CALLS or reader.forwarded(call, value, kind)


def _truth_test(node: ast.AST, parents: Mapping[ast.AST, ast.AST]) -> bool:
    parent = parents.get(node)
    match parent:
        case ast.If(test=test) | ast.While(test=test) | ast.IfExp(test=test) | ast.Assert(test=test):
            return test is node
        case ast.UnaryOp(op=ast.Not()):
            return True
        case ast.BoolOp():
            return _truth_test(parent, parents)
        case ast.comprehension(ifs=conditions):
            return any(condition is node for condition in conditions)
        case _:
            return False
