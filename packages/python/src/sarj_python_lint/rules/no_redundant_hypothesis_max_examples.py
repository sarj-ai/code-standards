import ast
from bisect import bisect_right
from dataclasses import dataclass
from itertools import accumulate
from typing import TYPE_CHECKING, Final, final, override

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
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._ast_names import terminal_name
from sarj_python_lint.rules._comments import comment_line_numbers
from sarj_python_lint.rules._imports import ImportIndex
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules._pytest import collected_tests, opts_out
from sarj_python_lint.rules._pytest_config import (
    HypothesisAncestorKey,
    declared_pytest_plugins,
    has_local_top_package,
    resolve_import_path,
    resolve_plugin_module,
)
from sarj_python_lint.rules._runtime_names import RuntimeNames


if TYPE_CHECKING:
    from collections.abc import Collection, Iterator, Mapping, Sequence
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._pytest_config import PytestConfig


type _Test = ast.FunctionDef | ast.AsyncFunctionDef

_DEFAULT_MAX_EXAMPLES: Final = 100
_MAX_ANCESTORS: Final = 24
_MAX_IMPORT_DEPTH: Final = 3
_MAX_VISITED_MODULES: Final = 64
_SETTINGS_QUALIFIED: Final = "hypothesis.settings"
_GIVEN_QUALIFIED: Final = "hypothesis.given"
_EXAMPLE_QUALIFIED: Final = "hypothesis.example"
_STATE_MACHINE_QUALIFIED: Final = "hypothesis.stateful.RuleBasedStateMachine"
_SAFE_HYPOTHESIS_DECORATORS: Final = frozenset(
    {
        _GIVEN_QUALIFIED,
        _EXAMPLE_QUALIFIED,
        "hypothesis.seed",
        "hypothesis.reproduce_failure",
    }
)
_SAFE_UNITTEST_DECORATORS: Final = frozenset(
    {
        "unittest.skip",
        "unittest.skipIf",
        "unittest.skipUnless",
        "unittest.expectedFailure",
    }
)
_PROFILE_HOOK_NAMES: Final = frozenset(
    {"register_profile", "load_profile", "hypothesis_profile", "_assign_default_internal"}
)
_PROFILE_ENV_VAR: Final = "HYPOTHESIS_PROFILE"
_PROFILE_STRING_MARKERS: Final = frozenset(
    {*_PROFILE_HOOK_NAMES, _PROFILE_ENV_VAR, "_hypothesis_internal_use_settings"}
)
_PLUGINMANAGER_METHODS: Final = frozenset({"register", "import_plugin", "load_setuptools_entrypoints"})
_DYNAMIC_IMPORTS: Final = frozenset({"import_module", "__import__"})
_PROFILE_LOWER_MARKERS: Final = (
    *_DYNAMIC_IMPORTS,
    "hypothesis",
    "register_profile",
    "load_profile",
    "pluginmanager",
    "_assign_default_internal",
)
_SETTINGS_INSPECTION_ATTRS: Final = frozenset(
    {
        "max_examples",
        "_hypothesis_internal_use_settings",
        "_hypothesis_internal_settings_applied",
        "show_changed",
        "get_profile",
        *_PROFILE_HOOK_NAMES,
    }
)
_INSPECTION_LOWER_MARKERS: Final = (
    *_PROFILE_LOWER_MARKERS,
    "max_examples",
    "show_changed",
    "get_profile",
)
_WHITESPACE_BYTES: Final = frozenset(b" \t\r\n")
_HORIZ_WS_BYTES: Final = frozenset(b" \t")

_PATH: Final = "tests/test_round_trip.py"
_REDUNDANT: Final = """\
from hypothesis import given, settings, strategies as st


@settings(max_examples=100, deadline=None)
@given(st.text())
def test_round_trip(text: str) -> None:
    assert text.encode().decode() == text
"""
_CLEAN: Final = _REDUNDANT.replace("max_examples=100, ", "")
_CUSTOM_COUNT: Final = _REDUNDANT.replace("max_examples=100", "max_examples=200")
_CONFTEST_PROFILE: Final = """\
from hypothesis import settings

settings.register_profile("fast", max_examples=20)
settings.load_profile("fast")
"""


@dataclass(frozen=True, slots=True)
class _Match:
    call: ast.Call
    keyword: ast.keyword
    inline_decorator: bool


@dataclass(frozen=True, slots=True)
class _AssignmentParts:
    targets: Sequence[ast.expr]
    value: ast.expr | None


@dataclass(frozen=True, slots=True)
class _ByteSpan:
    start: int
    end: int


@dataclass(frozen=True, slots=True)
class _ImportStatementTarget:
    module: str | None
    level: int
    aliases: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _VisitState:
    min_depth: int
    checked_inspection: bool


@dataclass(slots=True)
class _ProfileScan:
    context: PythonFileContext
    config: PytestConfig | None
    visited: dict[Path, _VisitState]


@dataclass(frozen=True, slots=True)
class _LineCol:
    line: int
    col: int


@final
class NoRedundantHypothesisMaxExamples(Rule):
    id = "no-redundant-hypothesis-max-examples"
    code = "SARJ822"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Leave out `max_examples=100` in Hypothesis `settings(...)` when it only restates the default example count.",
        rationale=(
            "Hypothesis's built-in default `max_examples` is `100`. Hardcoding `max_examples=100` adds noise under "
            "the default profile and silently overrides `--hypothesis-profile` (preventing CI or fast local profiles "
            "from scaling example counts)."
        ),
        remediation=(
            "Check whether a CLI flag or plugin changes the active default. If it stays at 100, remove only "
            "`max_examples=100`. Keep `@settings()` when it was the only argument because deleting the decorator "
            "can change the settings applied by `@seed`."
        ),
        category=RuleCategory.TESTING,
        autofix=AutofixPolicy.SUGGESTION,
        limitations=(
            (
                "Checks test files (`tests/`/`test_`/`_test.py`) for `@settings(...)` decorators on collected `test_*` "
                "functions and plain `Test*` or `unittest.TestCase` class methods decorated with Hypothesis "
                "`@given(...)` (alongside `pytest.mark.*`, Hypothesis `@example`/`@seed`/`@reproduce_failure`, or "
                "`unittest` skip decorators), private module settings used exclusively in those positions, and "
                "`TestCase.settings` assignments on direct `RuleBasedStateMachine` subclasses."
            ),
            (
                "Skips `settings(...)` calls with positional arguments (`parent`), `parent=...`, `*args`, `**kwargs`, "
                "`settings.register_profile(...)`, context-manager `with settings(...)`, non-`int` literals such as "
                "`100.0`, `__test__ = False` modules/classes/tests, and subclasses of other state machines."
            ),
            (
                "Abstains when the module reads `.max_examples`, `._hypothesis_internal_use_settings`, or "
                "`.show_changed`, calls `settings()` inside a function body, exposes `hypothesis` or `settings()` to "
                "helpers, or when the module, an ancestor `conftest.py`, a resolved `pytest_plugins` module, or "
                "`addopts` configures a Hypothesis profile or declares an unresolvable plugin."
            ),
            (
                "Skips configured environment files without reading them, unsupported uv workspace member patterns "
                "and unresolved dynamic imports in pytest setup code. Only follows local imports up to three levels."
            ),
            (
                "Suggests removing just the argument in comment-free `settings(...)` calls. Leaves `@settings()` "
                "in place and omits sole-argument edits for private bindings or `TestCase.settings` assignments."
            ),
        ),
        examples={
            "redundant-default": RuleExample(
                title="Redundant max_examples=100 alongside other settings",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _REDUNDANT},
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "custom-count": RuleExample(
                title="Non-default max_examples overrides the default",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _CUSTOM_COUNT},
                focus_path=_PATH,
                expected_count=0,
                public=False,
            ),
            "conftest-profile": RuleExample(
                title="An ancestor conftest.py loads a custom Hypothesis profile",
                outcome=ExampleOutcome.NO_MATCH,
                files={"tests/conftest.py": _CONFTEST_PROFILE, _PATH: _REDUNDANT},
                focus_path=_PATH,
                expected_count=0,
                public=False,
            ),
            "default-inherited": RuleExample(
                title="Default max_examples is inherited without hardcoding 100",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _CLEAN},
                focus_path=_PATH,
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.tree is None or not _is_candidate_test_context(context, context.tree):
            return []
        names = RuntimeNames(context)
        attributes = {node.attr for node in context.nodes(ast.Attribute)}
        matches = list(_find_matches(context.tree, names, attributes))
        if (
            not matches
            or _reads_or_exposes_settings(names, attributes)
            or _has_external_hypothesis_profile(context, context.tree)
        ):
            return []
        comments = comment_line_numbers(context.source)
        return [
            Diagnostic(
                path=context.path,
                line=match.keyword.lineno,
                col=match.keyword.col_offset + 1,
                code=self.code,
                message=(
                    "`max_examples=100` repeats the built-in Hypothesis default. If the active profile also uses 100, "
                    "remove only the argument and keep the `settings()` call."
                ),
                severity=Severity.WARNING,
                fixes=_build_fix(match, context.source, comments),
            )
            for match in matches
        ]


def _is_candidate_test_context(context: PythonFileContext, tree: ast.Module) -> bool:
    return (
        "max_examples" in context.symbol_source
        and is_test_path(context.path)
        and not context.generated
        and not opts_out(tree.body)
        and _has_candidate_max_examples_call(context)
    )


def _has_candidate_max_examples_call(context: PythonFileContext) -> bool:
    return any(_redundant_max_examples(call, inline_decorator=False) is not None for call in context.nodes(ast.Call))


def _has_attr_reference(name: str, attr: str, context: PythonFileContext) -> bool:
    return any(
        node.attr == attr and isinstance(node.value, ast.Name) and node.value.id == name
        for node in context.nodes(ast.Attribute)
    )


def _reads_or_exposes_settings(names: RuntimeNames, attributes: Collection[str]) -> bool:
    if not _SETTINGS_INSPECTION_ATTRS.isdisjoint(attributes):
        return True
    for node in names.context.nodes(ast.Name, ast.Attribute):
        if isinstance(node, ast.Name) and node.id in _PROFILE_HOOK_NAMES:
            return True
        if not isinstance(node.ctx, ast.Load) or names.qualified(node) != _SETTINGS_QUALIFIED:
            continue
        parent = names.context.parents.get(node)
        scope = names.inventory.scope(node)
        if isinstance(scope, ast.ClassDef):
            scope = names.context.parents.get(scope)
        if not isinstance(parent, ast.Call) or parent.func is not node or scope is not names.context.tree:
            return True
    return any(_exposes_settings(node, names) for node in names.context.nodes(ast.Name, ast.Call))


def _exposes_settings(node: ast.Name | ast.Call, names: RuntimeNames) -> bool:
    if isinstance(node, ast.Name) and not isinstance(node.ctx, ast.Load):
        return False
    parent = names.context.parents.get(node)
    if not isinstance(parent, ast.Attribute) and names.imported_qualified(node) == "hypothesis":
        return True
    if isinstance(parent, ast.keyword):
        parent = names.context.parents.get(parent)
    match parent:
        case ast.Call() if parent.func is node or names.qualified(parent.func) == _SETTINGS_QUALIFIED:
            return False
        case ast.Attribute() if parent.value is not node:
            return False
        case ast.Call() | ast.Attribute() | ast.arguments() | ast.Tuple() | ast.List() | ast.Dict() | ast.Set():
            pass
        case _:
            return False
    value = names.assigned_value(node) if isinstance(node, ast.Name) else node
    return isinstance(value, ast.Call) and names.qualified(value.func) == _SETTINGS_QUALIFIED


def _origin(expression: ast.expr, names: RuntimeNames) -> str | None:
    root = expression
    while isinstance(root, ast.Attribute):
        root = root.value
    if not isinstance(root, ast.Name) or root.id in names.inventory.mutated:
        return None
    declarations = names.declarations(root)
    aliases = [binding for binding in declarations if isinstance(binding, ast.alias)]
    if (
        not aliases
        or len(aliases) != len(declarations)
        or not all(
            names.context.parents.get(names.context.parents[binding]) is names.context.tree for binding in aliases
        )
        or not any(binding.lineno < root.lineno for binding in aliases)
    ):
        return None
    return names.imported_qualified(expression)


def _find_matches(tree: ast.Module, names: RuntimeNames, attributes: Collection[str]) -> Iterator[_Match]:
    private_uses: set[ast.Name] = set()
    for test in collected_tests(tree.body):
        result = _test_settings_match(test, names, attributes)
        if isinstance(result, ast.Name):
            private_uses.add(result)
        elif result is not None:
            yield result
    for result in _state_machine_matches(tree, names):
        if isinstance(result, ast.Name):
            private_uses.add(result)
        else:
            yield result
    if not private_uses or "__all__" in names.inventory.bindings.get(tree, {}) or names.context.dynamic_namespace:
        return
    yield from _private_matches(tree, names, attributes, private_uses)


def _test_settings_match(test: _Test, names: RuntimeNames, attributes: Collection[str]) -> _Match | ast.Name | None:
    if not _is_eligible_test_target(test, names.context.parents.get(test), names, attributes):
        return None
    has_given = False
    settings_decorators: list[ast.expr] = []
    for decorator in test.decorator_list:
        if _is_given_decorator(decorator, names):
            has_given = True
        elif _is_settings_decorator(decorator, names) or (
            isinstance(decorator, ast.Name) and decorator.id.startswith("_") and not decorator.id.startswith("__")
        ):
            settings_decorators.append(decorator)
        elif not _is_safe_companion_decorator(decorator, names):
            return None
    if not has_given or len(settings_decorators) != 1:
        return None
    match settings_decorators[0]:
        case ast.Name() as chosen:
            return chosen
        case ast.Call() as chosen:
            return _redundant_max_examples(chosen, inline_decorator=True)
        case _:
            return None


def _is_eligible_test_target(
    test: _Test, owner: ast.AST | None, names: RuntimeNames, attributes: Collection[str]
) -> bool:
    if (
        not test.name.startswith("test_")
        or test.name in names.inventory.reads
        or test.name in attributes
        or len(names.inventory.bindings.get(owner, {}).get(test.name, ())) != 1
    ):
        return False
    return not isinstance(owner, ast.ClassDef) or _eligible_test_class(owner, names)


def _eligible_test_class(owner: ast.ClassDef, names: RuntimeNames) -> bool:
    if (
        names.context.parents.get(owner) is not names.context.tree
        or owner.keywords
        or opts_out(owner.body)
        or _has_attr_reference(owner.name, "__test__", names.context)
    ):
        return False
    return (
        not _defines_constructor(owner.body)
        and _has_allowed_test_bases(owner, names)
        and all(_is_safe_class_decorator(dec, names) for dec in owner.decorator_list)
    )


def _has_allowed_test_bases(owner: ast.ClassDef, names: RuntimeNames) -> bool:
    return not owner.bases or (len(owner.bases) == 1 and _origin(owner.bases[0], names) == "unittest.TestCase")


def _defines_constructor(statements: Sequence[ast.stmt]) -> bool:
    return any(
        isinstance(stmt, ast.FunctionDef | ast.AsyncFunctionDef) and stmt.name in {"__init__", "__new__"}
        for stmt in statements
    )


def _is_given_decorator(decorator: ast.expr, names: RuntimeNames) -> bool:
    return isinstance(decorator, ast.Call) and _origin(decorator.func, names) == _GIVEN_QUALIFIED


def _is_settings_decorator(decorator: ast.expr, names: RuntimeNames) -> bool:
    return isinstance(decorator, ast.Call) and _origin(decorator.func, names) == _SETTINGS_QUALIFIED


def _is_safe_companion_decorator(decorator: ast.expr, names: RuntimeNames) -> bool:
    if _is_example_chain(decorator, names):
        return True
    target = decorator.func if isinstance(decorator, ast.Call) else decorator
    if (origin := _origin(target, names)) is None:
        return False
    return (
        origin.startswith("pytest.mark.")
        or origin in _SAFE_HYPOTHESIS_DECORATORS
        or origin in _SAFE_UNITTEST_DECORATORS
    )


def _is_example_chain(decorator: ast.expr, names: RuntimeNames) -> bool:
    current: ast.expr = decorator
    while isinstance(current, ast.Call):
        if _origin(current.func, names) == _EXAMPLE_QUALIFIED:
            return True
        if isinstance(current.func, ast.Attribute) and isinstance(current.func.value, ast.Call):
            current = current.func.value
        else:
            break
    return False


def _is_safe_class_decorator(decorator: ast.expr, names: RuntimeNames) -> bool:
    target = decorator.func if isinstance(decorator, ast.Call) else decorator
    origin = _origin(target, names)
    return origin is not None and (origin.startswith("pytest.mark.") or origin in _SAFE_UNITTEST_DECORATORS)


def _state_machine_matches(tree: ast.Module, names: RuntimeNames) -> Iterator[_Match | ast.Name]:
    direct_machines = _direct_state_machines(tree, names)
    if not direct_machines:
        return
    assignment_counts = _testcase_settings_assignment_counts(names)
    rebound_testcases = _rebound_testcase_owners(names)
    for statement in tree.body:
        parts = _assignment_parts(statement)
        if not parts.targets or parts.value is None:
            continue
        machine_names = [_testcase_settings_owner(target) for target in parts.targets]
        if not all(
            owner is not None
            and owner in direct_machines
            and owner not in rebound_testcases
            and assignment_counts.get(owner) == 1
            and direct_machines[owner].lineno < statement.lineno
            for owner in machine_names
        ):
            continue
        match parts.value:
            case ast.Name() as value:
                yield value
            case ast.Call() as value if _origin(value.func, names) == _SETTINGS_QUALIFIED:
                if (match := _redundant_max_examples(value, inline_decorator=False)) is not None:
                    yield match
            case _:
                pass


def _direct_state_machines(tree: ast.Module, names: RuntimeNames) -> dict[str, ast.ClassDef]:
    machines: dict[str, ast.ClassDef] = {}
    module_bindings = names.inventory.bindings.get(tree, {})
    for statement in tree.body:
        if isinstance(statement, ast.ClassDef) and _is_direct_state_machine(statement, module_bindings, names):
            machines[statement.name] = statement
    return machines


def _is_direct_state_machine(
    statement: ast.ClassDef,
    module_bindings: Mapping[str, tuple[ast.AST, ...]],
    names: RuntimeNames,
) -> bool:
    if (
        statement.keywords
        or statement.decorator_list
        or len(statement.bases) != 1
        or _origin(statement.bases[0], names) != _STATE_MACHINE_QUALIFIED
    ):
        return False
    return (
        len(module_bindings.get(statement.name, ())) == 1
        and not opts_out(statement.body)
        and not _has_attr_reference(statement.name, "__test__", names.context)
        and not _defines_testcase_attr(statement.body)
    )


def _defines_testcase_attr(statements: Sequence[ast.stmt]) -> bool:
    for statement in statements:
        match statement:
            case (
                ast.ClassDef(name="TestCase") | ast.FunctionDef(name="TestCase") | ast.AsyncFunctionDef(name="TestCase")
            ):
                return True
            case ast.Assign(targets=targets) if any(
                isinstance(target, ast.Name) and target.id == "TestCase" for target in targets
            ):
                return True
            case ast.AnnAssign(target=ast.Name(id="TestCase")):
                return True
            case _:
                pass
    return False


def _testcase_settings_owner(target: ast.expr) -> str | None:
    match target:
        case ast.Attribute(
            value=ast.Attribute(value=ast.Name(id=owner), attr="TestCase"),
            attr="settings",
        ):
            return owner
        case _:
            return None


def _testcase_settings_assignment_counts(names: RuntimeNames) -> dict[str, int]:
    counts: dict[str, int] = {}
    for node in names.context.nodes(ast.Attribute):
        if isinstance(node.ctx, ast.Store) and (owner := _testcase_settings_owner(node)) is not None:
            counts[owner] = counts.get(owner, 0) + 1
    return counts


def _rebound_testcase_owners(names: RuntimeNames) -> set[str]:
    rebound: set[str] = set()
    for node in names.context.nodes(ast.Attribute):
        if isinstance(node.ctx, ast.Store) and node.attr == "TestCase" and isinstance(node.value, ast.Name):
            rebound.add(node.value.id)
    return rebound


def _assignment_parts(statement: ast.stmt) -> _AssignmentParts:
    match statement:
        case ast.Assign(targets=targets, value=value):
            return _AssignmentParts(targets, value)
        case ast.AnnAssign(target=target, value=value):
            return _AssignmentParts((target,), value)
        case _:
            return _AssignmentParts((), None)


def _private_matches(
    tree: ast.Module, names: RuntimeNames, attributes: Collection[str], private_uses: Collection[ast.Name]
) -> Iterator[_Match]:
    for statement in tree.body:
        match statement:
            case (
                ast.Assign(targets=[ast.Name() as target], value=ast.Call() as call)
                | ast.AnnAssign(target=ast.Name() as target, value=ast.Call() as call)
            ):
                pass
            case _:
                continue
        if not target.id.startswith("_") or target.id.startswith("__") or target.id in attributes:
            continue
        reads = names.inventory.reads.get(target.id, ())
        if not reads or not all(
            use in private_uses and use.lineno > target.lineno and names.declarations(use) == (target,) for use in reads
        ):
            continue
        if (
            _origin(call.func, names) == _SETTINGS_QUALIFIED
            and (match := _redundant_max_examples(call, inline_decorator=False)) is not None
        ):
            yield match


def _redundant_max_examples(call: ast.Call, *, inline_decorator: bool) -> _Match | None:
    if call.args or any(kw.arg is None or kw.arg == "parent" for kw in call.keywords):
        return None
    for kw in call.keywords:
        if (
            kw.arg == "max_examples"
            and isinstance(kw.value, ast.Constant)
            and type(kw.value.value) is int
            and kw.value.value == _DEFAULT_MAX_EXAMPLES
        ):
            return _Match(call, kw, inline_decorator)
    return None


def _has_external_hypothesis_profile(context: PythonFileContext, tree: ast.Module) -> bool:
    config = context.session.pytest_config.hypothesis_config(context.path)
    if config is not None:
        if config.hypothesis_profile_overridden or config.has_unparsed_addopts:
            return True
        config_origin = config.directory / "pyproject.toml"
        addopts_scan = _ProfileScan(context, config, {})
        if any(
            _plugin_modifies_hypothesis_profile(config_origin, name, addopts_scan) for name in config.addopts_plugins
        ):
            return True
    test_path = context.path.absolute()
    if _cached_test_ancestors_modify_hypothesis_profile(test_path, context, config):
        return True
    module_scan = _ProfileScan(context, config, {test_path: _VisitState(0, checked_inspection=False)})
    return _module_modifies_hypothesis_profile(
        test_path, tree, module_scan, check_inspection=False, depth=0, source_text=context.source
    )


def _cached_test_ancestors_modify_hypothesis_profile(
    origin_path: Path, context: PythonFileContext, config: PytestConfig | None
) -> bool:
    cache = context.session.pytest_config.hypothesis_ancestor_cache
    key = HypothesisAncestorKey(origin_path.parent, None if config is None else config.directory)
    if key not in cache:
        cache[key] = _test_ancestors_modify_hypothesis_profile(origin_path, _ProfileScan(context, config, {}))
    return cache[key]


def _should_visit(scan: _ProfileScan, path: Path, *, depth: int, check_inspection: bool) -> bool:
    previous = scan.visited.get(path)
    if previous is None:
        if depth > 0 and len(scan.visited) >= _MAX_VISITED_MODULES:
            return False
        scan.visited[path] = _VisitState(depth, check_inspection)
        return True
    best_depth = min(previous.min_depth, depth)
    best_inspection = previous.checked_inspection or check_inspection
    if best_depth == previous.min_depth and best_inspection == previous.checked_inspection:
        return False
    scan.visited[path] = _VisitState(best_depth, best_inspection)
    return True


def _test_ancestors_modify_hypothesis_profile(origin_path: Path, scan: _ProfileScan) -> bool:
    facts = scan.context.session.pytest_config
    for directory in list(origin_path.parents)[:_MAX_ANCESTORS]:
        if (
            facts.pytest_env_overrides(directory)
            or _conftest_modifies_hypothesis_profile(directory / "conftest.py", scan)
            or _strict_init_modifies_hypothesis_profile(directory / "__init__.py", scan)
        ):
            return True
        if scan.config is not None and directory == scan.config.directory:
            break
    return False


def _package_inits_modify_hypothesis_profile(origin_path: Path, scan: _ProfileScan) -> bool:
    for directory in list(origin_path.parents)[:_MAX_ANCESTORS]:
        if _package_init_modifies_hypothesis_profile(directory / "__init__.py", scan):
            return True
        if scan.config is not None and directory == scan.config.directory:
            break
    return False


def _conftest_modifies_hypothesis_profile(file_path: Path, scan: _ProfileScan) -> bool:
    if not file_path.is_file():
        return False
    resolved = file_path.absolute()
    if not _should_visit(scan, resolved, depth=0, check_inspection=True):
        return False
    facts = scan.context.session.pytest_config
    if (text := facts.read_text_cached(resolved)) is None or (tree := facts.parsed_module(resolved)) is None:
        return True
    return _module_modifies_hypothesis_profile(resolved, tree, scan, check_inspection=True, depth=0, source_text=text)


def _strict_init_modifies_hypothesis_profile(file_path: Path, scan: _ProfileScan) -> bool:
    if not file_path.is_file():
        return False
    resolved = file_path.absolute()
    if not _should_visit(scan, resolved, depth=0, check_inspection=False):
        return False
    facts = scan.context.session.pytest_config
    if (text := facts.read_text_cached(resolved)) is None or (tree := facts.parsed_module(resolved)) is None:
        return True
    return _module_modifies_hypothesis_profile(resolved, tree, scan, check_inspection=False, depth=0, source_text=text)


def _package_init_modifies_hypothesis_profile(file_path: Path, scan: _ProfileScan) -> bool:
    if not file_path.is_file():
        return False
    resolved = file_path.absolute()
    if not _should_visit(scan, resolved, depth=0, check_inspection=False):
        return False
    facts = scan.context.session.pytest_config
    if (
        (text := facts.read_text_cached(resolved)) is None
        or ("import" not in text and not _text_has_profile_marker(text, check_inspection=False))
        or (tree := facts.parsed_module(resolved)) is None
    ):
        return False
    return _module_modifies_hypothesis_profile(resolved, tree, scan, check_inspection=False, depth=0, source_text=text)


def _plugin_modifies_hypothesis_profile(origin_path: Path, plugin_name: str, scan: _ProfileScan) -> bool:
    resolved = resolve_plugin_module(origin_path, plugin_name, scan.context, scan.config)
    if resolved is None or resolved.tree is None:
        return True
    if not _should_visit(scan, resolved.path, depth=0, check_inspection=True):
        return False
    text = scan.context.session.pytest_config.read_text_cached(resolved.path)
    return _module_modifies_hypothesis_profile(
        resolved.path, resolved.tree, scan, check_inspection=True, depth=0, source_text=text
    ) or _package_inits_modify_hypothesis_profile(resolved.path, scan)


def _module_modifies_hypothesis_profile(
    origin_path: Path,
    tree: ast.Module,
    scan: _ProfileScan,
    *,
    check_inspection: bool,
    depth: int,
    source_text: str | None,
) -> bool:
    needs_profile_walk = source_text is None or _text_has_profile_marker(source_text, check_inspection=check_inspection)
    if (
        needs_profile_walk
        and _tree_mentions_hypothesis_profile(origin_path, tree, scan, check_inspection=check_inspection, depth=depth)
    ) or (depth == 0 and _declared_plugins_modify_profile(origin_path, tree, scan, source_text)):
        return True
    if depth >= _MAX_IMPORT_DEPTH or (source_text is not None and "import" not in source_text):
        return False
    return _imported_locals_modify_hypothesis_profile(
        origin_path, tree, scan, check_inspection=check_inspection, depth=depth + 1
    )


def _declared_plugins_modify_profile(
    origin_path: Path, tree: ast.Module, scan: _ProfileScan, source_text: str | None
) -> bool:
    if source_text is not None and "pytest_plugins" not in source_text:
        return False
    if (plugins := declared_pytest_plugins(tree)) is None:
        return True
    return any(_plugin_modifies_hypothesis_profile(origin_path, name, scan) for name in plugins)


def _text_has_profile_marker(text: str, *, check_inspection: bool) -> bool:
    lower = text.lower()
    markers = _INSPECTION_LOWER_MARKERS if check_inspection else _PROFILE_LOWER_MARKERS
    return any(marker in lower for marker in markers)


def _imported_locals_modify_hypothesis_profile(
    origin_path: Path, tree: ast.Module, scan: _ProfileScan, *, check_inspection: bool, depth: int
) -> bool:
    for stmt_target in _iter_local_import_targets(tree.body):
        if len(scan.visited) >= _MAX_VISITED_MODULES:
            return False
        if _import_target_modifies_hypothesis_profile(
            origin_path, stmt_target, scan, check_inspection=check_inspection, depth=depth
        ):
            return True
    return False


def _import_target_modifies_hypothesis_profile(
    origin_path: Path,
    stmt_target: _ImportStatementTarget,
    scan: _ProfileScan,
    *,
    check_inspection: bool,
    depth: int,
) -> bool:
    if stmt_target.module is None:
        return any(
            _resolved_local_import_modifies_profile(
                origin_path, alias, stmt_target.level, scan, check_inspection=check_inspection, depth=depth
            )
            for alias in stmt_target.aliases
        )
    if stmt_target.level == 0 and not has_local_top_package(
        origin_path, stmt_target.module.split(".", 1)[0], scan.context, scan.config
    ):
        return False
    base = resolve_import_path(origin_path, stmt_target.module, stmt_target.level, scan.context, scan.config)
    if base is not None:
        if _check_resolved_local_import(base, scan, check_inspection=check_inspection, depth=depth):
            return True
        if base.name != "__init__.py":
            return False
    return any(
        _resolved_local_import_modifies_profile(
            origin_path,
            f"{stmt_target.module}.{alias}",
            stmt_target.level,
            scan,
            check_inspection=check_inspection,
            depth=depth,
        )
        for alias in stmt_target.aliases
    )


def _resolved_local_import_modifies_profile(
    origin_path: Path,
    module_name: str,
    level: int,
    scan: _ProfileScan,
    *,
    check_inspection: bool,
    depth: int,
) -> bool:
    if (
        len(scan.visited) >= _MAX_VISITED_MODULES
        or (resolved := resolve_import_path(origin_path, module_name, level, scan.context, scan.config)) is None
    ):
        return False
    return _check_resolved_local_import(resolved, scan, check_inspection=check_inspection, depth=depth)


def _check_resolved_local_import(path: Path, scan: _ProfileScan, *, check_inspection: bool, depth: int) -> bool:
    if not _should_visit(scan, path, depth=depth, check_inspection=check_inspection):
        return False
    if _package_inits_modify_hypothesis_profile(path, scan):
        return True
    facts = scan.context.session.pytest_config
    if (
        (text := facts.read_text_cached(path)) is None
        or (
            not _text_has_profile_marker(text, check_inspection=check_inspection)
            and (depth >= _MAX_IMPORT_DEPTH or "import" not in text)
        )
        or (tree := facts.parsed_module(path)) is None
    ):
        return False
    return _module_modifies_hypothesis_profile(
        path, tree, scan, check_inspection=check_inspection, depth=depth, source_text=text
    )


def _iter_local_import_targets(statements: Sequence[ast.stmt]) -> Iterator[_ImportStatementTarget]:
    for statement in statements:
        if isinstance(statement, ast.Import | ast.ImportFrom):
            yield from _direct_import_targets(statement)
        else:
            for body in _nested_statement_bodies(statement):
                yield from _iter_local_import_targets(body)


def _direct_import_targets(statement: ast.Import | ast.ImportFrom) -> Iterator[_ImportStatementTarget]:
    if isinstance(statement, ast.Import):
        for alias in statement.names:
            yield _ImportStatementTarget(alias.name, 0, ())
        return
    if statement.module != "__future__":
        yield _ImportStatementTarget(
            statement.module,
            statement.level,
            tuple(alias.name for alias in statement.names if alias.name != "*"),
        )


def _nested_statement_bodies(statement: ast.stmt) -> tuple[Sequence[ast.stmt], ...]:
    match statement:
        case ast.If(test=ast.Name(id="TYPE_CHECKING") | ast.Attribute(attr="TYPE_CHECKING"), orelse=orelse):
            return (orelse,)
        case (
            ast.If(body=body, orelse=orelse)
            | ast.For(body=body, orelse=orelse)
            | ast.AsyncFor(body=body, orelse=orelse)
            | ast.While(body=body, orelse=orelse)
        ):
            return (body, orelse)
        case ast.Match(cases=cases):
            return tuple(match_case.body for match_case in cases)
        case (
            ast.Try(body=body, handlers=handlers, orelse=orelse, finalbody=finalbody)
            | ast.TryStar(body=body, handlers=handlers, orelse=orelse, finalbody=finalbody)
        ):
            return (body, *(handler.body for handler in handlers), orelse, finalbody)
        case (
            ast.FunctionDef(body=body)
            | ast.AsyncFunctionDef(body=body)
            | ast.ClassDef(body=body)
            | ast.With(body=body)
            | ast.AsyncWith(body=body)
        ):
            return (body,)
        case _:
            return ()


def _dynamic_import_modifies_profile(
    origin_path: Path, call: ast.Call, scan: _ProfileScan, imports: ImportIndex, *, depth: int
) -> bool:
    if terminal_name(call.func) not in _DYNAMIC_IMPORTS and imports.resolved_qualified_name(call.func) not in {
        "importlib.import_module",
        "builtins.__import__",
    }:
        return False
    if depth >= _MAX_IMPORT_DEPTH:
        return True
    match call.args:
        case [ast.Constant(value=str(name))] if not call.keywords:
            path = resolve_import_path(origin_path, name, 0, scan.context, scan.config)
            if path is None or (path not in scan.visited and len(scan.visited) >= _MAX_VISITED_MODULES):
                return True
            return _check_resolved_local_import(path, scan, check_inspection=True, depth=depth + 1)
        case _:
            return True


def _tree_mentions_hypothesis_profile(
    origin_path: Path, tree: ast.Module, scan: _ProfileScan, *, check_inspection: bool, depth: int
) -> bool:
    imports = ImportIndex.from_tree(tree)
    has_pluginmanager = False
    has_pluginmanager_hook = False
    for node in walk_ast(tree):
        if _node_mentions_profile_or_inspection(node, imports=imports, check_inspection=check_inspection):
            return True
        match node:
            case ast.Call():
                if _dynamic_import_modifies_profile(origin_path, node, scan, imports, depth=depth):
                    return True
            case ast.Attribute(attr=name) | ast.Name(id=name):
                has_pluginmanager = has_pluginmanager or name == "pluginmanager"
                has_pluginmanager_hook = has_pluginmanager_hook or name in _PLUGINMANAGER_METHODS
            case ast.Constant(value=str(text)) if text in _PLUGINMANAGER_METHODS:
                has_pluginmanager_hook = True
            case _:
                pass
    return has_pluginmanager and has_pluginmanager_hook


def _node_mentions_profile_or_inspection(node: ast.AST, *, imports: ImportIndex, check_inspection: bool) -> bool:
    if (
        check_inspection
        and isinstance(node, ast.Call)
        and imports.resolved_qualified_name(node.func) == _SETTINGS_QUALIFIED
    ):
        return True
    attr_targets = _SETTINGS_INSPECTION_ATTRS if check_inspection else _PROFILE_HOOK_NAMES
    string_targets = (
        _PROFILE_STRING_MARKERS | _SETTINGS_INSPECTION_ATTRS if check_inspection else _PROFILE_STRING_MARKERS
    )
    match node:
        case ast.Attribute(attr=name) if name in attr_targets or name == "_hypothesis_internal_use_settings":
            return True
        case ast.Name(id=name) if name in _PROFILE_HOOK_NAMES:
            return True
        case ast.alias(name=name) if name in _PROFILE_HOOK_NAMES:
            return True
        case ast.Constant(value=str(text)) if text in string_targets:
            return True
        case _:
            return False


def _build_fix(match: _Match, source: str, comments: frozenset[int]) -> tuple[Fix, ...]:
    call = match.call
    if (
        call.end_lineno is None
        or call.end_col_offset is None
        or not comments.isdisjoint(range(call.lineno, call.end_lineno + 1))
    ):
        return ()
    if len(call.keywords) == 1:
        return _build_sole_decorator_fix(match, source)
    return _build_kwarg_removal_fix(match, source)


def _build_sole_decorator_fix(match: _Match, source: str) -> tuple[Fix, ...]:
    call = match.call
    if (
        not match.inline_decorator
        or call.end_lineno is None
        or call.end_col_offset is None
        or call.func.lineno != call.func.end_lineno
        or not (func := ast.get_source_segment(source, call.func))
    ):
        return ()
    edit = TextEdit(call.lineno, call.col_offset + 1, call.end_lineno, call.end_col_offset + 1, f"{func}()")
    return (
        Fix(
            "Keep the settings decorator and inherit the default example count",
            AutofixPolicy.SUGGESTION,
            python_source_hash(source),
            (edit,),
        ),
    )


def _build_kwarg_removal_fix(match: _Match, source: str) -> tuple[Fix, ...]:
    call = match.call
    kw = match.keyword
    if call.end_lineno is None or call.end_col_offset is None or kw.end_lineno is None or kw.end_col_offset is None:
        return ()
    raw = source.removeprefix("\ufeff").encode("utf-8")
    line_starts = list(accumulate((len(line) for line in raw.splitlines(keepends=True)), initial=0))
    keywords = sorted(call.keywords, key=lambda item: (item.lineno, item.col_offset))
    try:
        idx = keywords.index(kw)
    except ValueError:
        return ()
    if (span := _kwarg_removal_byte_span(raw, line_starts, keywords, idx)) is None:
        return ()
    start = _byte_to_line_col(line_starts, span.start)
    end = _byte_to_line_col(line_starts, span.end)
    edit = TextEdit(start.line, start.col, end.line, end.col, "")
    return (
        Fix(
            "Remove redundant max_examples=100 argument",
            AutofixPolicy.SUGGESTION,
            python_source_hash(source),
            (edit,),
        ),
    )


def _kwarg_removal_byte_span(
    raw: bytes,
    line_starts: Sequence[int],
    keywords: Sequence[ast.keyword],
    idx: int,
) -> _ByteSpan | None:
    kw = keywords[idx]
    if kw.end_lineno is None or kw.end_col_offset is None:
        return None
    kw_start = line_starts[kw.lineno - 1] + kw.col_offset
    if (kw_end := _advance_balanced_parens(raw, kw_start, line_starts[kw.end_lineno - 1] + kw.end_col_offset)) is None:
        return None
    bounds = _ByteSpan(kw_start, kw_end)
    if idx < len(keywords) - 1:
        return _non_last_kwarg_span(raw, line_starts, kw=kw, kw_bounds=bounds, next_kw=keywords[idx + 1])
    return _last_kwarg_span(raw, line_starts, kw=kw, kw_bounds=bounds)


def _non_last_kwarg_span(
    raw: bytes,
    line_starts: Sequence[int],
    *,
    kw: ast.keyword,
    kw_bounds: _ByteSpan,
    next_kw: ast.keyword,
) -> _ByteSpan | None:
    if (comma := _next_comma(raw, kw_bounds.end)) is None:
        return None
    next_start = line_starts[next_kw.lineno - 1] + next_kw.col_offset
    if next_kw.lineno == kw.end_lineno:
        return _ByteSpan(kw_bounds.start, next_start)
    kw_line_start = line_starts[kw.lineno - 1]
    after_comma_eol = _end_of_line_after(raw, comma + 1)
    if _only_horiz_ws(raw, kw_line_start, kw_bounds.start) and after_comma_eol is not None:
        return _ByteSpan(kw_line_start, after_comma_eol)
    return _ByteSpan(kw_bounds.start, _skip_horiz_ws(raw, comma + 1))


def _last_kwarg_span(
    raw: bytes,
    line_starts: Sequence[int],
    *,
    kw: ast.keyword,
    kw_bounds: _ByteSpan,
) -> _ByteSpan | None:
    if (prev_comma := _prev_comma(raw, kw_bounds.start)) is None:
        return None
    if (trailing_comma := _next_comma(raw, kw_bounds.end)) is not None:
        kw_line_start = line_starts[kw.lineno - 1]
        after_comma_eol = _end_of_line_after(raw, trailing_comma + 1)
        if _only_horiz_ws(raw, kw_line_start, kw_bounds.start) and after_comma_eol is not None:
            return _ByteSpan(kw_line_start, after_comma_eol)
        return _ByteSpan(prev_comma + 1, trailing_comma + 1)
    return _ByteSpan(prev_comma, kw_bounds.end)


def _advance_balanced_parens(raw: bytes, start: int, end: int) -> int | None:
    depth = raw[start:end].count(b"(") - raw[start:end].count(b")")
    pos = end
    while depth > 0 and pos < len(raw):
        byte = raw[pos]
        if byte == ord(")"):
            depth -= 1
            pos += 1
        elif byte in _WHITESPACE_BYTES:
            pos += 1
        else:
            return None
    return pos if depth == 0 else None


def _next_comma(raw: bytes, pos: int) -> int | None:
    while pos < len(raw) and raw[pos] in _WHITESPACE_BYTES:
        pos += 1
    return pos if pos < len(raw) and raw[pos] == ord(",") else None


def _prev_comma(raw: bytes, pos: int) -> int | None:
    cursor = pos - 1
    while cursor >= 0 and raw[cursor] in _WHITESPACE_BYTES:
        cursor -= 1
    return cursor if cursor >= 0 and raw[cursor] == ord(",") else None


def _only_horiz_ws(raw: bytes, start: int, end: int) -> bool:
    return all(byte in _HORIZ_WS_BYTES for byte in raw[start:end])


def _skip_horiz_ws(raw: bytes, pos: int) -> int:
    while pos < len(raw) and raw[pos] in _HORIZ_WS_BYTES:
        pos += 1
    return pos


def _end_of_line_after(raw: bytes, pos: int) -> int | None:
    cursor = _skip_horiz_ws(raw, pos)
    if cursor >= len(raw):
        return None
    if raw[cursor] == ord("\r"):
        return cursor + 2 if cursor + 1 < len(raw) and raw[cursor + 1] == ord("\n") else cursor + 1
    if raw[cursor] == ord("\n"):
        return cursor + 1
    return None


def _byte_to_line_col(line_starts: Sequence[int], byte_pos: int) -> _LineCol:
    idx = bisect_right(line_starts, byte_pos) - 1
    return _LineCol(idx + 1, byte_pos - line_starts[idx] + 1)
