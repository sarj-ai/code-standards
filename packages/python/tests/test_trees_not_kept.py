from __future__ import annotations

import ast
from pathlib import Path

import pytest

from sarj_python_lint.rules._project_index import ProjectIndexSet, SourceUnit, SymbolRef


_SOURCE = "import app.orders as orders\nfrom app.models import Order\n\norders.LIMIT = Order\n"


def _unit(source: str) -> SourceUnit:
    return SourceUnit.lazy(Path("app/service.py"), "app.service", source)


def test_a_temporary_tree_equals_the_kept_tree() -> None:
    unit = _unit(_SOURCE)

    temporary = unit.tree_without_keeping_it()

    assert temporary is not None
    assert unit.parsed_tree_if_loaded() is None
    assert unit.tree is not None
    assert ast.dump(temporary, include_attributes=True) == ast.dump(unit.tree, include_attributes=True)
    assert unit.tree_without_keeping_it() is unit.tree


@pytest.mark.parametrize("tree_first", [False, True], ids=["imports-first", "tree-first"])
def test_imports_do_not_depend_on_which_tree_was_read(tree_first: bool) -> None:
    unit = _unit(_SOURCE)
    if tree_first:
        assert unit.tree is not None

    assert dict(unit.imports) == {"orders": SymbolRef("app.orders", ""), "Order": SymbolRef("app.models", "Order")}
    assert (unit.parsed_tree_if_loaded() is not None) is tree_first


@pytest.mark.parametrize(("source", "expected"), [("value = 1\n", True), ("def broken(:\n", False)])
@pytest.mark.parametrize("tree_first", [False, True], ids=["unread", "tree-first"])
def test_reports_a_syntax_error_without_keeping_a_tree(source: str, expected: bool, tree_first: bool) -> None:
    unit = _unit(source)
    if tree_first:
        assert (unit.tree is not None) is expected

    assert unit.has_tree is expected
    assert (unit.tree_without_keeping_it() is not None) is expected
    assert (unit.parsed_tree_if_loaded() is not None) is (expected and tree_first)


def test_keeps_the_tree_of_a_file_that_is_read_a_third_time() -> None:
    unit = _unit(_SOURCE)

    assert unit.imports
    assert unit.tree_without_keeping_it() is not None
    assert unit.parsed_tree_if_loaded() is None
    kept = unit.tree_without_keeping_it()

    assert kept is not None
    assert kept is unit.parsed_tree_if_loaded()
    assert unit.tree_without_keeping_it() is kept


def test_import_facts_of_a_large_project_keep_no_tree(tmp_path: Path) -> None:
    modules = {
        f"module_{number}": f"import app.module_{number + 1} as later\nlater.LIMIT = 1\n" for number in range(40)
    }
    units = [SourceUnit.lazy(tmp_path / f"{name}.py", f"app.{name}", source) for name, source in modules.items()]
    project = ProjectIndexSet({unit.path: unit for unit in units})

    written = project.import_namespace_mutations.for_unit(units[0])

    assert written is not None
    assert {f"app.module_{number}" for number in range(1, 40)} <= written
    assert [unit.path.name for unit in units if unit.parsed_tree_if_loaded() is not None] == []
