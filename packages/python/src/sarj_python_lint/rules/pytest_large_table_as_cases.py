import ast
import builtins
from dataclasses import dataclass
import types
from typing import TYPE_CHECKING, ClassVar, Final, final, override

from sarj_python_lint._fixes import python_source_hash
from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    Fix,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
    TextEdit,
)
from sarj_python_lint.rules._annotation_semantics import bit_or_members
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._ast_names import expression_root
from sarj_python_lint.rules._comments import comment_line_numbers
from sarj_python_lint.rules._docstrings import without_docstring
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules._pytest import collected_unit_tests
from sarj_python_lint.rules._pytest_config import conftest_trees
from sarj_python_lint.rules._test_composition import call_arguments


if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence, Set as AbstractSet

    from pydantic import NonNegativeInt

    from sarj_python_lint._file_context import PythonFileContext


_MIN_ROWS = 8
_MIN_LITERAL_OR_NAMED_ROWS = 4
_MIN_NAMED_LITERAL_ROWS = 3
_MAX_STATEMENTS = 3
_PYTEST_WITH_SUBTESTS = (9, 1)
_BUILTINS = frozenset(dir(builtins))
_PARAMETRIZE = "pytest.mark.parametrize"
_TEXT_METHODS = frozenset(
    {"capitalize", "format", "join", "lower", "lstrip", "replace", "rstrip", "strip", "title", "upper", "zfill"}
)
_PER_CASE_HOOKS = frozenset({"setup_function", "teardown_function", "setup_method", "teardown_method"})
_CONFTEST_HOOKS = ("pytest_fixture_setup", "pytest_pyfunc_call", "pytest_runtest_")
_INFERRED_TYPES = frozenset({"bool", "bytes", "float", "int", "object", "str", "tuple"})
_INVARIANT_BUILDERS = frozenset({"dict", "frozenset", "list", "set"})
_SCALARS: Final[Mapping[str, AbstractSet[str]]] = {
    "bool": {"bool"},
    "bytes": {"bytes"},
    "float": {"bool", "float", "int"},
    "int": {"bool", "int"},
    "object": set(),
    "str": {"str"},
}
_READ_ONLY_CONTAINERS: Final[Mapping[str, str]] = {
    "collections.abc.Mapping": "dict",
    "collections.abc.Sequence": "list",
}
_JSON_VALUE: Final = "pydantic.JsonValue"
_CASE = "case"
_CASES = "cases"
_FIXTURE = "fixture"
_SUBTESTS = "subtests"
_ADDED_NAMES = frozenset({_CASE, _SUBTESTS})
_SCOPE_READERS = frozenset({"locals", "vars", "dir", "eval", "exec", "f_locals"})
_TAKEN_NAMES = frozenset({"msg", "pytest", "self"})
_DECORATED = (ast.AsyncFunctionDef, ast.ClassDef, ast.FunctionDef)
_NOT_STRAIGHT = (
    ast.AsyncFor,
    ast.AsyncFunctionDef,
    ast.AsyncWith,
    ast.Await,
    ast.ClassDef,
    ast.Delete,
    ast.For,
    ast.FunctionDef,
    ast.Global,
    ast.If,
    ast.Import,
    ast.ImportFrom,
    ast.Lambda,
    ast.Match,
    ast.Nonlocal,
    ast.Return,
    ast.Try,
    ast.TryStar,
    ast.While,
    ast.Yield,
    ast.YieldFrom,
)
_SCOPES = (
    ast.AsyncFunctionDef,
    ast.ClassDef,
    ast.DictComp,
    ast.FunctionDef,
    ast.GeneratorExp,
    ast.Lambda,
    ast.ListComp,
    ast.SetComp,
)
_PROJECT = '[project]\nname = "shop"\n\n[dependency-groups]\ndev = ["pytest>=9.1"]\n'
_BAD = """\
import pytest

from shop.phone import is_mobile


@pytest.mark.parametrize("number", ["0501", "0502", "0503", "0504", "0505", "0506", "0507", "0508"])
def test_accepts_mobile_numbers(number: str) -> None:
    assert is_mobile(number)
"""
_GOOD = """\
import pytest

from shop.phone import is_mobile


def test_accepts_mobile_numbers(subtests: pytest.Subtests) -> None:
    for number in ["0501", "0502", "0503", "0504", "0505", "0506", "0507", "0508"]:
        with subtests.test(number=number):
            assert is_mobile(number)
"""


@final
class PytestLargeTableAsCases(Rule):
    id: str = "pytest-large-table-as-cases"
    code: str = "SARJ804"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Check a large table of inputs as subtests of one test instead of one test case per row.",
        rationale=(
            "A table of plain inputs checks one behavior, yet pytest registers, schedules and reports every row as "
            "its own test. Large tables hide how many behaviors a suite covers and push it over its case budget. "
            "Subtests keep every row, still run the rows after a failure and name the failing one."
        ),
        remediation=(
            "Loop over the table and wrap each row in `with subtests.test(...)`. Keep pytest.mark.parametrize "
            "when each case needs its own fixtures, marks or process state."
        ),
        category=RuleCategory.TESTING,
        autofix=AutofixPolicy.SAFE,
        limitations=(
            f"Reports synchronous default-collected tests whose only decorator is one parametrize with a literal table, whose only parameters are the table's columns, and whose body is at most {_MAX_STATEMENTS} straight-line statements.",
            f"The limit is {_MIN_LITERAL_OR_NAMED_ROWS} rows for literal data or distinct literal string IDs on every row, {_MIN_NAMED_LITERAL_ROWS} when both apply, and {_MIN_ROWS} otherwise. Literal data includes constants, signed numbers and nested tuples, lists, sets or dicts of literals, including rows named with pytest.param.",
            f"Below {_MIN_ROWS} rows, nonliteral tables are reported only when ancestor directories have no conftest or recognized INI-style config and their pytest TOML settings contain only collection options. These findings require a manual rewrite to preserve collection-time behavior.",
            "The nearest pyproject.toml must require pytest 9.1 or later. Pytest 9.0 added the subtests fixture but fails under pytest-xdist when a row value, such as an enum member, cannot be serialized.",
            "Tests with loops, branches, nested functions, attribute or item assignment, returns or awaits are not reported. Neither are decorated classes. An autouse fixture, setup or teardown function, or pytestmark exempts its whole module when declared at module level and only its own class when declared inside a class. Either way, the fix is withheld throughout the file.",
            "The fix is withheld when a conftest.py up to the pytest configuration holds an autouse fixture or a per-test hook, or when that configuration sets `usefixtures`: these would run once for the whole table. A pytest-timeout limit then covers the whole table. Autouse fixtures and hooks of plugins or imported from another module are not visible to the rule. Suppress the finding when a row needs state they reset.",
            "Tables built at runtime and rows carrying marks are not reported.",
            "The fix keeps distinct literal row ids as subtest names. It is withheld for other ids, aliases of pytest.param, tests that use self or inspect local variables, and visible overrides of the subtests fixture.",
            "The fix also skips comments it would move, names the table and the test share, a name assigned inside a with statement that later statements could read, assignment expressions, multi-line strings in the body, and column annotations that hold the only use of a name in the module, such as an import.",
            "After the fix the table is evaluated when the test runs, not at import. The fix is withheld when the module binds or deletes a name used in the table again below the test, or when a row uses a name that a function of the file declares `global`, stores an item or attribute of, or calls a method of as a statement, such as `CASES.append(1)`; changes made to such an object in other ways or files are not detected.",
            "The fix drops the column annotations, so it is also withheld when a type checker would infer another type from the rows: list, dict and set displays or constructor calls, plain values for an alias or a named type, lambdas with parameters, any other value that is not text, a constant of the file, a member or instance of the annotated class itself, or the result of a function of the file declared to return the annotated type, and rows written as lists when the table has several columns.",
        ),
        examples={
            "one-case-per-row": RuleExample(
                title="Eight numbers register eight tests",
                outcome=ExampleOutcome.MATCH,
                files={"pyproject.toml": _PROJECT, "tests/test_phone.py": _BAD},
                fixed_files={"tests/test_phone.py": _GOOD},
                focus_path="tests/test_phone.py",
                expected_count=1,
                public=True,
            ),
            "one-test-with-subtests": RuleExample(
                title="One test reports each number as a subtest",
                outcome=ExampleOutcome.NO_MATCH,
                files={"pyproject.toml": _PROJECT, "tests/test_phone.py": _GOOD},
                focus_path="tests/test_phone.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description: str = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        tree = context.tree
        if (
            tree is None
            or context.generated
            or "parametrize" not in context.symbol_source
            or not is_test_path(context.path)
        ):
            return []
        prepared = _prepared_scopes(tree)
        if tree in prepared:
            return []
        tables = [
            table
            for test in collected_unit_tests(tree, context.imports)
            if (table := _table(test, context)) is not None and context.parents[test] not in prepared
        ]
        if not tables or not context.session.python_target.requires_minimum(
            context.path, "pytest", _PYTEST_WITH_SUBTESTS
        ):
            return []
        fixes = self._table_fixes(tables, tree, context) if not prepared else {}
        return [
            Diagnostic(
                path=context.path,
                line=table.test.lineno,
                col=table.test.col_offset + 1,
                code=self.code,
                severity=Severity.WARNING,
                message=(
                    f"`{table.test.name}` registers one test for each of its {len(table.rows)} rows; loop over the "
                    "table and check each row in `with subtests.test(...)`."
                ),
                fixes=fixes.get(table, ()),
            )
            for table in tables
            if not context.suppressions.is_suppressed(table.test.lineno, self.code)
        ]

    def _table_fixes(
        self, tables: Sequence[_Table], tree: ast.Module, context: PythonFileContext
    ) -> dict[_Table, tuple[Fix, ...]]:
        candidates = [table for table in tables if len(table.rows) >= _MIN_ROWS or _literal_table(table, context)]
        if not candidates or not _runs_each_case_alone(context) or _shadows_subtests(tree) or _reads_scope(tree):
            return {}
        return {
            table: _fixes(table, context)
            for table in candidates
            if not context.suppressions.is_suppressed(table.test.lineno, self.code)
            and _keeps_names_in_use(table, candidates, tree, context)
        }


@dataclass(frozen=True, slots=True)
class _Table:
    test: ast.FunctionDef
    decorator: ast.Call
    names: tuple[str, ...]
    unpacks: bool
    values: ast.List | ast.Tuple
    ids: ast.expr | None

    @property
    def rows(self) -> list[ast.expr]:
        return self.values.elts


def _prepared_scopes(tree: ast.Module) -> set[ast.AST]:
    scopes: set[ast.AST] = set()
    for statement in tree.body:
        if _prepares_each_case(statement):
            if not isinstance(statement, ast.ClassDef):
                return {tree}
            scopes.add(statement)
    return scopes


def _prepares_each_case(tree: ast.AST) -> bool:
    return any(
        (isinstance(node, ast.keyword) and node.arg == "autouse")
        or (isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in _PER_CASE_HOOKS)
        or (isinstance(node, ast.Name) and node.id == "pytestmark")
        for node in walk_ast(tree)
    )


def _runs_each_case_alone(context: PythonFileContext) -> bool:
    config = context.session.pytest_config.nearest(context.path)
    return (config is None or not config.uses_fixtures) and not any(
        tree is None or _prepares_each_case(tree) or _hooks_into_each_case(tree) or _shadows_subtests(tree)
        for tree in conftest_trees(context.path, config)
    )


def _shadows_subtests(tree: ast.Module) -> bool:
    return any(_bound_name(node) == _SUBTESTS for node in walk_ast(tree)) or any(
        _may_name_subtests(keyword) for call in _fixture_makers(tree) for keyword in call.keywords
    )


def _fixture_makers(tree: ast.Module) -> Sequence[ast.Call]:
    calls = [node for node in walk_ast(tree) if isinstance(node, ast.Call)]
    decorators = {
        id(decorator) for node in walk_ast(tree) if isinstance(node, _DECORATED) for decorator in node.decorator_list
    }
    called = decorators.union(id(call.func) for call in calls)
    if any(_names_fixture(node) and id(node) not in called for node in walk_ast(tree)):
        return calls
    return [call for call in calls if id(call) in decorators or _names_fixture(call.func)]


def _names_fixture(node: ast.AST) -> bool:
    match node:
        case ast.Name(id=name) | ast.Attribute(attr=name):
            return name == _FIXTURE
        case ast.alias(name=name, asname=asname):
            return name == _FIXTURE and asname not in {None, _FIXTURE}
        case _:
            return False


def _may_name_subtests(keyword: ast.keyword) -> bool:
    return keyword.arg is None or (
        keyword.arg == "name" and (not isinstance(keyword.value, ast.Constant) or keyword.value.value == _SUBTESTS)
    )


def _reads_scope(tree: ast.Module) -> bool:
    for node in walk_ast(tree):
        match node:
            case (
                ast.Name(id=name) | ast.Attribute(attr=name) | ast.alias(name=name) | ast.Constant(value=str() as name)
            ):
                if name in _SCOPE_READERS:
                    return True
            case _:
                pass
    return False


def _hooks_into_each_case(conftest: ast.Module) -> bool:
    return any(
        isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith(_CONFTEST_HOOKS)
        for node in walk_ast(conftest)
    )


def _table(test: ast.FunctionDef | ast.AsyncFunctionDef, context: PythonFileContext) -> _Table | None:
    match test:
        case ast.FunctionDef(decorator_list=[ast.Call() as decorator]):
            pass
        case _:
            return None
    if context.imports.resolved_qualified_name(decorator.func) != _PARAMETRIZE or not _straight_line(test):
        return None
    arguments = call_arguments(decorator, ("argnames", "argvalues"))
    if arguments is None or not arguments.keys() <= {"argnames", "argvalues", "ids"}:
        return None
    names = _argument_names(arguments.get("argnames"))
    values = arguments.get("argvalues")
    if (
        names is None
        or not isinstance(values, (ast.List, ast.Tuple))
        or len(values.elts) < _MIN_NAMED_LITERAL_ROWS
        or not _takes_only(test, names, context)
        or any(isinstance(row, ast.Starred) or _has_marks(row, context) for row in values.elts)
    ):
        return None
    argnames = arguments["argnames"]
    unpacks = len(names) > 1 or not (
        isinstance(argnames, ast.Constant) and isinstance(argnames.value, str) and "," not in argnames.value
    )
    table = _Table(test, decorator, names, unpacks, values, arguments.get("ids"))
    return table if _large_table(table, context) else None


def _large_table(table: _Table, context: PythonFileContext) -> bool:
    if len(table.rows) >= _MIN_ROWS:
        return True
    enough_rows = len(table.rows) >= _MIN_LITERAL_OR_NAMED_ROWS
    if _literal_table(table, context):
        return enough_rows or bool(_row_names(table, context))
    if not enough_rows or not _row_names(table, context):
        return False
    return _can_share_short_item(context)


def _can_share_short_item(context: PythonFileContext) -> bool:
    tree = context.tree
    return (
        tree is not None
        and not _declares_plugins(tree)
        and context.session.pytest_config.has_collection_only_ancestry(context.path)
    )


def _declares_plugins(tree: ast.Module) -> bool:
    return any(_bound_name(node) == "pytest_plugins" for node in walk_ast(tree))


def _literal_table(table: _Table, context: PythonFileContext) -> bool:
    return all(_literal_row(row, context) for row in table.rows)


def _literal_row(row: ast.expr, context: PythonFileContext) -> bool:
    values = [row]
    if isinstance(row, ast.Call) and _is_param(row, context):
        match row.keywords:
            case [ast.keyword(arg="id", value=ast.Constant(value=str()))] if row.args:
                values = row.args
            case _:
                return False
    return all(_literal_value(value) for value in values)


def _literal_value(value: ast.expr) -> bool:
    match value:
        case ast.Tuple(elts=items) | ast.List(elts=items) | ast.Set(elts=items):
            return all(_literal_value(item) for item in items)
        case ast.Dict(keys=keys, values=values):
            return all(
                key is not None and _literal_value(key) and _literal_value(item)
                for key, item in zip(keys, values, strict=True)
            )
        case ast.UnaryOp(op=ast.UAdd() | ast.USub(), operand=ast.Constant(value=number)):
            return type(number) in {int, float, complex}
        case _:
            return isinstance(value, ast.Constant)


def _straight_line(test: ast.FunctionDef) -> bool:
    nodes = _nodes(without_docstring(test.body))
    return 0 < sum(isinstance(node, ast.stmt) for node in nodes) <= _MAX_STATEMENTS and not any(
        isinstance(node, _NOT_STRAIGHT)
        or (isinstance(node, (ast.Attribute, ast.Subscript)) and not isinstance(node.ctx, ast.Load))
        for node in nodes
    )


def _argument_names(node: ast.expr | None) -> tuple[str, ...] | None:
    match node:
        case ast.Constant(value=str() as listed):
            stripped = (name.strip() for name in listed.split(","))
            return tuple(name for name in stripped if name)
        case ast.List(elts=elements) | ast.Tuple(elts=elements):
            names = tuple(
                element.value
                for element in elements
                if isinstance(element, ast.Constant) and isinstance(element.value, str)
            )
            return names if len(names) == len(elements) else None
        case _:
            return None


def _takes_only(test: ast.FunctionDef, names: tuple[str, ...], context: PythonFileContext) -> bool:
    arguments = test.args
    if arguments.posonlyargs or arguments.vararg or arguments.kwarg or arguments.defaults or test.type_params:
        return False
    taken = [argument.arg for argument in (*arguments.args, *arguments.kwonlyargs)]
    owner = context.parents.get(test)
    if isinstance(owner, ast.ClassDef) and (owner.decorator_list or not taken or taken.pop(0) != "self"):
        return False
    return bool(names) and sorted(taken) == sorted(names)


def _is_param(row: ast.expr, context: PythonFileContext) -> bool:
    return isinstance(row, ast.Call) and context.imports.resolved_qualified_name(row.func) == "pytest.param"


def _has_marks(row: ast.expr, context: PythonFileContext) -> bool:
    return (
        isinstance(row, ast.Call) and _is_param(row, context) and any(keyword.arg != "id" for keyword in row.keywords)
    )


def _fixes(table: _Table, context: PythonFileContext) -> tuple[Fix, ...]:
    test = table.test
    if test.end_lineno is None or not _rewritable(table, context) or (named := _named_rows(table, context)) is None:
        return ()
    indent = " " * test.col_offset
    method = isinstance(context.parents.get(test), ast.ClassDef)
    returns = f" -> {_segment(test.returns, context)}" if test.returns is not None else ""
    loop = _loop(table, named, f"{indent}    ", context)
    documentation = _lines(test.body[0], context) if len(without_docstring(test.body)) < len(test.body) else []
    replacement = "\n".join(
        [
            f"def {test.name}({'self, ' if method else ''}{_SUBTESTS}: pytest.Subtests){returns}:",
            *documentation,
            *loop.header,
            *_checked_row(test, f"{indent}        ", f"{_SUBTESTS}.test({loop.label})", context),
        ]
    )
    start = table.decorator
    end_column = len(context.source_lines[test.end_lineno - 1].rstrip().encode()) + 1
    return (
        Fix(
            "Check each row as a subtest",
            AutofixPolicy.SAFE,
            python_source_hash(context.source),
            (TextEdit(start.lineno, start.col_offset, test.end_lineno, end_column, replacement),),
        ),
    )


@dataclass(frozen=True, slots=True)
class _Loop:
    header: tuple[str, ...]
    label: str


def _loop(table: _Table, named: Sequence[Sequence[str]], indent: str, context: PythonFileContext) -> _Loop:
    column = None if _infers_columns(table, context) else _column_type(table, context)
    if not named:
        target = ", ".join(table.names) if len(table.names) > 1 or not table.unpacks else f"({''.join(table.names)},)"
        rows = _segment(table.values, context)
        label = ", ".join(f"{name}={name}" for name in table.names)
        if column is None:
            return _Loop((f"{indent}for {target} in {rows}:",), label)
        return _Loop((f"{indent}{_CASES}: list[{column}] = {rows}", f"{indent}for {target} in {_CASES}:"), label)
    target = ", ".join((_CASE, *table.names))
    if column is None:
        rows = "".join(f"{indent}    ({', '.join(cells)}),\n" for cells in named)
        return _Loop((f"{indent}for {target} in [\n{rows}{indent}]:",), _CASE)
    rows = "".join(f"{indent}    {': '.join(cells)},\n" for cells in named)
    return _Loop(
        (
            f"{indent}{_CASES}: dict[str, {column}] = {{\n{rows}{indent}}}",
            f"{indent}for {target} in {_CASES}.items():",
        ),
        _CASE,
    )


def _rewritable(table: _Table, context: PythonFileContext) -> bool:
    return _keeps_layout(table, context) and _keeps_names(table, context) and _keeps_column_types(table, context)


def _keeps_names_in_use(table: _Table, tables: Sequence[_Table], tree: ast.Module, context: PythonFileContext) -> bool:
    dropped = {id(node) for other in tables for node in _annotation_names(other)}
    used = {node.id for node in walk_ast(tree) if isinstance(node, ast.Name) and id(node) not in dropped}
    return (
        table.test.name not in used
        and (
            not _infers_columns(table, context) or all(node.id in used | _BUILTINS for node in _annotation_names(table))
        )
        and not any(
            (isinstance(node, ast.Attribute) and node.attr == table.test.name)
            or (isinstance(node, ast.Constant) and node.value == table.test.name)
            for node in walk_ast(tree)
        )
    )


def _annotation_names(table: _Table) -> list[ast.Name]:
    arguments = (*table.test.args.args, *table.test.args.kwonlyargs)
    return [
        node
        for argument in arguments
        if argument.annotation is not None
        for node in walk_ast(argument.annotation)
        if isinstance(node, ast.Name)
    ]


def _keeps_layout(table: _Table, context: PythonFileContext) -> bool:
    test = table.test
    body = without_docstring(test.body)
    first = body[0] if body else test
    comments = comment_line_numbers(context.source)
    inside_table = {*_table_lines(table)} - {table.values.end_lineno}
    before_body = {*range(table.decorator.lineno, first.lineno)} - inside_table
    source = context.source_lines
    return (
        "\r" not in context.source
        and before_body.isdisjoint(comments)
        and source[first.lineno - 1][: first.col_offset] == " " * (test.col_offset + 4)
        and source[table.decorator.lineno - 1].encode()[: table.decorator.col_offset].strip() == b"@"
        and source[table.decorator.lineno - 1].encode()[table.decorator.col_offset - 1 :].startswith(b"@")
        and ";" not in source[(test.end_lineno or test.lineno) - 1]
        and not _has_trailing_body_comment(test, source)
        and not any(
            isinstance(node, (ast.Constant, ast.JoinedStr, ast.TemplateStr)) and node.end_lineno != node.lineno
            for node in _nodes(body)
        )
    )


def _has_trailing_body_comment(test: ast.FunctionDef, lines: Sequence[str]) -> bool:
    following = next((line for line in lines[test.end_lineno or test.lineno :] if line.strip()), "")
    return following.lstrip().startswith("#") and len(following) - len(following.lstrip()) > test.col_offset


def _keeps_names(table: _Table, context: PythonFileContext) -> bool:
    body = [node for node in _nodes(without_docstring(table.test.body)) if isinstance(node, ast.Name)]
    columns = {*table.names}
    stored = {node.id for node in body if isinstance(node.ctx, ast.Store)}
    loaded = {node.id for node in walk_ast(table.values) if isinstance(node, ast.Name)}
    return (
        ast.unparse(table.decorator.func) == _PARAMETRIZE
        and loaded.isdisjoint(stored | columns | _ADDED_NAMES | _class_names(table.test, context))
        and _ADDED_NAMES.isdisjoint({node.id for node in body} | columns)
        and all(node.id != "self" for node in body)
        and columns.isdisjoint(_TAKEN_NAMES)
        and "pytest" not in stored
        and not any(isinstance(node, ast.NamedExpr) for node in walk_ast(table.values))
        and loaded.isdisjoint(_names_bound_below(table.test, context))
        and loaded.isdisjoint(name for node in context.nodes(ast.Global) for name in node.names)
        and loaded.isdisjoint(_names_changed_in_place(context))
        and not _may_keep_an_earlier_value(without_docstring(table.test.body))
    )


def _names_bound_below(test: ast.FunctionDef, context: PythonFileContext) -> frozenset[str]:
    tree = context.tree
    if tree is None:
        return frozenset()
    end = test.end_lineno or test.lineno
    return frozenset(
        name
        for node in _nodes([statement for statement in tree.body if statement.lineno > end])
        if (name := _bound_name(node)) is not None and _in_module_scope(node, context)
    )


def _names_changed_in_place(context: PythonFileContext) -> frozenset[str]:
    stored = (node for node in context.nodes(ast.Attribute, ast.Subscript) if isinstance(node.ctx, ast.Store | ast.Del))
    called = (
        node.value.func
        for node in context.nodes(ast.Expr)
        if isinstance(node.value, ast.Call) and isinstance(node.value.func, ast.Attribute)
    )
    return frozenset(name for node in (*stored, *called) if (name := expression_root(node)) is not None)


def _in_module_scope(node: ast.AST, context: PythonFileContext) -> bool:
    owner = context.parents.get(node)
    while owner is not None and not isinstance(owner, _SCOPES):
        owner = context.parents.get(owner)
    return owner is None


def _may_keep_an_earlier_value(body: Sequence[ast.stmt]) -> bool:
    if any(isinstance(node, ast.NamedExpr) for node in _nodes(body)):
        return True
    return len(body) > 1 and any(
        isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store)
        for statement in body
        if isinstance(statement, ast.With)
        for part in (*statement.items[1:], *statement.body)
        for node in walk_ast(part)
    )


def _nodes(body: Sequence[ast.stmt]) -> list[ast.AST]:
    return [node for statement in body for node in walk_ast(statement)]


def _table_lines(table: _Table) -> range:
    return range(table.values.lineno, (table.values.end_lineno or table.values.lineno) + 1)


def _keeps_column_types(table: _Table, context: PythonFileContext) -> bool:
    return _infers_columns(table, context) or (
        (bool(_row_names(table, context)) or (not table.unpacks and isinstance(table.values, ast.List)))
        and _can_declare(table, context)
    )


def _can_declare(table: _Table, context: PythonFileContext) -> bool:
    match _annotations(table):
        case [ast.expr() as annotation]:
            pass
        case _:
            return False
    read = {node.id for node in _nodes([*table.test.body]) if isinstance(node, ast.Name)}
    read.update(node.id for node in walk_ast(table.values) if isinstance(node, ast.Name))
    typed = {"dict", "list", "str"}.union(node.id for node in _annotation_names(table))
    stored = {
        node.id for node in _nodes([*table.test.body]) if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store)
    }
    return (
        _CASES not in read.union(table.names)
        and typed.isdisjoint({_CASE, _CASES, *table.names})
        and stored.isdisjoint(table.names)
        and all(
            (columns := _columns(row, table, context)) is not None
            and len(columns) == 1
            and _fits(columns[0], annotation, context)
            for row in table.rows
        )
    )


def _fits(value: ast.expr, annotation: ast.expr, context: PythonFileContext) -> bool:
    match annotation:
        case ast.BinOp(left=left, op=ast.BitOr(), right=right):
            return _fits(value, left, context) or _fits(value, right, context)
        case ast.Constant(value=None):
            return isinstance(value, ast.Constant) and value.value is None
        case ast.Name(id=name) if name in _SCALARS and context.imports.builtin_is_unshadowed(name):
            return name == "object" or _scalar(value) in _SCALARS[name]
        case ast.Subscript(value=container, slice=member):
            return _fits_container(value, _container(container, context), member, context)
        case ast.Name() | ast.Attribute() if context.imports.resolved_qualified_name(annotation) == _JSON_VALUE:
            return _is_json(value)
        case _:
            return False


def _container(node: ast.expr, context: PythonFileContext) -> str | None:
    match node:
        case ast.Name(id="dict" | "list" as name) if context.imports.builtin_is_unshadowed(name):
            return name
        case _:
            return _READ_ONLY_CONTAINERS.get(context.imports.resolved_qualified_name(node) or "")


def _fits_container(value: ast.expr, container: str | None, member: ast.expr, context: PythonFileContext) -> bool:
    match container, value, member:
        case "list", ast.List(elts=elements), _:
            return all(_fits(element, member, context) for element in elements)
        case "dict", ast.Dict(keys=keys, values=values), ast.Tuple(elts=[key_type, value_type]):
            return all(key is not None and _fits(key, key_type, context) for key in keys) and all(
                _fits(item, value_type, context) for item in values
            )
        case _:
            return False


def _is_json(value: ast.expr) -> bool:
    match value:
        case ast.List(elts=elements):
            return all(map(_is_json, elements))
        case ast.Dict(keys=keys, values=values):
            return all(key is not None and _scalar(key) == "str" for key in keys) and all(map(_is_json, values))
        case _:
            return _scalar(value) in {"None", "bool", "float", "int", "str"}


def _scalar(value: ast.expr) -> str | None:
    match value:
        case ast.Constant(value=None):
            return "None"
        case ast.Constant(value=constant):
            return type(constant).__name__
        case ast.JoinedStr():
            return "str"
        case ast.UnaryOp(op=ast.USub() | ast.UAdd(), operand=ast.Constant(value=int() | float() as number)):
            return "float" if isinstance(number, float) else "int"
        case _:
            return None


def _column_type(table: _Table, context: PythonFileContext) -> str | None:
    match _annotations(table):
        case [ast.expr() as annotation]:
            return _segment(annotation, context)
        case _:
            return None


def _annotations(table: _Table) -> Sequence[ast.expr | None]:
    parameters = {
        parameter.arg: parameter.annotation for parameter in (*table.test.args.args, *table.test.args.kwonlyargs)
    }
    return [parameters[name] for name in table.names]


def _infers_columns(table: _Table, context: PythonFileContext) -> bool:
    annotations = _annotations(table)
    for row in table.rows:
        if (columns := _columns(row, table, context)) is None or (
            isinstance(row, ast.List) and len(columns) > 1 and any(annotations)
        ):
            return False
        for annotation, value in zip(annotations, columns, strict=False):
            if annotation is not None and not _infers_annotation(value, annotation, context):
                return False
    return True


def _infers_annotation(value: ast.expr, annotation: ast.expr, context: PythonFileContext) -> bool:
    if any(isinstance(node, ast.Constant) and isinstance(node.value, str) for node in walk_ast(annotation)):
        return False
    match value:
        case ast.BinOp(left=left, right=right):
            return _is_text(value, annotation, context) or (
                _infers_annotation(left, annotation, context) and _infers_annotation(right, annotation, context)
            )
        case ast.Constant() | ast.JoinedStr() | ast.UnaryOp(operand=ast.Constant()):
            return all(
                node.id in _INFERRED_TYPES for node in walk_ast(annotation) if isinstance(node, ast.Name)
            ) and not any(isinstance(node, ast.Attribute) for node in walk_ast(annotation))
        case ast.Tuple(elts=elements):
            return all(_infers_annotation(element, _item_annotation(annotation), context) for element in elements)
        case ast.List() | ast.Dict() | ast.Set() | ast.ListComp() | ast.DictComp() | ast.SetComp():
            return False
        case ast.Call(func=ast.Name(id=name)) if name in _INVARIANT_BUILDERS:
            return False
        case _:
            return _is_text(value, annotation, context) or _has_annotated_type(value, annotation, context)


def _has_annotated_type(value: ast.expr, annotation: ast.expr, context: PythonFileContext) -> bool:
    match annotation, value:
        case ast.BinOp(left=left, op=ast.BitOr(), right=right), _:
            return _has_annotated_type(value, left, context) or _has_annotated_type(value, right, context)
        case (
            [ast.Name(id="object"), _]
            | [ast.Name(id="type") | ast.Subscript(value=ast.Name(id="type")), ast.Name() | ast.Attribute()]
            | [ast.Subscript(value=ast.Name(id="Callable") | ast.Attribute(attr="Callable")), ast.Name()]
        ):
            return True
        case ((ast.Name() | ast.Attribute() | ast.Subscript()), (ast.Call(func=owner) | ast.Attribute(value=owner))):
            return ast.unparse(owner) == ast.unparse(annotation) or (
                isinstance(value, ast.Call) and _returns_annotation(owner, annotation, context)
            )
        case _, ast.Call(func=ast.Name() as owner):
            return _returns_annotation(owner, annotation, context)
        case _, ast.Name():
            return _is_declared_constant(value, annotation, context)
        case _:
            return False


def _returns_annotation(function: ast.expr, annotation: ast.expr, context: PythonFileContext) -> bool:
    if not isinstance(function, ast.Name) or context.tree is None:
        return False
    found = [node for node in context.tree.body if isinstance(node, ast.FunctionDef) and node.name == function.id]
    return any(
        node.returns is not None and ast.unparse(node.returns) == ast.unparse(annotation) and not node.decorator_list
        for node in found
    )


def _is_declared_constant(name: ast.Name, annotation: ast.expr, context: PythonFileContext) -> bool:
    match _module_constant(name, context):
        case (
            ast.AnnAssign(annotation=ast.Subscript(value=ast.Name(id="Final"), slice=declared))
            | ast.AnnAssign(annotation=declared)
        ) if ast.unparse(declared) != "Final":
            return ast.unparse(declared) == ast.unparse(annotation)
        case ast.Assign(value=value) | ast.AnnAssign(value=ast.expr() as value):
            return _infers_annotation(value, annotation, context)
        case _:
            return False


def _module_constant(name: ast.Name, context: PythonFileContext) -> ast.Assign | ast.AnnAssign | None:
    match context.binding_inventory.bindings.get(context.tree, {}).get(name.id, ()):
        case (ast.Name() as target,):
            pass
        case _:
            return None
    match context.parents.get(target):
        case ast.Assign(targets=[_]) | ast.AnnAssign() as statement if (
            statement.end_lineno or statement.lineno
        ) < name.lineno:
            return statement
        case _:
            return None


def _is_text(value: ast.expr, annotation: ast.expr, context: PythonFileContext) -> bool:
    return any(isinstance(member, ast.Name) and member.id == "str" for member in bit_or_members(annotation)) and (
        _builds_text(value, context)
    )


def _builds_text(value: ast.expr, context: PythonFileContext) -> bool:
    match value:
        case ast.Constant(value=str()) | ast.JoinedStr():
            return True
        case ast.BinOp(left=left, op=ast.Add() | ast.Mult(), right=right):
            return _builds_text(left, context) or _builds_text(right, context)
        case ast.Call(func=ast.Attribute(value=text, attr=method)) if method in _TEXT_METHODS:
            return _builds_text(text, context)
        case ast.Call(func=ast.Attribute() as function):
            return context.imports.resolved_qualified_name(function) == "json.dumps"
        case ast.Call(func=ast.Name(id="str")):
            return context.imports.builtin_is_unshadowed("str")
        case ast.Name():
            constant = _module_constant(value, context)
            return constant is not None and constant.value is not None and _builds_text(constant.value, context)
        case _:
            return False


def _item_annotation(annotation: ast.expr) -> ast.expr:
    match annotation:
        case ast.Subscript(
            value=ast.Name(id="tuple"), slice=ast.Tuple(elts=[item, ast.Constant(value=types.EllipsisType())])
        ):
            return item
        case _:
            return annotation


def _class_names(test: ast.FunctionDef, context: PythonFileContext) -> frozenset[str]:
    owner = context.parents.get(test)
    if not isinstance(owner, ast.ClassDef):
        return frozenset()
    return frozenset(name for node in _nodes(owner.body) if (name := _bound_name(node)) is not None)


def _bound_name(node: ast.AST) -> str | None:
    match node:
        case ast.Name(id=name, ctx=ast.Store() | ast.Del()):
            return name
        case ast.FunctionDef(name=name) | ast.AsyncFunctionDef(name=name) | ast.ClassDef(name=name):
            return name
        case ast.alias(name=name, asname=asname):
            return (asname or name).partition(".")[0]
        case ast.ExceptHandler(name=name) | ast.MatchAs(name=name) | ast.MatchStar(name=name):
            return name
        case ast.MatchMapping(rest=name):
            return name
        case _:
            return None


def _named_rows(table: _Table, context: PythonFileContext) -> list[Sequence[str]] | None:
    names = _row_names(table, context)
    if not names:
        return names if names is None else []
    if not {*_table_lines(table)}.isdisjoint(comment_line_numbers(context.source)):
        return None
    rows = [_columns(row, table, context) for row in table.rows]
    if any(columns is None or len(columns) != len(table.names) for columns in rows):
        return None
    return [
        [_segment(cell, context) for cell in (name, *(columns or ()))]
        for name, columns in zip(names, rows, strict=True)
    ]


def _row_names(table: _Table, context: PythonFileContext) -> list[ast.expr] | None:
    params = [row for row in table.rows if isinstance(row, ast.Call) and _is_param(row, context)]
    if any(ast.unparse(row.func) != "pytest.param" for row in params):
        return None
    match table.ids:
        case None if params:
            names = [keyword.value for row in params for keyword in row.keywords]
        case None | ast.Name(id="str" | "repr") if not params:
            return []
        case ast.List(elts=names) | ast.Tuple(elts=names) if not params:
            pass
        case _:
            return None
    return names if len(names) == len(table.rows) and _distinct_labels(names) else None


def _distinct_labels(names: Sequence[ast.expr]) -> bool:
    labels = {name.value for name in names if isinstance(name, ast.Constant) and isinstance(name.value, str)}
    return len(labels) == len(names)


def _columns(row: ast.expr, table: _Table, context: PythonFileContext) -> Sequence[ast.expr] | None:
    match row:
        case ast.Call() if _is_param(row, context):
            columns = row.args
        case _ if not table.unpacks:
            columns = [row]
        case ast.List(elts=columns) | ast.Tuple(elts=columns):
            pass
        case _:
            return None
    return None if any(isinstance(column, ast.Starred) for column in columns) else columns


def _checked_row(test: ast.FunctionDef, indent: str, row: str, context: PythonFileContext) -> list[str]:
    body = without_docstring(test.body)
    end = test.end_lineno or test.lineno
    match body:
        case [ast.With() as only] if (joined := _header_items(only, context)) is not None:
            return [f"{indent}with {row}, {joined}:", *_shifted(range(only.lineno, end), 4, context)]
        case _:
            start = min((statement.lineno for statement in body), default=end) - 1
            return [f"{indent}with {row}:", *_shifted(range(start, end), 8, context)]


def _header_items(statement: ast.With, context: PythonFileContext) -> str | None:
    line = statement.lineno
    first, last = statement.items[0].context_expr, statement.items[-1]
    end = last.optional_vars or last.context_expr
    if (
        {first.lineno, end.end_lineno} != {line}
        or any(inner.lineno == line for inner in statement.body)
        or line in comment_line_numbers(context.source)
    ):
        return None
    header = context.source_lines[line - 1].encode()
    if header[: first.col_offset].strip() != b"with" or header[end.end_col_offset :].strip() != b":":
        return None
    return header[first.col_offset : end.end_col_offset].decode()


def _shifted(indexes: range, columns: NonNegativeInt, context: PythonFileContext) -> list[str]:
    lines = [context.source_lines[index].rstrip() for index in indexes]
    return [f"{' ' * columns}{line}" if line else "" for line in lines]


def _lines(statement: ast.stmt, context: PythonFileContext) -> list[str]:
    return [line.rstrip("\r\n") for line in context.source_lines[statement.lineno - 1 : statement.end_lineno]]


def _segment(node: ast.expr, context: PythonFileContext) -> str:
    return ast.get_source_segment(context.source, node) or ast.unparse(node)
