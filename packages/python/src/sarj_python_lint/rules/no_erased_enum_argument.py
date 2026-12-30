import ast
from collections import defaultdict
from dataclasses import dataclass
from itertools import chain
from pathlib import Path
import re
import sys
from typing import TYPE_CHECKING, Final, final, override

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
from sarj_python_lint.rules._annotation_origins import AnnotationOrigins
from sarj_python_lint.rules._ast_index import children as child_nodes, walk as walk_ast
from sarj_python_lint.rules._ast_names import terminal_name
from sarj_python_lint.rules._enum_declarations import class_enum_members
from sarj_python_lint.rules._enum_resolver import MAX_DEPTH, ClassResolver, ResolvedClass
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules._project_index import ProjectIndexSet


if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping, Sequence

    from sarj_python_lint.rules._project_index import SourceUnit, SymbolRef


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
_SIGNATURE_DECORATORS: Final = frozenset(
    {
        "abc.abstractmethod",
        "typing.final",
        "typing.override",
        "typing_extensions.final",
        "typing_extensions.override",
    }
)
_CLASS_LEVEL: Final = ("staticmethod", "classmethod")
_DATACLASS: Final = frozenset({"dataclasses.dataclass", "pydantic.dataclasses.dataclass"})
_OPEN_PARAMETER: Final = re.compile(
    r"(^|_)(attr|attribute|body|code|content|description|detail|details|error_type|key|label|line|log|message|"
    r"model|model_id|msg|name|path|prefix|prompt|query|suffix|summary|tag|template|text|title|url|value)s?$"
)

_UUID_FACTORIES: Final = frozenset(f"uuid.{name}" for name in ("UUID", *(f"uuid{version}" for version in range(1, 9))))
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


@dataclass(frozen=True, slots=True)
class _Receiver:
    path: str
    line: int
    column: int
    name: str


@dataclass(frozen=True, slots=True)
class _CallSite:
    resolver: _ArgumentResolver
    call: ast.Call


@dataclass(frozen=True, slots=True)
class _Caller:
    resolver: _CallerResolver
    renamed: Mapping[str, str]


_FULL_CALLER_SCAN_THRESHOLD: Final = 32


@final
class _ProjectCalls:
    def __init__(self, project: ProjectIndexSet) -> None:
        self.project = project
        self._callers: Mapping[str, tuple[SourceUnit, ...]] | None = None
        self._callers_by_name: dict[str, tuple[SourceUnit, ...]] = {}
        self._scripts: Mapping[Path, SourceUnit] | None = None
        self._projects: Mapping[str, tuple[SourceUnit, ...]] | None = None
        self._callers_by_path: dict[Path, _Caller | None] = {}

    def sites(self, context: PythonFileContext, name: str) -> Iterator[_CallSite]:
        units = self._caller_units(name)
        local = self.project.unit(context.path)
        for unit in units:
            if unit is local or (caller := self.caller(unit, context)) is None:
                continue
            yield from (
                _CallSite(caller.resolver, call)
                for call in caller.resolver.local.context.nodes(ast.Call)
                if caller.renamed.get(callee := terminal_name(call.func) or "", callee) == name
            )

    def slot_sites(self, context: PythonFileContext, slot: _Slot) -> Iterator[_CallSite]:
        names = {slot.owner}
        if isinstance(slot.declaration, ast.ClassDef) and (unit := self.project.unit(slot.facts.context.path)):
            names.update(name for _, name in self.project.direct_subclasses(unit, slot.owner))
        for name in sorted(names):
            yield from self.sites(context, name)

    def stores_outside(self, context: PythonFileContext, slot: _Slot, enum: ResolvedClass) -> bool:
        if not isinstance(slot.declaration, ast.ClassDef):
            return False
        tokens = (slot.owner, f".{slot.name}", "=")
        return any(
            caller.resolver.stores_outside(slot, enum)
            for unit in self.project.source_units
            if not is_test_path(unit.path)
            and ProjectIndexSet.unit_may_contain_all(unit, tokens)
            and (caller := self.caller(unit, context)) is not None
        )

    def _caller_units(self, name: str) -> tuple[SourceUnit, ...]:
        if self._callers is not None:
            return self._callers.get(name, ())
        if (cached := self._callers_by_name.get(name)) is not None:
            return cached
        if len(self._callers_by_name) >= _FULL_CALLER_SCAN_THRESHOLD:
            self._callers = _units_calling(self.project.source_units)
            return self._callers.get(name, ())
        found = _units_calling_name(self.project.source_units, name)
        self._callers_by_name[name] = found
        return found

    def caller(self, unit: SourceUnit, context: PythonFileContext) -> _Caller | None:
        if unit.path not in self._callers_by_path:
            other = PythonFileContext(unit.path, unit.source, context.session)
            self._callers_by_path[unit.path] = (
                None
                if other.tree is None or other.generated or other.has_wildcard_import or other.dynamic_namespace
                else _Caller(_CallerResolver(other, self), _renamed(other.tree))
            )
        return self._callers_by_path[unit.path]

    def script(self, path: Path) -> SourceUnit | None:
        if self._scripts is None:
            units = self.project.source_units
            packages = {unit.path.parent for unit in units if unit.path.name == "__init__.py"}
            self._scripts = {unit.path.with_suffix(""): unit for unit in units if unit.path.parent not in packages}
        return self._scripts.get(path)

    def in_project(self, name: str) -> SourceUnit | None:
        if self._projects is None:
            projects: defaultdict[str, list[SourceUnit]] = defaultdict(list)
            for unit in self.project.source_units:
                if unit.module is not None:
                    projects[unit.module.partition(".")[2]].append(unit)
            for unit in self.project.source_units:
                projects.pop(unit.module or "", None)
            self._projects = {module: tuple(units) for module, units in projects.items()}
        match [unit for unit in self._projects.get(name, ()) if _project_directory(unit)]:
            case [unit]:
                return unit
            case _:
                return None


@final
class NoErasedEnumArgument(ProjectRule):
    id = "no-erased-enum-argument"
    code = "SARJ776"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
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
                "A receiver stays silent when any call in the project outside tests passes it a value outside the "
                "enum: a string literal or constant that is not a member value, an f-string, a concatenation, an open-text "
                "attribute such as `error.message`, a `str`-annotated parameter, local, `self` attribute or model "
                "field, `str(...)` of a new UUID or of a value annotated `UUID`, `int` or `float`, a local assigned one of these, or a member of a different enum. Calls of a direct subclass "
                "of the declaring record count for its fields, and so do plain assignments to the field in a file that names the "
                "record, and a string literal, even an empty one, as the receiver's own default. Typing a receiver shared with such callers with "
                "the enum would be wrong. Callers in a script directory without `__init__.py` may import the receiver from "
                "a sibling script (`from bundle import read_sources`). Imports also resolve into a project directory "
                "that holds both `pyproject.toml` and `__init__.py`, whose own name is not part of the import, unless a module with the imported name exists elsewhere."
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

    def __init__(self) -> None:
        self._calls: _ProjectCalls | None = None

    @override
    def prepare(self, indexes: ProjectIndexSet) -> None:
        super().prepare(indexes)
        self._calls = None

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
        project = self.project_indexes
        if project is not None and (self._calls is None or self._calls.project is not project):
            self._calls = _ProjectCalls(project)
        resolver = _ArgumentResolver(context) if self._calls is None else _ProjectResolver(context, self._calls)
        findings: list[Diagnostic] = []
        for call in context.nodes(ast.Call):
            for found in resolver.slots(call):
                argument, slot = found.value, found.slot
                enum = resolver.erased_enum(argument) if _plain_text(slot) else None
                if (
                    enum is None
                    or self._fed_outside(context, resolver, slot, enum)
                    or context.suppressions.is_suppressed(argument.lineno, self.code)
                ):
                    continue
                findings.append(
                    Diagnostic(
                        path=context.path,
                        line=argument.lineno,
                        col=argument.col_offset + 1,
                        code=self.code,
                        severity=Severity.ERROR,
                        message=(
                            f"`{slot.owner}` parameter `{slot.name}` is `str` but receives `{enum.node.name}` "
                            f"here; annotate it `{enum.node.name}` and pass the member so the closed set survives."
                        ),
                    )
                )
        return findings

    def _fed_outside(
        self, context: PythonFileContext, resolver: _ArgumentResolver, slot: _Slot, enum: ResolvedClass
    ) -> bool:
        if _outside_text(_default(slot), enum):
            return True
        receiver = _receiver(slot)
        local = (_CallSite(resolver, call) for call in context.nodes(ast.Call))
        project = () if self.project_indexes is None or self._calls is None else self._calls.slot_sites(context, slot)
        return any(
            found.slot.name == slot.name
            and _receiver(found.slot) == receiver
            and site.resolver.outside(found.value, enum)
            for site in chain(local, project)
            for found in site.resolver.slots(site.call)
        ) or (self._calls is not None and self._calls.stores_outside(context, slot, enum))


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

    def receiver_slots(self, call: ast.Call) -> Iterator[_Argument]:
        match call.func:
            case ast.Attribute(value=receiver, attr=name) if (owner := self._declared_model(receiver)) is not None and (
                method := _method(owner.node, name)
            ) is not None:
                if self._plain(method, owner):
                    arguments = method.args
                    positional = [*arguments.posonlyargs, *arguments.args][1:]
                    yield from _signature_slots(
                        call, positional, arguments.kwonlyargs, _Owner(method.name, owner.facts, method)
                    )
            case _:
                pass

    def outside(self, argument: ast.expr, enum: ResolvedClass, depth: int = 0) -> bool:
        if depth >= MAX_DEPTH:
            return False
        match argument:
            case ast.IfExp(body=body, orelse=orelse):
                return self.outside(body, enum, depth + 1) or self.outside(orelse, enum, depth + 1)
            case ast.Constant(value=str()):
                return _outside_text(argument, enum)
            case ast.JoinedStr() | ast.BinOp(op=ast.Add()):
                return True
            case ast.Attribute(attr=attr) if attr != "value" and _OPEN_PARAMETER.search(attr) is not None:
                return True
            case _:
                pass
        if (found := self.erased_enum(argument)) is not None:
            return self.qualified_name(found) != self.qualified_name(enum)
        if (value := self._assigned(argument)) is not None:
            return self.outside(value, enum, depth + 1)
        return (
            self._str_typed(argument)
            or self._stringified_scalar(argument)
            or _outside_text(self._constant(argument), enum)
        )

    def stores_outside(self, slot: _Slot, enum: ResolvedClass) -> bool:
        return any(
            isinstance(target, ast.Attribute)
            and target.attr == slot.name
            and self._may_hold(target.value, slot)
            and self.outside(statement.value, enum)
            for statement in self.local.context.nodes(ast.Assign)
            for target in statement.targets
        )

    def _may_hold(self, receiver: ast.expr, slot: _Slot) -> bool:
        if (model := self._declared_model(receiver)) is not None:
            field = self._fields(model, 0).get(slot.name)
            return field is not None and _receiver(field) == _receiver(slot)
        return any(
            isinstance(node, ast.Name) and node.id == slot.owner
            for origin in self._origins(receiver)
            for node in walk_ast(origin)
        )

    def _origins(self, receiver: ast.expr) -> Iterator[ast.expr]:
        match receiver:
            case ast.Name(id=name):
                binding = self.local.provenance.runtime_binding(name, receiver)
                if isinstance(binding, ast.arg) and binding.annotation is not None:
                    yield binding.annotation
                elif (value := self._assigned(receiver)) is not None:
                    yield value
            case ast.Attribute(value=ast.Name(id="self"), attr=attr):
                for statement in self.local.context.nodes(ast.Assign):
                    if any(isinstance(target, ast.Attribute) and target.attr == attr for target in statement.targets):
                        yield statement.value
            case _:
                pass

    def _constant(self, argument: ast.expr) -> ast.expr | None:
        if not isinstance(argument, ast.Name):
            return None
        match self.local.provenance.runtime_binding(argument.id, argument):
            case ast.Name() as binding:
                return _assigned_value(binding, self.local)
            case ast.alias() as binding:
                symbol = self._import_symbol(argument, binding, self.local)
            case _:
                return None
        for _ in range(MAX_DEPTH):
            if symbol is None or (facts := self._module(symbol.module)) is None:
                return None
            match facts.provenance.bindings.get(facts.context.tree, {}).get(symbol.name, ()):
                case [ast.Name() as binding]:
                    return _assigned_value(binding, facts)
                case [ast.alias() as binding]:
                    symbol = self._import_symbol(ast.Name(id=symbol.name, ctx=ast.Load()), binding, facts)
                case _:
                    return None
        return None

    def _stringified_scalar(self, argument: ast.expr) -> bool:
        match argument:
            case ast.Call(func=ast.Name() as function, args=[value], keywords=[]) if self.local.builtin(
                function, "str", argument
            ):
                pass
            case _:
                return False
        source = self._assigned(value) or value
        if isinstance(source, ast.Call):
            return self.local.qualified(source.func, source.func) in _UUID_FACTORIES
        return (declared := self.declared(source)) is not None and _scalar_annotation(*declared)

    def _assigned(self, argument: ast.expr) -> ast.expr | None:
        if not isinstance(argument, ast.Name):
            return None
        provenance = self.local.provenance
        binding = provenance.runtime_binding(argument.id, argument)
        if not isinstance(binding, ast.Name) or isinstance(self.local.context.parents.get(binding), ast.AnnAssign):
            return None
        return provenance.assignment_value(binding, argument)

    def _str_typed(self, argument: ast.expr) -> bool:
        return (declared := self.declared(argument)) is not None and _str_annotation(*declared)

    def declared(self, argument: ast.expr) -> tuple[ast.expr, AnnotationOrigins] | None:
        annotation: ast.expr | None = None
        facts = self.local
        match argument:
            case ast.Name(id=name):
                match self.local.provenance.runtime_binding(name, argument):
                    case ast.arg(annotation=ast.expr() as declared):
                        annotation = declared
                    case ast.Name() as binding if isinstance(
                        statement := self.local.context.parents.get(binding), ast.AnnAssign
                    ):
                        annotation = statement.annotation
                    case _:
                        pass
            case ast.Attribute(value=ast.Name(id=name) as receiver, attr=field) if (
                owner := self._receiver_class(name, receiver, decorated=True)
            ) is not None:
                annotation = _init_attribute(owner.node, field) or _class_field(owner.node, field)
            case ast.Attribute(value=receiver, attr=field) if (model := self._declared_model(receiver)) is not None:
                annotation, facts = _class_field(model.node, field), model.facts
            case _:
                pass
        return None if annotation is None else (annotation, facts)

    def _declared_model(self, receiver: ast.expr) -> ResolvedClass | None:
        if (model := self.value_type(receiver)) is not None or not isinstance(receiver, ast.Name):
            return model
        declared = self.declared(receiver)
        return None if declared is None else self._annotation_type(*declared)

    def _own_method(self, call: ast.Call) -> _Function | None:
        match call.func:
            case ast.Attribute(value=ast.Name(id="self") as receiver, attr=name) if (
                owner := self._receiver_class("self", receiver)
            ) is not None and _enclosing_class(owner.node, call, self.local):
                method = _method(owner.node, name)
                return (
                    method
                    if method is not None
                    and all(
                        self.local.qualified(decorator, decorator) in _SIGNATURE_DECORATORS
                        for decorator in method.decorator_list
                    )
                    else None
                )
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

    def _receiver_class(self, name: str, at: ast.expr, *, decorated: bool = False) -> ResolvedClass | None:
        binding = self.local.provenance.runtime_binding(name, at)
        if not isinstance(binding, ast.arg) or binding.annotation is not None:
            return None
        context = self.local.context
        arguments = context.parents.get(binding)
        function = context.parents.get(arguments) if arguments is not None else None
        owner = context.parents.get(function) if function is not None else None
        match function:
            case (
                ast.FunctionDef(args=ast.arguments(args=[first, *_]), decorator_list=decorators)
                | ast.AsyncFunctionDef(args=ast.arguments(args=[first, *_]), decorator_list=decorators)
            ) if (
                first is binding
                and isinstance(owner, ast.ClassDef)
                and (not decorators or (decorated and not any(self._class_level(item) for item in decorators)))
            ):
                return ResolvedClass(owner, self.local)
            case _:
                return None

    def _class_level(self, decorator: ast.expr) -> bool:
        return any(self.local.builtin(decorator, name, decorator) for name in _CLASS_LEVEL)


class _ProjectResolver(_ArgumentResolver):
    def __init__(self, context: PythonFileContext, calls: _ProjectCalls) -> None:
        super().__init__(context)
        self.calls = calls

    @override
    def _module(self, name: str) -> AnnotationOrigins | None:
        found = super()._module(name)
        if found is None and (unit := self._unit(name)) is not None:
            context = PythonFileContext(unit.path, unit.source, self.local.context.session)
            if context.tree is not None and not context.has_wildcard_import and not context.dynamic_namespace:
                found = self.modules[name] = AnnotationOrigins(context)
        return found

    def _unit(self, name: str) -> SourceUnit | None:
        return None if name.partition(".")[0] in sys.stdlib_module_names else self.calls.in_project(name)


@final
class _CallerResolver(_ProjectResolver):
    @override
    def _unit(self, name: str) -> SourceUnit | None:
        script = None if "." in name else self.calls.script(self.local.context.path.with_name(name))
        return script or super()._unit(name)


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


def _assigned_value(binding: ast.Name, facts: AnnotationOrigins) -> ast.expr | None:
    statement = facts.context.parents.get(binding)
    return statement.value if isinstance(statement, ast.Assign | ast.AnnAssign) else None


def _outside_text(value: ast.expr | None, enum: ResolvedClass) -> bool:
    match value:
        case ast.Constant(value=str() as text):
            members = _member_values(enum.node)
            return _TOKEN.fullmatch(text) is None if members is None else text not in members
        case _:
            return False


def _default(slot: _Slot) -> ast.expr | None:
    match slot.declaration:
        case ast.FunctionDef(args=arguments) | ast.AsyncFunctionDef(args=arguments):
            defaults = [
                *zip(reversed([*arguments.posonlyargs, *arguments.args]), reversed(arguments.defaults), strict=False),
                *zip(arguments.kwonlyargs, arguments.kw_defaults, strict=True),
            ]
            return next((default for parameter, default in defaults if parameter.annotation is slot.annotation), None)
        case ast.ClassDef(body=body):
            return next(
                (
                    statement.value
                    for statement in body
                    if isinstance(statement, ast.AnnAssign) and statement.annotation is slot.annotation
                ),
                None,
            )
        case _:
            return None


def _scalar_annotation(annotation: ast.expr, facts: AnnotationOrigins) -> bool:
    return any(
        facts.qualified(member, annotation) == "uuid.UUID"
        or (isinstance(member, ast.Name) and any(facts.builtin(member, name, annotation) for name in ("int", "float")))
        for member in facts.context.annotation_semantics.transparent_members(annotation)
    )


def _method(declaration: ast.ClassDef, name: str) -> _Function | None:
    found = [
        statement
        for statement in declaration.body
        if isinstance(statement, ast.FunctionDef | ast.AsyncFunctionDef) and statement.name == name
    ]
    if len(found) != 1 or _rebound_in_class_body(declaration.body, name, found[0]):
        return None
    return found[0]


def _rebound_in_class_body(body: Sequence[ast.stmt], name: str, original: _Function) -> bool:
    pending: list[ast.AST] = list(body)
    while pending:
        node = pending.pop()
        if node is original:
            continue
        if _binds_class_member(node, name):
            return True
        if not isinstance(
            node,
            ast.FunctionDef
            | ast.AsyncFunctionDef
            | ast.ClassDef
            | ast.Lambda
            | ast.ListComp
            | ast.SetComp
            | ast.DictComp
            | ast.GeneratorExp,
        ):
            pending.extend(child_nodes(node))
    return False


def _binds_class_member(node: ast.AST, name: str) -> bool:
    match node:
        case ast.FunctionDef(name=found) | ast.AsyncFunctionDef(name=found) | ast.ClassDef(name=found):
            return found == name
        case ast.Name(id=found, ctx=ast.Store() | ast.Del()):
            return found == name
        case ast.Import(names=aliases) | ast.ImportFrom(names=aliases):
            return any((alias.asname or alias.name.partition(".")[0]) == name for alias in aliases)
        case (
            ast.MatchAs(name=found)
            | ast.MatchStar(name=found)
            | ast.MatchMapping(rest=found)
            | ast.ExceptHandler(name=found)
        ):
            return found == name
        case _:
            return False


def _module_level(function: _Function, facts: AnnotationOrigins) -> bool:
    return isinstance(facts.context.parents.get(function), ast.Module) and not function.decorator_list


def _init_attribute(declaration: ast.ClassDef, field: str) -> ast.expr | None:
    if (init := _method(declaration, "__init__")) is None:
        return None
    parameters = {
        parameter.arg: parameter.annotation
        for parameter in [*init.args.posonlyargs, *init.args.args, *init.args.kwonlyargs]
    }
    found: list[ast.expr | None] = []
    for statement in walk_ast(init):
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


def _receiver(slot: _Slot) -> _Receiver:
    declaration = slot.declaration
    line, column = (declaration.lineno, declaration.col_offset) if isinstance(declaration, ast.stmt) else (0, 0)
    return _Receiver(str(slot.facts.context.path.resolve()), line, column, slot.name)


def _units_calling(units: Iterable[SourceUnit]) -> Mapping[str, tuple[SourceUnit, ...]]:
    found: dict[str, list[SourceUnit]] = {}
    for unit in units:
        if is_test_path(unit.path) or not ProjectIndexSet.unit_may_contain_all(unit, ("(",)) or unit.tree is None:
            continue
        renamed = _renamed(unit.tree)
        names = {
            renamed.get(callee, callee)
            for node in walk_ast(unit.tree)
            if isinstance(node, ast.Call) and (callee := terminal_name(node.func)) is not None
        }
        for name in names:
            found.setdefault(name, []).append(unit)
    return {name: tuple(callers) for name, callers in found.items()}


def _units_calling_name(units: Iterable[SourceUnit], target: str) -> tuple[SourceUnit, ...]:
    pattern = re.compile(rf"\b{re.escape(target)}\b") if target.isascii() else None
    bytes_pattern = re.compile(rf"\b{re.escape(target)}\b".encode("ascii")) if target.isascii() else None
    found: list[SourceUnit] = []
    tokens = (target, "(")
    for unit in units:
        if is_test_path(unit.path) or not ProjectIndexSet.unit_may_contain_all(unit, tokens):
            continue
        matches_target = (
            bytes_pattern is None
            or pattern is None
            or ProjectIndexSet.unit_may_match_regex(unit, bytes_pattern, pattern)
        )
        if not matches_target or unit.tree is None:
            continue
        renamed = _renamed(unit.tree)
        if any(
            renamed.get(callee, callee) == target
            for node in walk_ast(unit.tree)
            if isinstance(node, ast.Call) and (callee := terminal_name(node.func)) is not None
        ):
            found.append(unit)
    return tuple(found)


def _project_directory(unit: SourceUnit) -> bool:
    depth = (unit.module or "").count(".") + (unit.path.name == "__init__.py")
    return (unit.path.parents[depth - 1] / "pyproject.toml").is_file()


def _renamed(tree: ast.Module) -> Mapping[str, str]:
    return {
        alias.asname: alias.name
        for node in walk_ast(tree)
        if isinstance(node, ast.ImportFrom)
        for alias in node.names
        if alias.asname is not None
    }


def _member_values(declaration: ast.ClassDef) -> frozenset[str] | None:
    values: set[str] = set()
    for statement in declaration.body:
        match statement:
            case ast.Assign(targets=[ast.Name(id=name)]) if name.startswith("_"):
                pass
            case ast.Assign(targets=[ast.Name()], value=ast.Constant(value=str() as value)):
                values.add(value)
            case ast.Assign(targets=[ast.Name(id=name)], value=ast.Call(func=func, args=[], keywords=[])) if (
                terminal_name(func) == "auto"
            ):
                values.add(name.lower())
            case ast.Assign():
                return None
            case _:
                pass
    return frozenset(values)


def _class_field(declaration: ast.ClassDef, field: str) -> ast.expr | None:
    found = [
        statement.annotation
        for statement in declaration.body
        if isinstance(statement, ast.AnnAssign)
        and isinstance(statement.target, ast.Name)
        and statement.target.id == field
    ]
    return found[0] if len(found) == 1 else None
