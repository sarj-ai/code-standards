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
from sarj_python_lint.rules._declared_contracts import DeclaredContracts
from sarj_python_lint.rules._enum_declarations import closed_enum_class
from sarj_python_lint.rules._imports import ambiguous_import_names
from sarj_python_lint.rules._model_scope import parse_annotation
from sarj_python_lint.rules._numeric_proof import native_builtin
from sarj_python_lint.rules._paths import is_generated, is_test_path, is_test_support_path


if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping, Sequence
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
_REPLACER_TOKENS = tuple(sorted(_REPLACERS))
_FULL_SCAN_THRESHOLD = 32


class _Polarity(Enum):
    PRESENT = "is not None"
    ABSENT = "is None"
    TRUTHY = "bool"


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
@dataclass(frozen=True, slots=True)
class _Constructions:
    calls: Mapping[str, list[_Construction]]
    replaced: frozenset[str]


@final
@dataclass(slots=True)
class _Index:
    project: ProjectIndexSet
    replaced: frozenset[str] | None
    replaced_checked: dict[str, bool]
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
            "`@property` on the record when several readers need the name."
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
                "sibling it passes. A computed flag, positional arguments, `**` arguments, `cls(...)` inside the "
                "class, or a `replace`/`model_copy`/`model_construct` call naming the flag anywhere in the project (its receiver is not resolved) keeps the rule silent."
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
        constructions: _Constructions,
        context: PythonFileContext,
    ) -> list[Diagnostic]:
        findings: list[Diagnostic] = []
        calls = constructions.calls.get(record.name, ())
        for flag, field in fields.items():
            if not _is_bool(field.annotation) or context.suppressions.is_suppressed(field.lineno, self.code):
                continue
            mirror = _mirrored(flag, fields, calls, context)
            if mirror is None or self._is_replaced(flag, constructions):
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
                        f"`{mirror.source}`; delete the field and derive it from `{mirror.source}`."
                    ),
                )
            )
        return findings

    def _is_replaced(self, flag: str, constructions: _Constructions) -> bool:
        project = self.project_indexes
        if project is None:
            return flag in constructions.replaced
        index = self._index
        if index is None or index.project is not project:
            return flag in constructions.replaced
        if index.replaced is not None:
            return flag in index.replaced
        if (cached := index.replaced_checked.get(flag)) is not None:
            return cached
        if len(index.replaced_checked) >= _FULL_SCAN_THRESHOLD:
            index.replaced = _collect_replaced(project)
            return flag in index.replaced
        found = _is_flag_replaced(project, flag)
        index.replaced_checked[flag] = found
        return found

    def _constructions(self, context: PythonFileContext, names: frozenset[str]) -> _Constructions:
        project = self.project_indexes
        if project is None:
            return _collect([context])
        if self._index is None or self._index.project is not project:
            self._index = _Index(project, None, {}, {}, complete=False)
        index = self._index
        if index.complete:
            return _Constructions(index.calls, index.replaced or frozenset())
        missing = names - index.calls.keys()
        if not missing:
            return _Constructions(index.calls, index.replaced or frozenset())
        if len(index.calls) + len(missing) > _FULL_SCAN_THRESHOLD or not all(name.isascii() for name in missing):
            contexts = [
                PythonFileContext(unit.path, unit.source, context.session)
                for unit in project.source_units
                if _production(unit.path, unit.source) and unit.tree is not None
            ]
            collected = _collect(contexts)
            index.calls = dict(collected.calls)
            index.replaced = collected.replaced
            index.complete = True
            return collected
        found = _collect_calls_for_names(project, context.session, missing)
        for name in missing:
            index.calls[name] = found.get(name, [])
        return _Constructions(index.calls, index.replaced or frozenset())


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


def _describe(mirror: _Mirror) -> str:
    match mirror.polarity:
        case _Polarity.TRUTHY:
            return f"`bool({mirror.source})`"
        case _Polarity.PRESENT | _Polarity.ABSENT:
            return f"`{mirror.source} {mirror.polarity.value}`"


def _fields(record: ast.ClassDef) -> dict[str, ast.AnnAssign] | None:
    fields: dict[str, ast.AnnAssign] = {}
    for statement in record.body:
        match statement:
            case ast.FunctionDef(name="__init__") | ast.AsyncFunctionDef(name="__init__"):
                return None
            case ast.AnnAssign(target=ast.Name(id=name)) if not _is_class_var(statement.annotation):
                fields[name] = statement
            case _:
                pass
    if any(isinstance(node, ast.Call) and terminal_name(node.func) == "cls" for node in walk_ast(record)):
        return None
    return fields or None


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


def _is_flag_replaced(project: ProjectIndexSet, flag: str) -> bool:
    replaced: set[str] = set()
    for unit in project.source_units:
        if (
            not _is_production_path(unit)
            or not project.unit_may_contain_all(unit, (flag,))
            or not project.unit_may_contain_any(unit, _REPLACER_TOKENS)
            or project.is_generated_unit(unit)
            or unit.tree is None
        ):
            continue
        for node in walk_ast(unit.tree):
            if isinstance(node, ast.Call) and terminal_name(node.func) in _REPLACERS:
                _record_replacement(node, replaced)
                if flag in replaced:
                    return True
    return False


def _collect_replaced(project: ProjectIndexSet) -> frozenset[str]:
    replaced: set[str] = set()
    for unit in project.source_units:
        if (
            not _is_production_path(unit)
            or not project.unit_may_contain_any(unit, _REPLACER_TOKENS)
            or project.is_generated_unit(unit)
            or unit.tree is None
        ):
            continue
        for node in walk_ast(unit.tree):
            if isinstance(node, ast.Call) and terminal_name(node.func) in _REPLACERS:
                _record_replacement(node, replaced)
    return frozenset(replaced)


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


def _collect(contexts: Sequence[PythonFileContext]) -> _Constructions:
    records = {name for context in contexts for name in _record_names(context)}
    calls: defaultdict[str, list[_Construction]] = defaultdict(list)
    replaced: set[str] = set()
    for context in contexts:
        tree = context.tree
        if tree is None:
            continue
        for node in walk_ast(tree):
            if isinstance(node, ast.Call) and (name := terminal_name(node.func)) is not None:
                if name in _REPLACERS:
                    _record_replacement(node, replaced)
                elif name in records:
                    calls[name].append(_Construction(node, context))
    return _Constructions(calls, frozenset(replaced))


def _record_names(context: PythonFileContext) -> Iterator[str]:
    if "bool" not in context.source:
        return
    for record in context.nodes(ast.ClassDef):
        if any(isinstance(field, ast.AnnAssign) and _is_bool(field.annotation) for field in record.body):
            yield record.name


def _record_replacement(call: ast.Call, replaced: set[str]) -> None:
    keywords = _named_arguments(call)
    replaced.update(keywords)
    replaced.update(_update_keys(keywords.get("update")))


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
        if (mirror := _mirror_of(flag, keywords)) is None:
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


def _mirror_of(flag: str, keywords: Mapping[str, ast.expr]) -> _Mirror | None:
    if (tested := _presence_test(keywords.get(flag))) is None:
        return None
    expression = ast.unparse(tested.expression)
    sources = [name for name, value in keywords.items() if name != flag and ast.unparse(value) == expression]
    return _Mirror(sources[0], tested.polarity) if len(sources) == 1 else None


def _presence_test(value: ast.expr | None) -> _PresenceTest | None:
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
    if polarity is _Polarity.TRUTHY:
        return _falsy_literal(value, context) is (not flag)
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
            return (
                not context.has_wildcard_import
                and native_builtin(context, call.func, name)
                and name not in ambiguous_import_names(context)
            )
        case _:
            return False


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
