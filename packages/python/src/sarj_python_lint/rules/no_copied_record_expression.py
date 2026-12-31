import ast
from collections import defaultdict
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
from sarj_python_lint.rules._ast_names import terminal_name
from sarj_python_lint.rules._project_index import SymbolRef
from sarj_python_lint.rules._repeated_statements import is_reusable_module


if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._project_index import ProjectIndexSet, SourceUnit


_COMBINES: Final = (ast.BinOp, ast.BoolOp, ast.Compare, ast.IfExp)
_READS_ONLY: Final = (
    *_COMBINES,
    ast.Attribute,
    ast.Constant,
    ast.Name,
    ast.UnaryOp,
    ast.boolop,
    ast.cmpop,
    ast.expr_context,
    ast.operator,
    ast.unaryop,
)
_SCOPES: Final = (ast.AsyncFunctionDef, ast.ClassDef, ast.FunctionDef)
_FEWEST_FIELDS: Final = 2
_FEWEST_PLACES: Final = 3
_FEWEST_MODULES: Final = 2
_MOST_REEXPORTS: Final = 4
_RECORD: Final = "<record>"
_PROJECT: Final = '[project]\nname = "library"\nversion = "1"\n'
_LOANS: Final = (
    "from dataclasses import dataclass\nfrom datetime import date\n\n\n"
    "@dataclass(frozen=True)\nclass Loan:\n    due_on: date\n    extended_to: date | None = None\n"
)
_PROPERTY: Final = "\n    @property\n    def ends_on(self) -> date:\n        return self.extended_to or self.due_on\n"
_WRITTEN: Final = "{loan}.extended_to or {loan}.due_on"
_NOTICES: Final = "from app.loans import Loan\n\n\ndef remind(loan: Loan) -> str:\n    return f'Return it by {VALUE}'\n"
_FINES: Final = (
    "from datetime import date\n\nfrom app.loans import Loan\n\n\n"
    "def is_late(item: Loan, today: date) -> bool:\n    return today > (VALUE)\n\n\n"
    "def days_late(item: Loan, today: date) -> int:\n    return (today - (VALUE)).days\n"
)
_FOCUS: Final = "app/fines.py"


class _Record(NamedTuple):
    symbol: SymbolRef
    fields: Sequence[str]
    shape: str


class _Place(NamedTuple):
    path: Path
    start: tuple[int, int]
    end: tuple[int, int]
    record: _Record


class _Copies(NamedTuple):
    places: Mapping[Path, Sequence[_Place]]
    properties: Mapping[_Record, str]


class _Property(NamedTuple):
    method: ast.FunctionDef
    record: _Record


_COPIES: WeakKeyDictionary[ProjectIndexSet, _Copies] = WeakKeyDictionary()


@final
class NoCopiedRecordExpression(ProjectRule):
    id = "no-copied-record-expression"
    code = "SARJ844"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Work out a value from two fields of a class once, on that class.",
        rationale=(
            "An expression such as `loan.extended_to or loan.due_on` answers a question about the loan: when it ends. "
            "When a router, a service and a store each write it, nobody can see that they must agree. A copy that "
            "changes alone gives two answers for one record, and nothing fails."
        ),
        remediation=(
            "Add a property with a name for the answer to the class, such as `ends_on`, and read it in each place. "
            "When the class must stay plain data, use one function next to it. When the places only happen to agree "
            "today, suppress the finding and say why."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Reports every place once the same expression is written in at least three places and two modules. "
                "Two places, and any number in one module, stay silent, unless the class already has a property that "
                "returns the expression: then each place is reported, also on `self` in the methods of that class."
            ),
            (
                "Such a property must return the expression directly. A `cached_property` does not count, because it "
                "keeps its first value, and neither does a property of a parent class."
            ),
            (
                "The expression must combine at least two fields of one parameter with `or`, `and`, a comparison, "
                "arithmetic or `x if y else z`, and hold nothing else but constants and imported names. A call, a "
                "subscript, a second parameter or a local variable keeps it silent."
            ),
            (
                "The parameter needs an annotation that names a class of the project, alone or with `| None`, and must "
                "not be assigned again in the function. Values from a loop or a call are not followed, and `self` is "
                "not counted, so a count can be too low."
            ),
            (
                "A condition such as `if loan.due_on is None or loan.extended_to is None` stays silent, because a "
                "property would not tell the type checker that the fields are set. This also hides a condition that only "
                "joins two true-or-false fields."
            ),
            "The same expression on a class and on its subclass counts as two different ones.",
            "Tests, scripts, migrations and generated files are not checked, and neither are generated classes.",
        ),
        examples={
            "three-places": RuleExample(
                title="Two modules work out when a loan ends",
                outcome=ExampleOutcome.MATCH,
                files={
                    "pyproject.toml": _PROJECT,
                    "app/__init__.py": '"""Library."""\n',
                    "app/loans.py": _LOANS,
                    "app/notices.py": _NOTICES.replace("VALUE", _WRITTEN.format(loan="loan")),
                    _FOCUS: _FINES.replace("VALUE", _WRITTEN.format(loan="item")),
                },
                focus_path=_FOCUS,
                expected_count=2,
                public=True,
            ),
            "one-property": RuleExample(
                title="The loan says when it ends",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "pyproject.toml": _PROJECT,
                    "app/__init__.py": '"""Library."""\n',
                    "app/loans.py": _LOANS + _PROPERTY,
                    "app/notices.py": _NOTICES.replace("VALUE", "loan.ends_on"),
                    _FOCUS: _FINES.replace("(VALUE)", "item.ends_on"),
                },
                focus_path=_FOCUS,
                expected_count=0,
                public=True,
            ),
            "missed-by-the-property": RuleExample(
                title="One place still works out what the property gives",
                outcome=ExampleOutcome.MATCH,
                files={
                    "pyproject.toml": _PROJECT,
                    "app/__init__.py": '"""Library."""\n',
                    "app/loans.py": _LOANS + _PROPERTY,
                    "app/notices.py": _NOTICES.replace("VALUE", _WRITTEN.format(loan="loan")),
                },
                focus_path="app/notices.py",
                expected_count=1,
                public=False,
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
            or (unit := project.unit(context.path)) is None
        ):
            return []
        copies = _copies(project)
        return [
            Diagnostic(
                context.path,
                line,
                column + 1,
                self.code,
                _message(place.record, copies.properties.get(place.record)),
                severity=Severity.WARNING,
            )
            for place in copies.places.get(unit.path, ())
            for line, column in (place.start,)
            if not context.suppressions.is_suppressed(line, self.code)
        ]


def _message(record: _Record, existing: str | None) -> str:
    owner = record.symbol.name
    if existing is not None:
        return f"`{owner}.{existing}` already combines {_listed(record.fields)} in this way; read that property."
    return (
        f"Several places combine {_listed(record.fields)} of `{owner}` in this way; "
        f"write it once, as a property of `{owner}`, and read that."
    )


def _listed(names: Sequence[str]) -> str:
    *others, last = (f"`{name}`" for name in names)
    return f"{', '.join(others)} and {last}"


def _copies(project: ProjectIndexSet) -> _Copies:
    if (cached := _COPIES.get(project)) is not None:
        return cached
    found: dict[_Record, list[_Place]] = defaultdict(list)
    properties: dict[_Record, str] = {}
    for unit in project.source_units:
        if (
            is_reusable_module(unit.path)
            and not project.is_generated_unit(unit)
            and (tree := unit.tree_without_keeping_it()) is not None
        ):
            answers = tuple(_properties(unit, tree))
            for answer in answers:
                properties.setdefault(answer.record, answer.method.name)
            for place in (*_module_places(project, unit, tree), *_places_on_self(unit, tree, answers)):
                found[place.record].append(place)
    copied: dict[Path, list[_Place]] = defaultdict(list)
    for record, places in found.items():
        if record in properties or (
            len(places) >= _FEWEST_PLACES and len({place.path for place in places}) >= _FEWEST_MODULES
        ):
            for place in places:
                copied[place.path].append(place)
    copies = _Copies({path: list(_outermost(places)) for path, places in copied.items()}, properties)
    _COPIES[project] = copies
    return copies


def _properties(unit: SourceUnit, tree: ast.Module) -> Iterator[_Property]:
    if unit.module is None:
        return
    for owner in tree.body:
        if not isinstance(owner, ast.ClassDef):
            continue
        for method in owner.body:
            match method:
                case ast.FunctionDef(
                    args=ast.arguments(args=[ast.arg(arg=receiver)]),
                    body=[ast.Return(value=ast.expr() as value)]
                    | [ast.Expr(value=ast.Constant()), ast.Return(value=ast.expr() as value)],
                ) if (
                    isinstance(value, _COMBINES)
                    and any(terminal_name(decorator) == "property" for decorator in method.decorator_list)
                    and _only_parameter(value, (receiver,)) is not None
                    and len(fields := _fields(value, receiver)) >= _FEWEST_FIELDS
                    and (shape := _shape(value, receiver, unit, ())) is not None
                ):
                    yield _Property(method, _Record(SymbolRef(unit.module, owner.name), fields, shape))
                case _:
                    pass


def _places_on_self(unit: SourceUnit, tree: ast.Module, answers: Sequence[_Property]) -> Iterator[_Place]:
    answered = {answer.record for answer in answers}
    answering = {answer.method for answer in answers}
    symbols = {answer.record.symbol.name: answer.record.symbol for answer in answers}
    for owner in tree.body:
        if not isinstance(owner, ast.ClassDef) or (symbol := symbols.get(owner.name)) is None:
            continue
        for method in owner.body:
            if (
                isinstance(method, ast.FunctionDef | ast.AsyncFunctionDef)
                and method not in answering
                and not any(terminal_name(item) in {"classmethod", "staticmethod"} for item in method.decorator_list)
                and (positional := (*method.args.posonlyargs, *method.args.args))
            ):
                yield from (
                    place
                    for place in _places_in(method, unit, (positional[0].arg,), lambda _, known=symbol: known)
                    if place.record in answered
                )


def _outermost(places: Collection[_Place]) -> Iterator[_Place]:
    end = (0, 0)
    for place in sorted(places, key=lambda item: (item.start, tuple(-part for part in item.end))):
        if place.end > end:
            end = place.end
            yield place


def _module_places(project: ProjectIndexSet, unit: SourceUnit, tree: ast.Module) -> Iterator[_Place]:
    for function in walk_ast(tree):
        if not isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        parameters = {
            parameter.arg: parameter.annotation
            for parameter in (*function.args.posonlyargs, *function.args.args, *function.args.kwonlyargs)
        }
        if any(parameters.values()):
            yield from _places_in(
                function, unit, parameters, lambda name, known=parameters: _project_class(project, unit, known[name])
            )


def _places_in(
    function: ast.FunctionDef | ast.AsyncFunctionDef,
    unit: SourceUnit,
    parameters: Collection[str],
    class_of: Callable[[str], SymbolRef | None],
) -> Iterator[_Place]:
    for node in _own_expressions(function):
        if (
            (name := _only_parameter(node, parameters)) is not None
            and len(fields := _fields(node, name)) >= _FEWEST_FIELDS
            and (symbol := class_of(name)) is not None
            and (shape := _shape(node, name, unit, _rebound_names(function))) is not None
        ):
            yield _Place(
                unit.path,
                (node.lineno, node.col_offset),
                (node.end_lineno or node.lineno, node.end_col_offset or node.col_offset),
                _Record(symbol, fields, shape),
            )


def _own_expressions(
    function: ast.FunctionDef | ast.AsyncFunctionDef,
) -> Iterator[ast.BinOp | ast.BoolOp | ast.Compare | ast.IfExp]:
    pending: list[tuple[ast.AST, bool]] = [(statement, False) for statement in function.body]
    while pending:
        node, is_condition = pending.pop()
        if isinstance(node, _SCOPES):
            continue
        if isinstance(node, _COMBINES) and not (is_condition and _tests_a_value(node)):
            yield node
        conditions = _conditions(node, is_condition=is_condition)
        pending.extend((child, child in conditions) for child in child_nodes(node))


def _conditions(node: ast.AST, *, is_condition: bool) -> Sequence[ast.expr]:
    match node:
        case (
            ast.If(test=test)
            | ast.While(test=test)
            | ast.IfExp(test=test)
            | ast.Assert(test=test)
            | ast.UnaryOp(op=ast.Not(), operand=test)
            | ast.match_case(guard=ast.expr() as test)
        ):
            return (test,)
        case ast.comprehension(ifs=tests):
            return tests
        case ast.BoolOp(values=values) if is_condition:
            return values
        case _:
            return ()


def _tests_a_value(node: ast.expr) -> bool:
    match node:
        case ast.BoolOp(values=values):
            return any(_tests_a_value(value) for value in values)
        case ast.UnaryOp(op=ast.Not(), operand=operand):
            return _tests_a_value(operand)
        case ast.Attribute() | ast.Compare(ops=[ast.Is() | ast.IsNot()], comparators=[ast.Constant(value=None)]):
            return True
        case _:
            return False


def _only_parameter(node: ast.expr, parameters: Collection[str]) -> str | None:
    read: set[str] = set()
    for part in walk_ast(node):
        if not isinstance(part, _READS_ONLY):
            return None
        if isinstance(part, ast.Name) and part.id in parameters:
            read.add(part.id)
    return read.pop() if len(read) == 1 else None


def _fields(node: ast.expr, parameter: str) -> tuple[str, ...]:
    return tuple(
        sorted(
            {
                part.attr
                for part in walk_ast(node)
                if isinstance(part, ast.Attribute) and isinstance(part.value, ast.Name) and part.value.id == parameter
            }
        )
    )


def _rebound_names(function: ast.FunctionDef | ast.AsyncFunctionDef) -> frozenset[str]:
    names: set[str] = set()
    for statement in function.body:
        for node in walk_ast(statement):
            match node:
                case ast.Name(id=name, ctx=ast.Store() | ast.Del()):
                    names.add(name)
                case ast.arg(arg=name):
                    names.add(name)
                case (
                    ast.ExceptHandler(name=str() as name)
                    | ast.MatchAs(name=str() as name)
                    | ast.MatchStar(name=str() as name)
                    | ast.MatchMapping(rest=str() as name)
                ):
                    names.add(name)
                case _:
                    pass
    return frozenset(names)


def _project_class(project: ProjectIndexSet, unit: SourceUnit, annotation: ast.expr | None) -> SymbolRef | None:
    match annotation:
        case ast.BinOp(left=named, op=ast.BitOr(), right=ast.Constant(value=None)):
            pass
        case ast.BinOp(left=ast.Constant(value=None), op=ast.BitOr(), right=named):
            pass
        case None:
            return None
        case _:
            named = annotation
    symbol = project.resolve(unit, named)
    for _ in range(_MOST_REEXPORTS):
        if (
            symbol is None
            or (owner := project.source_unit(symbol.module)) is None
            or not is_reusable_module(owner.path)
            or project.is_generated_unit(owner)
        ):
            return None
        if (reexported := owner.imports.get(symbol.name)) is None:
            break
        symbol = reexported
    else:
        return None
    tree = owner.tree_without_keeping_it()
    is_class = tree is not None and any(
        isinstance(statement, ast.ClassDef) and statement.name == symbol.name for statement in tree.body
    )
    return symbol if is_class else None


def _shape(node: ast.expr, parameter: str, unit: SourceUnit, rebound: Collection[str]) -> str | None:
    if parameter in rebound:
        return None
    names: dict[str, str] = {parameter: _RECORD}
    for part in walk_ast(node):
        if isinstance(part, ast.Name) and part.id not in names:
            if part.id in rebound or (symbol := unit.imports.get(part.id)) is None:
                return None
            names[part.id] = f"{symbol.module}.{symbol.name}"
    return _described(node, names)


def _described(node: ast.AST, names: Mapping[str, str]) -> str:
    match node:
        case ast.Name(id=name):
            return names[name]
        case ast.Attribute(value=value, attr=attr):
            return f"{_described(value, names)}.{attr}"
        case ast.Constant(value=value):
            return repr(value)
        case _:
            return f"{type(node).__name__}({', '.join(_described(child, names) for child in child_nodes(node))})"
