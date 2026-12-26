import ast
from dataclasses import dataclass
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
from sarj_python_lint.rules._ast_index import nodes
from sarj_python_lint.rules._ast_names import assigned_values
from sarj_python_lint.rules._imports import ImportIndex
from sarj_python_lint.rules._pytest import collected_tests
from sarj_python_lint.rules._pytest_config import conftest_trees, is_fixture_name
from sarj_python_lint.rules._runtime_names import RuntimeNames


if TYPE_CHECKING:
    from collections.abc import Collection

    from sarj_python_lint._file_context import PythonFileContext


type _Test = ast.FunctionDef | ast.AsyncFunctionDef

_PATH: Final = "tests/test_round_trip.py"
_SUPPRESSED: Final = """\
from hypothesis import HealthCheck, given, settings, strategies as st


@given(st.integers())
@settings(suppress_health_check=[HealthCheck.too_slow, HealthCheck.function_scoped_fixture])
def test_round_trip(number: int) -> None:
    assert int(str(number)) == number
"""
_CHECKED: Final = _SUPPRESSED.replace(", HealthCheck.function_scoped_fixture", "")
_WITH_FIXTURE: Final = """\
from pathlib import Path

from hypothesis import HealthCheck, given, settings, strategies as st


@given(name=st.text(alphabet="abc", min_size=1, max_size=10))
@settings(suppress_health_check=[HealthCheck.function_scoped_fixture])
def test_parent(tmp_path: Path, name: str) -> None:
    assert (tmp_path / name).parent == tmp_path
"""
_FIXTURE_CHECK: Final = "hypothesis.HealthCheck.function_scoped_fixture"


@dataclass(frozen=True, slots=True)
class _Suppression:
    checks: ast.List | ast.Tuple
    redundant: tuple[ast.expr, ...]


@final
class NoRedundantHypothesisFixtureSuppression(Rule):
    id = "no-redundant-hypothesis-fixture-suppression"
    code = "SARJ821"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Keep the Hypothesis function-scoped fixture check enabled when `@given` supplies every test argument.",
        rationale=(
            "A test with only generated parameters usually needs no fixture suppression. If the test later takes a "
            "function-scoped fixture, this setting hides a warning that all generated examples share its state."
        ),
        remediation=(
            "Check for wrappers, fixtures named `self` and code that reads the active settings. If none apply, "
            "remove `HealthCheck.function_scoped_fixture` from `suppress_health_check`. Keep an explicit empty list "
            "when it was the only entry to avoid inheriting suppressions from a parent profile."
        ),
        category=RuleCategory.TESTING,
        autofix=AutofixPolicy.SUGGESTION,
        limitations=(
            (
                "Checks test functions and plain Test class methods decorated only with Hypothesis `@given` and "
                "inline `@settings` in either order. Requires explicit strategies for all parameters except the method "
                "receiver. Skips unpacked arguments, defaults, positional-only and variadic signatures and shared settings."
            ),
            (
                "Requires module-level imports. Skips nested classes, tests referenced in the module and modules reading "
                "`suppress_health_check` or using Hypothesis settings in a function body. For methods, checks the module "
                "and ancestor `conftest.py` files up to the nearest pytest configuration for fixtures named `self` "
                "or with a dynamic name."
            ),
            (
                "Reports literal lists and tuples. Suggests an edit only for comment-free lists of imported HealthCheck "
                "members. Review it because plugins, external wrappers or helpers can change a signature or read settings. "
                "Ruff F401 can remove an unused HealthCheck import."
            ),
        ),
        examples={
            "generated-arguments": RuleExample(
                title="Only Hypothesis supplies arguments",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _SUPPRESSED},
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "fixture-argument": RuleExample(
                title="The test also takes a pytest fixture",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _WITH_FIXTURE},
                focus_path=_PATH,
                expected_count=0,
                public=False,
            ),
            "fixture-check-enabled": RuleExample(
                title="Only the unrelated check is suppressed",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _CHECKED},
                focus_path=_PATH,
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if "suppress_health_check" not in context.symbol_source or context.generated or context.tree is None:
            return []
        names = RuntimeNames(context)
        attributes = {node.attr for node in context.nodes(ast.Attribute)}
        if _reads_settings(names, attributes):
            return []
        findings: list[Diagnostic] = []
        self_fixture = None
        for test in collected_tests(context.tree.body):
            if (match := _inline_checks(test, names, attributes)) is None:
                continue
            if isinstance(context.parents.get(test), ast.ClassDef):
                if self_fixture is None:
                    self_fixture = _has_self_fixture(context.tree, context)
                if self_fixture:
                    continue
            findings.append(
                Diagnostic(
                    path=context.path,
                    line=match.redundant[0].lineno,
                    col=match.redundant[0].col_offset + 1,
                    code=self.code,
                    message=(
                        "`@given` supplies every explicit test argument. Check whether "
                        "`HealthCheck.function_scoped_fixture` can be removed from `suppress_health_check`."
                    ),
                    severity=Severity.WARNING,
                    fixes=_remove_checks(match, names),
                )
            )
        return findings


def _reads_settings(names: RuntimeNames, attributes: Collection[str]) -> bool:
    if (
        "suppress_health_check" in attributes
        or "_hypothesis_internal_use_settings" in attributes
        or "show_changed" in attributes
    ):
        return True
    for node in names.context.nodes(ast.Name, ast.Attribute):
        if not isinstance(node.ctx, ast.Load) or names.qualified(node) != "hypothesis.settings":
            continue
        parent = names.context.parents.get(node)
        scope = names.inventory.scope(node)
        if isinstance(scope, ast.ClassDef):
            scope = names.context.parents.get(scope)
        if not isinstance(parent, ast.Call) or parent.func is not node or scope is not names.context.tree:
            return True
    return False


def _has_self_fixture(tree: ast.Module, context: PythonFileContext) -> bool:
    config = context.session.pytest_config.nearest(context.path)
    for module in (tree, *conftest_trees(context.path, config)):
        if module is None or _stored_fixture_decorator(module):
            return True
        imports = ImportIndex.from_tree(module, module_scope_only=True)
        candidates = nodes(module, ast.FunctionDef, ast.AsyncFunctionDef, ast.Call, ast.Name, ast.alias)
        if any(_may_register_self(node, imports) for node in candidates):
            return True
    return False


def _stored_fixture_decorator(module: ast.Module) -> bool:
    decorators = {
        expr.id
        for function in nodes(module, ast.FunctionDef, ast.AsyncFunctionDef)
        for expr in function.decorator_list
        if isinstance(expr, ast.Name)
    }
    return any(
        isinstance(target, ast.Name)
        and target.id in decorators
        and isinstance(value, ast.Call)
        and _may_name_self(value, fixture=True)
        for target, value in assigned_values(nodes(module, ast.Assign, ast.AnnAssign))
    )


def _may_register_self(node: _Test | ast.Call | ast.Name | ast.alias, imports: ImportIndex) -> bool:
    match node:
        case ast.Name():
            return node.id == "self" and isinstance(node.ctx, ast.Store)
        case ast.alias():
            return (node.asname or node.name) == "self"
        case ast.Call():
            fixture = is_fixture_name(node.func, imports=imports) or any(kw.arg == "autouse" for kw in node.keywords)
            return _may_name_self(node, fixture=fixture)
        case ast.FunctionDef() | ast.AsyncFunctionDef():
            if node.name == "self" and node.decorator_list:
                return True
            return any(
                _may_name_self(decorator, fixture=True)
                for decorator in node.decorator_list
                if isinstance(decorator, ast.Call)
                and imports.resolved_qualified_name(decorator.func) != "hypothesis.given"
            )


def _may_name_self(node: ast.Call, *, fixture: bool) -> bool:
    for keyword in node.keywords:
        match keyword:
            case ast.keyword(arg="name", value=ast.Constant(value="self")):
                return True
            case ast.keyword(arg="name", value=ast.Constant()):
                continue
            case ast.keyword(arg="name" | None) if fixture:
                return True
            case _:
                pass
    return False


def _origin(expression: ast.expr, names: RuntimeNames) -> str | None:
    root = expression
    while isinstance(root, ast.Attribute):
        root = root.value
    if not isinstance(root, ast.Name) or root.id in names.inventory.mutated:
        return None
    match names.declarations(root):
        case (ast.alias() as binding,) if (
            binding.lineno < root.lineno
            and names.context.parents.get(names.context.parents[binding]) is names.context.tree
        ):
            return names.imported_qualified(expression)
        case _:
            return None


def _inline_checks(test: _Test, names: RuntimeNames, attributes: Collection[str]) -> _Suppression | None:
    owner = names.context.parents.get(test)
    if (
        test.name in names.inventory.reads
        or test.name in attributes
        or len(names.inventory.bindings.get(owner, {}).get(test.name, ())) != 1
        or (isinstance(owner, ast.ClassDef) and names.context.parents.get(owner) is not names.context.tree)
    ):
        return None
    match test.decorator_list:
        case [ast.Call() as first, ast.Call() as second]:
            pass
        case _:
            return None
    match _origin(first.func, names), _origin(second.func, names):
        case "hypothesis.given", "hypothesis.settings":
            given, settings = first, second
        case "hypothesis.settings", "hypothesis.given":
            given, settings = second, first
        case _:
            return None
    if not _fully_generated(test, given, owner):
        return None
    checks = next((kw.value for kw in settings.keywords if kw.arg == "suppress_health_check"), None)
    if not isinstance(checks, ast.List | ast.Tuple):
        return None
    redundant = tuple(item for item in checks.elts if _origin(item, names) == _FIXTURE_CHECK)
    return _Suppression(checks, redundant) if redundant else None


def _fully_generated(test: _Test, given: ast.Call, owner: ast.AST | None) -> bool:
    args = test.args
    if args.posonlyargs or args.vararg or args.kwarg or args.defaults or any(args.kw_defaults):
        return False
    positional = args.args
    if isinstance(owner, ast.ClassDef):
        if owner.bases or owner.keywords or owner.decorator_list or not positional or positional[0].arg != "self":
            return False
        positional = positional[1:]
    if given.args:
        return (
            not given.keywords
            and not args.kwonlyargs
            and len(given.args) == len(positional)
            and not any(isinstance(arg, ast.Starred | ast.Constant) for arg in given.args)
        )
    parameters = {arg.arg for arg in (*positional, *args.kwonlyargs)}
    return bool(parameters) and {keyword.arg for keyword in given.keywords} == parameters


def _remove_checks(match: _Suppression, names: RuntimeNames) -> tuple[Fix, ...]:
    checks = match.checks
    if (
        not isinstance(checks, ast.List)
        or checks.end_lineno is None
        or checks.end_col_offset is None
        or not all(
            isinstance(item, ast.Attribute) and _origin(item.value, names) == "hypothesis.HealthCheck"
            for item in checks.elts
        )
    ):
        return ()
    source = names.context.source
    segment = ast.get_source_segment(source, checks)
    if not segment or "#" in segment:
        return ()
    parts = segment[1:-1].split(",")
    kept = [parts[index] for index, item in enumerate(checks.elts) if item not in match.redundant]
    if kept and len(parts) > len(checks.elts):
        kept.append(parts[-1])
    replacement = "[" + ",".join(kept).lstrip(" \t") + "]"
    edit = TextEdit(checks.lineno, checks.col_offset + 1, checks.end_lineno, checks.end_col_offset + 1, replacement)
    return (
        Fix("Remove the redundant fixture suppression", AutofixPolicy.SUGGESTION, python_source_hash(source), (edit,)),
    )
