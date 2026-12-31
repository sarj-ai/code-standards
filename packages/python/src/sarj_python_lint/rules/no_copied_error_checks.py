import ast
import builtins
from collections import defaultdict
import re
from typing import TYPE_CHECKING, Final, NamedTuple, final, override
from weakref import WeakKeyDictionary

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
from sarj_python_lint.rules._ast_index import children as child_nodes, walk as walk_ast
from sarj_python_lint.rules._repeated_statements import is_reusable_module


if TYPE_CHECKING:
    from collections.abc import Collection, Iterator, Mapping, Sequence
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._project_index import ProjectIndexSet, SourceUnit


type _Function = ast.FunctionDef | ast.AsyncFunctionDef

_FEWEST_SHARED: Final = 2
_FEWEST_WORDS: Final = 4
_SCOPES: Final = (ast.AsyncFunctionDef, ast.ClassDef, ast.FunctionDef, ast.Lambda)
_BUILTINS: Final = frozenset(dir(builtins))
_WORD: Final = re.compile(r"[^\W\d_]+(?:'[^\W\d_]+)?")
_NAMED_VALUE: Final = re.compile(r"`[^`]*`|\b[a-z][a-z0-9]*(?:_[a-z0-9]+)+\b")
_RAISES: Final = re.compile(r"\braise\s+[\w.]+\(.*?\braise\s+[\w.]+\(", re.DOTALL)
_RAISES_BYTES: Final = re.compile(_RAISES.pattern.encode("ascii"), re.DOTALL)
_PROJECT: Final = '[project]\nname = "library"\nversion = "1"\n'
_CHECKS: Final = (
    "    if not settings.desk:\n"
    '        raise ValueError("A loan needs a desk to start from")\n'
    "    if settings.days < 1:\n"
    '        raise ValueError(f"A loan of {settings.days} days is too short")\n'
)
_START: Final = f"def start_loan(settings, book):\n{_CHECKS}    return book.lend(settings.desk, settings.days)\n"
_RENEW: Final = f"def renew_loan(settings, loan):\n{_CHECKS}    loan.extend(settings.days)\n"
_SHARED: Final = f"def check_loan(settings):\n{_CHECKS}"
_CALLS: Final = (
    "from app.rules import check_loan\n\n\n"
    "def renew_loan(settings, loan):\n    check_loan(settings)\n    loan.extend(settings.days)\n"
)
_FOCUS: Final = "app/renewals.py"


class _Error(NamedTuple):
    raised: str
    arguments: tuple[str, ...]


class _Checks(NamedTuple):
    path: Path
    module: str
    name: str
    line: int
    column: int
    errors: frozenset[_Error]


class _Index(NamedTuple):
    by_path: Mapping[Path, Sequence[_Checks]]
    by_error: Mapping[_Error, Sequence[_Checks]]


_INDEXES: Final[WeakKeyDictionary[ProjectIndexSet, _Index]] = WeakKeyDictionary()


@final
class NoCopiedErrorChecks(ProjectRule):
    id = "no-copied-error-checks"
    code = "SARJ845"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Write checks that raise the same errors once, not in two modules.",
        rationale=(
            "Two functions that raise the same two errors with the same words hold one set of rules twice. When the "
            "rules change, for example when a setting gets a second allowed value, the copy in the other module keeps "
            "the old ones, and one program refuses what the other accepts."
        ),
        remediation=(
            "Move the checks to one function that both modules import. Let it return the value that the checks lead "
            "to, and pass in what differs. When the two sets of rules only happen to agree today, suppress the finding "
            "and say why."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Two functions in different modules are reported when at least two of the errors they raise are equal: "
                "the same class or function is called, with the same text of at least four words. The conditions are not "
                "compared, so read both before moving them."
            ),
            (
                "The text may be an argument, or a string assigned to a name in the same function. Values inside an "
                "f-string and other variables are ignored; a different constant, such as another status code, makes two "
                "different errors."
            ),
            "Errors that differ only in a name, such as `loan_id`, count as one: they check arguments, not rules.",
            (
                "Functions of one module are not compared, and neither are packages with no first-party package in "
                "common. Two packages that share only a small one are compared, and the checks may not belong there."
            ),
            "One shared error stays silent, because a missing record is often reported with the same words.",
            "Tests, scripts, migrations and generated files are not checked.",
        ),
        examples={
            "copied-checks": RuleExample(
                title="Two modules refuse the same settings",
                outcome=ExampleOutcome.MATCH,
                files={
                    "pyproject.toml": _PROJECT,
                    "app/__init__.py": '"""Library."""\n',
                    "app/loans.py": _START,
                    _FOCUS: _RENEW,
                },
                focus_path=_FOCUS,
                expected_count=1,
                public=True,
            ),
            "one-check": RuleExample(
                title="Both modules call one function",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "pyproject.toml": _PROJECT,
                    "app/__init__.py": '"""Library."""\n',
                    "app/rules.py": _SHARED,
                    _FOCUS: _CALLS,
                },
                focus_path=_FOCUS,
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        project = self.project_indexes
        if (
            project is None
            or context.generated
            or not is_reusable_module(context.path)
            or _RAISES.search(context.source) is None
            or (unit := project.unit(context.path)) is None
        ):
            return []
        index = _project_index(project)
        return [
            Diagnostic(
                context.path,
                checks.line,
                checks.column + 1,
                self.code,
                f"`{checks.name}` raises the same errors as `{copy.name}` in `{copy.module}`; "
                "move the checks to one function that both call.",
                severity=Severity.WARNING,
            )
            for checks in index.by_path.get(unit.path, ())
            if not context.suppressions.is_suppressed(checks.line, self.code)
            and (copy := _first_copy(checks, index, context, project)) is not None
        ]


def _first_copy(checks: _Checks, index: _Index, context: PythonFileContext, project: ProjectIndexSet) -> _Checks | None:
    session = context.session
    others = {other for error in checks.errors for other in index.by_error[error] if other.path != checks.path}
    for other in sorted(others, key=lambda item: (item.module, item.line)):
        if _count_without_names(checks.errors & other.errors) < _FEWEST_SHARED:
            continue
        if not session.nominal_project.proves_unlinked(context.path, other.path, session.first_party, project):
            return other
    return None


def _count_without_names(errors: Collection[_Error]) -> int:
    return len({(error.raised, *(_NAMED_VALUE.sub("", text) for text in error.arguments)) for error in errors})


def _project_index(project: ProjectIndexSet) -> _Index:
    if (cached := _INDEXES.get(project)) is not None:
        return cached
    by_path: dict[Path, list[_Checks]] = defaultdict(list)
    by_error: dict[_Error, list[_Checks]] = defaultdict(list)
    for unit in project.source_units:
        if (
            unit.module is None
            or not is_reusable_module(unit.path)
            or not project.unit_may_match_regex(unit, _RAISES_BYTES, _RAISES)
            or project.is_generated_unit(unit)
            or (tree := unit.tree_without_keeping_it()) is None
        ):
            continue
        for function in walk_ast(tree):
            if not isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef):
                continue
            errors = frozenset(_errors(function, unit))
            if _count_without_names(errors) < _FEWEST_SHARED:
                continue
            checks = _Checks(unit.path, unit.module, function.name, function.lineno, function.col_offset, errors)
            by_path[unit.path].append(checks)
            for error in errors:
                by_error[error].append(checks)
    index = _Index(by_path, by_error)
    _INDEXES[project] = index
    return index


def _errors(function: _Function, unit: SourceUnit) -> Iterator[_Error]:
    nodes = list(_own_nodes(function))
    assigned = _assigned_values(nodes)
    for node in nodes:
        match node:
            case ast.Raise(exc=ast.Call() as raised) if (error := _error(raised, assigned, unit)) is not None:
                yield error
            case _:
                pass


def _error(raised: ast.Call, assigned: Mapping[str, Sequence[ast.expr]], unit: SourceUnit) -> _Error | None:
    if (origin := _origin(raised.func, unit)) is None:
        return None
    named = sorted(((keyword.arg or "**", keyword.value) for keyword in raised.keywords), key=lambda item: item[0])
    values = [
        (name, _latest(value, assigned, raised.lineno)) for name, value in [*(("", arg) for arg in raised.args), *named]
    ]
    if not any(_is_message(value) for _, value in values):
        return None
    return _Error(origin, tuple(f"{name}={_described(value, unit)}" for name, value in values))


def _assigned_values(nodes: Sequence[ast.AST]) -> Mapping[str, Sequence[ast.expr]]:
    assigned: dict[str, list[ast.expr]] = defaultdict(list)
    for node in nodes:
        match node:
            case ast.Assign(targets=[ast.Name(id=name)], value=value):
                assigned[name].append(value)
            case _:
                pass
    return assigned


def _own_nodes(function: _Function) -> Iterator[ast.AST]:
    pending: list[ast.AST] = [*function.body]
    while pending:
        node = pending.pop()
        yield node
        if not isinstance(node, _SCOPES):
            pending.extend(child_nodes(node))


def _latest(value: ast.expr, assigned: Mapping[str, Sequence[ast.expr]], line: int) -> ast.expr:
    if not isinstance(value, ast.Name):
        return value
    earlier = [item for item in assigned.get(value.id, ()) if item.lineno < line]
    return max(earlier, key=lambda item: item.lineno, default=value)


def _is_message(value: ast.expr) -> bool:
    return (text := _text(value)) is not None and len(_WORD.findall(text)) >= _FEWEST_WORDS


def _text(value: ast.expr) -> str | None:
    match value:
        case ast.Constant(value=str() as text):
            return text
        case ast.JoinedStr(values=parts):
            return "".join(_text(part) or "{}" for part in parts)
        case _:
            return None


def _described(value: ast.expr, unit: SourceUnit) -> str:
    if (text := _text(value)) is not None:
        return repr(text)
    if isinstance(value, ast.Constant):
        return repr(value.value)
    return _imported(value, unit) or "variable"


def _origin(raised: ast.expr, unit: SourceUnit) -> str | None:
    if (imported := _imported(raised, unit)) is not None:
        return imported
    if not isinstance(raised, ast.Name):
        return None
    return raised.id if raised.id in _BUILTINS else f"{unit.module}.{raised.id}"


def _imported(value: ast.expr, unit: SourceUnit) -> str | None:
    match value:
        case ast.Name(id=name):
            symbol = unit.imports.get(name)
            return f"{symbol.module}.{symbol.name}".rstrip(".") if symbol is not None else None
        case ast.Attribute(value=owner, attr=name):
            return f"{prefix}.{name}" if (prefix := _imported(owner, unit)) is not None else None
        case _:
            return None
