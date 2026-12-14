import ast
from collections import defaultdict
from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING, ClassVar, final, override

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
from sarj_python_lint.rules._ast_names import terminal_name
from sarj_python_lint.rules._paths import is_generated, is_test_path, is_test_support_path


if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._project_index import ProjectIndexSet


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


@final
@dataclass(frozen=True, slots=True)
class _Constructions:
    calls: Mapping[str, tuple[Mapping[str, ast.expr] | None, ...]]
    replaced: frozenset[str]


@final
@dataclass(frozen=True, slots=True)
class _Index:
    project: ProjectIndexSet
    constructions: _Constructions


@final
class NoPresenceMirrorFlag(ProjectRule):
    id = "no-presence-mirror-flag"
    code = "SARJ744"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.WARNING,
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
        constructions = self._constructions(context.tree)
        findings: list[Diagnostic] = []
        for record in context.nodes(ast.ClassDef):
            fields = _fields(record)
            if fields is None:
                continue
            for flag, field in fields.items():
                if (
                    not _is_bool(field.annotation)
                    or flag in constructions.replaced
                    or context.suppressions.is_suppressed(field.lineno, self.code)
                ):
                    continue
                mirror = _mirrored(flag, fields, constructions.calls.get(record.name, ()))
                if mirror is None:
                    continue
                findings.append(
                    Diagnostic(
                        path=context.path,
                        line=field.lineno,
                        col=field.col_offset + 1,
                        code=self.code,
                        severity=Severity.WARNING,
                        message=(
                            f"Every `{record.name}` is built with `{flag}` set from `{mirror.source}` "
                            f"({_describe(mirror)}), so the record can hold a `{flag}` that disagrees with "
                            f"`{mirror.source}`; delete the field and derive it from `{mirror.source}`."
                        ),
                    )
                )
        return findings

    def _constructions(self, tree: ast.Module) -> _Constructions:
        project = self.project_indexes
        if project is None:
            return _collect([tree])
        if self._index is None or self._index.project is not project:
            trees = (
                unit.tree
                for unit in project.source_units
                if unit.tree is not None and _production(unit.path, unit.source)
            )
            self._index = _Index(project, _collect(trees))
        return self._index.constructions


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
    if any(isinstance(node, ast.Call) and terminal_name(node.func) == "cls" for node in ast.walk(record)):
        return None
    return fields or None


def _is_class_var(annotation: ast.expr) -> bool:
    match annotation:
        case ast.Subscript(value=value) | value:
            return terminal_name(value) in {"ClassVar", "InitVar"}


def _is_bool(annotation: ast.expr) -> bool:
    match annotation:
        case ast.Name(id="bool"):
            return True
        case ast.Subscript(
            value=ast.Name(id="Annotated") | ast.Attribute(attr="Annotated"), slice=ast.Tuple(elts=elts)
        ):
            return bool(elts) and _is_bool(elts[0])
        case _:
            return False


def _collect(trees: Iterable[ast.Module]) -> _Constructions:
    calls: defaultdict[str, list[Mapping[str, ast.expr] | None]] = defaultdict(list)
    replaced: set[str] = set()
    for tree in trees:
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and (name := terminal_name(node.func)) is not None:
                _record_call(node, name, calls, replaced)
    return _Constructions({name: tuple(found) for name, found in calls.items()}, frozenset(replaced))


def _record_call(
    call: ast.Call, name: str, calls: defaultdict[str, list[Mapping[str, ast.expr] | None]], replaced: set[str]
) -> None:
    keywords = {keyword.arg: keyword.value for keyword in call.keywords if keyword.arg is not None}
    if name in _REPLACERS:
        replaced.update(keywords)
        replaced.update(_update_keys(keywords.get("update")))
        return
    positional = bool(call.args) or len(keywords) != len(call.keywords)
    calls[name].append(None if positional else keywords)


def _update_keys(update: ast.expr | None) -> Iterator[str]:
    match update:
        case ast.Dict(keys=keys):
            yield from (key.value for key in keys if isinstance(key, ast.Constant) and isinstance(key.value, str))
        case _:
            pass


def _mirrored(
    flag: str, fields: Mapping[str, ast.AnnAssign], calls: Iterable[Mapping[str, ast.expr] | None]
) -> _Mirror | None:
    mirrors: set[_Mirror] = set()
    literals: list[_LiteralBuild] = []
    flag_default = _bool_default(fields[flag].value)
    for keywords in calls:
        if keywords is None:
            return None
        match keywords.get(flag):
            case ast.Constant(value=bool() as literal):
                literals.append(_LiteralBuild(literal, keywords))
            case ast.expr() if (mirror := _mirror_of(flag, keywords)) is not None:
                mirrors.add(mirror)
            case None if flag_default is not None:
                literals.append(_LiteralBuild(flag_default, keywords))
            case _:
                return None
    if len(mirrors) != 1 or (sibling := fields.get(next(iter(mirrors)).source)) is None:
        return None
    [mirror] = mirrors
    agreeing = all(
        _agrees(flag=build.flag, value=build.keywords.get(mirror.source, sibling.value), polarity=mirror.polarity)
        for build in literals
    )
    return mirror if agreeing else None


def _mirror_of(flag: str, keywords: Mapping[str, ast.expr]) -> _Mirror | None:
    if (tested := _presence_test(keywords[flag])) is None:
        return None
    expression = ast.unparse(tested.expression)
    sources = [name for name, value in keywords.items() if name != flag and ast.unparse(value) == expression]
    return _Mirror(sources[0], tested.polarity) if len(sources) == 1 else None


def _presence_test(value: ast.expr) -> _PresenceTest | None:
    match value:
        case ast.Compare(left=left, ops=[ast.IsNot()], comparators=[ast.Constant(value=None)]):
            return _PresenceTest(left, _Polarity.PRESENT)
        case ast.Compare(left=left, ops=[ast.Is()], comparators=[ast.Constant(value=None)]):
            return _PresenceTest(left, _Polarity.ABSENT)
        case ast.Call(func=ast.Name(id="bool"), args=[argument], keywords=[]):
            return _PresenceTest(argument, _Polarity.TRUTHY)
        case _:
            return None


def _bool_default(value: ast.expr | None) -> bool | None:
    match value:
        case ast.Constant(value=bool() as literal):
            return literal
        case ast.Call(func=ast.Name(id="Field") | ast.Attribute(attr="Field"), keywords=keywords):
            return _bool_default(next((keyword.value for keyword in keywords if keyword.arg == "default"), None))
        case _:
            return None


def _agrees(*, flag: bool, value: ast.expr | None, polarity: _Polarity) -> bool:
    absent = value is None or (isinstance(value, ast.Constant) and value.value is None)
    match polarity:
        case _Polarity.PRESENT:
            return flag is not absent
        case _Polarity.ABSENT:
            return flag is absent
        case _Polarity.TRUTHY:
            return flag is not (absent or _falsy_literal(value))


def _falsy_literal(value: ast.expr | None) -> bool:
    match value:
        case ast.Constant(value=constant):
            return not constant
        case (
            ast.List(elts=[])
            | ast.Tuple(elts=[])
            | ast.Set(elts=[])
            | ast.Dict(keys=[])
            | ast.Call(func=ast.Name(id="list" | "tuple" | "dict" | "set" | "frozenset"), args=[], keywords=[])
        ):
            return True
        case _:
            return False
