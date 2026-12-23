import ast
from collections import Counter
from collections.abc import Sequence
from typing import TYPE_CHECKING, Final, NamedTuple, final, override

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
from sarj_python_lint.rules._ast_names import empty_literal_iterable, is_none, self_field
from sarj_python_lint.rules._paths import is_test_path


if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping, Set as AbstractSet

    from sarj_python_lint._file_context import PythonFileContext


_EMPTY_FACTORIES: Final = frozenset({"dict", "frozenset", "list", "set", "tuple"})
_SCALAR_PLACEHOLDERS: Final = frozenset({0, ""})

_MATCH = """\
from livekit.agents import tts
from pydantic import BaseModel


class VoiceChain(tts.FallbackAdapter):
    voices: tuple[tts.TTS, ...] = ()
    primary_name: str = ""

    @classmethod
    def create(cls, primary: tts.TTS, backup: tts.TTS) -> "VoiceChain":
        chain = cls([primary, backup])
        chain.voices = (primary, backup)
        chain.primary_name = primary.label
        return chain


class Shutdown:
    def __init__(self) -> None:
        self._deadline = 0.0
        self._task: object | None = None

    def start(self, now: float, task: object) -> None:
        if self._task is None:
            self._deadline = now + 10
            self._task = task


class Session(BaseModel):
    member: Member
    delegate: Member | None = None
    delegate_roles: tuple[Role, ...] = ()

    @property
    def acting_roles(self) -> tuple[Role, ...]:
        return self.delegate_roles if self.delegate else self.member.roles
"""

_NO_MATCH = """\
from dataclasses import dataclass

from livekit.agents import tts
from pydantic import BaseModel, ConfigDict


class VoiceChain(tts.FallbackAdapter):
    def __init__(self, primary: tts.TTS, backup: tts.TTS) -> None:
        super().__init__([primary, backup])
        self.voices = (primary, backup)
        self.primary_name = primary.label


@dataclass(frozen=True, slots=True)
class _Stopping:
    deadline: float
    task: object


class Shutdown:
    def __init__(self) -> None:
        self._stopping: _Stopping | None = None

    def start(self, now: float, task: object) -> None:
        if self._stopping is None:
            self._stopping = _Stopping(deadline=now + 10, task=task)


class Delegation(BaseModel):
    model_config = ConfigDict(frozen=True)

    member: Member
    roles: tuple[Role, ...]


class Session(BaseModel):
    member: Member
    delegation: Delegation | None = None

    @property
    def acting_roles(self) -> tuple[Role, ...]:
        return self.delegation.roles if self.delegation else self.member.roles
"""


class _Finding(NamedTuple):
    node: ast.stmt
    message: str


class _Write(NamedTuple):
    statement: ast.stmt
    name: str


class _Fill(NamedTuple):
    name: str
    value: ast.expr


class _Default(NamedTuple):
    name: str
    value: ast.expr | None


class _Built(NamedTuple):
    variable: str
    cls: ast.ClassDef


class _Guard(NamedTuple):
    slot: str
    inner: frozenset[int]


type _Function = ast.FunctionDef | ast.AsyncFunctionDef


@final
class NoPlaceholderFieldDefault(Rule):
    id = "no-placeholder-field-default"
    code = "SARJ622"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Set a field when its object or state is built instead of holding a placeholder until then.",
        rationale=(
            "A field that defaults to `None`, `''`, `0`, `-1` or an empty collection only so a factory can fill it "
            "after `cls(...)`, so a later branch can fill it together with a sibling slot, or because it means "
            "something only while a nullable sibling is set, makes the half-built "
            "object a valid value. Readers then guard the placeholder (`self.streams or ()`, `if chain.voices:`) "
            "or read a meaningless `0.0` deadline, and a direct construction silently skips the fill."
        ),
        remediation=(
            "Take the values in `__init__` (calling `super().__init__` for a library base class) so every instance "
            "is complete, or move a field that only exists once a sibling slot is filled into that slot's value, "
            "for example a frozen dataclass holding both."
        ),
        category=RuleCategory.ARCHITECTURE,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Factory fills: a `v = cls(...)` in a method of the class, or `v = C(...)` for a class declared in the "
                "same file, directly followed by a run of `v.field = value` statements for a field annotated in "
                "the class body with no value, or set in the class body or once at the top level of `__init__`, to `None`, "
                "`''`, `0`, `-1`, an empty literal collection or an empty "
                "`dict()`/`list()`/`set()`/`tuple()`/`frozenset()`. A fill that assigns `None`, the same literal as "
                "the default, or a factory parameter that has a default or admits `None`, passed through "
                "unchanged, is not reported. Neither is a value that uses the new object, such as "
                "`v.task = create_task(v.run())`."
            ),
            (
                "Sibling fills: a field set to `''`, `0`, `0.0` or `-1` in `__init__` and assigned outside `__init__` "
                "only inside `if self.slot is None:` blocks that also assign `self.slot`, where `self.slot` starts as "
                "`None` and is never reset to `None`. Augmented assignments disqualify the field."
            ),
            (
                "Guarded companions: a class-body field with a placeholder default that no method assigns, read in "
                "the class's methods only in the body of an `if self.slot:` or `if self.slot is not None:` statement "
                "or conditional expression, for one sibling field `slot` annotated as nullable. A read in a test, an "
                "`else` branch, a boolean operation or a nested condition leaves the field unreported."
            ),
            "Tests and generated files are skipped.",
        ),
        examples={
            "placeholder-fields": RuleExample(
                scenario="placeholder-field-default",
                title=(
                    "A factory fills placeholder fields after construction, a deadline waits for its task, "
                    "and roles are read only while a delegate is set"
                ),
                outcome=ExampleOutcome.MATCH,
                files={"app/voices.py": _MATCH},
                focus_path="app/voices.py",
                expected_count=3,
                public=True,
            ),
            "fields-set-when-built": RuleExample(
                scenario="placeholder-field-default",
                title="The constructor takes the values, and the deadline and the roles live in the slot's value",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/voices.py": _NO_MATCH},
                focus_path="app/voices.py",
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
        classes = {node.name: node for node in context.nodes(ast.ClassDef)}
        findings = [
            *_factory_fills(context.tree, classes),
            *_sibling_fills(classes.values()),
            *_guarded_companions(classes.values()),
        ]
        return sorted(
            (
                Diagnostic(
                    context.path,
                    finding.node.lineno,
                    finding.node.col_offset + 1,
                    self.code,
                    finding.message,
                    severity=Severity.ERROR,
                )
                for finding in findings
                if not context.suppressions.is_suppressed(finding.node.lineno, self.code)
            ),
            key=lambda item: (item.line, item.col),
        )


def _factory_fills(tree: ast.Module, classes: Mapping[str, ast.ClassDef]) -> Iterator[_Finding]:
    for function in _functions(tree):
        owner = next((cls for cls in classes.values() if function in cls.body), None)
        optional = _optional_parameters(function)
        for block in _blocks(function):
            for index, statement in enumerate(block):
                if (built := _construction(statement, owner, classes)) is not None and (
                    names := _filled_placeholders(built, block[index + 1 :], optional)
                ):
                    yield _Finding(
                        statement,
                        f"`{built.cls.name}` starts with placeholder defaults for {names}, filled in only after "
                        "construction, so an instance made any other way keeps them. Take these values in "
                        "`__init__` instead.",
                    )


def _functions(tree: ast.Module) -> Iterator[_Function]:
    for node in walk_ast(tree):
        match node:
            case ast.FunctionDef() | ast.AsyncFunctionDef():
                yield node
            case _:
                continue


def _filled_placeholders(built: _Built, following: Sequence[ast.stmt], optional: frozenset[str]) -> str:
    declared = dict([*_placeholder_fields(built.cls), *_init_placeholders(built.cls)])
    filled = [
        fill.name
        for fill in _attribute_fills(following, built.variable)
        if fill.name in declared
        and _is_fill(fill.value, declared[fill.name], optional)
        and not _mentions(fill.value, built.variable)
    ]
    return ", ".join(f"`{name}`" for name in dict.fromkeys(filled))


def _sibling_fills(classes: Iterable[ast.ClassDef]) -> Iterator[_Finding]:
    for cls in classes:
        if (init := next((item for item in _methods(cls) if item.name == "__init__"), None)) is not None:
            yield from _class_sibling_fills(init, [item for item in _methods(cls) if item is not init])


def _class_sibling_fills(init: _Function, methods: Sequence[_Function]) -> Iterator[_Finding]:
    writes = [write for method in methods for write in _self_writes(method.body)]
    guards = [guard for method in methods for guard in _none_guards(method)]
    initial = {write.name: write.statement for write in _self_writes(init.body)}
    for name, declaration in initial.items():
        if (slot := _placeholder_slot(name, declaration, initial, writes, guards)) is not None:
            yield _Finding(
                declaration,
                f"`{name}` holds a placeholder until `{slot}` is filled and is only set together with it. "
                f"Store it in `{slot}`'s value instead.",
            )


def _guarded_companions(classes: Iterable[ast.ClassDef]) -> Iterator[_Finding]:
    for cls in classes:
        methods = list(_methods(cls))
        written = {write.name for method in methods for write in _self_writes(method.body)}
        nullable = _nullable_fields(cls)
        for name, item in _unwritten_placeholders(cls, written):
            if (slot := _read_only_under(name, methods, nullable - {name})) is not None:
                yield _Finding(
                    item,
                    f"`{name}` is read only while `{slot}` is set, so its default is a placeholder that a "
                    f"construction can leave beside a set `{slot}` or fill without it. Hold both in one "
                    f"optional value, for example a frozen model with both fields as `{slot}`.",
                )


def _nullable_fields(cls: ast.ClassDef) -> set[str]:
    return {
        item.target.id
        for item in cls.body
        if isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name) and _mentions_none(item.annotation)
    }


def _unwritten_placeholders(cls: ast.ClassDef, written: AbstractSet[str]) -> Iterator[tuple[str, ast.stmt]]:
    for item in cls.body:
        match item:
            case ast.AnnAssign(target=ast.Name(id=name), annotation=annotation, value=value) if (
                value is not None and name not in written and not _is_class_var(annotation) and _is_placeholder(value)
            ):
                yield name, item
            case _:
                continue


def _read_only_under(name: str, methods: Sequence[_Function], nullable: set[str]) -> str | None:
    slots: set[str | None] = set()
    for method in methods:
        parents = {child: node for node in walk_ast(method) for child in child_nodes(node)}
        slots.update(_guard_slot(read, parents, nullable) for read in walk_ast(method) if self_field(read) == name)
    return slots.pop() if len(slots) == 1 else None


def _guard_slot(read: ast.AST, parents: Mapping[ast.AST, ast.AST], nullable: set[str]) -> str | None:
    child, parent = read, parents.get(read)
    while parent is not None:
        match parent:
            case ast.IfExp(test=test, body=body) if child is body:
                return _presence_slot(test, nullable)
            case ast.If(test=test, body=body) if child in body:
                return _presence_slot(test, nullable)
            case ast.IfExp() | ast.If() | ast.BoolOp() | ast.Lambda():
                return None
            case _:
                child, parent = parent, parents.get(parent)
    return None


def _presence_slot(test: ast.expr, nullable: AbstractSet[str]) -> str | None:
    match test:
        case ast.Compare(left=left, ops=[ast.IsNot()], comparators=[ast.Constant(value=None)]):
            slot = self_field(left)
        case _:
            slot = self_field(test)
    return slot if slot in nullable else None


def _methods(cls: ast.ClassDef) -> Iterator[_Function]:
    for item in cls.body:
        match item:
            case ast.FunctionDef() | ast.AsyncFunctionDef():
                yield item
            case _:
                continue


def _placeholder_slot(
    name: str,
    declaration: ast.stmt,
    initial: Mapping[str, ast.stmt],
    writes: Sequence[_Write],
    guards: Sequence[_Guard],
) -> str | None:
    value = _assigned_value(declaration)
    sites = [write.statement for write in writes if write.name == name]
    if value is None or not _is_scalar_placeholder(value) or not sites or _augmented(sites):
        return None
    slots = {_enclosing_slot(site, guards) for site in sites}
    slot = slots.pop() if len(slots) == 1 else None
    if slot is None or slot not in initial or not is_none(_assigned_value(initial[slot])):
        return None
    reset = any(write.name == slot and is_none(_assigned_value(write.statement)) for write in writes)
    return None if reset else slot


def _augmented(sites: Sequence[ast.stmt]) -> bool:
    return any(isinstance(site, ast.AugAssign) for site in sites)


def _enclosing_slot(site: ast.stmt, guards: Sequence[_Guard]) -> str | None:
    return next((guard.slot for guard in guards if id(site) in guard.inner), None)


def _none_guards(method: _Function) -> Iterator[_Guard]:
    for node in walk_ast(method):
        match node:
            case ast.If(
                test=ast.Compare(left=left, ops=[ast.Is()], comparators=[ast.Constant(value=None)]), body=body
            ) if (slot := self_field(left)) is not None and any(write.name == slot for write in _self_writes(body)):
                inner = frozenset(id(child) for statement in body for child in walk_ast(statement))
                yield _Guard(slot, inner)
            case _:
                continue


def _optional_parameters(function: _Function) -> frozenset[str]:
    arguments = function.args
    positional = [*arguments.posonlyargs, *arguments.args]
    defaults: list[ast.expr | None] = [None] * (len(positional) - len(arguments.defaults)) + list(arguments.defaults)
    pairs = [*zip(positional, defaults, strict=True), *zip(arguments.kwonlyargs, arguments.kw_defaults, strict=True)]
    return frozenset(
        argument.arg
        for argument, default in pairs
        if default is not None or (argument.annotation is not None and _mentions_none(argument.annotation))
    )


def _mentions_none(annotation: ast.expr) -> bool:
    return any(isinstance(node, ast.Constant) and node.value is None for node in walk_ast(annotation))


def _blocks(function: _Function) -> Iterator[list[ast.stmt]]:
    for node in walk_ast(function):
        match node:
            case (
                ast.If(body=body, orelse=orelse)
                | ast.For(body=body, orelse=orelse)
                | ast.While(body=body, orelse=orelse)
            ):
                yield body
                yield orelse
            case ast.Try(body=body, orelse=orelse, finalbody=final):
                yield from (body, orelse, final)
            case ast.FunctionDef(body=body) | ast.AsyncFunctionDef(body=body) | ast.With(body=body):
                yield body
            case ast.AsyncWith(body=body) | ast.AsyncFor(body=body) | ast.ExceptHandler(body=body):
                yield body
            case _:
                continue


def _construction(
    statement: ast.stmt, owner: ast.ClassDef | None, classes: Mapping[str, ast.ClassDef]
) -> _Built | None:
    match statement:
        case ast.Assign(targets=[ast.Name(id=variable)], value=ast.Call(func=ast.Name(id="cls"))) if owner is not None:
            return _Built(variable, owner)
        case ast.Assign(targets=[ast.Name(id=variable)], value=ast.Call(func=ast.Name(id=callee))) if (
            cls := classes.get(callee)
        ) is not None:
            return _Built(variable, cls)
        case _:
            return None


def _placeholder_fields(cls: ast.ClassDef) -> Iterator[_Default]:
    for item in cls.body:
        match item:
            case ast.AnnAssign(target=ast.Name(id=name), annotation=annotation, value=value) if not _is_class_var(
                annotation
            ) and (value is None or _is_placeholder(value)):
                yield _Default(name, value)
            case _:
                continue


def _init_placeholders(cls: ast.ClassDef) -> Iterator[_Default]:
    for init in (method for method in _methods(cls) if method.name == "__init__"):
        stores = Counter(
            self_field(node)
            for node in walk_ast(init)
            if isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Store)
        )
        for write in _self_writes(init.body):
            value = _assigned_value(write.statement)
            if (
                stores[write.name] == 1
                and write.statement in init.body
                and not isinstance(write.statement, ast.AugAssign)
                and value is not None
                and _is_placeholder(value)
            ):
                yield _Default(write.name, value)


def _is_class_var(annotation: ast.expr) -> bool:
    match annotation:
        case (
            ast.Subscript(value=ast.Name(id="ClassVar" | "Final") | ast.Attribute(attr="ClassVar" | "Final"))
            | ast.Name(id="ClassVar" | "Final")
            | ast.Attribute(attr="ClassVar" | "Final")
        ):
            return True
        case _:
            return False


def _is_placeholder(value: ast.expr) -> bool:
    match value:
        case ast.Call(func=ast.Name(id=name), args=[], keywords=[]):
            return name in _EMPTY_FACTORIES
        case _:
            return is_none(value) or _is_scalar_placeholder(value) or empty_literal_iterable(value)


def _is_scalar_placeholder(value: ast.expr) -> bool:
    match value:
        case ast.Constant(value=bool()):
            return False
        case ast.Constant(value=int() | float() | str() as constant):
            return constant in _SCALAR_PLACEHOLDERS
        case ast.UnaryOp(op=ast.USub(), operand=ast.Constant(value=int() | float() as constant)):
            return constant == 1
        case _:
            return False


def _attribute_fills(statements: Sequence[ast.stmt], variable: str) -> Iterator[_Fill]:
    for statement in statements:
        match statement:
            case ast.Assign(targets=[ast.Attribute(value=ast.Name(id=name), attr=attr)], value=value) if (
                name == variable
            ):
                yield _Fill(attr, value)
            case _:
                return


def _is_fill(value: ast.expr, default: ast.expr | None, optional: frozenset[str]) -> bool:
    match value:
        case ast.Constant(value=None):
            return False
        case ast.Name(id=name) if name in optional:
            return False
        case _:
            return default is None or ast.dump(value) != ast.dump(default)


def _mentions(value: ast.expr, variable: str) -> bool:
    return any(isinstance(node, ast.Name) and node.id == variable for node in walk_ast(value))


def _self_writes(body: Sequence[ast.stmt]) -> Iterator[_Write]:
    for statement in body:
        for node in walk_ast(statement):
            match node:
                case ast.Assign(targets=targets):
                    yield from (_Write(node, name) for target in targets if (name := self_field(target)) is not None)
                case ast.AnnAssign(target=target) | ast.AugAssign(target=target) if (
                    name := self_field(target)
                ) is not None:
                    yield _Write(node, name)
                case _:
                    continue


def _assigned_value(statement: ast.stmt) -> ast.expr | None:
    match statement:
        case ast.Assign(value=value) | ast.AugAssign(value=value) | ast.AnnAssign(value=value):
            return value
        case _:
            return None
