import ast
from collections import defaultdict
import re
from typing import TYPE_CHECKING, Final, NamedTuple, final, override
from unicodedata import normalize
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
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._error_handlers import BUILTINS, Function, handled_errors, imported_name, own_nodes
from sarj_python_lint.rules._repeated_statements import is_reusable_module


if TYPE_CHECKING:
    from collections.abc import Collection, Iterable, Iterator, Mapping, Sequence
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._project_index import ProjectIndexSet, SourceUnit


_FEWEST_SHARED: Final = 2
_FEWEST_WORDS: Final = 4
_WORD: Final = re.compile(r"[^\W\d_]+(?:'[^\W\d_]+)?")
_NAMED_VALUE: Final = re.compile(r"`[^`]*`|\b[a-z][a-z0-9]*(?:_[a-z0-9]+)+\b")
_RAISES: Final = re.compile(r"\braise\s+[\w.]+\(.*?\braise\s+[\w.]+\(", re.DOTALL)
_PLAIN_TEXT: Final = re.compile(r"""[^=]*=(['"])([^\\]*)\1""")
_ASCII_WORD: Final = re.compile(r"[A-Za-z]+")
_DUMPED_NAME: Final = re.compile(r"\b(?:id|attr)='(?:\w+\.)*(\w+)'")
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
_ROUTES: Final = "app/routes.py"
_ANSWERS: Final = (
    "    except LoanEndedError as error:\n"
    "        raise HTTPException(HTTPStatus.CONFLICT, error.reason) from error\n"
    "    except DeskClosedError as error:\n"
    "        raise HTTPException(HTTPStatus.LOCKED, error.reason) from error\n"
)
_ROUTE_IMPORTS: Final = (
    "from http import HTTPStatus\n\n"
    "from fastapi import HTTPException\n\n"
    "from app.errors import DeskClosedError, LoanEndedError\n\n\n"
)
_BORROW: Final = f"async def borrow(book, loans):\n    try:\n        return await loans.start(book)\n{_ANSWERS}"
_EXTEND: Final = f"async def extend(loan, loans):\n    try:\n        return await loans.extend(loan)\n{_ANSWERS}"
_MANAGER: Final = f"@contextmanager\ndef loan_errors():\n    try:\n        yield\n{_ANSWERS}"
_USES_MANAGER: Final = (
    "async def borrow(book, loans):\n    with loan_errors():\n        return await loans.start(book)\n\n\n"
    "async def extend(loan, loans):\n    with loan_errors():\n        return await loans.extend(loan)\n"
)
_ERRORS: Final = "class LoanEndedError(Exception): ...\n\n\nclass DeskClosedError(Exception): ...\n"


class _Error(NamedTuple):
    raised: str
    arguments: tuple[str, ...]


class _Place(NamedTuple):
    path: Path
    module: str
    name: str
    line: int
    column: int
    is_async: bool


class _Checks(NamedTuple):
    place: _Place
    errors: frozenset[_Error]


class _Handlers(NamedTuple):
    place: _Place
    handlers: frozenset[str]
    is_context_manager: bool


class _Index(NamedTuple):
    checks: Mapping[Path, Sequence[_Checks]]
    by_error: Mapping[_Error, Sequence[_Checks]]
    handlers: Mapping[Path, Sequence[_Handlers]]
    by_handler: Mapping[str, Sequence[_Handlers]]


_INDEXES: Final[WeakKeyDictionary[ProjectIndexSet, _Index]] = WeakKeyDictionary()
_SEARCHES: Final[WeakKeyDictionary[ProjectIndexSet, int]] = WeakKeyDictionary()
_MOST_SEARCHES: Final = 4
_MOST_MODULES: Final = 100


@final
class NoCopiedErrorChecks(ProjectRule):
    id = "no-copied-error-checks"
    code = "SARJ845"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Write checks and `except` blocks that raise the same errors once.",
        rationale=(
            "Two functions that raise the same two errors with the same words hold one set of rules twice. When the "
            "rules change, for example when a setting gets a second allowed value, the copy in the other module keeps "
            "the old ones, and one program refuses what the other accepts. The same happens to `except` blocks that "
            "turn known errors into answers: a new error, or a better answer, reaches one copy, and the others keep "
            "failing in the old way."
        ),
        remediation=(
            "Move the checks to one function that both modules import. Let it return the value that the checks lead "
            "to, and pass in what differs. Move repeated `except` blocks to a function with `@contextmanager` and run "
            "each caller's work inside it. When the two sets of rules only happen to agree today, suppress the finding "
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
                "Two functions, in one module or two, are also reported when a `try` in each has at least two equal "
                "`except` blocks that end by raising a new error. Everything in the block is compared except the name of "
                "the caught error, and other blocks of the same `try` may differ."
            ),
            (
                "An `except` block that reads `self` or a local variable from outside the block is ignored, because a "
                "shared one could not read it. So is one that can also return, yield, or leave or continue a loop."
            ),
            (
                "When one copy is a module-level context manager, only the other copies are reported. Otherwise, "
                "asynchronous and ordinary functions are not compared, because such pairs are often two versions of one "
                "client."
            ),
            (
                "Checks inside one module are not compared, and neither are packages with no first-party package in "
                "common. Two packages that share only a small one are compared, and the checks may not belong there."
            ),
            "One shared error or `except` block stays silent, because a missing record is often reported with the same words.",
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
                scenario="checks",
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
                scenario="checks",
            ),
            "copied-except-blocks": RuleExample(
                title="Two routes turn the same errors into the same answers",
                outcome=ExampleOutcome.MATCH,
                files={
                    "pyproject.toml": _PROJECT,
                    "app/__init__.py": '"""Library."""\n',
                    "app/errors.py": _ERRORS,
                    _ROUTES: f"{_ROUTE_IMPORTS}{_BORROW}\n\n{_EXTEND}",
                },
                focus_path=_ROUTES,
                expected_count=2,
                public=True,
                scenario="except-blocks",
            ),
            "one-context-manager": RuleExample(
                title="Both routes run inside one context manager",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "pyproject.toml": _PROJECT,
                    "app/__init__.py": '"""Library."""\n',
                    "app/errors.py": _ERRORS,
                    _ROUTES: f"from contextlib import contextmanager\n{_ROUTE_IMPORTS}{_MANAGER}\n\n{_USES_MANAGER}",
                },
                focus_path=_ROUTES,
                expected_count=0,
                public=True,
                scenario="except-blocks",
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
        ):
            return []
        unit = project.unit(context.path)
        index = None if unit is None else _index_if_any_in(unit, project)
        if unit is None or index is None:
            return []
        advice: dict[_Place, str] = {}
        for checks in index.checks.get(unit.path, ()):
            if (copy := _first_copy(checks, index, context, project)) is not None:
                advice[checks.place] = (
                    f"`{checks.place.name}` raises the same errors as `{copy.name}` in `{copy.module}`; "
                    "move the checks to one function that both call."
                )
        for handlers in index.handlers.get(unit.path, ()):
            if (same := _first_same_handlers(handlers, index, context, project)) is not None:
                advice.setdefault(handlers.place, _handlers_advice(handlers.place, same))
        return [
            Diagnostic(context.path, place.line, place.column + 1, self.code, message, severity=Severity.WARNING)
            for place, message in sorted(advice.items())
            if not context.suppressions.is_suppressed(place.line, self.code)
        ]


def _handlers_advice(place: _Place, same: _Handlers) -> str:
    copy = same.place
    if same.is_context_manager:
        return (
            f"`{place.name}` repeats the `except` blocks of `{copy.name}` in `{copy.module}`; "
            "run its work inside that context manager instead."
        )
    return (
        f"`{place.name}` and `{copy.name}` in `{copy.module}` have the same `except` blocks; "
        "write them once, in a context manager that both use."
    )


def _first_copy(checks: _Checks, index: _Index, context: PythonFileContext, project: ProjectIndexSet) -> _Place | None:
    others = {
        other.place
        for error in checks.errors
        for other in index.by_error[error]
        if other.place.path != checks.place.path
        and _count_without_names(checks.errors & other.errors) >= _FEWEST_SHARED
    }
    return next((other for other in _in_order(others) if _may_share(other, context, project)), None)


def _first_same_handlers(
    handlers: _Handlers, index: _Index, context: PythonFileContext, project: ProjectIndexSet
) -> _Handlers | None:
    others = {
        other
        for handler in handlers.handlers
        for other in index.by_handler[handler]
        if other.place != handlers.place
        and len(handlers.handlers & other.handlers) >= _FEWEST_SHARED
        and (other.is_context_manager or not handlers.is_context_manager)
        and (other.place.is_async == handlers.place.is_async or (other.is_context_manager and not other.place.is_async))
    }
    ordered = sorted(others, key=lambda item: (not item.is_context_manager, item.place.module, item.place.line))
    return next((other for other in ordered if _may_share(other.place, context, project)), None)


def _in_order(places: Collection[_Place]) -> Sequence[_Place]:
    return sorted(places, key=lambda place: (place.module, place.line))


def _may_share(other: _Place, context: PythonFileContext, project: ProjectIndexSet) -> bool:
    session = context.session
    return not session.nominal_project.proves_unlinked(context.path, other.path, session.first_party, project)


def _count_without_names(errors: Collection[_Error]) -> int:
    return len({(error.raised, *(_NAMED_VALUE.sub("", text) for text in error.arguments)) for error in errors})


def _index_if_any_in(unit: SourceUnit, project: ProjectIndexSet) -> _Index | None:
    if (cached := _INDEXES.get(project)) is not None:
        return cached
    if (module := unit.module) is None or (tree := unit.tree_without_keeping_it()) is None:
        return None
    wanted = [
        *([_words_of_error(error) for error in found.errors] for found in _checks(tree, unit, module)),
        *([_words_of_handler(handler) for handler in found.handlers] for found in _handlers(tree, unit, module)),
    ]
    if not wanted:
        return None
    searches = _SEARCHES[project] = _SEARCHES.get(project, 0) + 1
    if searches <= _MOST_SEARCHES:
        similar = [
            item for item in project.source_units if item.path == unit.path or _may_repeat(item, wanted, project)
        ]
        if len(similar) <= _MOST_MODULES:
            return _index_of(project, similar)
    index = _INDEXES[project] = _index_of(project, project.source_units)
    return index


def _words_of_error(error: _Error) -> tuple[str, ...]:
    texts = [text[2] for argument in error.arguments if (text := _PLAIN_TEXT.fullmatch(argument)) is not None]
    return _searchable(
        [error.raised.rpartition(".")[2], *_ASCII_WORD.findall(normalize("NFKC", " ".join(texts)))],
    )


def _words_of_handler(handler: str) -> tuple[str, ...]:
    return _searchable(_DUMPED_NAME.findall(handler))


def _searchable(words: Iterable[str]) -> tuple[str, ...]:
    return tuple(sorted({word for word in words if word.isascii()}, key=len, reverse=True))


def _may_repeat(unit: SourceUnit, wanted: Iterable[Sequence[tuple[str, ...]]], project: ProjectIndexSet) -> bool:
    return any(
        sum(project.unit_may_contain_all(unit, words) for words in repeated) >= _FEWEST_SHARED for repeated in wanted
    )


def _index_of(project: ProjectIndexSet, units: Iterable[SourceUnit]) -> _Index:
    checks: dict[Path, list[_Checks]] = defaultdict(list)
    by_error: dict[_Error, list[_Checks]] = defaultdict(list)
    handlers: dict[Path, list[_Handlers]] = defaultdict(list)
    by_handler: dict[str, list[_Handlers]] = defaultdict(list)
    for unit in units:
        if (
            (module := unit.module) is None
            or not is_reusable_module(unit.path)
            or not project.unit_may_match_regex(unit, _RAISES_BYTES, _RAISES)
            or project.is_generated_unit(unit)
            or (tree := unit.tree_without_keeping_it()) is None
        ):
            continue
        for found in _checks(tree, unit, module):
            checks[unit.path].append(found)
            for error in found.errors:
                by_error[error].append(found)
        for tried in _handlers(tree, unit, module):
            handlers[unit.path].append(tried)
            for handler in tried.handlers:
                by_handler[handler].append(tried)
    return _Index(checks, by_error, handlers, by_handler)


def _checks(tree: ast.Module, unit: SourceUnit, module: str) -> Iterator[_Checks]:
    for function in walk_ast(tree):
        if isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef):
            errors = frozenset(_errors(function, unit))
            if _count_without_names(errors) >= _FEWEST_SHARED:
                yield _Checks(_place(function, unit, module), errors)


def _handlers(tree: ast.Module, unit: SourceUnit, module: str) -> Iterator[_Handlers]:
    for found in handled_errors(tree, unit):
        if len(found.handlers) >= _FEWEST_SHARED:
            yield _Handlers(_place(found.function, unit, module), found.handlers, found.is_context_manager)


def _place(function: Function, unit: SourceUnit, module: str) -> _Place:
    return _Place(
        unit.path,
        module,
        function.name,
        function.lineno,
        function.col_offset,
        is_async=isinstance(function, ast.AsyncFunctionDef),
    )


def _errors(function: Function, unit: SourceUnit) -> Iterator[_Error]:
    nodes = list(own_nodes(function.body))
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
    return imported_name(value, unit) or "variable"


def _origin(raised: ast.expr, unit: SourceUnit) -> str | None:
    if (imported := imported_name(raised, unit)) is not None:
        return imported
    if not isinstance(raised, ast.Name):
        return None
    return raised.id if raised.id in BUILTINS else f"{unit.module}.{raised.id}"
