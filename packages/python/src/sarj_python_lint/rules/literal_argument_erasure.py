import ast
from collections.abc import Sequence
from dataclasses import dataclass, field as dataclass_field, replace
import re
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
from sarj_python_lint.rules._annotation_semantics import union_members
from sarj_python_lint.rules._ast_names import parameters_with_defaults
from sarj_python_lint.rules._imports import TYPING_SOURCES
from sarj_python_lint.rules._literal_domains import string_literal_members
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules.no_erased_enum_argument import (
    _ArgumentResolver,  # pyright: ignore[reportPrivateUsage] -- reuse the first-party call slot resolver.
    _method,  # pyright: ignore[reportPrivateUsage] -- same initializer resolution.
    _plain_text,  # pyright: ignore[reportPrivateUsage] -- same exact-`str` slot test and open-text names.
    _Slot,  # pyright: ignore[reportPrivateUsage] -- same slot record.
)
from sarj_python_lint.rules.no_erased_nominal_argument import (
    _resolve_own_method,  # pyright: ignore[reportPrivateUsage] -- same own-class method resolution.
)
from sarj_python_lint.rules.no_nominal_rebrand import (
    _NominalBindings,  # pyright: ignore[reportPrivateUsage] -- the shared value resolver needs the scoped bindings.
)
from sarj_python_lint.rules.no_optional_nominal_rewrap import (
    _MAX_DEPTH,  # pyright: ignore[reportPrivateUsage] -- same resolution depth as the shared resolver.
    _AnnotatedSources,  # pyright: ignore[reportPrivateUsage] -- reuse the first-party value resolver.
    _Reference,  # pyright: ignore[reportPrivateUsage] -- the value resolver's annotation reference.
    _Source,  # pyright: ignore[reportPrivateUsage] -- the scoped value resolver's source record.
)


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._annotation_origins import AnnotationOrigins
    from sarj_python_lint.rules._enum_resolver import ResolvedClass


_MIN_MEMBERS: Final = 2
_IDENTIFIER_SLOT: Final = re.compile(r"(^|_)ids?$")
_PYDANTIC_FIELD: Final = frozenset({"pydantic.Field", "pydantic.fields.Field"})
_DATACLASS: Final = frozenset({"dataclasses.dataclass", "pydantic.dataclasses.dataclass"})
_NON_FIELDS: Final = frozenset({"typing.ClassVar", "typing_extensions.ClassVar", "dataclasses.KW_ONLY"})
_PATH: Final = "app/rooms.py"
_BAD: Final = """\
from dataclasses import dataclass
from typing import Literal

type RoomRole = Literal["origin", "answer"]


@dataclass(frozen=True)
class RoomMarker:
    attempt: str
    role: str


def report(attempt: str, outcome: str | None) -> None: ...


def mark(attempt: str, role: RoomRole) -> RoomMarker:
    return RoomMarker(attempt, role)


def close(attempt: str, outcome: Literal["kept", "dropped"] | None) -> None:
    report(attempt, outcome)
"""
_GOOD: Final = _BAD.replace("    role: str\n", "    role: RoomRole\n").replace(
    "outcome: str | None) -> None: ...", 'outcome: Literal["kept", "dropped"] | None) -> None: ...'
)


@dataclass(frozen=True, slots=True)
class _Domain:
    name: str | None
    members: frozenset[str]
    optional: bool
    private_to: Path | None


@dataclass(frozen=True, slots=True)
class _Received:
    argument: ast.expr
    slot: _Slot
    domain: _Domain


@dataclass(frozen=True, slots=True)
class _Default:
    value: ast.expr
    factory: bool = False


@dataclass(slots=True)
class _Evidence:
    slot: _Slot
    default: _Default | None
    members: set[str] = dataclass_field(default_factory=set)
    candidates: list[_Received] = dataclass_field(default_factory=list)


class _LiteralSources(_AnnotatedSources):
    def value_domain(self, value: ast.expr) -> _Domain | None:
        source = self._value(value, _MAX_DEPTH)
        return self._domain(source.reference, _MAX_DEPTH) if source is not None else None

    def default_domain(self, default: _Default) -> _Domain | None:
        if default.factory:
            return self._return_domain(default.value)
        match default.value:
            case ast.Call(func=callee):
                return self._return_domain(callee)
            case value:
                constant = _constant_domain(value)
                return constant if constant is not None else self.value_domain(value)

    def _return_domain(self, callee: ast.expr) -> _Domain | None:
        if isinstance(callee, ast.Lambda):
            return _constant_domain(callee.body)
        match self._call_definition(callee, _MAX_DEPTH):
            case owner, ast.FunctionDef(returns=ast.expr() as annotation):
                parsed = owner.annotation_semantics.parse(annotation)
                if isinstance(parsed, ast.Constant) and _is_none(parsed):
                    return _constant_domain(parsed)
                return self._domain(_Reference(owner, annotation), _MAX_DEPTH)
            case _:
                return None

    @override
    def _name_value(self, expression: ast.Name, at: ast.expr, remaining: int) -> _Source | None:
        owner = self.context
        provenance = owner.static_resource_provenance
        if expression.id not in provenance.external_bindings and isinstance(
            binding := provenance.runtime_binding(expression.id, at), ast.Name
        ):
            statement = owner.parents.get(binding)
            if (
                isinstance(statement, ast.AnnAssign)
                and provenance.scope(binding) in {owner.tree, provenance.scope(at)}
                and provenance.assignment_value(binding, at) is not None
            ):
                annotation = statement.annotation
                parsed = owner.annotation_semantics.parse(annotation)
                reference = _Reference(owner, annotation)
                if (
                    isinstance(parsed, ast.Subscript)
                    and (bindings := self._bindings(owner)) is not None
                    and bindings.origins.qualified(parsed.value, annotation)
                    in {
                        "typing.Final",
                        "typing_extensions.Final",
                    }
                ):
                    reference = _Reference(owner, parsed.slice, annotation)
                if self._domain(reference, remaining) is not None:
                    return _Source(reference)
        return super()._name_value(expression, at, remaining)

    def _domain(self, reference: _Reference, remaining: int) -> _Domain | None:
        owner, annotation, at = reference
        if remaining <= 0 or (node := owner.annotation_semantics.parse(annotation)) is None:
            return None
        if (members := union_members(node, owner.module_imports)) is not None:
            return self._union(_Reference(owner, node, at or annotation), members, remaining - 1)
        if isinstance(node, ast.Subscript) and owner.module_imports.resolves(
            node.value, sources=TYPING_SOURCES, symbol="Literal"
        ):
            literal = string_literal_members(node, minimum=1)
            return _Domain(None, literal, optional=False, private_to=owner.path) if literal is not None else None
        if isinstance(node, ast.Name):
            return self._named(_Reference(owner, node, at or annotation), node.id, remaining - 1)
        return None

    def _union(self, reference: _Reference, members: Sequence[ast.expr], remaining: int) -> _Domain | None:
        owner, _, at = reference
        present = [member for member in members if not _is_none(member)]
        parts = [self._domain(_Reference(owner, member, at), remaining) for member in present]
        found = [part for part in parts if part is not None]
        if not found or len(found) != len(parts):
            return None
        owners = {part.private_to for part in found}
        return _Domain(
            found[0].name if len(found) == 1 else None,
            frozenset[str]().union(*(part.members for part in found)),
            len(present) < len(members) or any(part.optional for part in found),
            owners.pop() if len(owners) == 1 else None,
        )

    def _named(self, reference: _Reference, name: str, remaining: int) -> _Domain | None:
        alias = self._alias(reference) or self._assigned_alias(reference)
        domain = self._domain(alias, remaining) if alias is not None else None
        if alias is None or domain is None:
            return None
        return _Domain(name, domain.members, domain.optional, alias.owner.path if name.startswith("_") else None)

    def _assigned_alias(self, reference: _Reference) -> _Reference | None:
        if (definition := self._definition(reference, annotation=True)) is None:
            return None
        owner, binding = definition
        statement = owner.parents.get(binding)
        match statement:
            case ast.Assign(targets=[target], value=ast.Subscript() as value) if (
                target is binding and owner.parents.get(statement) is owner.tree
            ):
                return _Reference(owner, value)
            case _:
                return None


@final
class NoErasedLiteralArgument(ProjectRule):
    id = "no-erased-literal-argument"
    code = "SARJ742"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Type a `str` field or parameter with the string `Literal` it receives instead of erasing it.",
        rationale=(
            "When a value typed with a string `Literal` (or a `Literal` alias) flows unchanged into a first-party "
            "field or parameter annotated `str`, the receiver forgets the closed set the caller already proved. "
            "Readers compare it against bare strings, its schema loses the allowed values, and any other producer "
            "can store text the `Literal` would reject. SARJ776 covers the same erasure for enums."
        ),
        remediation=(
            "Annotate the field or parameter with the `Literal` alias (move the alias to the receiver's module or a "
            "shared module when the receiver cannot import it). Keep `str` only for open text."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Checks the callables SARJ789 resolves: dataclass, Pydantic model, NamedTuple or TypedDict keyword "
                "arguments, a class with an undecorated `__init__`, an undecorated module-level function, and "
                "`self.method(...)` / `cls.method(...)` calls of a method defined in the enclosing class body."
            ),
            (
                "The receiving slot must be annotated exactly `str` or `str | None`, and its name must not denote "
                "open text or an identifier (message, detail, name, key, code, model, value, `*_id`, ...). A "
                "`Literal | None` value only "
                "counts for a `str | None` slot."
            ),
            (
                "The argument is a name, attribute or first-party call that resolves through parameters, locals, "
                "fields and return annotations to string `Literal` members (directly, through an alias, or a union "
                "of them) with at least two members in total. A conditional or `or` fallback counts when one branch's "
                "`Literal` holds every member of the other. A slot is reported only when every argument this module passes to it is "
                "such a value, a string constant or None. Tests and generated files are skipped."
            ),
        ),
        examples={
            "room-role-erased": RuleExample(
                title="A room role and an outcome are passed to `str` slots",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _BAD},
                focus_path=_PATH,
                expected_count=2,
                public=True,
            ),
            "room-role-kept": RuleExample(
                title="The receivers declare the `Literal` they receive",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _GOOD},
                focus_path=_PATH,
                expected_count=0,
                public=True,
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
        sources = _LiteralSources(context, _NominalBindings(context, tree))
        return [
            self._diagnostic(context, item)
            for item in _received(context, sources)
            if not context.suppressions.is_suppressed(item.argument.lineno, self.code)
        ]

    def _diagnostic(self, context: PythonFileContext, item: _Received) -> Diagnostic:
        domain = item.domain
        shown = domain.name if domain.name is not None else _literal_text(sorted(domain.members))
        return Diagnostic(
            path=context.path,
            line=item.argument.lineno,
            col=item.argument.col_offset + 1,
            code=self.code,
            severity=Severity.ERROR,
            message=(
                f"`{item.slot.owner}` parameter `{item.slot.name}` is `str` but receives `{shown}` here; "
                "annotate it with that Literal so the closed set survives."
            ),
        )


@dataclass(frozen=True, slots=True)
class _Binding:
    slot: _Slot
    value: ast.expr | None
    default: _Default | None = None


@dataclass(frozen=True, slots=True)
class _Signature:
    positional: tuple[str, ...]
    keywords: frozenset[str]
    slots: Mapping[str, _Slot]
    defaults: Mapping[str, _Default]

    def bind(self, call: ast.Call) -> Iterator[_Binding]:
        explicit: dict[str, ast.expr] = {}
        for name, value in zip(self.positional, call.args, strict=False):
            if isinstance(value, ast.Starred):
                break
            explicit[name] = value
        first_unbound = len(explicit)
        for keyword in call.keywords:
            if (name := keyword.arg) is not None and name in self.keywords:
                explicit.setdefault(name, keyword.value)

        for name, value in explicit.items():
            if (slot := self.slots.get(name)) is not None:
                yield _Binding(slot, value, self.defaults.get(name))
        for name in self._opaque_names(call, explicit, first_unbound):
            if (slot := self.slots.get(name)) is not None:
                yield _Binding(slot, None)

    def _opaque_names(self, call: ast.Call, explicit: Mapping[str, ast.expr], first_unbound: int) -> set[str]:
        names: set[str] = set()
        if any(keyword.arg is None for keyword in call.keywords):
            names.update(self.keywords.difference(explicit))
        if first_unbound < len(call.args) and isinstance(call.args[first_unbound], ast.Starred):
            for name in self.positional[first_unbound:]:
                if name in explicit:
                    break
                names.add(name)
        return names


class _LiteralReceiver(_ArgumentResolver):
    def __init__(self, context: PythonFileContext) -> None:
        super().__init__(context)
        self.signatures: dict[ast.AST, _Signature | None] = {}

    def bindings(self) -> Iterator[_Binding]:
        for call in self.local.context.nodes(ast.Call):
            if (signature := self._call_signature(call)) is not None:
                yield from signature.bind(call)

    def _call_signature(self, call: ast.Call) -> _Signature | None:
        callee = call.func
        if (method := _resolve_own_method(callee, self)) is not None:
            return self._signature((function := method.function), function.name, self.local, method.skip)
        if (model := self.runtime_reference(callee, self.local, callee)) is not None:
            declaration = model.node
            if declaration not in self.signatures:
                self.signatures[declaration] = self._constructor(model)
            return self.signatures[declaration]
        if (own := self._own_method(call)) is not None:
            return self._signature(own, own.name, self.local, 1)
        if (target := self._function(callee)) is not None:
            return self._signature(target.function, target.function.name, target.facts, 0)
        return None

    def _signature(
        self, function: ast.FunctionDef | ast.AsyncFunctionDef, owner: str, facts: AnnotationOrigins, skip: int
    ) -> _Signature | None:
        if function not in self.signatures:
            self.signatures[function] = _function_signature(function, owner, facts, skip)
        return self.signatures[function]

    def _constructor(self, model: ResolvedClass) -> _Signature | None:
        declaration, facts = model.node, model.facts
        if self.is_enum(model):
            return None
        if (init := _method(declaration, "__init__")) is not None:
            if init.decorator_list:
                return None
            return _function_signature(init, declaration.name, facts, 1)
        if not self._record(model, 0):
            return None
        fields = self._fields(model, 0)
        slots = {name: slot for name, slot in fields.items() if _receives_text(slot)}
        if not slots:
            return None
        defaults = {name: default for name, slot in slots.items() if (default := _field_default(slot)) is not None}
        return _Signature(_positional_fields(model), frozenset(fields), slots, defaults)


def _function_signature(
    function: ast.FunctionDef | ast.AsyncFunctionDef, owner: str, facts: AnnotationOrigins, skip: int
) -> _Signature | None:
    args = function.args
    positional_count = len(args.posonlyargs) + len(args.args)
    first = min(skip, positional_count)
    parameters = parameters_with_defaults(args)
    positional = tuple(parameter.arg for parameter, _ in parameters[first:positional_count])
    keywords = frozenset(parameter.arg for parameter, _ in parameters[max(first, len(args.posonlyargs)) :])
    slots: dict[str, _Slot] = {}
    defaults: dict[str, _Default] = {}
    for parameter, default in parameters[first:]:
        if parameter.annotation is None:
            continue
        name = parameter.arg
        slot = _Slot(owner, name, parameter.annotation, facts, function)
        if _receives_text(slot):
            slots[name] = slot
            if default is not None:
                defaults[name] = _Default(default)
    return _Signature(positional, keywords, slots, defaults) if slots else None


def _receives_text(slot: _Slot) -> bool:
    context = slot.facts.context
    return not (context.generated or is_test_path(context.path) or _IDENTIFIER_SLOT.search(slot.name)) and _plain_text(
        slot
    )


def _received(context: PythonFileContext, sources: _LiteralSources) -> Iterator[_Received]:
    resolver = _LiteralReceiver(context)
    evidence: dict[int, _Evidence] = {}
    blocked: set[int] = set()
    for binding in resolver.bindings():
        slot, argument = binding.slot, binding.value
        key = id(slot.annotation)
        if key in blocked:
            continue
        if argument is None or (domain := _argument_domain(argument, sources)) is None:
            blocked.add(key)
            continue
        if (group := evidence.get(key)) is None:
            group = evidence[key] = _Evidence(slot, binding.default)
        group.members.update(domain.members)
        if _can_recommend(argument, domain, slot, context.path):
            group.candidates.append(_Received(argument, slot, domain))

    providers = {context.path: sources}
    for key, group in evidence.items():
        if key not in blocked and group.candidates:
            yield from _compatible(group, providers)


def _argument_domain(argument: ast.expr, sources: _LiteralSources) -> _Domain | None:
    match argument:
        case ast.Name() | ast.Attribute() | ast.Call() | ast.Await():
            return sources.value_domain(argument)
        case ast.IfExp(body=left, orelse=right):
            return _covering_domain(_argument_domain(left, sources), _argument_domain(right, sources))
        case ast.BoolOp(op=ast.Or(), values=[left, right]):
            tested = _argument_domain(left, sources)
            return _covering_domain(
                replace(tested, optional=False) if tested is not None else None, _argument_domain(right, sources)
            )
        case _:
            return _constant_domain(argument)


def _covering_domain(left: _Domain | None, right: _Domain | None) -> _Domain | None:
    if left is None or right is None:
        return None
    wide, narrow = (left, right) if left.members >= right.members else (right, left)
    if not narrow.members <= wide.members:
        return None
    return replace(wide, optional=left.optional or right.optional)


def _constant_domain(value: ast.expr) -> _Domain | None:
    match value:
        case ast.Constant(value=str() as text):
            return _Domain(None, frozenset({text}), optional=False, private_to=None)
        case ast.Constant(value=None):
            return _Domain(None, frozenset(), optional=True, private_to=None)
        case _:
            return None


def _can_recommend(argument: ast.expr, domain: _Domain, slot: _Slot, caller: Path) -> bool:
    return (
        not isinstance(argument, ast.Constant)
        and len(domain.members) >= _MIN_MEMBERS
        and (not domain.optional or _optional_slot(slot))
        and (domain.private_to != caller or slot.facts.context.path == caller)
    )


def _compatible(group: _Evidence, providers: dict[Path, _LiteralSources]) -> Iterator[_Received]:
    required = group.members
    if group.default is not None:
        default = _default_domain(group.slot, group.default, providers)
        if default is None or (default.optional and not _optional_slot(group.slot)):
            return
        required.update(default.members)
    yield from (item for item in group.candidates if required <= item.domain.members)


def _default_domain(slot: _Slot, default: _Default, providers: dict[Path, _LiteralSources]) -> _Domain | None:
    owner = slot.facts.context
    if (sources := providers.get(owner.path)) is None:
        if owner.tree is None:
            return None
        sources = providers[owner.path] = _LiteralSources(owner, _NominalBindings(owner, owner.tree))
    return sources.default_domain(default)


def _field_default(slot: _Slot) -> _Default | None:
    facts = slot.facts
    match facts.context.parents.get(slot.annotation):
        case ast.AnnAssign(value=value):
            if (default := _assigned_field_default(value, facts)) is not None:
                return default
            return _annotated_field_default(slot)
        case _:
            return None


def _assigned_field_default(value: ast.expr | None, facts: AnnotationOrigins) -> _Default | None:
    match value:
        case ast.Call() if (origin := facts.qualified(value.func, value)) in _PYDANTIC_FIELD or (
            origin == "dataclasses.field"
        ):
            return _wrapped_field_default(value, origin)
        case ast.expr():
            return _Default(value)
        case _:
            return None


def _annotated_field_default(slot: _Slot) -> _Default | None:
    facts = slot.facts
    metadata: list[ast.expr] = []
    facts.context.annotation_semantics.transparent_members(slot.annotation, annotated_metadata=metadata)
    for expression in reversed(metadata):
        if (
            isinstance(expression, ast.Call)
            and (origin := facts.qualified(expression.func, slot.annotation)) in _PYDANTIC_FIELD
            and (default := _wrapped_field_default(expression, origin)) is not None
        ):
            return default
    return None


def _wrapped_field_default(wrapper: ast.Call, origin: str | None) -> _Default | None:
    keywords = {keyword.arg: keyword.value for keyword in wrapper.keywords}
    if None in keywords or any(isinstance(arg, ast.Starred) for arg in wrapper.args):
        return _Default(wrapper)
    if (factory := keywords.get("default_factory")) is not None and not _is_none(factory):
        return _Default(factory, factory=True)
    value = keywords.get("default")
    if origin in _PYDANTIC_FIELD:
        if wrapper.args:
            value = wrapper.args[0]
        if isinstance(value, ast.Constant) and value.value is Ellipsis:
            return None
    return _Default(value) if value is not None else None


@dataclass(frozen=True, slots=True)
class _Field:
    name: str
    origin: str | None
    value: ast.expr | None


def _declared_fields(model: ResolvedClass) -> Iterator[_Field]:
    facts = model.facts
    for statement in model.node.body:
        if isinstance(statement, ast.AnnAssign) and isinstance(statement.target, ast.Name):
            annotation = facts.context.annotation_semantics.parse(statement.annotation)
            origin = facts.qualified(_head(annotation), statement.annotation) if annotation is not None else None
            yield _Field(statement.target.id, origin, statement.value)


def _positional_fields(model: ResolvedClass) -> tuple[str, ...]:
    declaration, facts = model.node, model.facts
    if declaration.bases:
        if [facts.qualified(base, base) for base in declaration.bases] == ["typing.NamedTuple"]:
            return tuple(field.name for field in _declared_fields(model) if field.origin not in _NON_FIELDS)
        return ()
    for decorator in declaration.decorator_list:
        target = decorator.func if isinstance(decorator, ast.Call) else decorator
        if facts.qualified(target, target) in _DATACLASS:
            if _field_flag(decorator, "init", default=True) is True:
                return tuple(_dataclass_positionals(model, kw_only=_field_flag(decorator, "kw_only", default=False)))
            break
    return ()


def _dataclass_positionals(model: ResolvedClass, *, kw_only: bool | None) -> Iterator[str]:
    for field in _declared_fields(model):
        if field.origin == "dataclasses.KW_ONLY":
            kw_only = True
        if field.origin in _NON_FIELDS:
            continue
        if (is_positional := _dataclass_field_position(field.value, model.facts, kw_only=kw_only)) is None:
            break
        if is_positional:
            yield field.name


def _dataclass_field_position(value: ast.expr | None, facts: AnnotationOrigins, *, kw_only: bool | None) -> bool | None:
    if isinstance(value, ast.Call) and facts.qualified(value.func, value) == "dataclasses.field":
        if (init := _field_flag(value, "init", default=True)) is not True:
            return init
        kw_only = _field_flag(value, "kw_only", default=kw_only)
    return None if kw_only is None else not kw_only


def _field_flag(expression: ast.expr | None, key: str, *, default: bool | None) -> bool | None:
    if not isinstance(expression, ast.Call):
        return default
    for keyword in expression.keywords:
        if keyword.arg == key:
            match keyword.value:
                case ast.Constant(value=bool() as flag):
                    return flag
                case _:
                    return None
    return None if any(keyword.arg is None for keyword in expression.keywords) else default


def _head(annotation: ast.expr) -> ast.expr:
    return annotation.value if isinstance(annotation, ast.Subscript) else annotation


def _optional_slot(slot: _Slot) -> bool:
    members = slot.facts.context.annotation_semantics.transparent_members(slot.annotation)
    return any(_is_none(member) for member in members)


def _is_none(expression: ast.expr) -> bool:
    return isinstance(expression, ast.Constant) and expression.value is None


def _literal_text(members: Sequence[str]) -> str:
    return "Literal[" + ", ".join(repr(member) for member in members) + "]"
