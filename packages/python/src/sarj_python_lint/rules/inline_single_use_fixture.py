from __future__ import annotations

import ast
import builtins
from collections import Counter, defaultdict
from contextlib import suppress
from dataclasses import dataclass
from io import StringIO
import sys
import tokenize
from typing import TYPE_CHECKING, final, override

from sarj_python_lint._file_context import PythonFileContext
from sarj_python_lint._fixes import python_source_hash
from sarj_python_lint._prepared_sources import NeedsSerialSourceError
from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    Fix,
    ProjectRule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
    TextEdit,
)
from sarj_python_lint.rules._ast_index import children as child_nodes, walk
from sarj_python_lint.rules._ast_names import expression_root
from sarj_python_lint.rules._model_scope import parse_annotation
from sarj_python_lint.rules._project_index import ProjectIndexSet
from sarj_python_lint.rules._pytest import collected_tests
from sarj_python_lint.rules.prefer_pytest_dependency_fixtures import PreferPytestDependencyFixtures
from sarj_python_lint.rules.pytest_fixture_returns_bare_tuple import fixture_declarations, fixture_yields


if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping, Sequence, Set as AbstractSet
    from pathlib import Path

    from sarj_python_lint.rules._project_index import SourceUnit, SymbolRef
    from sarj_python_lint.rules.pytest_fixture_returns_bare_tuple import FixtureDeclaration


type _Function = ast.FunctionDef | ast.AsyncFunctionDef
type _Comprehension = ast.ListComp | ast.SetComp | ast.DictComp | ast.GeneratorExp

_BUILTINS = frozenset(dir(builtins))
_MAX_STATEMENTS = 3
_MAX_BODY_LINES = 6
_MIN_POSITIONAL_AUTOUSE_ARGS = 2
_MIN_GROUP_FOR_DEFER = 2
_FIXTURE_MODULES = frozenset({"pytest", "pytest_asyncio"})
_DEFAULT_KEYWORDS = frozenset({("autouse", False), ("scope", "function")})
_MESSAGE = "Inline this fixture into its only test; a small function-scoped fixture used once adds indirection."
_TEST = 'def test_empty_order_has_no_total(order):\n    assert order["total"] == 0\n'
_BAD = 'import pytest\n\n\n@pytest.fixture\ndef order():\n    return {"id": 1, "total": 0}\n\n\n' + _TEST
_SHARED_INVOICE = "import pytest\n\n\n@pytest.fixture\ndef invoice(order):\n    return dict(order, paid=False)\n"
_OVERRIDE = (
    "import pytest\n\n\n@pytest.fixture\ndef order():\n    return dict(total=0)\n\n\n"
    "def test_unpaid_order(order, invoice):\n    assert invoice != order\n"
)
_GOOD = 'def test_empty_order_has_no_total():\n    order = {"id": 1, "total": 0}\n    assert order["total"] == 0\n'


@dataclass(frozen=True, slots=True)
class _SourceLayout:
    lines: tuple[str, ...]
    comment_lines: frozenset[int]
    tokens: tuple[tokenize.TokenInfo, ...]


@dataclass(frozen=True, slots=True)
class _TestSignature:
    lparen_end_line: int
    lparen_end_col: int
    rparen_start_line: int
    rparen_start_col: int
    colon_line: int


@dataclass(frozen=True, slots=True)
class _MatchedFixture:
    fixture: FixtureDeclaration
    test: _Function


@dataclass(frozen=True, slots=True)
class _DecoratorRoot:
    name: str
    node_id: int


@dataclass(frozen=True, slots=True)
class _CoreEdits:
    fixture_delete: TextEdit
    param_delete: TextEdit
    body_insert: TextEdit


@dataclass(frozen=True, slots=True)
class _InsertPlacement:
    insert_line: int
    insert_col: int
    comment_end_line: int
    indent: str
    prefix: str
    suffix: str


@dataclass(frozen=True, slots=True)
class _ImportCleanup:
    ok: bool
    edit: TextEdit | None = None


@dataclass(frozen=True, slots=True)
class _FixCandidate:
    fixture: FixtureDeclaration
    test: ast.FunctionDef
    decorator_root_name: str
    decorator_root_id: int
    fixture_delete: TextEdit
    param_delete: TextEdit
    body_insert: TextEdit


@dataclass(frozen=True, slots=True)
class _ModuleFacts:
    tree: ast.Module
    layout: _SourceLayout
    reads: Mapping[str, int]
    attr_names: frozenset[str]
    blocked: frozenset[str]
    exported_names: frozenset[str]
    string_annotation_names: frozenset[str]
    top_level_def_counts: Mapping[str, int]
    name_nodes: tuple[ast.Name, ...]
    import_nodes: tuple[ast.Import | ast.ImportFrom, ...]
    top_level_imported_names: frozenset[str]


@final
class InlineSingleUseFixture(ProjectRule):
    id = "inline-single-use-fixture"
    code = "SARJ797"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Inline a small function-scoped fixture that only one test uses.",
        rationale=(
            "A fixture that builds a value for exactly one test moves that test's setup away from its assertions "
            "without sharing anything, so a reader has to jump to another definition to understand the case."
        ),
        remediation="Move the fixture body into the test that requests it and delete the fixture.",
        category=RuleCategory.TESTING,
        autofix=AutofixPolicy.SUGGESTION,
        limitations=(
            "Only `test_*.py` and `*_test.py` modules outside `testing/` directories are analyzed; `conftest.py` fixtures are shared and never reported.",
            "Reports module-level or `Test*` class fixtures whose only decorator arguments are `autouse=False` or `scope='function'`, without `yield`, and with at most three statements spanning at most six lines after the `def` line.",
            "A `type[...]` fixture that only returns a class reference, after an optional docstring, is the typed factory seam `prefer-pytest-dependency-fixtures` asks for and is never reported.",
            "A fixture that constructs a collaborator, directly or through a single-return factory, is not reported when `prefer-pytest-dependency-fixtures` would report the same construction inside the test.",
            "Exactly one collected test in the module, in the fixture's class for a class fixture, must request the fixture. A fixture parameter, a `Name` read outside that test, a string literal naming it (as in `usefixtures`, `getfixturevalue`, `parametrize` or `__all__`) or a second definition skips it.",
            "A fixture is not reported when a test in its scope uses a shared fixture that requests the same name, directly or through other fixtures: pytest passes the module's version to it, which a local variable cannot do. Shared fixtures are those that the `conftest.py` files of the module's folder and its parents define or import, those of project modules named in `pytest_plugins`, and those the module imports by name. A use is a parameter, `usefixtures`, `getfixturevalue` with a literal name, or `autouse=True`.",
            "Not visible: star imports, fixtures of installed plugins or under a condition, nested and inherited test classes, `usefixtures` in the pytest configuration, and names computed at run time or looked up in a helper.",
            (
                "The suggested edit inlines module-level zero-parameter sync single-return fixtures (with a single "
                "decorator and no docstring) into an undecorated sync `def test_...` whose sole parameter is the "
                "fixture, removing standalone top-level `pytest` or `fixture` imports that become unused. It skips "
                "modules with `autouse=True` fixtures, wildcard imports, dynamic namespace access, shadowed free "
                "names, external references to the test function, cross-unit imports of the fixture or test, "
                "multi-alias imports that would become unused, or comments on the fixture, test signature, or first "
                "test line. The fixer reads one file at a time and cannot rule out a collaborator, so it also skips "
                "fixtures that call anything other than a builtin or the standard library."
            ),
            (
                "The edit is not applied automatically, because the rule cannot rule out that another test file imports "
                "the fixture, that `getfixturevalue` looks it up under a computed name, or that it replaces a fixture "
                "of an installed plugin."
            ),
        ),
        examples={
            "fixture-used-once": RuleExample(
                title="A fixture builds one test's input",
                outcome=ExampleOutcome.MATCH,
                files={"tests/test_orders.py": _BAD},
                focus_path="tests/test_orders.py",
                expected_count=1,
                public=True,
            ),
            "fixture-read-by-conftest": RuleExample(
                scenario="conftest-override",
                title="A shared fixture receives the module's version",
                outcome=ExampleOutcome.NO_MATCH,
                files={"tests/conftest.py": _SHARED_INVOICE, "tests/test_orders.py": _OVERRIDE},
                focus_path="tests/test_orders.py",
                expected_count=0,
                public=True,
            ),
            "fixture-not-read-by-conftest": RuleExample(
                scenario="conftest-override",
                title="The shared fixture the test uses does not read the module's version",
                outcome=ExampleOutcome.MATCH,
                files={
                    "tests/conftest.py": _SHARED_INVOICE.replace("(order)", "()").replace("order, ", ""),
                    "tests/test_orders.py": _OVERRIDE,
                },
                focus_path="tests/test_orders.py",
                expected_count=1,
                public=True,
            ),
            "setup-in-test": RuleExample(
                title="The test builds its own input",
                outcome=ExampleOutcome.NO_MATCH,
                files={"tests/test_orders.py": _GOOD},
                focus_path="tests/test_orders.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        tree = context.tree
        if not _test_module(context.path) or context.generated or tree is None or "fixture" not in context.source:
            return []
        fixtures = list(fixture_declarations(tree))
        definitions = Counter(fixture.name for fixture in fixtures)
        blocked = frozenset(_string_items(tree) | {name for fixture in fixtures for name in _parameters(fixture.node)})
        reads = Counter(node.id for node in context.nodes(ast.Name))
        requests: dict[str, list[_Function]] = {}
        for test in collected_tests(tree.body):
            for name in _parameters(test):
                requests.setdefault(name, []).append(test)
        matched = [
            _MatchedFixture(fixture=fixture, test=test)
            for fixture in fixtures
            if definitions[fixture.name] == 1
            and fixture.name not in blocked
            and _small_function_fixture(fixture)
            and not _typed_factory(fixture.node)
            and (test := _only_request(fixture, requests.get(fixture.name, []), reads[fixture.name], context))
            is not None
            and not _overrides_shared_input(context, fixture)
            and not _builds_reported_collaborator(context, fixture.node, test)
        ]
        fixes_by_fixture: Mapping[int, tuple[Fix, ...]] = (
            _build_fixes(context, tree, fixtures, matched, reads=reads, blocked=blocked, rule_code=self.code)
            if matched
            else {}
        )
        return [
            Diagnostic(
                context.path,
                item.fixture.node.lineno,
                item.fixture.node.col_offset + 1,
                self.code,
                _MESSAGE,
                severity=Severity.ERROR,
                fixes=fixes_by_fixture.get(id(item.fixture.node), ()),
            )
            for item in matched
        ]


def _test_module(path: Path) -> bool:
    name = path.name
    return (name.startswith("test_") or name.endswith("_test.py")) and "testing" not in path.parts[:-1]


def _parameters(function: _Function) -> list[str]:
    args = function.args
    return [arg.arg for arg in (*args.posonlyargs, *args.args, *args.kwonlyargs)]


def _string_items(tree: ast.Module) -> set[str]:
    return {
        item.strip()
        for node in walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
        for item in node.value.split(",")
    }


def _small_function_fixture(fixture: FixtureDeclaration) -> bool:
    match fixture.decorator:
        case ast.Call(args=[_, *_]):
            return False
        case ast.Call(keywords=keywords) if not all(
            isinstance(keyword.value, ast.Constant) and (keyword.arg, keyword.value.value) in _DEFAULT_KEYWORDS
            for keyword in keywords
        ):
            return False
        case _:
            node = fixture.node
            small = (
                len(node.body) <= _MAX_STATEMENTS and (node.end_lineno or node.lineno) - node.lineno <= _MAX_BODY_LINES
            )
            return small and not fixture_yields(node)


def _typed_factory(node: _Function) -> bool:
    match node.returns, node.body:
        case (
            ast.Subscript(value=ast.Name(id="type")),
            [ast.Return(value=ast.Name() | ast.Attribute())]
            | [ast.Expr(value=ast.Constant(value=str())), ast.Return(value=ast.Name() | ast.Attribute())],
        ):
            return True
        case _:
            return False


def _only_request(
    fixture: FixtureDeclaration, tests: Sequence[_Function], reads: int, context: PythonFileContext
) -> _Function | None:
    owner = context.parents.get(fixture.node)
    match tests:
        case [test] if not isinstance(owner, ast.ClassDef) or context.parents.get(test) is owner:
            inside = sum(
                isinstance(node, ast.Name) and node.id == fixture.name
                for statement in test.body
                for node in walk(statement)
            )
            return test if inside == reads else None
        case _:
            return None


def _overrides_shared_input(context: PythonFileContext, fixture: FixtureDeclaration) -> bool:
    project = context.session.project
    if project is None and context.path.is_file():
        project = ProjectIndexSet.build([context.path], {context.path: context.source})
    if context.tree is None or project is None or (unit := project.unit(context.path)) is None:
        return False
    shared = _shared_fixtures(project, unit, context.tree)
    if any(declaration.name == fixture.name and _autouse(declaration.node) for declaration in shared):
        return True
    owner = context.parents.get(fixture.node)
    return any(
        _reaches_reader(fixture, _requested_names(test, context), _visible_fixtures(shared, context, test))
        for test in collected_tests(context.tree.body)
        if not isinstance(owner, ast.ClassDef) or context.parents.get(test) is owner
    )


def _visible_fixtures(
    shared: Sequence[FixtureDeclaration], context: PythonFileContext, test: _Function
) -> dict[str, list[_Function]]:
    own = [] if context.tree is None else list(fixture_declarations(context.tree))
    owner = context.parents.get(test)
    visible: dict[str, list[_Function]] = {}
    for declaration in (*shared, *own):
        parent = context.parents.get(declaration.node)
        if not isinstance(parent, ast.ClassDef) or parent is owner:
            visible.setdefault(declaration.name, []).append(declaration.node)
    return visible


@dataclass(frozen=True, slots=True)
class _Request:
    name: str
    depth: int


def _reaches_reader(
    fixture: FixtureDeclaration, requested: Iterable[str], visible: Mapping[str, list[_Function]]
) -> bool:
    automatic = [name for name, nodes in visible.items() if any(map(_autouse, nodes))]
    pending = [_Request(name, len(visible[name]) - 1) for name in (*requested, *automatic) if name in visible]
    reached: set[_Request] = set()
    while pending:
        request = pending.pop()
        if request.depth < 0 or request in reached:
            continue
        reached.add(request)
        node = visible[request.name][request.depth]
        wanted = (_injected(node) | _looked_up(node)) & visible.keys()
        if fixture.name in wanted - {request.name}:
            return True
        pending.extend(
            _Request(name, request.depth - 1 if name == request.name else len(visible[name]) - 1) for name in wanted
        )
    return False


def _injected(function: _Function) -> set[str]:
    args = function.args
    positional = [*args.posonlyargs, *args.args]
    required = positional[: len(positional) - len(args.defaults)]
    keyword_only = [arg for arg, default in zip(args.kwonlyargs, args.kw_defaults, strict=True) if default is None]
    return {arg.arg for arg in (*required, *keyword_only)}


def _requested_names(test: _Function, context: PythonFileContext) -> set[str]:
    calls = _mark_calls(test, context)
    marked = {name for call in calls if _called(call) == "usefixtures" for name in _strings(call)}
    replaced = {name for call in calls if _called(call) == "parametrize" for name in _replaced_names(call)}
    return (_injected(test) - replaced) | marked | _looked_up(test)


def _mark_calls(test: _Function, context: PythonFileContext) -> list[ast.Call]:
    marks = [*test.decorator_list]
    owner = context.parents.get(test)
    if isinstance(owner, ast.ClassDef):
        marks.extend([*owner.decorator_list, *_assigned(owner.body, "pytestmark")])
    if context.tree is not None:
        marks.extend(_assigned(context.tree.body, "pytestmark"))
    return [node for mark in marks for node in walk(mark) if isinstance(node, ast.Call)]


def _replaced_names(parametrize: ast.Call) -> list[str]:
    if not parametrize.args or any(
        keyword.arg == "indirect" and not (isinstance(keyword.value, ast.Constant) and keyword.value.value is False)
        for keyword in parametrize.keywords
    ):
        return []
    return _strings(parametrize.args[0])


def _looked_up(function: _Function) -> set[str]:
    return {
        name
        for statement in function.body
        for node in walk(statement)
        if isinstance(node, ast.Call) and _called(node) == "getfixturevalue"
        for name in _strings(node)
    }


def _called(call: ast.Call) -> str | None:
    return call.func.attr if isinstance(call.func, ast.Attribute) else None


def _strings(node: ast.AST) -> list[str]:
    return [
        name.strip()
        for item in walk(node)
        if isinstance(item, ast.Constant) and isinstance(item.value, str)
        for name in item.value.split(",")
    ]


def _assigned(statements: Sequence[ast.stmt], name: str) -> list[ast.expr]:
    values: list[ast.expr] = []
    for statement in statements:
        match statement:
            case (
                ast.Assign(targets=[ast.Name(id=target)], value=value)
                | ast.AnnAssign(target=ast.Name(id=target), value=ast.expr() as value)
            ) if target == name:
                values.append(value)
            case _:
                pass
    return values


def _shared_fixtures(project: ProjectIndexSet, unit: SourceUnit, tree: ast.Module) -> list[FixtureDeclaration]:
    folders = frozenset(unit.path.parents)
    conftests = sorted(
        (other for other in project.source_units if other.path.name == "conftest.py" and other.path.parent in folders),
        key=lambda other: len(other.path.parts),
    )
    named = [name for other in conftests if other.tree is not None for name in _plugin_names(other.tree)]
    plugins = _plugin_units(project, [*named, *_plugin_names(tree)])
    defined = [declaration for other in (*plugins, *conftests) for declaration in _unit_fixtures(project, other)]
    return [*defined, *_imported_fixtures(project, unit)]


def _plugin_units(project: ProjectIndexSet, names: Sequence[str]) -> list[SourceUnit]:
    plugins: dict[str, SourceUnit] = {}
    pending = [*reversed(names)]
    while pending:
        name = pending.pop()
        if name in plugins or (plugin := project.source_unit(name)) is None or plugin.tree is None:
            continue
        plugins[name] = plugin
        pending.extend(reversed(_plugin_names(plugin.tree)))
    return [*plugins.values()]


def _unit_fixtures(project: ProjectIndexSet, unit: SourceUnit) -> list[FixtureDeclaration]:
    if unit.tree is None:
        return []
    return [*_imported_fixtures(project, unit), *fixture_declarations(unit.tree)]


def _imported_fixtures(project: ProjectIndexSet, unit: SourceUnit) -> Iterator[FixtureDeclaration]:
    for name, symbol in unit.imports.items():
        if (declaration := _exported_fixture(project, symbol)) is not None:
            renamed = declaration.name == declaration.node.name
            yield declaration._replace(name=name) if renamed else declaration


def _exported_fixture(project: ProjectIndexSet, symbol: SymbolRef) -> FixtureDeclaration | None:
    seen: set[SymbolRef] = set()
    current: SymbolRef | None = symbol
    while current is not None and current not in seen:
        seen.add(current)
        origin = project.source_unit(current.module)
        if origin is None or not project.unit_may_contain_any(origin, (current.name,)) or origin.tree is None:
            return None
        for declaration in fixture_declarations(origin.tree):
            if declaration.node.name == current.name:
                return declaration
        current = origin.imports.get(current.name)
    return None


def _plugin_names(tree: ast.Module) -> list[str]:
    return [name for value in _assigned(tree.body, "pytest_plugins") for name in _strings(value)]


def _autouse(fixture: _Function) -> bool:
    return any(
        keyword.arg == "autouse" and isinstance(keyword.value, ast.Constant) and keyword.value.value is True
        for decorator in fixture.decorator_list
        if isinstance(decorator, ast.Call)
        for keyword in decorator.keywords
    )


def _builds_reported_collaborator(context: PythonFileContext, fixture: _Function, test: _Function) -> bool:
    if not any(isinstance(node, ast.Call) for statement in fixture.body for node in walk(statement)):
        return False
    tree = ast.parse(context.source)
    functions = {
        (node.lineno, node.col_offset): node
        for node in walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    inlined = functions[test.lineno, test.col_offset]
    setup = _inline_setup(functions[fixture.lineno, fixture.col_offset], inlined)
    position = [*collected_tests(tree.body)].index(inlined)
    try:
        source = ast.unparse(tree)
    except RecursionError, ValueError:
        return False
    preview = PythonFileContext(context.path, source, session=context.session)
    if preview.tree is None:
        return False
    body = [*collected_tests(preview.tree.body)][position].body
    lines = range(body[0].lineno, (body[setup - 1].end_lineno or body[setup - 1].lineno) + 1)
    return any(finding.line in lines for finding in PreferPytestDependencyFixtures().check_context(preview))


def _inline_setup(fixture: _Function, test: _Function) -> int:
    match fixture.body:
        case [
            *setup,
            ast.FunctionDef(name=factory, body=[ast.Return(value=ast.expr() as value)]),
            ast.Return(value=ast.Name(id=returned)),
        ] if returned == factory:
            pass
        case [*setup, ast.Return(value=ast.Lambda(body=value))] | [*setup, ast.Return(value=ast.expr() as value)]:
            pass
        case setup:
            value = ast.Constant(value=None)
    arguments = test.args
    defaults = {
        argument.arg: default for argument, default in zip(arguments.kwonlyargs, arguments.kw_defaults, strict=True)
    }
    for group in (arguments.posonlyargs, arguments.args, arguments.kwonlyargs):
        group[:] = [argument for argument in group if argument.arg != fixture.name]
    requested = frozenset(_parameters(test))
    arguments.kwonlyargs += [
        argument
        for argument in (*fixture.args.posonlyargs, *fixture.args.args, *fixture.args.kwonlyargs)
        if argument.arg not in requested
    ]
    arguments.kw_defaults = [defaults.get(argument.arg) for argument in arguments.kwonlyargs]
    assignment = ast.Assign(targets=[ast.Name(id=fixture.name, ctx=ast.Store())], value=value, lineno=fixture.lineno)
    test.body[:0] = [*setup, assignment]
    fixture.decorator_list = []
    fixture.name = f"_{fixture.name}"
    return len(setup) + 1


def _build_fixes(
    context: PythonFileContext,
    tree: ast.Module,
    all_fixtures: Sequence[FixtureDeclaration],
    matched: Sequence[_MatchedFixture],
    *,
    reads: Mapping[str, int],
    blocked: frozenset[str],
    rule_code: str,
) -> Mapping[int, tuple[Fix, ...]]:
    if (
        context.source.startswith("\ufeff")
        or context.has_wildcard_import
        or context.dynamic_namespace
        or _has_autouse_fixture(tree, all_fixtures)
        or (layout := _source_layout(context.source)) is None
    ):
        return {}
    facts = _collect_module_facts(context, tree, layout, reads=reads, blocked=blocked)
    candidates = _eligible_candidates(context, matched, facts, rule_code=rule_code)
    if not candidates:
        return {}
    deferred = _deferred_shared_import_candidates(candidates, facts)
    source_hash = python_source_hash(context.source)
    result: dict[int, tuple[Fix, ...]] = {}
    for candidate in candidates:
        if id(candidate.fixture.node) in deferred:
            continue
        if (fix := _finalize_fix(candidate, facts, source_hash)) is not None:
            result[id(candidate.fixture.node)] = (fix,)
    return result


def _collect_module_facts(
    context: PythonFileContext,
    tree: ast.Module,
    layout: _SourceLayout,
    *,
    reads: Mapping[str, int],
    blocked: frozenset[str],
) -> _ModuleFacts:
    import_nodes = tuple(context.nodes(ast.Import, ast.ImportFrom))
    top_level_imported = frozenset(
        alias.asname or alias.name.partition(".")[0]
        for statement in tree.body
        if isinstance(statement, (ast.Import, ast.ImportFrom))
        for alias in statement.names
        if alias.name != "*"
    )
    return _ModuleFacts(
        tree=tree,
        layout=layout,
        reads=reads,
        attr_names=frozenset(node.attr for node in context.nodes(ast.Attribute)),
        blocked=blocked,
        exported_names=_exported_names(tree),
        string_annotation_names=_string_annotation_names(context),
        top_level_def_counts=Counter(
            statement.name
            for statement in tree.body
            if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
        ),
        name_nodes=tuple(context.nodes(ast.Name)),
        import_nodes=import_nodes,
        top_level_imported_names=top_level_imported,
    )


def _eligible_candidates(
    context: PythonFileContext,
    matched: Sequence[_MatchedFixture],
    facts: _ModuleFacts,
    *,
    rule_code: str,
) -> tuple[_FixCandidate, ...]:
    candidates: list[_FixCandidate] = []
    for item in matched:
        if context.suppressions.is_suppressed(item.fixture.node.lineno, rule_code):
            continue
        if (candidate := _build_candidate(context, item.fixture, item.test, facts)) is not None:
            candidates.append(candidate)
    return tuple(candidates)


def _deferred_shared_import_candidates(candidates: Sequence[_FixCandidate], facts: _ModuleFacts) -> frozenset[int]:
    groups: defaultdict[str, list[_FixCandidate]] = defaultdict(list)
    for candidate in candidates:
        groups[candidate.decorator_root_name].append(candidate)
    deferred: set[int] = set()
    for name, group in groups.items():
        if len(group) < _MIN_GROUP_FOR_DEFER or name in facts.exported_names or name in facts.string_annotation_names:
            continue
        group_ids = {candidate.decorator_root_id for candidate in group}
        if not any(node.id == name and id(node) not in group_ids for node in facts.name_nodes):
            deferred.add(id(group[-1].fixture.node))
    return frozenset(deferred)


def _build_candidate(
    context: PythonFileContext,
    fixture: FixtureDeclaration,
    test: _Function,
    facts: _ModuleFacts,
) -> _FixCandidate | None:
    if (
        not _is_safe_fixture(fixture, facts.tree)
        or not isinstance(test, ast.FunctionDef)
        or not _is_safe_test(test, fixture.name, facts)
    ):
        return None
    return_stmt = fixture.node.body[0]
    if not isinstance(return_stmt, ast.Return) or return_stmt.value is None:
        return None
    if any(isinstance(node, ast.NamedExpr) for node in walk(return_stmt.value)):
        return None
    if context.session.project is None and any(
        isinstance(node, ast.Call) and _may_build_collaborator(node.func, context, facts)
        for node in walk(return_stmt.value)
    ):
        return None
    param = test.args.args[0]
    if not _safe_scopes_and_annotations(fixture, test, param, return_stmt.value, facts):
        return None
    if _imported_by_other_unit(context, frozenset({fixture.name, test.name})):
        return None
    if (decorator_root := _decorator_root(fixture.decorator)) is None:
        return None
    if (edits := _core_edits(fixture, test, param, return_stmt, facts.layout)) is None:
        return None
    return _FixCandidate(
        fixture=fixture,
        test=test,
        decorator_root_name=decorator_root.name,
        decorator_root_id=decorator_root.node_id,
        fixture_delete=edits.fixture_delete,
        param_delete=edits.param_delete,
        body_insert=edits.body_insert,
    )


def _may_build_collaborator(callee: ast.expr, context: PythonFileContext, facts: _ModuleFacts) -> bool:
    if (qualified := context.module_imports.resolved_qualified_name(callee)) is not None:
        return qualified.partition(".")[0] not in sys.stdlib_module_names
    root = expression_root(callee)
    return root is not None and (root not in _BUILTINS or root in facts.top_level_def_counts)


def _is_safe_fixture(fixture: FixtureDeclaration, tree: ast.Module) -> bool:
    node = fixture.node
    if not isinstance(node, ast.FunctionDef) or node not in tree.body or node.col_offset != 0:
        return False
    if fixture.name != node.name or len(node.decorator_list) != 1 or bool(node.type_params):
        return False
    if len(node.body) != 1 or not isinstance(node.body[0], ast.Return) or node.body[0].value is None:
        return False
    args = node.args
    return not (args.posonlyargs or args.args or args.kwonlyargs or args.vararg or args.kwarg)


def _is_safe_test(test: ast.FunctionDef, fixture_name: str, facts: _ModuleFacts) -> bool:
    if test not in facts.tree.body or test.col_offset != 0 or not test.name.startswith("test_"):
        return False
    if bool(test.decorator_list) or bool(test.type_params) or not test.body:
        return False
    if (
        facts.reads.get(test.name, 0) != 0
        or test.name in facts.attr_names
        or test.name in facts.blocked
        or facts.top_level_def_counts.get(test.name, 0) != 1
    ):
        return False
    args = test.args
    if len(args.args) != 1 or args.args[0].arg != fixture_name:
        return False
    return not (args.posonlyargs or args.kwonlyargs or args.vararg or args.kwarg or args.defaults or args.kw_defaults)


def _safe_scopes_and_annotations(
    fixture: FixtureDeclaration,
    test: ast.FunctionDef,
    param: ast.arg,
    expr: ast.expr,
    facts: _ModuleFacts,
) -> bool:
    test_bindings = _function_scope_bindings(test)
    if _free_names(expr) & test_bindings:
        return False
    if param.annotation is not None:
        if param.annotation.lineno != param.annotation.end_lineno:
            return False
        if _free_names(param.annotation) & test_bindings:
            return False
    return fixture.node.returns is None or not _return_annotation_orphans_import(fixture.node.returns, facts)


def _return_annotation_orphans_import(annotation: ast.expr, facts: _ModuleFacts) -> bool:
    annotation_nodes = {id(node) for node in walk(annotation) if isinstance(node, ast.Name)}
    used_imports = {
        node.id for node in walk(annotation) if isinstance(node, ast.Name) and node.id in facts.top_level_imported_names
    }
    for name in used_imports:
        if name in facts.exported_names or name in facts.string_annotation_names:
            continue
        if not any(node.id == name and id(node) not in annotation_nodes for node in facts.name_nodes):
            return True
    return False


def _core_edits(
    fixture: FixtureDeclaration,
    test: ast.FunctionDef,
    param: ast.arg,
    return_stmt: ast.Return,
    layout: _SourceLayout,
) -> _CoreEdits | None:
    fixture_delete = _fixture_delete_edit(fixture, layout)
    signature = _parse_test_signature(test, layout)
    if fixture_delete is None or signature is None:
        return None
    param_delete = TextEdit(
        signature.lparen_end_line,
        signature.lparen_end_col,
        signature.rparen_start_line,
        signature.rparen_start_col,
        "",
    )
    body_insert = _body_insert_edit(
        test,
        return_stmt,
        layout,
        fixture_name=fixture.name,
        annotation=param.annotation,
        sig_colon_line=signature.colon_line,
    )
    if body_insert is None:
        return None
    return _CoreEdits(fixture_delete=fixture_delete, param_delete=param_delete, body_insert=body_insert)


def _fixture_delete_edit(fixture: FixtureDeclaration, layout: _SourceLayout) -> TextEdit | None:
    start_line = fixture.decorator.lineno
    end_line = fixture.node.end_lineno
    end_col = fixture.node.end_col_offset
    if end_line is None or end_col is None or start_line >= fixture.node.lineno:
        return None
    if (
        not layout.lines[start_line - 1].startswith("@")
        or _has_comment_in_range(layout.comment_lines, start_line, end_line)
        or _has_indented_trailing_comment(end_line, layout)
        or layout.lines[end_line - 1].encode("utf-8")[end_col:].strip(b" \t\r\n")
    ):
        return None
    after = end_line + 1
    while after <= len(layout.lines) and not layout.lines[after - 1].strip():
        after += 1
    if after <= len(layout.lines):
        return TextEdit(start_line, 1, after, 1, "")
    del_start = start_line
    while del_start > 1 and not layout.lines[del_start - 2].strip():
        del_start -= 1
    if not layout.lines:
        return None
    if layout.lines[-1].endswith(("\r\n", "\n")):
        return TextEdit(del_start, 1, len(layout.lines) + 1, 1, "")
    return TextEdit(del_start, 1, len(layout.lines), len(layout.lines[-1].encode("utf-8")) + 1, "")


def _body_insert_edit(
    test: ast.FunctionDef,
    return_stmt: ast.Return,
    layout: _SourceLayout,
    *,
    fixture_name: str,
    annotation: ast.expr | None,
    sig_colon_line: int,
) -> TextEdit | None:
    if (placement := _insert_placement(test, sig_colon_line, layout)) is None:
        return None
    if _has_comment_in_range(layout.comment_lines, test.lineno, placement.comment_end_line):
        return None
    expr_text = _extract_return_expression(return_stmt, placement.indent, layout.lines)
    if expr_text is None:
        return None
    if (lhs := _assignment_lhs(fixture_name, annotation, layout.lines)) is None:
        return None
    text = f"{placement.prefix}{placement.indent}{lhs} = {expr_text}{placement.suffix}"
    return TextEdit(placement.insert_line, placement.insert_col, placement.insert_line, placement.insert_col, text)


def _insert_placement(test: ast.FunctionDef, sig_colon_line: int, layout: _SourceLayout) -> _InsertPlacement | None:
    newline = "\r\n" if layout.lines[test.lineno - 1].endswith("\r\n") else "\n"
    first = test.body[0]
    has_docstring = (
        isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str)
    )
    if not has_docstring:
        return _before_statement_placement(first, sig_colon_line, layout.lines, newline=newline)
    doc_end = first.end_lineno
    if first.lineno <= sig_colon_line or doc_end is None:
        return None
    if len(test.body) >= _MIN_GROUP_FOR_DEFER:
        return _before_statement_placement(test.body[1], doc_end, layout.lines, newline=newline)
    if (indent := _verified_indent(layout.lines[first.lineno - 1], first.col_offset)) is None:
        return None
    insert_col = len(layout.lines[doc_end - 1].rstrip("\r\n").encode("utf-8")) + 1
    return _InsertPlacement(doc_end, insert_col, doc_end, indent, newline, "")


def _before_statement_placement(
    anchor: ast.stmt, previous_line: int, lines: Sequence[str], *, newline: str
) -> _InsertPlacement | None:
    anchor_line = (
        anchor.decorator_list[0].lineno
        if isinstance(anchor, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and anchor.decorator_list
        else anchor.lineno
    )
    if anchor_line <= previous_line:
        return None
    if (indent := _verified_indent(lines[anchor_line - 1], anchor.col_offset)) is None:
        return None
    return _InsertPlacement(anchor_line, 1, anchor_line, indent, "", newline)


def _verified_indent(line: str, expected_col: int) -> str | None:
    indent = line[: len(line) - len(line.lstrip(" \t"))]
    if not indent or len(indent.encode("utf-8")) != expected_col:
        return None
    return indent


def _assignment_lhs(fixture_name: str, annotation: ast.expr | None, lines: Sequence[str]) -> str | None:
    if annotation is None:
        return fixture_name
    if annotation.end_lineno is None or annotation.end_col_offset is None:
        return None
    ann_text = _slice_utf8(
        lines, annotation.lineno, annotation.col_offset, annotation.end_lineno, annotation.end_col_offset
    )
    return f"{fixture_name}: {ann_text}"


def _extract_return_expression(return_stmt: ast.Return, test_indent: str, lines: Sequence[str]) -> str | None:
    if return_stmt.end_lineno is None or return_stmt.end_col_offset is None:
        return None
    raw = _slice_utf8(
        lines, return_stmt.lineno, return_stmt.col_offset, return_stmt.end_lineno, return_stmt.end_col_offset
    )
    if not raw.startswith("return"):
        return None
    expr_text = raw[len("return") :].lstrip(" \t")
    if not expr_text:
        return None
    if return_stmt.lineno == return_stmt.end_lineno:
        return expr_text
    fixture_indent = lines[return_stmt.lineno - 1][
        : len(lines[return_stmt.lineno - 1]) - len(lines[return_stmt.lineno - 1].lstrip(" \t"))
    ]
    if fixture_indent == test_indent:
        return expr_text
    return _reindent_multiline_expression(expr_text, fixture_indent=fixture_indent, test_indent=test_indent)


def _reindent_multiline_expression(expr_text: str, *, fixture_indent: str, test_indent: str) -> str | None:
    if _contains_multiline_string(expr_text):
        return None
    expr_lines = StringIO(expr_text, newline="").readlines()
    rebuilt = [expr_lines[0]]
    for line in expr_lines[1:]:
        if not line.strip():
            rebuilt.append(line)
            continue
        if not line.startswith(fixture_indent):
            return None
        rebuilt.append(test_indent + line.removeprefix(fixture_indent))
    return "".join(rebuilt)


def _contains_multiline_string(expr_text: str) -> bool:
    try:
        tokens = tokenize.generate_tokens(StringIO(expr_text, newline="").readline)
        return any(token.type == tokenize.STRING and token.start[0] != token.end[0] for token in tokens)
    except tokenize.TokenError:
        return True


def _finalize_fix(candidate: _FixCandidate, facts: _ModuleFacts, source_hash: str) -> Fix | None:
    cleanup = _cleanup_import_edit(candidate, facts)
    if not cleanup.ok:
        return None
    edits = _merge_edits(cleanup.edit, candidate.fixture_delete, candidate.param_delete, candidate.body_insert)
    return Fix(
        f"Inline fixture `{candidate.fixture.name}` into `{candidate.test.name}`",
        AutofixPolicy.SUGGESTION,
        source_hash,
        edits,
    )


def _cleanup_import_edit(candidate: _FixCandidate, facts: _ModuleFacts) -> _ImportCleanup:
    name = candidate.decorator_root_name
    if (
        name in facts.exported_names
        or name in facts.string_annotation_names
        or any(node.id == name and id(node) != candidate.decorator_root_id for node in facts.name_nodes)
    ):
        return _ImportCleanup(ok=True)
    import_stmt = _sole_standalone_fixture_import(name, candidate.fixture.decorator.lineno, facts)
    if import_stmt is None:
        return _ImportCleanup(ok=False)
    return _ImportCleanup(ok=True, edit=_import_delete_edit(import_stmt, facts.layout.lines))


def _sole_standalone_fixture_import(
    name: str, decorator_lineno: int, facts: _ModuleFacts
) -> ast.Import | ast.ImportFrom | None:
    bindings = [
        statement
        for statement in facts.import_nodes
        if any((alias.asname or alias.name.partition(".")[0]) == name for alias in statement.names)
    ]
    if len(bindings) != 1 or _has_non_import_top_level_binding(facts.tree, name):
        return None
    statement = bindings[0]
    if statement not in facts.tree.body or len(statement.names) != 1 or statement.col_offset != 0:
        return None
    if statement.lineno != statement.end_lineno or statement.end_col_offset is None:
        return None
    line_bytes = facts.layout.lines[statement.lineno - 1].encode("utf-8")
    if (
        statement.lineno >= decorator_lineno
        or statement.lineno in facts.layout.comment_lines
        or bool(line_bytes[statement.end_col_offset :].strip(b" \t\r\n"))
        or not facts.layout.lines[statement.lineno - 1].endswith(("\r\n", "\n"))
    ):
        return None
    match statement:
        case ast.Import(names=[ast.alias(name=imported)]) if imported in _FIXTURE_MODULES:
            return statement
        case ast.ImportFrom(level=0, module=module, names=[ast.alias(name="fixture")]) if module in _FIXTURE_MODULES:
            return statement
        case _:
            return None


def _has_non_import_top_level_binding(tree: ast.Module, name: str) -> bool:
    for statement in tree.body:
        if isinstance(statement, (ast.Import, ast.ImportFrom)):
            continue
        if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and statement.name == name:
            return True
        if any(
            isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)) and node.id == name
            for node in walk(statement)
        ):
            return True
    return False


def _import_delete_edit(statement: ast.Import | ast.ImportFrom, lines: Sequence[str]) -> TextEdit:
    lineno = statement.lineno
    if all(not lines[index].strip() for index in range(lineno - 1)):
        end = lineno + 1
        while end <= len(lines) and not lines[end - 1].strip():
            end += 1
        return TextEdit(lineno, 1, end, 1, "")
    if lineno > 1 and not lines[lineno - 2].strip() and lineno < len(lines) and not lines[lineno].strip():
        start = lineno
        while start > 1 and not lines[start - 2].strip():
            start -= 1
        return TextEdit(start, 1, lineno + 1, 1, "")
    return TextEdit(lineno, 1, lineno + 1, 1, "")


def _merge_edits(
    import_edit: TextEdit | None,
    fixture_delete: TextEdit,
    param_delete: TextEdit,
    body_insert: TextEdit,
) -> tuple[TextEdit, ...]:
    edits: list[TextEdit] = []
    if import_edit is not None:
        if (
            import_edit.end_line == fixture_delete.start_line
            and import_edit.end_col == fixture_delete.start_col
            and not import_edit.replacement
            and not fixture_delete.replacement
        ):
            edits.append(
                TextEdit(
                    import_edit.start_line,
                    import_edit.start_col,
                    fixture_delete.end_line,
                    fixture_delete.end_col,
                    "",
                )
            )
        else:
            edits.extend((import_edit, fixture_delete))
    else:
        edits.append(fixture_delete)
    edits.extend((param_delete, body_insert))
    edits.sort(key=lambda edit: (edit.start_line, edit.start_col, edit.end_line, edit.end_col))
    return tuple(edits)


def _has_autouse_fixture(tree: ast.Module, fixtures: Sequence[FixtureDeclaration]) -> bool:
    if any(_decorator_may_be_autouse(fixture.decorator) for fixture in fixtures):
        return True
    return any(
        isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and any(_explicit_autouse_decorator(dec) for dec in node.decorator_list)
        for node in walk(tree)
    )


def _decorator_may_be_autouse(decorator: ast.expr) -> bool:
    if not isinstance(decorator, ast.Call):
        return False
    if len(decorator.args) >= _MIN_POSITIONAL_AUTOUSE_ARGS or any(
        isinstance(arg, ast.Starred) for arg in decorator.args
    ):
        return True
    return any(
        keyword.arg is None
        or (keyword.arg == "autouse" and not (isinstance(keyword.value, ast.Constant) and keyword.value.value is False))
        for keyword in decorator.keywords
    )


def _explicit_autouse_decorator(decorator: ast.expr) -> bool:
    return isinstance(decorator, ast.Call) and any(
        keyword.arg == "autouse" and not (isinstance(keyword.value, ast.Constant) and keyword.value.value is False)
        for keyword in decorator.keywords
    )


def _decorator_root(decorator: ast.expr) -> _DecoratorRoot | None:
    target = decorator.func if isinstance(decorator, ast.Call) else decorator
    match target:
        case ast.Attribute(value=ast.Name(id=name) as root):
            return _DecoratorRoot(name=name, node_id=id(root))
        case ast.Name(id=name):
            return _DecoratorRoot(name=name, node_id=id(target))
        case _:
            return None


def _parse_test_signature(test: ast.FunctionDef, layout: _SourceLayout) -> _TestSignature | None:
    if (def_index := _find_def_token(test, layout)) is None:
        return None
    meaningful = [
        token
        for token in layout.tokens[def_index + 1 :]
        if token.type not in {tokenize.NL, tokenize.NEWLINE, tokenize.INDENT, tokenize.DEDENT, tokenize.COMMENT}
    ]
    if (
        len(meaningful) < _MIN_GROUP_FOR_DEFER
        or meaningful[0].type != tokenize.NAME
        or meaningful[0].string != test.name
    ):
        return None
    if meaningful[1].type != tokenize.OP or meaningful[1].string != "(":
        return None
    lparen = meaningful[1]
    if (rparen_index := _matching_rparen_index(meaningful, start=2)) is None:
        return None
    rparen = meaningful[rparen_index]
    if (colon := _signature_colon(meaningful[rparen_index + 1 :])) is None:
        return None
    return _TestSignature(
        lparen_end_line=lparen.end[0],
        lparen_end_col=_utf8_col(layout.lines[lparen.end[0] - 1], lparen.end[1]),
        rparen_start_line=rparen.start[0],
        rparen_start_col=_utf8_col(layout.lines[rparen.start[0] - 1], rparen.start[1]),
        colon_line=colon.start[0],
    )


def _find_def_token(test: ast.FunctionDef, layout: _SourceLayout) -> int | None:
    for index, token in enumerate(layout.tokens):
        if (
            token.type == tokenize.NAME
            and token.string == "def"
            and token.start[0] == test.lineno
            and _utf8_col(layout.lines[test.lineno - 1], token.start[1]) == test.col_offset + 1
        ):
            return index
    return None


def _matching_rparen_index(tokens: Sequence[tokenize.TokenInfo], *, start: int) -> int | None:
    depth = 1
    for index in range(start, len(tokens)):
        token = tokens[index]
        if token.type == tokenize.OP:
            if token.string == "(":
                depth += 1
            elif token.string == ")":
                depth -= 1
                if depth == 0:
                    return index
    return None


def _signature_colon(tokens: Sequence[tokenize.TokenInfo]) -> tokenize.TokenInfo | None:
    depth = 0
    for token in tokens:
        if token.type != tokenize.OP:
            continue
        if token.string in {"(", "[", "{"}:
            depth += 1
        elif token.string in {")", "]", "}"}:
            depth = max(0, depth - 1)
        elif token.string == ":" and depth == 0:
            return token
    return None


def _free_names(node: ast.AST, bound: frozenset[str] = frozenset()) -> frozenset[str]:
    names: set[str] = set()
    _collect_free_names(node, bound, names)
    return frozenset(names)


def _collect_free_names(node: ast.AST, bound: frozenset[str], output: set[str]) -> None:
    match node:
        case ast.Name(id=name, ctx=ast.Load()):
            if name not in bound:
                output.add(name)
        case ast.Lambda(args=args, body=body):
            for default in (*args.defaults, *(value for value in args.kw_defaults if value is not None)):
                _collect_free_names(default, bound, output)
            lambda_bound = {arg.arg for arg in (*args.posonlyargs, *args.args, *args.kwonlyargs)}
            if args.vararg is not None:
                lambda_bound.add(args.vararg.arg)
            if args.kwarg is not None:
                lambda_bound.add(args.kwarg.arg)
            _collect_free_names(body, bound | lambda_bound, output)
        case ast.ListComp() | ast.SetComp() | ast.GeneratorExp() | ast.DictComp():
            _collect_comprehension_free_names(node, bound, output)
        case _:
            for child in child_nodes(node):
                _collect_free_names(child, bound, output)


def _collect_comprehension_free_names(node: _Comprehension, bound: frozenset[str], output: set[str]) -> None:
    inner = set(bound)
    for index, generator in enumerate(node.generators):
        iter_bound = bound if index == 0 else frozenset(inner)
        _collect_free_names(generator.iter, iter_bound, output)
        inner.update(_target_names(generator.target))
        current = frozenset(inner)
        for condition in generator.ifs:
            _collect_free_names(condition, current, output)
    final_bound = frozenset(inner)
    if isinstance(node, ast.DictComp):
        _collect_free_names(node.key, final_bound, output)
        _collect_free_names(node.value, final_bound, output)
    else:
        _collect_free_names(node.elt, final_bound, output)


def _target_names(target: ast.AST) -> frozenset[str]:
    return frozenset(node.id for node in walk(target) if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store))


def _function_scope_bindings(function: ast.FunctionDef) -> frozenset[str]:
    bound: set[str] = {
        param.name
        for param in function.type_params
        if isinstance(param, (ast.TypeVar, ast.ParamSpec, ast.TypeVarTuple))
    }
    pending: list[ast.AST] = list(function.body)
    while pending:
        node = pending.pop()
        match node:
            case ast.FunctionDef(name=name) | ast.AsyncFunctionDef(name=name) | ast.ClassDef(name=name):
                bound.add(name)
            case ast.Lambda():
                continue
            case ast.ListComp() | ast.SetComp() | ast.DictComp() | ast.GeneratorExp():
                bound.update(child.target.id for child in walk(node) if isinstance(child, ast.NamedExpr))
            case _:
                _record_local_binding(node, bound)
                pending.extend(child_nodes(node))
    return frozenset(bound)


def _record_local_binding(node: ast.AST, bound: set[str]) -> None:
    match node:
        case ast.Name(id=name, ctx=ast.Store() | ast.Del()):
            bound.add(name)
        case ast.Import(names=aliases) | ast.ImportFrom(names=aliases):
            bound.update(alias.asname or alias.name.partition(".")[0] for alias in aliases if alias.name != "*")
        case ast.ExceptHandler(name=str() as name):
            bound.add(name)
        case ast.MatchAs(name=str() as name) | ast.MatchStar(name=str() as name):
            bound.add(name)
        case ast.MatchMapping(rest=str() as name):
            bound.add(name)
        case ast.TypeAlias(name=ast.Name(id=name)):
            bound.add(name)
        case _:
            return


def _imported_by_other_unit(context: PythonFileContext, names: AbstractSet[str]) -> bool:
    project = context.session.project
    if project is None:
        return False
    current_unit: SourceUnit | None = None
    with suppress(NeedsSerialSourceError):
        current_unit = project.unit(context.path)
    current_path = current_unit.path if current_unit is not None else context.path
    current_module = current_unit.module if current_unit is not None else None
    stem = context.path.stem
    for unit in project.source_units:
        if unit is current_unit or unit.path == current_path:
            continue
        if stem not in unit.source and not any(name in unit.source for name in names):
            continue
        if _unit_imports_symbol(unit, current_module=current_module, stem=stem, names=names):
            return True
    return False


def _unit_imports_symbol(unit: SourceUnit, *, current_module: str | None, stem: str, names: AbstractSet[str]) -> bool:
    for ref in unit.imports.values():
        if _symbol_ref_matches(ref.module, ref.name, current_module=current_module, stem=stem, names=names):
            return True
    if unit.tree is None:
        return True
    for node in walk(unit.tree):
        match node:
            case ast.Import(names=aliases) if any(
                _module_matches(alias.name, current_module=current_module, stem=stem, relative=False)
                for alias in aliases
            ):
                return True
            case ast.ImportFrom() if _import_from_matches(node, current_module=current_module, stem=stem, names=names):
                return True
            case _:
                pass
    return False


def _symbol_ref_matches(
    module: str, name: str, *, current_module: str | None, stem: str, names: AbstractSet[str]
) -> bool:
    if current_module is not None:
        if module == current_module and (not name or name in names):
            return True
        return name == stem and f"{module}.{name}" == current_module
    if (module == stem or module.endswith(f".{stem}")) and (not name or name in names):
        return True
    return name == stem


def _module_matches(target: str, *, current_module: str | None, stem: str, relative: bool) -> bool:
    if current_module is not None and not relative:
        return target in {current_module, stem}
    return target == stem or target.endswith(f".{stem}")


def _import_from_matches(
    node: ast.ImportFrom, *, current_module: str | None, stem: str, names: AbstractSet[str]
) -> bool:
    if (
        node.module is not None
        and _module_matches(node.module, current_module=current_module, stem=stem, relative=node.level > 0)
        and any(alias.name == "*" or alias.name in names for alias in node.names)
    ):
        return True
    if any(alias.name == stem for alias in node.names):
        return (
            current_module is None or node.level > 0 or node.module is None or f"{node.module}.{stem}" == current_module
        )
    return False


def _exported_names(tree: ast.Module) -> frozenset[str]:
    exported: set[str] = set()
    for statement in tree.body:
        if any(isinstance(node, ast.Name) and node.id == "__all__" for node in walk(statement)):
            exported.update(
                node.value for node in walk(statement) if isinstance(node, ast.Constant) and isinstance(node.value, str)
            )
    return frozenset(exported)


def _string_annotation_names(context: PythonFileContext) -> frozenset[str]:
    names: set[str] = set()
    for annotation in _all_annotations(context):
        names.update(_parsed_string_annotation_names(annotation))
    return frozenset(names)


def _parsed_string_annotation_names(annotation: ast.expr) -> set[str]:
    names: set[str] = set()
    for node in walk(annotation):
        if not (isinstance(node, ast.Constant) and isinstance(node.value, str)):
            continue
        parsed = parse_annotation(node)
        if parsed is not None and parsed is not node:
            names.update(child.id for child in walk(parsed) if isinstance(child, ast.Name))
    return names


def _all_annotations(context: PythonFileContext) -> tuple[ast.expr, ...]:
    annotations: list[ast.expr] = []
    for node in context.nodes(ast.arg, ast.AnnAssign, ast.FunctionDef, ast.AsyncFunctionDef):
        match node:
            case ast.arg(annotation=ast.expr() as expr) | ast.AnnAssign(annotation=ast.expr() as expr):
                annotations.append(expr)
            case ast.FunctionDef(returns=ast.expr() as expr) | ast.AsyncFunctionDef(returns=ast.expr() as expr):
                annotations.append(expr)
            case _:
                pass
    return tuple(annotations)


def _source_layout(source: str) -> _SourceLayout | None:
    lines = tuple(StringIO(source, newline="").readlines())
    tokens: list[tokenize.TokenInfo] = []
    comment_lines: set[int] = set()
    try:
        for token in tokenize.generate_tokens(StringIO(source, newline="").readline):
            tokens.append(token)
            if token.type == tokenize.COMMENT:
                comment_lines.add(token.start[0])
    except tokenize.TokenError:
        return None
    return _SourceLayout(lines=lines, comment_lines=frozenset(comment_lines), tokens=tuple(tokens))


def _has_comment_in_range(comment_lines: frozenset[int], start_line: int, end_line: int) -> bool:
    return any(start_line <= line <= end_line for line in comment_lines)


def _has_indented_trailing_comment(end_line: int, layout: _SourceLayout) -> bool:
    for line_no in range(end_line + 1, len(layout.lines) + 1):
        line = layout.lines[line_no - 1]
        stripped = line.lstrip(" \t")
        if not stripped.strip():
            continue
        if line_no in layout.comment_lines and stripped.startswith("#"):
            return len(stripped) < len(line)
        return False
    return False


def _utf8_col(line: str, char_col: int) -> int:
    return len(line[:char_col].encode("utf-8")) + 1


def _slice_utf8(lines: Sequence[str], start_line: int, start_col: int, end_line: int, end_col: int) -> str:
    if start_line == end_line:
        return lines[start_line - 1].encode("utf-8")[start_col:end_col].decode("utf-8")
    first = lines[start_line - 1].encode("utf-8")[start_col:].decode("utf-8")
    middle = "".join(lines[start_line : end_line - 1])
    return first + middle + lines[end_line - 1].encode("utf-8")[:end_col].decode("utf-8")
