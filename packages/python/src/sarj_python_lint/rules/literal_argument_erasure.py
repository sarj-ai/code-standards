import ast
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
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
from sarj_python_lint.rules._imports import TYPING_SOURCES
from sarj_python_lint.rules._literal_domains import string_literal_members
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules.no_erased_enum_argument import (
    _Argument,  # pyright: ignore[reportPrivateUsage] -- same resolved argument record.
    _ArgumentResolver,  # pyright: ignore[reportPrivateUsage] -- reuse the first-party call slot resolver.
    _plain_text,  # pyright: ignore[reportPrivateUsage] -- same exact-`str` slot test and open-text names.
    _Slot,  # pyright: ignore[reportPrivateUsage] -- same slot record.
)
from sarj_python_lint.rules.no_erased_nominal_argument import (
    _slots,  # pyright: ignore[reportPrivateUsage] -- same slots, including own-class method calls.
)
from sarj_python_lint.rules.no_nominal_rebrand import (
    _NominalBindings,  # pyright: ignore[reportPrivateUsage] -- the shared value resolver needs the scoped bindings.
)
from sarj_python_lint.rules.no_optional_nominal_rewrap import (
    _MAX_DEPTH,  # pyright: ignore[reportPrivateUsage] -- same resolution depth as the shared resolver.
    _AnnotatedSources,  # pyright: ignore[reportPrivateUsage] -- reuse the first-party value resolver.
    _Reference,  # pyright: ignore[reportPrivateUsage] -- the value resolver's annotation reference.
)


if TYPE_CHECKING:
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext


_MIN_MEMBERS: Final = 2
_IDENTIFIER_SLOT: Final = re.compile(r"(^|_)ids?$")
_DATACLASS: Final = frozenset({"dataclasses.dataclass", "pydantic.dataclasses.dataclass"})
_NON_FIELDS: Final = frozenset({"typing.ClassVar", "dataclasses.KW_ONLY", "dataclasses.InitVar"})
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
    domain: _Domain | None


class _LiteralSources(_AnnotatedSources):
    def value_domain(self, value: ast.expr) -> _Domain | None:
        source = self._value(value, _MAX_DEPTH)
        if source is None or source.returned:
            return None
        return self._domain(source.reference, _MAX_DEPTH)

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
                "The argument is a name or attribute that resolves through parameters, locals and first-party "
                "fields to string `Literal` members (directly, through an alias, or a union of them) with at least "
                "two members in total. A slot is reported only when every argument this module passes to it is "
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
        findings: list[Diagnostic] = []
        for received in _received(context, sources).values():
            if any(item.domain is None for item in received):
                continue
            findings.extend(
                self._diagnostic(context, item)
                for item in received
                if item.domain is not None
                and len(item.domain.members) >= _MIN_MEMBERS
                and not context.suppressions.is_suppressed(item.argument.lineno, self.code)
            )
        return findings

    def _diagnostic(self, context: PythonFileContext, item: _Received) -> Diagnostic:
        domain = item.domain
        members = sorted(domain.members) if domain is not None else []
        shown = domain.name if domain is not None and domain.name is not None else _literal_text(members)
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


def _received(context: PythonFileContext, sources: _LiteralSources) -> dict[int, list[_Received]]:
    resolver = _ArgumentResolver(context)
    received: defaultdict[int, list[_Received]] = defaultdict(list)
    for call in context.nodes(ast.Call):
        for found in (*_slots(call, resolver), *_positional_fields(call, resolver)):
            argument, slot = found.value, found.slot
            if (
                slot.facts.context.generated
                or is_test_path(slot.facts.context.path)
                or _IDENTIFIER_SLOT.search(slot.name)
                or not _plain_text(slot)
            ):
                continue
            item = _item(argument, slot, sources)
            if item is not None:
                received[id(slot.annotation)].append(item)
    return received


def _positional_fields(call: ast.Call, resolver: _ArgumentResolver) -> list[_Argument]:
    if not call.args or (model := resolver.runtime_reference(call.func, resolver.local, call.func)) is None:
        return []
    declaration, facts = model.node, model.facts
    dataclass = any(
        facts.qualified(target, target) in _DATACLASS
        for decorator in declaration.decorator_list
        for target in [decorator.func if isinstance(decorator, ast.Call) else decorator]
    )
    named_tuple = [facts.qualified(base, base) for base in declaration.bases] == ["typing.NamedTuple"]
    if not (dataclass and not declaration.bases) and not named_tuple:
        return []
    fields = [
        (statement.target.id, statement.annotation)
        for statement in declaration.body
        if isinstance(statement, ast.AnnAssign)
        and isinstance(statement.target, ast.Name)
        and facts.qualified(_head(statement.annotation), statement.annotation) not in _NON_FIELDS
    ]
    if any(isinstance(value, ast.Starred) for value in call.args) or len(call.args) > len(fields):
        return []
    return [
        _Argument(value, _Slot(declaration.name, name, annotation, facts, declaration))
        for value, (name, annotation) in zip(call.args, fields, strict=False)
    ]


def _head(annotation: ast.expr) -> ast.expr:
    return annotation.value if isinstance(annotation, ast.Subscript) else annotation


def _item(argument: ast.expr, slot: _Slot, sources: _LiteralSources) -> _Received | None:
    match argument:
        case ast.Constant(value=str() | None):
            return None
        case ast.Name() | ast.Attribute():
            domain = sources.value_domain(argument)
        case _:
            domain = None
    if domain is not None and domain.optional and not _optional_slot(slot):
        return None
    caller = sources.context.path
    if domain is not None and domain.private_to == caller and slot.facts.context.path != caller:
        return None
    return _Received(argument, slot, domain)


def _optional_slot(slot: _Slot) -> bool:
    members = slot.facts.context.annotation_semantics.transparent_members(slot.annotation)
    return any(_is_none(member) for member in members)


def _is_none(expression: ast.expr) -> bool:
    return isinstance(expression, ast.Constant) and expression.value is None


def _literal_text(members: Sequence[str]) -> str:
    return "Literal[" + ", ".join(repr(member) for member in members) + "]"
