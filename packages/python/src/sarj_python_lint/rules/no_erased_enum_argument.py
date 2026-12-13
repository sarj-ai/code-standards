import ast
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
from sarj_python_lint.rules._enum_declarations import class_enum_members
from sarj_python_lint.rules._enum_resolver import MAX_DEPTH, ClassResolver, ResolvedClass
from sarj_python_lint.rules._paths import is_test_path


if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._annotation_origins import AnnotationOrigins
    from sarj_python_lint.rules._project_index import SymbolRef


type _Function = ast.FunctionDef | ast.AsyncFunctionDef

_RECORD_BASES: Final = frozenset(
    {
        "pydantic.BaseModel",
        "pydantic.main.BaseModel",
        "typing.NamedTuple",
        "typing.TypedDict",
        "typing_extensions.NamedTuple",
        "typing_extensions.TypedDict",
    }
)
_MIN_MEMBERS: Final = 2
_SIGNATURE_DECORATORS: Final = frozenset({"abc.abstractmethod", "typing.override", "typing_extensions.override"})
_DATACLASS: Final = frozenset({"dataclasses.dataclass", "pydantic.dataclasses.dataclass"})
_OPEN_PARAMETER: Final = re.compile(
    r"(^|_)(attr|attribute|body|code|content|description|detail|details|error_type|key|label|line|log|message|"
    r"model|model_id|msg|name|path|prefix|prompt|query|suffix|summary|tag|template|text|title|url|value)s?$"
)

_TOKEN: Final = re.compile(r"[A-Za-z][A-Za-z0-9_]*")

_PATH = "app/jobs.py"
_BAD = """\
from enum import StrEnum

from pydantic import BaseModel


class JobKind(StrEnum):
    IMPORT = "import"
    EXPORT = "export"


class Job(BaseModel):
    id: str
    kind: JobKind


class JobView(BaseModel):
    id: str
    kind: str


class JobPending(Exception):
    def __init__(self, kind: str | None) -> None:
        super().__init__(kind)
        self.kind = kind


def view(job: Job) -> JobView:
    return JobView(id=job.id, kind=job.kind.value)


def refuse(job: Job | None) -> None:
    raise JobPending(str(job.kind) if job else None)
"""
_GOOD = """\
from enum import StrEnum

from pydantic import BaseModel


class JobKind(StrEnum):
    IMPORT = "import"
    EXPORT = "export"


class Job(BaseModel):
    id: str
    kind: JobKind
    title: str


class JobView(BaseModel):
    id: str
    kind: JobKind
    title: str


class JobPending(Exception):
    def __init__(self, kind: JobKind | None) -> None:
        super().__init__(kind)
        self.kind = kind


def view(job: Job) -> JobView:
    return JobView(id=job.id, kind=job.kind, title=job.title)


def refuse(job: Job | None) -> None:
    raise JobPending(job.kind if job else None)
"""


@dataclass(frozen=True, slots=True)
class _Owner:
    name: str
    facts: AnnotationOrigins
    declaration: ast.AST


@dataclass(frozen=True, slots=True)
class _Callee:
    function: _Function
    facts: AnnotationOrigins


@dataclass(frozen=True, slots=True)
class _Slot:
    owner: str
    name: str
    annotation: ast.expr
    facts: AnnotationOrigins
    declaration: ast.AST


@dataclass(frozen=True, slots=True)
class _Argument:
    value: ast.expr
    slot: _Slot


@final
class NoErasedEnumArgument(ProjectRule):
    id = "no-erased-enum-argument"
    code = "SARJ776"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Type a `str` field or parameter with the enum it receives instead of erasing the enum to text.",
        rationale=(
            "When a first-party model field, constructor or function parameter is annotated `str` but a caller "
            "fills it from a typed enum (`status.value`, `str(status)` or the member itself), the receiver forgets "
            "a closed set the caller already proved. Its JSON schema and readers lose the allowed values, and any "
            "other producer can store text the enum would reject."
        ),
        remediation=(
            "Annotate the field or parameter with the enum (or `Enum | None`) and pass the member unchanged. "
            "Keep `str` only for open text such as messages, names and keys."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Checks calls of source-resolved first-party callables: a dataclass, Pydantic model, NamedTuple or "
                "TypedDict (keyword arguments), a class with an undecorated `__init__`, an undecorated "
                "module-level function, local or imported, or an undecorated method called as `self.method(...)` "
                "inside its own class. Other method calls on instances are out of scope."
            ),
            (
                "A receiver stays silent when another call in the same module passes it text: an f-string, a "
                "concatenation, a string that is not an identifier-like token, an open-text attribute such as "
                "`error.message`, or a `str`-annotated parameter."
            ),
            (
                "The receiving field or parameter must be annotated exactly `str` or `str | None`; parameter names "
                "that denote open text or cross-source identifiers (message, detail, name, key, code, error_type, "
                "model, value, ...) are skipped."
            ),
            (
                "The argument must be `x.value`, `str(x)` or `x` (or a conditional whose non-None branches all "
                "erase the same enum) where x resolves to a string enum of at least two members through a member reference, an annotated parameter or local, a model "
                "field, a `self` attribute set from an annotated `__init__` parameter, an annotated method result "
                "or a `match` class pattern. Tests and generated files are skipped."
            ),
        ),
        examples={
            "job-kind-erased": RuleExample(
                title="A job's kind is copied into `str` slots as text",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _BAD},
                focus_path=_PATH,
                expected_count=2,
                public=True,
            ),
            "job-kind-kept": RuleExample(
                title="The receivers declare the job kind enum; the title stays text",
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
            context.tree is None
            or context.generated
            or context.has_wildcard_import
            or context.dynamic_namespace
            or is_test_path(context.path)
        ):
            return []
        resolver = _ArgumentResolver(context)
        findings: list[Diagnostic] = []
        for call in context.nodes(ast.Call):
            for found in resolver.slots(call):
                argument, slot = found.value, found.slot
                enum = resolver.erased_enum(argument) if _plain_text(slot) else None
                if (
                    enum is None
                    or resolver.fed_text(call, slot)
                    or context.suppressions.is_suppressed(argument.lineno, self.code)
                ):
                    continue
                findings.append(
                    Diagnostic(
                        path=context.path,
                        line=argument.lineno,
                        col=argument.col_offset + 1,
                        code=self.code,
                        severity=Severity.WARNING,
                        message=(
                            f"`{slot.owner}` parameter `{slot.name}` is `str` but receives `{enum.node.name}` "
                            f"here; annotate it `{enum.node.name}` and pass the member so the closed set survives."
                        ),
                    )
                )
        return findings


@final
class _ArgumentResolver(ClassResolver):
    def slots(self, call: ast.Call) -> Iterator[_Argument]:
        callee = call.func
        if (model := self.runtime_reference(callee, self.local, callee)) is not None:
            yield from self._class_slots(call, model)
            return
        if (method := self._own_method(call)) is not None:
            arguments = method.args
            positional = [*arguments.posonlyargs, *arguments.args][1:]
            yield from _signature_slots(call, positional, arguments.kwonlyargs, _Owner(method.name, self.local, method))
            return
        if (target := self._function(callee)) is not None:
            function, facts = target.function, target.facts
            arguments = function.args
            positional = [*arguments.posonlyargs, *arguments.args]
            yield from _signature_slots(call, positional, arguments.kwonlyargs, _Owner(function.name, facts, function))

    def fed_text(self, call: ast.Call, slot: _Slot) -> bool:
        for other in self.local.context.nodes(ast.Call):
            if other is call:
                continue
            for found in self.slots(other):
                if (
                    found.slot.declaration is slot.declaration
                    and found.slot.name == slot.name
                    and self._text(found.value)
                ):
                    return True
        return False

    def _text(self, argument: ast.expr) -> bool:
        match argument:
            case ast.JoinedStr() | ast.BinOp(op=ast.Add()):
                return True
            case ast.Constant(value=str() as value):
                return _TOKEN.fullmatch(value) is None
            case ast.Attribute(attr=attr) if attr != "value":
                return _OPEN_PARAMETER.search(attr) is not None
            case ast.Name(id=name):
                binding = self.local.provenance.runtime_binding(name, argument)
                return (
                    isinstance(binding, ast.arg)
                    and binding.annotation is not None
                    and self.erased_enum(argument) is None
                    and _str_annotation(binding.annotation, self.local)
                )
            case ast.IfExp(body=body, orelse=orelse):
                return self._text(body) or self._text(orelse)
            case _:
                return False

    def _own_method(self, call: ast.Call) -> _Function | None:
        match call.func:
            case ast.Attribute(value=ast.Name(id="self") as receiver, attr=name) if (
                owner := self._receiver_class("self", receiver)
            ) is not None and _enclosing_class(owner.node, call, self.local):
                method = _method(owner.node, name)
                return method if method is not None and not method.decorator_list else None
            case _:
                return None

    def _class_slots(self, call: ast.Call, model: ResolvedClass) -> Iterator[_Argument]:
        if self.is_enum(model):
            return
        init = _method(model.node, "__init__")
        if init is not None:
            if not init.decorator_list:
                arguments = init.args
                positional = [*arguments.posonlyargs, *arguments.args][1:]
                yield from _signature_slots(
                    call, positional, arguments.kwonlyargs, _Owner(model.node.name, model.facts, init)
                )
            return
        if not self._record(model, 0):
            return
        fields = self._fields(model, 0)
        for keyword in call.keywords:
            if keyword.arg is not None and (field := fields.get(keyword.arg)) is not None:
                yield _Argument(keyword.value, field)

    def _record(self, model: ResolvedClass, depth: int) -> bool:
        if depth >= MAX_DEPTH:
            return False
        facts = model.facts
        for decorator in model.node.decorator_list:
            target = decorator.func if isinstance(decorator, ast.Call) else decorator
            if facts.qualified(target, target) in _DATACLASS:
                return True
        for base in model.node.bases:
            if facts.qualified(base, base) in _RECORD_BASES:
                return True
            parent = self.reference(base, facts, base)
            if parent is not None and self._record(parent, depth + 1):
                return True
        return False

    def _fields(self, model: ResolvedClass, depth: int) -> dict[str, _Slot]:
        fields: dict[str, _Slot] = {}
        if depth >= MAX_DEPTH:
            return fields
        for base in model.node.bases:
            parent = self.reference(base, model.facts, base)
            if parent is not None:
                fields.update(self._fields(parent, depth + 1))
        for statement in model.node.body:
            if isinstance(statement, ast.AnnAssign) and isinstance(statement.target, ast.Name):
                name = statement.target.id
                fields[name] = _Slot(model.node.name, name, statement.annotation, model.facts, model.node)
        return fields

    def _function(self, callee: ast.expr) -> _Callee | None:
        if not isinstance(callee, ast.Name | ast.Attribute):
            return None
        root = callee
        while isinstance(root, ast.Attribute):
            root = root.value
        provenance = self.local.provenance
        if not isinstance(root, ast.Name) or root.id in provenance.mutated | provenance.external_bindings:
            return None
        match provenance.runtime_binding(root.id, callee):
            case ast.FunctionDef() | ast.AsyncFunctionDef() as function if root is callee:
                return _Callee(function, self.local) if _module_level(function, self.local) else None
            case ast.alias() as binding:
                return self._imported_function(self._import_symbol(callee, binding, self.local))
            case _:
                return None

    def _imported_function(self, symbol: SymbolRef | None) -> _Callee | None:
        for _ in range(MAX_DEPTH):
            if (
                symbol is None
                or (facts := self._module(symbol.module)) is None
                or symbol.name in facts.provenance.mutated | facts.provenance.external_bindings
            ):
                return None
            match facts.provenance.bindings.get(facts.context.tree, {}).get(symbol.name, ()):
                case [ast.FunctionDef() | ast.AsyncFunctionDef() as function]:
                    return _Callee(function, facts)
                case [ast.alias() as binding]:
                    symbol = self._import_symbol(ast.Name(id=symbol.name, ctx=ast.Load()), binding, facts)
                case _:
                    return None
        return None

    def erased_enum(self, argument: ast.expr, depth: int = 0) -> ResolvedClass | None:
        if depth >= MAX_DEPTH:
            return None
        match argument:
            case ast.IfExp(body=body, orelse=orelse):
                branches = [
                    self.erased_enum(branch, depth + 1)
                    for branch in (body, orelse)
                    if not (isinstance(branch, ast.Constant) and branch.value is None)
                ]
                first = branches[0] if branches else None
                same = first is not None and all(found is not None and found.node is first.node for found in branches)
                return first if same else None
            case ast.Call(func=ast.Name() as function, args=[value], keywords=[]) if self.local.builtin(
                function, "str", argument
            ):
                return self._string_enum(value)
            case ast.Attribute(value=value, attr="value") if (found := self._string_enum(value)) is not None:
                return found
            case _:
                return self._string_enum(argument)

    def _string_enum(self, node: ast.expr) -> ResolvedClass | None:
        model = self.value_type(node)
        if model is None or not self.is_enum(model) or len(class_enum_members(model.node)) < _MIN_MEMBERS:
            return None
        return model if self._string_valued(model, 0) else None

    def _string_valued(self, model: ResolvedClass, depth: int) -> bool:
        facts = model.facts
        bases = model.node.bases
        if depth >= MAX_DEPTH or not bases:
            return False
        qualified = [facts.qualified(base, base) for base in bases]
        if "enum.StrEnum" in qualified or any(facts.builtin(base, "str", base) for base in bases):
            return True
        if qualified == ["enum.Enum"]:
            return _string_members(model.node)
        parent = self.reference(bases[0], facts, bases[0]) if len(bases) == 1 else None
        return parent is not None and self._string_valued(parent, depth + 1)

    @override
    def value_type(self, node: ast.expr, *, depth: int = 0) -> ResolvedClass | None:
        if depth >= MAX_DEPTH:
            return None
        match node:
            case ast.Await(value=value):
                return self.value_type(value, depth=depth + 1)
            case ast.Call(func=ast.Attribute(value=receiver, attr=method)):
                owner = self.value_type(receiver, depth=depth + 1)
                function = _method(owner.node, method) if owner is not None else None
                if owner is None or function is None or function.returns is None or not self._plain(function, owner):
                    return super().value_type(node, depth=depth)
                return self._annotation_type(function.returns, owner.facts)
            case ast.Name(id=name) if (
                model := self._receiver_class(name, node) or self._matched_class(node)
            ) is not None:
                return model
            case ast.Attribute(value=ast.Name(id=name) as receiver, attr=field) if (
                model := self._receiver_class(name, receiver)
            ) is not None and (assigned := _init_attribute(model.node, field)) is not None:
                return self._annotation_type(assigned, model.facts)
            case _:
                return super().value_type(node, depth=depth)

    def _plain(self, function: _Function, owner: ResolvedClass) -> bool:
        return all(
            owner.facts.qualified(decorator, decorator) in _SIGNATURE_DECORATORS
            for decorator in function.decorator_list
        )

    def _matched_class(self, node: ast.Name) -> ResolvedClass | None:
        context = self.local.context
        current: ast.AST = node
        while (parent := context.parents.get(current)) is not None:
            match parent, context.parents.get(parent):
                case ast.match_case(pattern=ast.MatchClass(cls=cls)), ast.Match(subject=ast.Name(id=subject)) if (
                    subject == node.id and current is not parent.pattern
                ):
                    return self.runtime_reference(cls, self.local, cls)
                case ((ast.FunctionDef() | ast.AsyncFunctionDef() | ast.Lambda() | ast.ClassDef()), _):
                    return None
                case _:
                    current = parent
        return None

    def _receiver_class(self, name: str, at: ast.expr) -> ResolvedClass | None:
        binding = self.local.provenance.runtime_binding(name, at)
        if not isinstance(binding, ast.arg) or binding.annotation is not None:
            return None
        context = self.local.context
        arguments = context.parents.get(binding)
        function = context.parents.get(arguments) if arguments is not None else None
        owner = context.parents.get(function) if function is not None else None
        match function:
            case (
                ast.FunctionDef(args=ast.arguments(args=[first, *_]), decorator_list=[])
                | ast.AsyncFunctionDef(args=ast.arguments(args=[first, *_]), decorator_list=[])
            ) if first is binding and isinstance(owner, ast.ClassDef):
                return ResolvedClass(owner, self.local)
            case _:
                return None


def _signature_slots(
    call: ast.Call, positional: Sequence[ast.arg], keyword_only: Sequence[ast.arg], owner: _Owner
) -> Iterator[_Argument]:
    named = {parameter.arg: parameter for parameter in [*positional, *keyword_only]}
    for index, value in enumerate(call.args):
        if isinstance(value, ast.Starred) or index >= len(positional):
            break
        if (slot := _slot(positional[index], owner)) is not None:
            yield _Argument(value, slot)
    for keyword in call.keywords:
        parameter = named.get(keyword.arg) if keyword.arg is not None else None
        if parameter is not None and (slot := _slot(parameter, owner)) is not None:
            yield _Argument(keyword.value, slot)


def _slot(parameter: ast.arg, owner: _Owner) -> _Slot | None:
    if parameter.annotation is None:
        return None
    return _Slot(owner.name, parameter.arg, parameter.annotation, owner.facts, owner.declaration)


def _plain_text(slot: _Slot) -> bool:
    return _OPEN_PARAMETER.search(slot.name) is None and _str_annotation(slot.annotation, slot.facts)


def _str_annotation(annotation: ast.expr, facts: AnnotationOrigins) -> bool:
    members = [
        member
        for member in facts.context.annotation_semantics.transparent_members(annotation)
        if not (isinstance(member, ast.Constant) and member.value is None)
    ]
    match members:
        case [ast.Name() as member]:
            return facts.builtin(member, "str", annotation)
        case _:
            return False


def _method(declaration: ast.ClassDef, name: str) -> _Function | None:
    found = [
        statement
        for statement in declaration.body
        if isinstance(statement, ast.FunctionDef | ast.AsyncFunctionDef) and statement.name == name
    ]
    return found[0] if len(found) == 1 else None


def _module_level(function: _Function, facts: AnnotationOrigins) -> bool:
    return isinstance(facts.context.parents.get(function), ast.Module) and not function.decorator_list


def _init_attribute(declaration: ast.ClassDef, field: str) -> ast.expr | None:
    if (init := _method(declaration, "__init__")) is None:
        return None
    parameters = {parameter.arg: parameter.annotation for parameter in [*init.args.args, *init.args.kwonlyargs]}
    found: list[ast.expr | None] = []
    for statement in ast.walk(init):
        match statement:
            case ast.AnnAssign(target=ast.Attribute(value=ast.Name(id="self"), attr=attr), annotation=annotation) if (
                attr == field
            ):
                found.append(annotation)
            case ast.Assign(
                targets=[ast.Attribute(value=ast.Name(id="self"), attr=attr)], value=ast.Name(id=source)
            ) if attr == field:
                found.append(parameters.get(source))
            case ast.Assign(targets=targets) if any(
                isinstance(target, ast.Attribute) and target.attr == field for target in targets
            ):
                found.append(None)
            case _:
                pass
    return found[0] if len(found) == 1 else None


def _enclosing_class(declaration: ast.ClassDef, node: ast.AST, facts: AnnotationOrigins) -> bool:
    current = facts.context.parents.get(node)
    while current is not None and not isinstance(current, ast.ClassDef):
        current = facts.context.parents.get(current)
    return current is declaration


def _string_members(declaration: ast.ClassDef) -> bool:
    values = [
        statement.value
        for statement in declaration.body
        if isinstance(statement, ast.Assign)
        and not any(isinstance(target, ast.Name) and target.id.startswith("_") for target in statement.targets)
    ]
    return bool(values) and all(isinstance(value, ast.Constant) and isinstance(value.value, str) for value in values)
