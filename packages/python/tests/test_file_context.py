from __future__ import annotations

import ast
import gc
from pathlib import Path
from types import MappingProxyType
from typing import TYPE_CHECKING, final, override
import weakref

import pytest
from sarj_rule_contracts import RuleId

from sarj_python_lint.__main__ import analyze, check_source
from sarj_python_lint._analysis_session import AnalysisSession
from sarj_python_lint._file_context import PythonFileContext
from sarj_python_lint.rule_base import Rule
from sarj_python_lint.rules import REGISTRY
from sarj_python_lint.rules._ast_index import nodes, parent_map, share_module, walk
from sarj_python_lint.rules._comments import all_comments, comment_line_numbers
from sarj_python_lint.rules._project_index import ProjectIndexSet
from sarj_python_lint.rules._resource_provenance import ResourceProvenance


if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from sarj_python_lint.rule_base import Diagnostic


def test_file_facts_are_lazy_and_preserve_breadth_first_queries() -> None:
    context = PythonFileContext(Path("app.py"), "class Outer:\n    def inner(self):\n        return len([])\n")
    assert "tree" not in vars(context)
    assert "generated" not in vars(context)
    tree = context.tree
    assert tree is not None
    expected = [node for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.Call))]
    assert context.nodes(ast.FunctionDef, ast.Call) == expected
    assert context.tree is tree
    assert context.node_index is context.node_index
    assert context.nodes(ast.AST) == list(ast.walk(tree))
    # Callers cannot mutate the index by changing a query result.
    context.nodes(ast.Call).clear()
    assert len(context.nodes(ast.Call)) == 1


@pytest.mark.parametrize("rich_scan_first", [False, True])
def test_comment_line_facts_are_lazy_shared_and_source_specific(*, rich_scan_first: bool) -> None:
    source = b'# retained comment\nvalue = "# string"\n'.decode()
    context = PythonFileContext(Path("app.py"), source)
    if rich_scan_first:
        all_comments(source)
    first = comment_line_numbers(context.source)
    assert first == frozenset({1})
    assert comment_line_numbers(context.source) is first
    all_comments(source)
    assert comment_line_numbers(context.source) is first
    other = PythonFileContext(context.path, 'value = "# string"\n# different comment\n')
    assert comment_line_numbers(other.source) == frozenset({2})
    assert "tree" not in vars(context)


@pytest.mark.parametrize(
    ("source", "lines"),
    [
        ('value = "# string"\r\n# retained\r\n', frozenset({2})),
        ('value = """# string\n# still a string"""\n# retained\n', frozenset({3})),
        ("value = (\n    # unfinished input\n", frozenset[int]()),
        ("if valid:\n    value = 1\n  # comment\n  value = 2\n", frozenset[int]()),
    ],
)
def test_comment_line_boundaries_match_tokenizer_behavior(source: str, lines: frozenset[int]) -> None:
    assert comment_line_numbers(source) == lines


def test_import_modes_preserve_local_shadowing_distinction() -> None:
    context = PythonFileContext(Path("app.py"), "from typing import Any\ndef scoped(Any):\n    return Any\n")
    name = ast.Name(id="Any")
    assert context.module_imports.resolved_qualified_name(name) == "typing.Any"
    assert context.imports.resolved_qualified_name(name) is None
    assert context.imports is context.imports
    assert context.module_imports is context.module_imports


def test_syntax_errors_do_not_poison_the_next_context() -> None:
    path = Path("app.py")
    assert PythonFileContext(path, "def broken(:").tree is None
    assert PythonFileContext(path, "answer = 42\n").tree is not None


@pytest.mark.parametrize(
    "source",
    [
        'def route(source_id: "\\ud800", destination_id: "\\ud800") -> None: ...\n',
        'def normalize(items: "list[\\udfff] | None" = None) -> None: ...\n',
    ],
)
def test_opaque_surrogate_annotations_do_not_crash_any_registered_rule(source: str) -> None:
    # The outer program is valid Python; only its forward annotation text is unparseable.
    compile(  # sarj-noqa: SARJ557 -- Compile reviewed fixtures to validate compiler behavior and transformation equivalence.
        source, "domain.py", "exec"
    )
    for rule_type in REGISTRY.values():
        assert rule_type().check(Path("app/services/domain.py"), source) == []


@pytest.mark.parametrize("prefix", ["# ", "# type: ignore "])
def test_unencodable_source_is_inert_and_does_not_poison_later_checks(prefix: str) -> None:
    path = Path("app/services/domain.py")
    source = f"{prefix}{chr(0xD800)}\n"
    assert PythonFileContext(path, source).tree is None
    for rule_type in REGISTRY.values():
        assert rule_type().check(path, source) == []
    rule = REGISTRY["no-dunder-all"]()
    assert rule.check(path, source) == []
    assert len(rule.check(path, '__all__ = ["value"]\nvalue = 1\n')) == 1


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig"])
def test_runner_accepts_python_utf8_signature_without_moving_findings(tmp_path: Path, encoding: str) -> None:
    path = tmp_path / "app.py"
    path.write_text('__all__ = ["record"]\nrecord = 1\n', encoding=encoding)
    compile(  # sarj-noqa: SARJ557 -- Compile reviewed fixtures to validate compiler behavior and transformation equivalence.
        path.read_bytes(), str(path), "exec"
    )
    findings = analyze(["no-dunder-all"], [path])
    assert [(finding.code, finding.line, finding.col) for finding in findings] == [("SARJ438", 1, 1)]


def test_utf8_signature_does_not_remove_embedded_characters_or_suppressions(tmp_path: Path) -> None:
    path = tmp_path / "app.py"
    path.write_text('value = "\ufeff"\n__all__ = ["value"]  # sarj-noqa: SARJ438\n', encoding="utf-8-sig")
    assert analyze(["no-dunder-all"], [path]) == []


def test_project_scan_accepts_utf8_signature_in_dependency(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "sample"\nversion = "0.1.0"\n', encoding="utf-8")
    path = tmp_path / "consumer.py"
    source = "from models import Record\n"
    path.write_text(source, encoding="utf-8")
    dependency = tmp_path / "models.py"
    dependency.write_text('class Record:\n    value: str = "\ufeff"\n', encoding="utf-8-sig")
    index = ProjectIndexSet.build([path], {path: source})
    unit = index.unit(dependency)
    assert unit is not None
    assert unit.tree is not None
    assert ast.unparse(unit.tree) == "class Record:\n    value: str = '\\ufeff'"


@pytest.mark.parametrize(
    ("rule_id", "example_id"),
    [
        (RuleId("no-hidden-constructor-fallback"), "ambient-settings-fallback"),
        (RuleId("prefer-pytest-fixture-injection"), "manual-shared-generic-pool"),
        (RuleId("prefer-pytest-fixture-injection"), "manual-pool-with-application-lifespan"),
    ],
)
def test_imported_rule_facts_accept_utf8_signatures(tmp_path: Path, rule_id: RuleId, example_id: str) -> None:
    case = REGISTRY[rule_id].public_examples()[example_id]
    (tmp_path / ".git").mkdir()
    for file_path, file_source in case.files.items():
        path = tmp_path / file_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(file_source, encoding="utf-8-sig" if path.suffix == ".py" else "utf-8")
    if not (tmp_path / "pyproject.toml").exists():
        (tmp_path / "pyproject.toml").write_text('[project]\nname = "sample"\nversion = "0.1.0"\n', encoding="utf-8")
    assert len(analyze([rule_id], [tmp_path / case.focus_path])) == case.expected_count


def test_context_and_ast_are_collectable_after_file_checks() -> None:
    context = PythonFileContext(Path("app.py"), "import typing\nvalue: typing.Any = None\n")
    tree = context.tree
    assert tree is not None
    context.nodes(ast.AST)
    assert context.imports is context.imports
    assert context.module_imports is context.module_imports
    assert context.fastapi.tree is tree
    assert context.parents is context.parents
    assert context.annotation_semantics is context.annotation_semantics
    assert context.annotation_semantics.imports is context.module_imports
    assert context.resource_provenance is context.resource_provenance
    assert context.static_resource_provenance is context.static_resource_provenance
    context_ref, tree_ref = weakref.ref(context), weakref.ref(tree)
    del context, tree  # sarj-noqa: SARJ442 -- release strong references to test fact lifetime.
    gc.collect()
    assert context_ref() is None
    assert tree_ref() is None


@pytest.mark.parametrize("require_static_namespace", [False, True])
def test_shared_provenance_does_not_retain_its_owner(require_static_namespace: bool) -> None:
    context = PythonFileContext(Path("app.py"), 'import re\npattern = re.compile("value")\n')
    provenance = context.static_resource_provenance if require_static_namespace else context.resource_provenance
    assert provenance.context is context
    assert provenance.parents is context.parents
    assert provenance.runtime_bindings.module is not None
    context_ref = weakref.ref(context)
    del context  # sarj-noqa: SARJ442 -- observe immediate release while the borrowed analysis remains alive.
    assert context_ref() is None
    with pytest.raises(ReferenceError, match="file context has been released"):
        provenance.context.nodes(ast.AST)


def test_direct_provenance_retains_its_owner_until_the_analysis_is_released() -> None:
    context = PythonFileContext(Path("app.py"), 'import re\npattern = re.compile("value")\n')
    provenance = ResourceProvenance(context)
    context_ref = weakref.ref(context)
    del context  # sarj-noqa: SARJ442 -- direct analysis construction retains its existing ownership contract.
    assert context_ref() is provenance.context
    del provenance  # sarj-noqa: SARJ442 -- releasing the last owner must also release its file context.
    assert context_ref() is None


def test_generated_markers_refresh_between_analysis_invocations(tmp_path: Path) -> None:
    path = tmp_path / "output" / "app.py"
    path.parent.mkdir()
    path.write_text("__all__ = ['value']\nvalue = 1\n", encoding="utf-8")
    rules = ["no-dunder-all"]
    assert analyze(rules, [path])
    marker = tmp_path / "codegen.yml"
    marker.write_text("generator: fixture\n", encoding="utf-8")
    assert analyze(rules, [path]) == []
    marker.unlink()
    assert analyze(rules, [path])


def _file_examples(selected: Sequence[str]) -> Iterator[tuple[Path, str]]:
    for rule_id in selected:
        for example in REGISTRY[rule_id].public_examples().values():
            if len(example.files) == 1:
                yield Path(example.focus_path), example.focus_source


def test_shared_facts_preserve_findings_and_rule_order() -> None:
    selected = (
        "fastapi-explicit-openapi-contract",
        "fastapi-class-router-contract",
        "docstring-returns-restate-signature",
        "no-docstring-type-restatement",
        "no-any-mapping-types",
        "named-record-at-boundaries",
        "no-broad-keyword-capture",
        "require-pydantic-for-mapping-shape",
        "prefer-pydantic-json-value",
        "no-psycopg-execution-in-loop",
        "no-discarded-validation-result",
        "no-mutating-container-transform",
        "prefer-declarative-batch-validation",
        "prefer-discriminated-model-union",
        "no-invalid-pydantic-bypass",
        "no-invalid-pydantic-validator-return",
        "no-shallow-record-type-guard",
    )
    rules = [REGISTRY[rule_id]() for rule_id in selected]
    total_findings = 0
    for path, source in _file_examples(selected):
        # Fresh per-rule contexts provide an independent comparison to shared facts.
        separate = sorted(finding.format() for rule in rules for finding in rule.check(path, source))
        context = PythonFileContext(path, source)
        shared = sorted(finding.format() for rule in rules for finding in rule.check_context(context))
        assert shared == separate
        total_findings += len(shared)
        forward = sorted(finding.format() for finding in check_source(rules, path, source))
        reverse = sorted(finding.format() for finding in check_source(list(reversed(rules)), path, source))
        assert forward == reverse
    assert total_findings > 0


def test_project_tree_is_reused_only_for_the_same_source() -> None:
    path = Path("app.py")
    source = "class Record:\n    value = 1\n"
    session = AnalysisSession()
    session.project = ProjectIndexSet.single(path, source)
    unit = session.project.unit(path)
    assert unit is not None
    assert unit.tree is not None
    original = PythonFileContext(path, source, session)
    assert original.tree is unit.tree
    inventory = original.binding_inventory
    changed = PythonFileContext(path, "value = 2\n", session)
    assert changed.tree is not unit.tree
    assert changed.tree is not None
    assert ast.unparse(changed.tree) == "value = 2"
    assert changed.binding_inventory is not inventory
    assert PythonFileContext(path, source, session).binding_inventory is inventory
    copied = PythonFileContext(Path("copy.py"), source, session)
    assert copied.binding_inventory is not inventory
    assert not original.dynamic_namespace
    share_module(unit.tree).dynamic_namespace = True
    assert PythonFileContext(path, source, session).dynamic_namespace
    assert not copied.dynamic_namespace
    assert not changed.dynamic_namespace


def test_index_does_not_supply_nodes_from_another_tree() -> None:

    context = PythonFileContext(Path("app.py"), "first = 1\n")
    other = ast.parse("second = 2\n")
    assert list(walk(other, index=context.node_index)) == list(ast.walk(other))
    assert nodes(other, ast.Name, index=context.node_index) == [
        node for node in ast.walk(other) if isinstance(node, ast.Name)
    ]


@final
class _ContextObserver(Rule):
    id = "context-observer"
    code = "SARJ999"
    description = "Records weak references to verify file analysis ownership."

    def __init__(self) -> None:
        self.context_ids: list[int] = []
        self.contexts: list[weakref.ReferenceType[PythonFileContext]] = []
        self.trees: list[weakref.ReferenceType[ast.Module]] = []

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        self.context_ids.append(id(context))
        self.contexts.append(weakref.ref(context))
        tree = context.tree
        if tree is not None:
            self.trees.append(weakref.ref(tree))
            context.nodes(ast.AST)
            assert context.imports is context.imports
        return []


def test_runner_shares_then_releases_file_contexts() -> None:
    first, second = _ContextObserver(), _ContextObserver()
    assert check_source([first, second], Path("app.py"), "value = 1\n") == []
    assert first.context_ids == second.context_ids
    gc.collect()
    assert {reference() for reference in (*first.contexts, *second.contexts, *first.trees, *second.trees)} == {None}


def test_explicit_context_session_owns_target_policy(tmp_path: Path) -> None:
    rule = REGISTRY["prefer-match-value-dispatch"]()
    example = next(example for example in rule.public_examples().values() if example.expected_count > 0)
    path = tmp_path / example.focus_path
    path.parent.mkdir(parents=True)
    path.write_text(example.focus_source, encoding="utf-8")
    manifest = tmp_path / "pyproject.toml"
    manifest.write_text("[project]\nname = 'sample'\nversion = '0.1.0'\nrequires-python = '>=3.9'\n", encoding="utf-8")
    previous = AnalysisSession()
    rule.prepare_session(previous)
    assert previous.python_target.has_declared_support_before(path, (3, 10))
    manifest.write_text("[project]\nname = 'sample'\nversion = '0.1.0'\nrequires-python = '>=3.10'\n", encoding="utf-8")
    current = PythonFileContext(path, example.focus_source, AnalysisSession())
    assert len(rule.check_context(current)) == example.expected_count


def test_parent_facts_preserve_breadth_first_last_parent_for_shared_nodes() -> None:
    context = PythonFileContext(
        Path("app.py"), "first = source\ndef nested():\n    return other + source\nlast = other\n"
    )
    tree = context.tree
    assert tree is not None
    expected = {child: parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}
    assert context.parents == expected
    assert context.parents is context.parents
    assert isinstance(context.parents, MappingProxyType)
    loads = [node for node in ast.walk(tree) if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)]
    assert len(loads) > 1
    assert all(node.ctx is loads[0].ctx for node in loads)
    assert context.parents[loads[0].ctx] is loads[-1]
    assert tree not in context.parents


def test_parent_facts_do_not_reuse_another_files_tree() -> None:
    first = PythonFileContext(Path("app.py"), "first = source\n")
    second = PythonFileContext(Path("app.py"), "second = source\n")
    second_tree = second.tree
    assert second_tree is not None
    assert first.parents is not second.parents
    assert parent_map(second_tree, index=first.node_index) == second.parents
    assert not any(isinstance(node, ast.Name) and node.id == "first" for node in second.parents)


def test_annotation_facts_belong_to_the_exact_file_source() -> None:
    first = PythonFileContext(Path("types.py"), "type Item = list[str]\n")
    second = PythonFileContext(Path("types.py"), "type Other = str\n")
    assert set(first.annotation_semantics.aliases) == {"Item"}
    assert set(second.annotation_semantics.aliases) == {"Other"}
    assert first.annotation_semantics is not second.annotation_semantics


def test_resource_provenance_modes_preserve_namespace_policy_and_source_isolation() -> None:
    path = Path("app.py")
    context = PythonFileContext(path, 'exec("dynamic = True")\n')
    assert context.resource_provenance is not context.static_resource_provenance
    assert not context.resource_provenance.dynamic_namespace
    assert context.static_resource_provenance.dynamic_namespace
    other = PythonFileContext(path, "value = 1\n")
    assert not other.static_resource_provenance.dynamic_namespace


@pytest.mark.parametrize("member", ["__self__", "__closure__"])
def test_application_reflection_does_not_invalidate_static_namespace(member: str) -> None:
    context = PythonFileContext(Path("app.py"), f"binding = callback.{member}\n")
    assert not context.static_resource_provenance.dynamic_namespace
    assert not context.resource_provenance.dynamic_namespace
