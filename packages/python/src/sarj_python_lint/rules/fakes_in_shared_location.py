from __future__ import annotations

import ast
from collections import Counter
import copy
import re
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
from sarj_python_lint.rules._ast_index import parent_map, walk as walk_ast
from sarj_python_lint.rules._ast_names import dotted_parts
from sarj_python_lint.rules._binding_inventory import binding_names, enclosing_scope
from sarj_python_lint.rules._paths import is_test_path


if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._project_index import ProjectIndexSet, SourceUnit


_DOUBLE_NAME_RE = re.compile(r"^_?(?:Fake|Stub|Mock|InMemory|Recording|Scripted)[A-Z0-9]")
_SHARED_SUPPORT_NAMES = frozenset(
    {
        "doubles",
        "fakes",
        "helpers",
        "mocks",
        "stubs",
        "support",
        "test_doubles",
        "test_fakes",
        "testing",
        "test_support",
        "test_utils",
    }
)
_TEST_ROOT_NAMES = frozenset({"integration_tests", "test", "tests"})
_NON_INFRA_ROOT_NAMES = frozenset({"benchmarks", "examples", "site-packages", "third_party", "vendor"})
_SUPPORT_STEM_RE = re.compile(r"(?:^|_)(?:fakes?|mocks?|stubs?|doubles?|testing)(?:$|_)")

_MIN_SHARED_STATEMENTS = 2

_GATEWAY = "class FakePaymentGateway:\n    async def charge(self, amount: int) -> None:\n        pass\n"


@final
class FakesInSharedLocation(ProjectRule):
    id = "fakes-in-shared-location"
    code = "SARJ428"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Keep a named test double that several modules define, copy or use in shared test support.",
        rationale=(
            "A double hidden in one test module is hard to discover, so other modules import it from a test file or "
            "write it again, and the copies drift apart. A double that only its own module uses is best kept there."
        ),
        remediation=(
            "If shared test support already has the double, delete this copy and import that one. Otherwise move it to "
            "a testing, fakes, stubs, mocks, doubles, helpers, support, or test_utils module and import it from there. "
            "If two doubles share a name but behave differently, name each after what it does."
        ),
        category=RuleCategory.TESTING,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Only top-level classes in test files with an explicit Fake, Stub, Mock, InMemory, Recording, or Scripted prefix are classified as doubles.",
            "conftest.py and conventional shared-support paths are already shared locations and are excluded.",
            "Another module must define a class with the same name, import the double from its module, or read it through its module name or import alias. Import paths must match the end of the file path. Short or relative imports can be ambiguous between packages. When both classes define public methods, a same-name definition counts only if they share a public method name or a double-underscore method name other than __init__.",
            "For names with a leading underscore, only an explicit use or an identical class with at least two nontrivial method statements counts. A star import does not imply use of a private name.",
            "A copy under another name is matched when it is a class in a test, testing, fakes, stubs, mocks, or doubles module, has a public method in common, and at least two and more than half of the method statements of the larger class are the same. Compound statements are compared with their bodies. Nested statements also count individually. Attribute names on self and annotations are ignored; renamed parameters are not.",
            "Names built at runtime, names inside strings, and imports of a name that a package re-exports with a star import are not followed.",
        ),
        examples={
            "local-fake-service": RuleExample(
                title="Two test modules each define the same fake",
                outcome=ExampleOutcome.MATCH,
                files={"tests/test_checkout.py": _GATEWAY, "tests/test_refund.py": _GATEWAY},
                focus_path="tests/test_checkout.py",
                expected_count=1,
                public=True,
                scenario="double-ownership",
            ),
            "module-local-fake": RuleExample(
                title="Only its own test module uses the fake",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "tests/test_checkout.py": _GATEWAY,
                    "tests/test_refund.py": "def test_refund() -> None:\n    assert refund(5) == 5\n",
                },
                focus_path="tests/test_checkout.py",
                expected_count=0,
                public=True,
                scenario="double-ownership",
            ),
            "scenario-local-fake": RuleExample(
                title="A nested double is visibly coupled to one scenario",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "tests/test_checkout.py": "def test_decline_retries_once():\n"
                    "    class FakePaymentGateway:\n"
                    "        async def charge(self, amount: int) -> None:\n"
                    "            raise Declined()\n"
                    "    assert retries(FakePaymentGateway()) == 1\n"
                },
                focus_path="tests/test_checkout.py",
                expected_count=0,
                public=False,
            ),
            "shared-fake-service": RuleExample(
                title="A shared support module owns the fake",
                outcome=ExampleOutcome.NO_MATCH,
                files={"tests/fakes/payment.py": _GATEWAY},
                focus_path="tests/fakes/payment.py",
                expected_count=0,
                public=False,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        path = context.path
        if not is_test_path(path) or _is_shared_support(path) or context.generated:
            return []
        project = self.project_indexes
        if context.tree is None or project is None or (unit := project.unit(path)) is None:
            return []
        return [
            Diagnostic(
                path=path,
                line=node.lineno,
                col=node.col_offset + 1,
                code=self.code,
                message=message,
                severity=Severity.WARNING,
            )
            for node in context.tree.body
            if isinstance(node, ast.ClassDef)
            and _DOUBLE_NAME_RE.match(node.name)
            and (message := _message(project, unit, node)) is not None
        ]


def _message(project: ProjectIndexSet, owner: SourceUnit, double: ast.ClassDef) -> str | None:
    if _is_shared(project, owner, double):
        return (
            f"another module also defines or uses the test double `{double.name}`; keep one in shared test support and "
            "import it from there"
        )
    if not double.name.startswith("_") and (twin := _renamed_copy(project, owner, double)) is not None:
        return (
            f"the test double `{double.name}` repeats most of `{twin}` in another module; keep one in shared test "
            "support and import it from there"
        )
    return None


def _is_shared(project: ProjectIndexSet, owner: SourceUnit, double: ast.ClassDef) -> bool:
    return any(
        _defines_or_uses(other.tree, double, owner.path)
        for other in project.source_units
        if other.path != owner.path and project.unit_may_contain_any(other, (double.name,)) and other.tree is not None
    )


def _renamed_copy(project: ProjectIndexSet, owner: SourceUnit, double: ast.ClassDef) -> str | None:
    public = _public_methods(double)
    statements = _method_statements(double)
    if not public or statements.total() < _MIN_SHARED_STATEMENTS:
        return None
    twins = [
        candidate.name
        for candidate in _other_test_classes(project, owner, public)
        if _is_mostly_the_same(statements, _method_statements(candidate))
    ]
    return min(twins, default=None)


def _other_test_classes(project: ProjectIndexSet, owner: SourceUnit, methods: set[str]) -> Iterator[ast.ClassDef]:
    pattern = rf"\bdef\s+(?:{'|'.join(sorted(methods))})\b"
    in_bytes, in_text = re.compile(pattern.encode()), re.compile(pattern)
    for other in project.source_units:
        if (
            other.path != owner.path
            and _may_hold_doubles(other.path)
            and project.unit_may_match_regex(other, in_bytes, in_text)
            and other.tree is not None
        ):
            for node in walk_ast(other.tree):
                if isinstance(node, ast.ClassDef) and any(method.name in methods for method in _methods(node)):
                    yield node


def _may_hold_doubles(path: Path) -> bool:
    return is_test_path(path) or any(_SUPPORT_STEM_RE.search(part) for part in (*path.parent.parts, path.stem))


def _is_mostly_the_same(left: Counter[str], right: Counter[str]) -> bool:
    shared = (left & right).total()
    return shared >= _MIN_SHARED_STATEMENTS and shared * 2 > max(left.total(), right.total())


def _methods(node: ast.ClassDef) -> list[ast.FunctionDef | ast.AsyncFunctionDef]:
    return [item for item in node.body if isinstance(item, ast.FunctionDef | ast.AsyncFunctionDef)]


def _public_methods(node: ast.ClassDef) -> set[str]:
    return {method.name for method in _methods(node) if not method.name.startswith("_")}


def _compatible_methods(left: ast.ClassDef, right: ast.ClassDef) -> bool:
    left_public = _public_methods(left)
    right_public = _public_methods(right)
    if not left_public or not right_public or not left_public.isdisjoint(right_public):
        return True
    return not _special_methods(left).isdisjoint(_special_methods(right))


def _special_methods(node: ast.ClassDef) -> set[str]:
    return {
        method.name
        for method in _methods(node)
        if method.name != "__init__" and method.name.startswith("__") and method.name.endswith("__")
    }


def _method_statements(node: ast.ClassDef) -> Counter[str]:
    return Counter(
        f"{method.name}: {ast.dump(statement)}"
        for method in _methods(node)
        for root in method.body
        for statement in walk_ast(_StatementNormalizer().visit(copy.deepcopy(root)))
        if isinstance(statement, ast.stmt) and not _is_empty(statement)
    )


def _is_empty(statement: ast.stmt) -> bool:
    match statement:
        case (
            ast.Pass()
            | ast.Expr(value=ast.Constant())
            | ast.Return(value=None | ast.Constant())
            | ast.Raise(exc=ast.Name(id="NotImplementedError") | ast.Call(func=ast.Name(id="NotImplementedError")))
        ):
            return True
        case _:
            return False


@final
class _StatementNormalizer(ast.NodeTransformer):
    @override
    def visit(self, node: ast.AST) -> ast.AST:
        self.generic_visit(node)
        match node:
            case ast.AnnAssign(target=target, value=ast.expr() as value):
                return ast.Assign([target], value)
            case ast.Attribute(value=ast.Name(id="self")):
                node.attr = "_"
            case _:
                pass
        return node


def _defines_or_uses(tree: ast.Module, double: ast.ClassDef, owner: Path) -> bool:
    name = double.name
    imported_names = {name} if name.startswith("_") else {name, "*"}
    for node in walk_ast(tree):
        match node:
            case ast.ClassDef(name=defined) if defined == name and _matching_class(double, node):
                return True
            case ast.Attribute(attr=attribute, ctx=ast.Load()) if (
                attribute == name and _matches_owner(owner, _module_name(tree, node.value))
            ):
                return True
            case ast.ImportFrom(module=module, names=names) if (
                _matches_owner(owner, module) and any(alias.name in imported_names for alias in names)
            ):
                return True
            case _:
                continue
    return False


def _matching_class(double: ast.ClassDef, other: ast.ClassDef) -> bool:
    if double.name.startswith("_"):
        return ast.compare(double, other) and _method_statements(double).total() >= _MIN_SHARED_STATEMENTS
    return _compatible_methods(double, other)


def _matches_owner(owner: Path, module: str | None) -> bool:
    if not module or module.rpartition(".")[2] != owner.stem:
        return False
    parts = tuple(module.split("."))
    return owner.with_suffix("").parts[-len(parts) :] == parts


def _module_name(tree: ast.Module, receiver: ast.expr) -> str | None:
    parts = dotted_parts(receiver)
    if not parts:
        return None
    root, *tail = parts
    parents = parent_map(tree)
    scope = enclosing_scope(parents, receiver)
    while scope is not None:
        bindings = {
            _imported_name(node, parents.get(node))
            for node in walk_ast(scope)
            if root in binding_names(node) and enclosing_scope(parents, node) is scope
        }
        if bindings:
            imported = bindings.pop()
            return ".".join((imported, *tail)) if imported and not bindings else None
        scope = enclosing_scope(parents, scope)
    return ".".join(parts)


def _imported_name(node: ast.AST, parent: ast.AST | None) -> str | None:
    if not isinstance(node, ast.alias):
        return None
    if isinstance(parent, ast.ImportFrom):
        return f"{parent.module}.{node.name}" if parent.module else node.name
    return node.name if node.asname else node.name.partition(".")[0]


def _is_shared_support(path: Path) -> bool:
    parts = [part.lower() for part in path.parts]
    return (
        path.name == "conftest.py"
        or path.stem.lower() in _SHARED_SUPPORT_NAMES
        or bool(_SUPPORT_STEM_RE.search(path.stem.lower()))
        or not _NON_INFRA_ROOT_NAMES.isdisjoint(parts)
        or _support_below_test_root(parts)
        or _non_collected_module_below_test_root(path, parts)
    )


def _support_below_test_root(parts: list[str]) -> bool:
    test_roots = [index for index, part in enumerate(parts) if part in _TEST_ROOT_NAMES]
    if not test_roots:
        return False
    below_root = parts[test_roots[-1] + 1 : -1]
    return not _SHARED_SUPPORT_NAMES.isdisjoint(below_root)


def _non_collected_module_below_test_root(path: Path, parts: list[str]) -> bool:
    return not _TEST_ROOT_NAMES.isdisjoint(parts) and not (
        path.name.startswith("test") or path.name.endswith("_test.py")
    )
