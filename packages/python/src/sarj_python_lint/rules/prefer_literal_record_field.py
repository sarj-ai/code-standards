import ast
from dataclasses import dataclass
from functools import cached_property
from itertools import chain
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
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._ast_names import parameters_with_defaults, terminal_name
from sarj_python_lint.rules._enum_resolver import MAX_DEPTH, ResolvedClass
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules._project_index import ProjectIndexSet
from sarj_python_lint.rules._resource_provenance import in_annotation_slot
from sarj_python_lint.rules.literal_argument_erasure import (
    _LiteralReceiver,  # pyright: ignore[reportPrivateUsage] -- same record constructor signatures as SARJ742.
)
from sarj_python_lint.rules.no_erased_enum_argument import (
    _SIGNATURE_DECORATORS,  # pyright: ignore[reportPrivateUsage] -- same decorators that leave a signature alone.
    _ArgumentResolver,  # pyright: ignore[reportPrivateUsage] -- same first-party call resolver as SARJ776.
    _ProjectCalls,  # pyright: ignore[reportPrivateUsage] -- same project call-site index as SARJ776.
)


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._annotation_origins import AnnotationOrigins
    from sarj_python_lint.rules.literal_argument_erasure import (
        _Signature,  # pyright: ignore[reportPrivateUsage] -- the shared signature record.
    )
    from sarj_python_lint.rules.no_erased_enum_argument import (
        _Slot,  # pyright: ignore[reportPrivateUsage] -- the shared slot record.
    )


_MIN_VALUES: Final = 2
_MAX_VALUES: Final = 8
_TOKEN: Final = re.compile(r"[a-z][a-z0-9]*(?:_[a-z0-9]+)*")
_NAMING_FIELD: Final = re.compile(
    r"(^|_)(column|comment|field|metric|package|param|parameter|parent|selector|table|tool)s?$"
)
_RECORD_DECORATORS: Final = frozenset(
    {"dataclasses.dataclass", "pydantic.dataclasses.dataclass", "typing.final", "typing_extensions.final"}
)
_OPEN_BASES: Final = frozenset({"typing.TypedDict", "typing_extensions.TypedDict"})
_COPIERS: Final = frozenset({"_replace", "model_copy", "replace"})
_REQUEST_DEFAULTS: Final = frozenset({"Body", "Cookie", "Depends", "File", "Form", "Header", "Path", "Query"})
_ROUTE_REGISTRAR: Final = "add_api_route"
_METHOD_DECORATORS: Final = ("classmethod", "staticmethod")
_PLAIN_DECORATORS: Final = _SIGNATURE_DECORATORS | {"contextlib.asynccontextmanager", "contextlib.contextmanager"}
_PATH: Final = "app/calls.py"
_BAD: Final = """\
from dataclasses import dataclass


@dataclass(frozen=True)
class CallFailure:
    reason: str
    message: str


def refuse(*, reachable: bool, detail: str) -> CallFailure:
    if not reachable:
        return CallFailure(reason="unreachable", message=detail)
    return CallFailure(reason="rejected", message=detail)
"""
_GOOD: Final = _BAD.replace(
    "from dataclasses import dataclass\n",
    'from dataclasses import dataclass\nfrom typing import Literal\n\ntype FailureReason = Literal["unreachable", "rejected"]\n',
).replace("reason: str", "reason: FailureReason")


@dataclass(frozen=True, slots=True)
class _Construction:
    resolver: _ArgumentResolver
    call: ast.Call


@dataclass(frozen=True, slots=True)
class _ClosedField:
    slot: _Slot
    values: frozenset[str]


@final
class PreferLiteralRecordField(ProjectRule):
    id = "prefer-literal-record-field"
    code = "SARJ850"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Declare the closed set of strings a record field takes instead of `str`.",
        rationale=(
            "When every constructor call in the project passes a record field one of a few fixed words, the field is a "
            "state, but `str` hides which states exist. A reader has to search for the constructors, a misspelled "
            "comparison type-checks, and a new state reaches no reader that has to handle it."
        ),
        remediation=(
            "Declare a named `Literal` alias or a `StrEnum` with those values and annotate the field with it. Keep `str` "
            "when the field really holds open text."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Checks fields annotated exactly `str` or `str | None` that a module-level dataclass, Pydantic model or "
                "NamedTuple declares itself. Names that denote open text, an identifier or a column, parameter, table or "
                "tool (message, name, code, `*_id`, `*_field`, ...) are skipped."
            ),
            (
                "Every constructor call outside tests must resolve and pass a string constant, a conditional of them or "
                "a local assigned only those; with the default they form two to eight lowercase words. A value typed "
                "with a `Literal` belongs to SARJ742."
            ),
            (
                "Stays silent when the record can be filled another way: a subclass, `Record.model_validate`, the class "
                "passed as a value, a parameter of a decorated function, of one passed to `add_api_route`, with "
                "`Annotated` metadata or with a default such as `Query()`, or a field of "
                "another record for which one of these holds; a class that rebuilds itself through `cls` or `type(self)`, "
                "or that a decorator or a base class using `cls` can register."
            ),
            (
                "Also stays silent when any module outside tests names the field in `replace(...)`, `_replace(...)` or "
                "`model_copy(...)` beside only fields of this record, or, unless the record is frozen, assigns an attribute "
                "of that name anything but None. An open `model_copy(update=changes)` in a module that never names the "
                "record is not seen, nor are `setattr`, Pydantic's old `.copy(update=...)` and a decorator called by hand "
                "(`router.post('/')(handler)`)."
            ),
            (
                "Words held in a module constant (`Row(origin=_TYPED)`) and records built mostly at module level "
                "(`LIMITS = (Limit('memory'), Limit('cpu'))`) are not reported."
            ),
        ),
        examples={
            "failure-reason-open": RuleExample(
                title="A failure reason is always one of two words",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _BAD},
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "failure-reason-closed": RuleExample(
                title="The record declares the two reasons; the message stays text",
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
        self._records: _Records | None = None

    @override
    def prepare(self, indexes: ProjectIndexSet) -> None:
        super().prepare(indexes)
        self._records = None

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (tree := context.tree) is None or (project := self.project_indexes) is None:
            return []
        if self._records is None or self._records.calls.project is not project:
            self._records = _Records(_ProjectCalls(project))
        receiver = _LiteralReceiver(context)
        return [
            self._diagnostic(context, found.slot, found.values)
            for node in tree.body
            if isinstance(node, ast.ClassDef)
            for found in self._records.closed_fields(receiver, node)
        ]

    def _diagnostic(self, context: PythonFileContext, slot: _Slot, values: frozenset[str]) -> Diagnostic:
        shown = ", ".join(repr(value) for value in sorted(values))
        statement = context.parents.get(slot.annotation)
        at = statement if isinstance(statement, ast.stmt) else slot.annotation
        return Diagnostic(
            path=context.path,
            line=at.lineno,
            col=at.col_offset + 1,
            code=self.code,
            severity=Severity.WARNING,
            message=(
                f"`{slot.owner}.{slot.name}` is `str`, but every constructor call outside tests passes one of {shown}; "
                "declare a named `Literal` alias or `StrEnum` with these values and annotate the field with it."
            ),
        )


@final
class _Records:
    def __init__(self, calls: _ProjectCalls) -> None:
        self.calls = calls

    def closed_fields(self, receiver: _LiteralReceiver, node: ast.ClassDef) -> Iterator[_ClosedField]:
        context = receiver.local.context
        local = [
            _Construction(receiver, call) for call in context.nodes(ast.Call) if terminal_name(call.func) == node.name
        ]
        if (
            _registered_or_rebuilt(receiver, ResolvedClass(node, receiver.local), MAX_DEPTH)
            or (signature := _record_signature(receiver, node)) is None
            or (built := _constructions(local, context)) is None
            or not (
                slots := [slot for slot in _state_slots(signature, node) if _words(signature, slot, built) is not None]
            )
        ):
            return
        elsewhere = [_Construction(site.resolver, site.call) for site in self.calls.sites(context, node.name)]
        if (imported := _constructions(elsewhere, context)) is None:
            return
        built += imported
        if 2 * sum(_in_function(site) for site in built) < len(built):
            return
        frozen = _frozen(node, receiver.local)
        for slot in slots:
            if (
                (values := _words(signature, slot, built)) is not None
                and len(values) >= _MIN_VALUES
                and not self._filled_elsewhere(context, node.name)
                and not self._written(slot.name, signature, frozen=frozen)
            ):
                yield _ClosedField(slot, values)

    def _written(self, field: str, record: _Signature, *, frozen: bool) -> bool:
        word = rf"\b{re.escape(field)}\b"
        text, raw = re.compile(word), re.compile(word.encode())
        return any(
            _copies(tree, field, record) or (not frozen and _assigns(tree, field))
            for unit in self.calls.project.source_units
            if not is_test_path(unit.path)
            and ProjectIndexSet.unit_may_match_regex(unit, raw, text)
            and (tree := unit.tree_without_keeping_it()) is not None
        )

    def _filled_elsewhere(self, context: PythonFileContext, record: str) -> bool:
        seen: set[str] = set()
        pending = [record]
        while pending:
            if (name := pending.pop()) in seen:
                continue
            seen.add(name)
            for user in self._users(context, name):
                if user is None or any(None in _copied(call) for call in user.context.nodes(ast.Call)):
                    return True
                for reference in _references(user, name):
                    if (holder := _holder(reference, user, name, self._endpoints)) is None:
                        return True
                    pending.append(holder)
        return False

    @cached_property
    def _endpoints(self) -> frozenset[str | None]:
        return frozenset(
            name
            for unit in self.calls.project.source_units
            if not is_test_path(unit.path)
            and ProjectIndexSet.unit_may_contain_all(unit, (_ROUTE_REGISTRAR,))
            and (tree := unit.tree_without_keeping_it()) is not None
            for name in _routed(tree)
        )

    def _users(self, context: PythonFileContext, name: str) -> Iterator[AnnotationOrigins | None]:
        text = re.compile(rf"\b{re.escape(name)}\b")
        raw = re.compile(rf"\b{re.escape(name)}\b".encode())
        for unit in self.calls.project.source_units:
            if is_test_path(unit.path) or not ProjectIndexSet.unit_may_match_regex(unit, raw, text):
                continue
            if (caller := self.calls.caller(unit, context)) is not None:
                yield caller.resolver.local
            elif unit.tree is not None and any(
                isinstance(node, ast.Name | ast.Attribute) and terminal_name(node) == name
                for node in walk_ast(unit.tree)
            ):
                yield None


def _record_signature(receiver: _LiteralReceiver, node: ast.ClassDef) -> _Signature | None:
    facts = receiver.local
    if any(facts.qualified(base, base) in _OPEN_BASES for base in node.bases):
        return None
    return receiver._constructor(ResolvedClass(node, facts))  # ruff: ignore[private-member-access] # pyright: ignore[reportPrivateUsage] -- the shared signature.


def _registered_or_rebuilt(receiver: _LiteralReceiver, model: ResolvedClass, remaining: int) -> bool:
    facts = model.facts
    return (
        any(
            facts.qualified(target := _callee(item), target) not in _RECORD_DECORATORS
            for item in model.node.decorator_list
        )
        or any(_names_own_class(item) for item in walk_ast(model.node))
        or any(
            remaining > 0
            and (parent := receiver.reference(base, facts, base)) is not None
            and _registered_or_rebuilt(receiver, parent, remaining - 1)
            for base in model.node.bases
        )
    )


def _callee(decorator: ast.expr) -> ast.expr:
    return decorator.func if isinstance(decorator, ast.Call) else decorator


def _names_own_class(node: ast.AST) -> bool:
    match node:
        case ast.Name(id="cls") | ast.Attribute(attr="__class__") | ast.Call(func=ast.Name(id="type"), args=[_]):
            return True
        case _:
            return False


def _frozen(node: ast.ClassDef, facts: AnnotationOrigins) -> bool:
    settings: list[ast.expr] = [*node.decorator_list]
    for statement in node.body:
        match statement:
            case (
                ast.Assign(targets=[ast.Name(id="model_config")], value=value)
                | ast.AnnAssign(target=ast.Name(id="model_config"), value=ast.expr() as value)
            ):
                settings.append(value)
            case _:
                pass
    return any(facts.qualified(base, base) == "typing.NamedTuple" for base in node.bases) or any(
        keyword.arg == "frozen" and isinstance(keyword.value, ast.Constant) and keyword.value.value is True
        for call in settings
        if isinstance(call, ast.Call)
        for keyword in call.keywords
    )


def _state_slots(signature: _Signature, node: ast.ClassDef) -> list[_Slot]:
    return [
        slot
        for slot in signature.slots.values()
        if slot.declaration is node and _NAMING_FIELD.search(slot.name) is None
    ]


def _constructions(sites: Sequence[_Construction], context: PythonFileContext) -> list[_Construction] | None:
    built: list[_Construction] = []
    for site in sites:
        resolver, callee = site.resolver, site.call.func
        if (model := resolver.runtime_reference(callee, resolver.local, callee)) is None:
            return None
        if model.facts.context.path == context.path:
            built.append(site)
    return built


def _in_function(site: _Construction) -> bool:
    parents = site.resolver.local.context.parents
    current = parents.get(site.call)
    while current is not None and not isinstance(current, ast.FunctionDef | ast.AsyncFunctionDef):
        current = parents.get(current)
    return current is not None


def _words(signature: _Signature, slot: _Slot, built: Sequence[_Construction]) -> frozenset[str] | None:
    values = _passed_values(signature, slot, built)
    if values is None or len(values) > _MAX_VALUES or not all(_TOKEN.fullmatch(value) for value in values):
        return None
    return values


def _passed_values(signature: _Signature, slot: _Slot, built: Sequence[_Construction]) -> frozenset[str] | None:
    default = signature.defaults.get(slot.name)
    found = [] if default is None else [_values(default.value, slot.facts)]
    for site in built:
        passed = [binding.value for binding in signature.bind(site.call) if binding.slot is slot]
        if len(site.call.args) > len(signature.positional) or (not passed and default is None):
            return None
        found.extend(_values(value, site.resolver.local) for value in passed)
    present = [values for values in found if values is not None]
    return frozenset(chain.from_iterable(present)) if len(present) == len(found) else None


def _values(value: ast.expr | None, facts: AnnotationOrigins) -> frozenset[str] | None:
    if not isinstance(value, ast.Name):
        return _constant_values(value)
    provenance, parents = facts.provenance, facts.context.parents
    scope = provenance.scope(value)
    found: frozenset[str] = frozenset()
    for binding in provenance.runtime_bindings.lookup(scope, value.id) or ():
        match parents.get(binding):
            case ast.Assign(targets=[_], value=assigned) if (
                provenance.scope(binding) is scope and (values := _constant_values(assigned)) is not None
            ):
                found |= values
            case _:
                return None
    return found or None


def _constant_values(value: ast.expr | None) -> frozenset[str] | None:
    match value:
        case ast.Constant(value=str() as text):
            return frozenset({text})
        case ast.Constant(value=None):
            return frozenset()
        case ast.IfExp(body=body, orelse=orelse):
            left, right = _constant_values(body), _constant_values(orelse)
            return None if left is None or right is None else left | right
        case _:
            return None


def _copies(tree: ast.Module, field: str, record: _Signature) -> bool:
    return any(
        field in (names := _copied(node)) and names <= record.keywords | {None}
        for node in walk_ast(tree)
        if isinstance(node, ast.Call)
    )


def _assigns(tree: ast.Module, field: str) -> bool:
    cleared = {
        target
        for node in walk_ast(tree)
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant) and node.value.value is None
        for target in node.targets
    }
    return any(
        isinstance(node, ast.Attribute)
        and isinstance(node.ctx, ast.Store)
        and node.attr == field
        and node not in cleared
        for node in walk_ast(tree)
    )


def _copied(call: ast.Call) -> set[str | None]:
    names: set[str | None] = set()
    if terminal_name(call.func) in _COPIERS:
        for keyword in call.keywords:
            match keyword:
                case ast.keyword(arg="update", value=ast.Dict(keys=keys)):
                    names.update(
                        key.value if isinstance(key, ast.Constant) and isinstance(key.value, str) else None
                        for key in keys
                    )
                case ast.keyword(arg="update"):
                    names.add(None)
                case ast.keyword(arg="deep"):
                    pass
                case _:
                    names.add(keyword.arg)
    return names


def _routed(tree: ast.Module) -> Iterator[str | None]:
    for node in walk_ast(tree):
        if isinstance(node, ast.Call) and terminal_name(node.func) == _ROUTE_REGISTRAR:
            yield from map(terminal_name, (*node.args, *(keyword.value for keyword in node.keywords)))


def _references(user: AnnotationOrigins, name: str) -> Iterator[ast.expr | ast.alias]:
    quoted = re.compile(rf"\b{re.escape(name)}\b")
    for node in user.context.nodes(ast.Name, ast.Attribute, ast.alias, ast.Constant):
        match node:
            case ast.Constant(value=str() as text) if quoted.search(text) and _names_type(node, user.context.parents):
                yield node
            case ast.Name(id=found) | ast.Attribute(attr=found) if found == name:
                yield node
            case ast.alias(name=found, asname=str()) if found == name:
                yield node
            case _:
                pass


def _names_type(node: ast.Constant, parents: Mapping[ast.AST, ast.AST]) -> bool:
    match parents.get(node):
        case ast.Call(func=callee, args=[target, *_]) if target is node and terminal_name(callee) == "cast":
            return True
        case _:
            return in_annotation_slot(node, parents)


def _holder(
    reference: ast.expr | ast.alias, user: AnnotationOrigins, name: str, endpoints: frozenset[str | None]
) -> str | None:
    parents = user.context.parents
    top: ast.AST = reference
    if isinstance(reference, ast.Constant) and "Annotated" in str(reference.value):
        return None
    while isinstance(parent := parents.get(top), ast.Subscript | ast.BinOp | ast.Tuple | ast.List):
        if isinstance(parent, ast.Subscript) and terminal_name(parent.value) == "Annotated":
            return None
        top = parent
    match parent:
        case ast.Call(func=callee) if callee is reference or terminal_name(callee) == "isinstance":
            return name
        case ast.MatchClass() | ast.FunctionDef() | ast.AsyncFunctionDef():
            return name
        case ast.AnnAssign(annotation=annotation) if annotation is top:
            owner = parents.get(parent)
            return owner.name if isinstance(owner, ast.ClassDef) else name
        case ast.TypeAlias(name=ast.Name(id=alias)):
            return alias
        case ast.arg():
            return (
                None if _receives_request(parent, parents.get(parents.get(parent, parent)), user, endpoints) else name
            )
        case _:
            return None


def _receives_request(
    parameter: ast.arg, function: ast.AST | None, user: AnnotationOrigins, endpoints: frozenset[str | None]
) -> bool:
    return isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef) and (
        function.name in endpoints
        or any(
            isinstance(default, ast.Call) and terminal_name(default.func) in _REQUEST_DEFAULTS
            for declared, default in parameters_with_defaults(function.args)
            if declared is parameter
        )
        or any(
            user.qualified(decorator, decorator) not in _PLAIN_DECORATORS
            and not any(user.builtin(decorator, method, decorator) for method in _METHOD_DECORATORS)
            for decorator in function.decorator_list
        )
    )
