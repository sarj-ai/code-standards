import ast
from collections import defaultdict
from dataclasses import dataclass
from enum import Enum
import re
from typing import TYPE_CHECKING, ClassVar, final, override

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
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._ast_names import terminal_name
from sarj_python_lint.rules._declared_contracts import MODEL_BASES, DeclaredClass, DeclaredContracts
from sarj_python_lint.rules._enum_declarations import closed_enum_class
from sarj_python_lint.rules._imports import ambiguous_import_names
from sarj_python_lint.rules._model_scope import parse_annotation
from sarj_python_lint.rules._numeric_proof import native_builtin
from sarj_python_lint.rules._paths import is_generated, is_test_path, is_test_support_path
from sarj_python_lint.rules._project_index import SymbolRef


if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping, Sequence, Set as AbstractSet
    from pathlib import Path

    from sarj_python_lint._analysis_session import AnalysisSession
    from sarj_python_lint.rules._project_index import ProjectIndexSet, SourceUnit


_RECORD = (
    "from dataclasses import dataclass\n\n\n"
    "@dataclass(frozen=True)\n"
    "class Candidate:\n"
    "    phone_number: str\n"
    "    has_route: bool\n"
    "    route_id: str | None = None\n"
)
_BUILDER = (
    "from app.policy import Candidate\n\n\n"
    "def candidate(phone_number: str, route_id: str | None) -> Candidate:\n"
    "    return Candidate(phone_number=phone_number, has_route=route_id is not None, route_id=route_id)\n"
)
_DERIVED = (
    "from dataclasses import dataclass\n\n\n"
    "@dataclass(frozen=True)\n"
    "class Candidate:\n"
    "    phone_number: str\n"
    "    route_id: str | None = None\n\n"
    "    @property\n"
    "    def has_route(self) -> bool:\n"
    "        return self.route_id is not None\n"
)
_REPLACERS = frozenset({"replace", "_replace", "model_copy", "model_construct", "evolve"})
_SETTERS = frozenset({"setattr", "delattr", "__setattr__", "__delattr__"})
_MUTATORS = frozenset(
    {"add", "append", "clear", "difference_update", "discard", "extend", "insert", "intersection_update", "pop"}
    | {"popitem", "remove", "setdefault", "symmetric_difference_update", "update"}
)
_LOADERS = frozenset(
    {"_make", "model_validate", "model_validate_json", "model_validate_strings", "parse_obj", "parse_raw"}
)
_CLASS_READERS = frozenset({"cast", "isinstance", "issubclass"})
_VALIDATORS = frozenset({"field_validator", "model_validator", "root_validator", "validator"})
_HOOKS = frozenset({"__init__", "__attrs_post_init__", "__new__", "__post_init__", "model_post_init"})
_TYPED_DICTS = frozenset({"typing.TypedDict", "typing_extensions.TypedDict"})
_FULL_SCAN_THRESHOLD = 32
_COLLECTIONS = frozenset({"dict", "frozenset", "list", "set", "tuple"})


class _Polarity(Enum):
    PRESENT = "is not None"
    ABSENT = "is None"
    TRUTHY = "bool"
    EMPTY = "not"


_EMPTINESS = frozenset({_Polarity.TRUTHY, _Polarity.EMPTY})


@final
@dataclass(frozen=True, slots=True)
class _Mirror:
    source: str
    polarity: _Polarity


@final
@dataclass(frozen=True, slots=True)
class _PresenceTest:
    expression: ast.expr
    polarity: _Polarity
    needs_collection: bool = False


@final
@dataclass(frozen=True, slots=True)
class _LiteralBuild:
    flag: bool
    keywords: Mapping[str, ast.expr]
    context: PythonFileContext


@final
@dataclass(frozen=True, slots=True)
class _Construction:
    call: ast.Call
    context: PythonFileContext


@final
@dataclass(slots=True)
class _Index:
    project: ProjectIndexSet
    calls: dict[str, list[_Construction]]
    complete: bool


@final
class NoPresenceMirrorFlag(ProjectRule):
    id = "no-presence-mirror-flag"
    code = "SARJ744"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Derive a bool field that every construction fills from a sibling field's presence.",
        rationale=(
            "When every place that builds a record writes `has_route=route_id is not None, route_id=route_id`, "
            "the flag is a stored copy of a fact the record already holds. The type still admits "
            "`has_route=True, route_id=None`, so a reader that trusts the flag can act on a route that does not "
            "exist, and a test or a new caller can build that state without any check failing."
        ),
        remediation=(
            "Delete the bool field and read the sibling instead: `record.route_id is not None` at the reader, or a "
            "`@property` on the record when several readers need the name. If the record is serialized, keep writing the "
            "key and accept it in old data. In a Pydantic model, `@computed_field` keeps the key, but only with "
            '`extra="forbid"` the model then fails to read its own JSON. In that case use a union of one model per '
            "`has_route: Literal[...]` and narrow `route_id` in each. The union loads old rows that have the key and "
            "agree with the sibling; rows without the key need a default on the `Literal`."
        ),
        category=RuleCategory.ARCHITECTURE,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Checks classes whose body declares annotated fields and no `__init__`, such as dataclasses, "
                "Pydantic models and NamedTuples, with a field annotated `bool` and a sibling field. Constructions "
                "are production calls to the class name, resolved by name across the project, not by import."
            ),
            (
                "Reports only when at least one construction passes the flag as `<expr> is not None`, "
                "`<expr> is None` or `bool(<expr>)` while passing the same `<expr>` to one sibling field, every "
                "such construction names the same sibling with the same test, and every other construction "
                "passes a bool literal (or omits the flag to take a literal default) that agrees with the "
                "sibling it passes. A computed flag, positional arguments, `**` arguments, `cls(...)`, a validator or "
                "a hook such as `__post_init__` inside the class keep the rule silent. TypedDicts, table models and "
                "a flag that a base class also declares are skipped."
            ),
            (
                "Stays silent when production code could make the two disagree, matched by name without resolving the "
                "receiver: a `setattr`, `replace`, `model_copy` or `model_construct` naming the flag, an assignment to "
                "an attribute of the flag's name (after an emptiness test also any change to the sibling) in a file "
                "that names the record or a function that builds it, or another way to build the record: an import alias, a subclass, `model_validate`, or the class passed "
                "to a call, directly or inside an argument such as `response_format=Record`. Not seen: an inherited or `Annotated` validator, an alias made by assignment, a request body parameter, a "
                "nested model that loads the record, and a collection changed through its own name after the record is built."
            ),
            (
                "`not items`, `len(items) > 0`, `len(items) != 0` and `len(items) == 0` count only when `items` is a name "
                "whose every binding is a builtin list, tuple, set, frozenset or dict by annotation or value. For such "
                "a name a sibling may also hold a whole copy, such as `tuple(items)` or `[*items]`, unless a call, "
                "`await` or `yield` runs between the two arguments."
            ),
            "Test and generated files are skipped and their constructions ignored. There is no automatic fix.",
        ),
        examples={
            "presence-mirror": RuleExample(
                title="The builder stores whether the route is set next to the route",
                outcome=ExampleOutcome.MATCH,
                files={"app/policy.py": _RECORD, "app/build.py": _BUILDER},
                focus_path="app/policy.py",
                expected_count=1,
                public=True,
            ),
            "derived-presence": RuleExample(
                title="The record derives the flag from the route",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/policy.py": _DERIVED},
                focus_path="app/policy.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    def __init__(self) -> None:
        self._index: _Index | None = None

    @override
    def prepare(self, indexes: ProjectIndexSet) -> None:
        super().prepare(indexes)
        self._index = None

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.tree is None or not _production(context.path, context.source) or "bool" not in context.source:
            return []
        records = _bool_records(context)
        if not records:
            return []
        constructions = self._constructions(context, frozenset(item.record.name for item in records))
        findings: list[Diagnostic] = []
        for item in records:
            findings.extend(self._record_findings(item.record, item.fields, constructions, context))
        return findings

    def _record_findings(
        self,
        record: ast.ClassDef,
        fields: Mapping[str, ast.AnnAssign],
        constructions: Mapping[str, list[_Construction]],
        context: PythonFileContext,
    ) -> list[Diagnostic]:
        findings: list[Diagnostic] = []
        calls = constructions.get(record.name, ())
        for flag, field in fields.items():
            if (
                not _is_bool(field.annotation)
                or context.suppressions.is_suppressed(field.lineno, self.code)
                or (mirror := _mirrored(flag, fields, calls, context)) is None
            ):
                continue
            contracts = DeclaredContracts(context)
            project = self.project_indexes or contracts.project
            if _inherits_contract(record, flag, contracts) or _may_disagree(record.name, flag, mirror, calls, project):
                continue
            findings.append(
                Diagnostic(
                    path=context.path,
                    line=field.lineno,
                    col=field.col_offset + 1,
                    code=self.code,
                    severity=Severity.ERROR,
                    message=(
                        f"Every `{record.name}` is built with `{flag}` set from `{mirror.source}` "
                        f"({_describe(mirror)}), so the record can hold a `{flag}` that disagrees with "
                        f"`{mirror.source}`; {_advice(flag, mirror, record, contracts)}"
                    ),
                )
            )
        return findings

    def _constructions(self, context: PythonFileContext, names: frozenset[str]) -> Mapping[str, list[_Construction]]:
        project = self.project_indexes
        if project is None:
            return _collect([context])
        if self._index is None or self._index.project is not project:
            self._index = _Index(project, {}, complete=False)
        index = self._index
        missing = names - index.calls.keys()
        if index.complete or not missing:
            return index.calls
        if len(index.calls) + len(missing) > _FULL_SCAN_THRESHOLD or not all(name.isascii() for name in missing):
            contexts = [
                PythonFileContext(unit.path, unit.source, context.session)
                for unit in project.source_units
                if _production(unit.path, unit.source) and unit.tree is not None
            ]
            index.calls = _collect(contexts)
            index.complete = True
            return index.calls
        found = _collect_calls_for_names(project, context.session, missing)
        for name in missing:
            index.calls[name] = found.get(name, [])
        return index.calls


@dataclass(frozen=True, slots=True)
class _BoolRecord:
    record: ast.ClassDef
    fields: Mapping[str, ast.AnnAssign]


def _bool_records(context: PythonFileContext) -> list[_BoolRecord]:
    return [
        _BoolRecord(record, fields)
        for record in context.nodes(ast.ClassDef)
        if (fields := _fields(record)) is not None and any(_is_bool(field.annotation) for field in fields.values())
    ]


def _production(path: Path, source: str) -> bool:
    return not (path.suffix == ".pyi" or is_test_path(path) or is_test_support_path(path) or is_generated(path, source))


def _advice(flag: str, mirror: _Mirror, record: ast.ClassDef, contracts: DeclaredContracts) -> str:
    if contracts.unit is None or not contracts.inherits(DeclaredClass(contracts.unit, record), MODEL_BASES):
        return (
            f"derive it from `{mirror.source}` instead. "
            f"If the record is serialized, keep writing the `{flag}` key and accept it in old data."
        )
    return (
        f"derive it from `{mirror.source}` instead. To keep `{flag}` in its JSON, use `@computed_field`; if the model "
        f"forbids extra keys and reads that JSON, use a union of one model per `{flag}: Literal[...]`, each narrowing "
        f"`{mirror.source}`."
    )


def _describe(mirror: _Mirror) -> str:
    match mirror.polarity:
        case _Polarity.TRUTHY:
            return f"`bool({mirror.source})`"
        case _Polarity.EMPTY:
            return f"`not {mirror.source}`"
        case _Polarity.PRESENT | _Polarity.ABSENT:
            return f"`{mirror.source} {mirror.polarity.value}`"


def _fields(record: ast.ClassDef) -> dict[str, ast.AnnAssign] | None:
    if (
        any(keyword.arg == "table" for keyword in record.keywords)
        or any(_shapes_values(statement) for statement in record.body)
        or any(isinstance(node, ast.Call) and terminal_name(node.func) == "cls" for node in walk_ast(record))
    ):
        return None
    return _annotated_fields(record) or None


def _annotated_fields(record: ast.ClassDef) -> dict[str, ast.AnnAssign]:
    return {
        statement.target.id: statement
        for statement in record.body
        if isinstance(statement, ast.AnnAssign)
        and isinstance(statement.target, ast.Name)
        and not _is_class_var(statement.annotation)
    }


def _shapes_values(statement: ast.stmt) -> bool:
    return isinstance(statement, ast.FunctionDef) and (
        statement.name in _HOOKS
        or any(
            terminal_name(item.func if isinstance(item, ast.Call) else item) in _VALIDATORS
            for item in statement.decorator_list
        )
    )


def _is_class_var(annotation: ast.expr) -> bool:
    match parse_annotation(annotation):
        case None:
            return False
        case ast.Subscript(value=value) | value:
            return terminal_name(value) in {"ClassVar", "InitVar"}


def _is_bool(annotation: ast.expr) -> bool:
    match parse_annotation(annotation):
        case ast.Name(id="bool") | ast.Attribute(value=ast.Name(id="builtins"), attr="bool"):
            return True
        case ast.Subscript(
            value=ast.Name(id="Annotated") | ast.Attribute(attr="Annotated"), slice=ast.Tuple(elts=elts)
        ):
            return bool(elts) and _is_bool(elts[0])
        case _:
            return False


def _is_production_path(unit: SourceUnit) -> bool:
    return unit.path.suffix != ".pyi" and not is_test_path(unit.path) and not is_test_support_path(unit.path)


def _inherits_contract(record: ast.ClassDef, flag: str, contracts: DeclaredContracts) -> bool:
    unit = contracts.unit
    if unit is None or unit.module is None:
        return False
    return contracts.inherits(DeclaredClass(unit, record), _TYPED_DICTS) or any(
        isinstance(node, ast.ClassDef) and node.name == base.name and flag in _annotated_fields(node)
        for base in contracts.project.ancestors(SymbolRef(unit.module, record.name))
        if (source := contracts.project.source_unit(base.module)) is not None and source.tree is not None
        for node in source.tree.body
    )


def _may_disagree(
    record: str, flag: str, mirror: _Mirror, builds: Sequence[_Construction], project: ProjectIndexSet
) -> bool:
    fields = {flag, mirror.source} if mirror.polarity in _EMPTINESS else {flag}
    reach = rf"\b(?:{'|'.join(re.escape(name) for name in sorted({record, *_builders(builds)}))})\b"
    for unit in project.source_units:
        if not _is_production_path(unit):
            continue
        reaches = project.unit_may_match_regex(unit, re.compile(reach.encode()), re.compile(reach))
        if (
            not (reaches or project.unit_may_contain_any(unit, (flag,)))
            or project.is_generated_unit(unit)
            or unit.tree is None
        ):
            continue
        if (reaches and _mutates(unit.tree, record, fields)) or any(
            _builds_elsewhere(node, record) or _rewrites(node, flag) for node in walk_ast(unit.tree)
        ):
            return True
    return False


def _builders(builds: Iterable[_Construction]) -> Iterator[str]:
    for build in builds:
        scope = build.context.binding_inventory.scope(build.call)
        if isinstance(scope, ast.FunctionDef | ast.AsyncFunctionDef):
            yield scope.name


def _builds_elsewhere(node: ast.AST, record: str) -> bool:
    match node:
        case ast.ImportFrom(names=names):
            return any(alias.name == record and alias.asname not in {None, record} for alias in names)
        case ast.ClassDef(bases=bases):
            return any(terminal_name(base) == record for base in bases)
        case ast.Call(func=ast.Attribute(value=owner, attr=name)) if name in _LOADERS:
            return terminal_name(owner) == record
        case ast.Call(func=function, args=arguments, keywords=keywords):
            return terminal_name(function) not in _CLASS_READERS and any(
                _hands_over(argument, record) for argument in (*arguments, *(keyword.value for keyword in keywords))
            )
        case _:
            return False


def _hands_over(value: ast.AST, record: str) -> bool:
    match value:
        case ast.Name() | ast.Attribute():
            return terminal_name(value) == record
        case ast.Call() | ast.Lambda():
            return False
        case _:
            return any(_hands_over(child, record) for child in ast.iter_child_nodes(value))


def _rewrites(node: ast.AST, flag: str) -> bool:
    if not isinstance(node, ast.Call):
        return False
    name = terminal_name(node.func)
    if name in _SETTERS:
        return any(isinstance(argument, ast.Constant) and argument.value == flag for argument in node.args)
    if name not in _REPLACERS:
        return False
    keywords = _named_arguments(node)
    return flag in keywords or flag in _update_keys(keywords.get("update"))


def _mutates(tree: ast.Module, record: str, fields: AbstractSet[str]) -> bool:
    other_selves = {
        node
        for owner in walk_ast(tree)
        if isinstance(owner, ast.ClassDef) and owner.name != record
        for node in walk_ast(owner)
        if isinstance(node, ast.Name) and node.id == "self"
    }
    return any(
        target.attr in fields and target.value not in other_selves
        for node in walk_ast(tree)
        if (target := _mutated_attribute(node)) is not None
    )


def _mutated_attribute(node: ast.AST) -> ast.Attribute | None:
    match node:
        case (ast.Attribute(ctx=ast.Store() | ast.Del()) as target) | ast.Subscript(
            value=ast.Attribute() as target, ctx=ast.Store() | ast.Del()
        ):
            return target
        case ast.Call(func=ast.Attribute(value=ast.Attribute() as target, attr=method)) if method in _MUTATORS:
            return target
        case _:
            return None


def _collect_calls_for_names(
    project: ProjectIndexSet, session: AnalysisSession, names: frozenset[str]
) -> dict[str, list[_Construction]]:
    sorted_names = tuple(sorted(names))
    pattern_str = rf"\b(?:{'|'.join(re.escape(name) for name in sorted_names)})\s*\("
    pattern = re.compile(pattern_str)
    bytes_pattern = re.compile(pattern_str.encode("ascii"))
    calls: defaultdict[str, list[_Construction]] = defaultdict(list)
    for unit in project.source_units:
        if (
            not _is_production_path(unit)
            or not project.unit_may_contain_any(unit, sorted_names)
            or not project.unit_may_match_regex(unit, bytes_pattern, pattern)
            or project.is_generated_unit(unit)
            or unit.tree is None
        ):
            continue
        unit_context: PythonFileContext | None = None
        for node in walk_ast(unit.tree):
            if isinstance(node, ast.Call) and (name := terminal_name(node.func)) in names:
                if unit_context is None:
                    unit_context = PythonFileContext(unit.path, unit.source, session)
                calls[name].append(_Construction(node, unit_context))
    return dict(calls)


def _collect(contexts: Sequence[PythonFileContext]) -> dict[str, list[_Construction]]:
    records = {name for context in contexts for name in _record_names(context)}
    calls: defaultdict[str, list[_Construction]] = defaultdict(list)
    for context in contexts:
        tree = context.tree
        if tree is None:
            continue
        for node in walk_ast(tree):
            if isinstance(node, ast.Call) and (name := terminal_name(node.func)) in records:
                calls[name].append(_Construction(node, context))
    return dict(calls)


def _record_names(context: PythonFileContext) -> Iterator[str]:
    if "bool" not in context.source:
        return
    for record in context.nodes(ast.ClassDef):
        if any(isinstance(field, ast.AnnAssign) and _is_bool(field.annotation) for field in record.body):
            yield record.name


def _named_arguments(call: ast.Call) -> dict[str, ast.expr]:
    return {keyword.arg: keyword.value for keyword in call.keywords if keyword.arg is not None}


def _update_keys(update: ast.expr | None) -> Iterator[str]:
    match update:
        case ast.Dict(keys=keys):
            yield from (key.value for key in keys if isinstance(key, ast.Constant) and isinstance(key.value, str))
        case _:
            pass


def _mirrored(
    flag: str, fields: Mapping[str, ast.AnnAssign], calls: Iterable[_Construction], record_context: PythonFileContext
) -> _Mirror | None:
    mirrors: set[_Mirror] = set()
    flag_default = _bool_default(fields[flag].value)
    literal_calls: list[_LiteralBuild] = []
    for build in calls:
        call = build.call
        keywords = _named_arguments(call)
        if call.args or len(keywords) != len(call.keywords):
            return None
        if (literal := _literal_flag(keywords.get(flag), default=flag_default)) is not None:
            literal_calls.append(_LiteralBuild(literal, keywords, build.context))
            continue
        if (mirror := _mirror_of(flag, keywords, build.context)) is None:
            return None
        mirrors.add(mirror)
    if len(mirrors) != 1 or (sibling := fields.get(next(iter(mirrors)).source)) is None:
        return None
    [mirror] = mirrors
    sibling_default = sibling.value
    if isinstance(sibling_default, ast.Constant) and sibling_default.value is Ellipsis:
        sibling_default = None
    agreeing = all(
        _agrees(
            flag=build.flag,
            value=build.keywords.get(mirror.source, sibling_default),
            polarity=mirror.polarity,
            context=build.context if mirror.source in build.keywords else record_context,
        )
        for build in literal_calls
    )
    return mirror if agreeing else None


def _literal_flag(value: ast.expr | None, *, default: bool | None) -> bool | None:
    match value:
        case ast.Constant(value=bool() as literal):
            return literal
        case None:
            return default
        case _:
            return None


def _mirror_of(flag: str, keywords: Mapping[str, ast.expr], context: PythonFileContext) -> _Mirror | None:
    if (tested := _presence_test(keywords.get(flag), context)) is None:
        return None
    collection = isinstance(tested.expression, ast.Name) and _is_collection(tested.expression, context)
    if tested.needs_collection and not collection:
        return None
    copies = collection and tested.polarity in _EMPTINESS
    expression = ast.unparse(tested.expression)
    sources = [
        name
        for name, value in keywords.items()
        if name != flag
        and (
            ast.unparse(value) == expression
            or (copies and (copied := _copied(value, context)) is not None and ast.unparse(copied) == expression)
        )
    ]
    if len(sources) != 1 or (copies and _runs_code_between(flag, sources[0], keywords)):
        return None
    return _Mirror(sources[0], tested.polarity)


def _copied(value: ast.expr, context: PythonFileContext) -> ast.expr | None:
    match value:
        case ast.Call(func=ast.Name(id=name) as function, args=[argument], keywords=[]) if name in _COLLECTIONS:
            return argument if _is_builtin(function, name, context) else None
        case ast.List(elts=[ast.Starred(value=argument)]) | ast.Tuple(elts=[ast.Starred(value=argument)]):
            return argument
        case _:
            return None


def _runs_code_between(flag: str, name: str, keywords: Mapping[str, ast.expr]) -> bool:
    names = list(keywords)
    first, last = sorted((names.index(flag), names.index(name)))
    return any(
        isinstance(node, ast.Call | ast.Await | ast.Yield | ast.YieldFrom)
        or (isinstance(node, ast.comprehension) and node.is_async)
        for between in names[first + 1 : last]
        for node in walk_ast(keywords[between])
    )


def _is_collection(name: ast.Name, context: PythonFileContext) -> bool:
    bindings = context.runtime_bindings.lookup(context.binding_inventory.scope(name), name.id) or ()
    sites = [
        (binding, parent)
        for binding in bindings
        if not isinstance(parent := context.parents.get(binding), ast.AugAssign)
    ]
    return bool(sites) and all(_binds_collection(binding, parent, context) for binding, parent in sites)


def _binds_collection(binding: ast.AST, parent: ast.AST | None, context: PythonFileContext) -> bool:
    match binding, parent:
        case (ast.arg(annotation=ast.expr() as annotation), _) | (_, ast.AnnAssign(annotation=annotation)):
            written = parse_annotation(annotation)
            return _is_native_collection(written.value if isinstance(written, ast.Subscript) else written, context)
        case _, ast.Assign(targets=[ast.Name()], value=value):
            return isinstance(
                value, ast.List | ast.Tuple | ast.Set | ast.Dict | ast.ListComp | ast.SetComp | ast.DictComp
            ) or (isinstance(value, ast.Call) and _is_native_collection(value.func, context))
        case _:
            return False


def _is_native_collection(node: ast.expr | None, context: PythonFileContext) -> bool:
    return isinstance(node, ast.Name) and node.id in _COLLECTIONS and _is_builtin(node, node.id, context)


def _presence_test(value: ast.expr | None, context: PythonFileContext) -> _PresenceTest | None:
    match value:
        case (
            ast.Compare(left=left, ops=[ast.IsNot()], comparators=[ast.Constant(value=None)])
            | ast.Compare(left=ast.Constant(value=None), ops=[ast.IsNot()], comparators=[left])
        ):
            return _PresenceTest(left, _Polarity.PRESENT)
        case (
            ast.Compare(left=left, ops=[ast.Is()], comparators=[ast.Constant(value=None)])
            | ast.Compare(left=ast.Constant(value=None), ops=[ast.Is()], comparators=[left])
        ):
            return _PresenceTest(left, _Polarity.ABSENT)
        case ast.Call(
            func=ast.Name(id="bool") | ast.Attribute(value=ast.Name(id="builtins"), attr="bool"),
            args=[argument],
            keywords=[],
        ):
            return _PresenceTest(argument, _Polarity.TRUTHY)
        case ast.UnaryOp(op=ast.Not(), operand=operand):
            return _PresenceTest(operand, _Polarity.EMPTY, needs_collection=True)
        case ast.Compare(
            left=ast.Call(func=function, args=[argument], keywords=[]),
            ops=[ast.Gt() | ast.NotEq() | ast.Eq() as operator],
            comparators=[ast.Constant(value=0)],
        ) if _is_builtin(function, "len", context):
            polarity = _Polarity.EMPTY if isinstance(operator, ast.Eq) else _Polarity.TRUTHY
            return _PresenceTest(argument, polarity, needs_collection=True)
        case _:
            return None


def _bool_default(value: ast.expr | None) -> bool | None:
    match value:
        case ast.Constant(value=bool() as literal):
            return literal
        case ast.Call(func=ast.Name(id="Field") | ast.Attribute(attr="Field"), args=args, keywords=keywords):
            if (default := next((keyword.value for keyword in keywords if keyword.arg == "default"), None)) is not None:
                return _bool_default(default)
            return _bool_default(args[0]) if args else None
        case ast.Call(func=ast.Name(id="field") | ast.Attribute(attr="field"), keywords=keywords):
            return _bool_default(next((keyword.value for keyword in keywords if keyword.arg == "default"), None))
        case _:
            return None


def _agrees(*, flag: bool, value: ast.expr | None, polarity: _Polarity, context: PythonFileContext) -> bool:
    if polarity in _EMPTINESS:
        return _falsy_literal(value, context) is (flag if polarity is _Polarity.EMPTY else not flag)
    return _literal_presence(value, context) is (flag if polarity is _Polarity.PRESENT else not flag)


def _literal_presence(value: ast.expr | None, context: PythonFileContext) -> bool | None:
    match value:
        case ast.Constant(value=constant):
            return constant is not None
        case (
            ast.List()
            | ast.Tuple()
            | ast.Set()
            | ast.Dict()
            | ast.UnaryOp(op=ast.UAdd() | ast.USub(), operand=ast.Constant(value=int() | float() | complex()))
        ):
            return True
        case ast.Call() if _empty_collection(value, context):
            return True
        case ast.Name() | ast.Attribute():
            return True if _enum_value(value, context) else None
        case _:
            return None


def _falsy_literal(value: ast.expr | None, context: PythonFileContext) -> bool | None:
    match value:
        case ast.Constant(value=constant):
            return not constant
        case ast.UnaryOp(op=ast.UAdd() | ast.USub(), operand=ast.Constant(value=int() | float() | complex() as number)):
            return not number
        case ast.List(elts=[]) | ast.Tuple(elts=[]) | ast.Set(elts=[]) | ast.Dict(keys=[]):
            return True
        case ast.List(elts=elements) | ast.Tuple(elts=elements) | ast.Set(elts=elements):
            return False if any(not isinstance(element, ast.Starred) for element in elements) else None
        case ast.Dict(keys=keys):
            return False if any(key is not None for key in keys) else None
        case ast.Call() if _empty_collection(value, context):
            return True
        case _:
            return None


def _empty_collection(call: ast.Call, context: PythonFileContext) -> bool:
    match call:
        case ast.Call(func=ast.Name(id="list" | "tuple" | "dict" | "set" | "frozenset" as name), args=[], keywords=[]):
            return _is_builtin(call.func, name, context)
        case _:
            return False


def _is_builtin(node: ast.expr, name: str, context: PythonFileContext) -> bool:
    return (
        not context.has_wildcard_import
        and native_builtin(context, node, name)
        and name not in ambiguous_import_names(context)
    )


def _enum_value(value: ast.Name | ast.Attribute, context: PythonFileContext) -> bool:
    match value:
        case ast.Attribute(value=owner, attr=member):
            enum = closed_enum_class(owner, DeclaredContracts(context))
            return enum is not None and member in enum.members
        case ast.Name(id=name):
            match context.runtime_bindings.lookup(context.binding_inventory.scope(value), name):
                case [ast.arg(annotation=ast.expr() as annotation) as parameter]:
                    owner = _required_parameter_owner(parameter, context)
                    return (
                        owner is not None
                        and closed_enum_class(annotation, DeclaredContracts(context), at=owner) is not None
                    )
                case _:
                    return False


def _required_parameter_owner(
    parameter: ast.arg, context: PythonFileContext
) -> ast.FunctionDef | ast.AsyncFunctionDef | None:
    arguments = context.parents.get(parameter)
    if not isinstance(arguments, ast.arguments):
        return None
    owner = context.parents.get(arguments)
    if not isinstance(owner, ast.FunctionDef | ast.AsyncFunctionDef) or owner.type_params:
        return None
    positional = arguments.posonlyargs + arguments.args
    required = parameter in positional[: len(positional) - len(arguments.defaults)] or any(
        argument is parameter and default is None
        for argument, default in zip(arguments.kwonlyargs, arguments.kw_defaults, strict=True)
    )
    return owner if required else None
