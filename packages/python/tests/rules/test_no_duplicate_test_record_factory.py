from dataclasses import dataclass
from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint._analysis_session import AnalysisSession
from sarj_python_lint.rules._project_index import ProjectIndexSet, SourceUnit
from sarj_python_lint.rules.no_duplicate_test_record_factory import NoDuplicateTestRecordFactory


_RECORD = (
    "from dataclasses import dataclass\n\n\n@dataclass\nclass Order:\n    id: str\n    customer: str\n    total: int\n"
)
_PRIVATE = "from app.orders import Order\n\n\ndef _order(_ID: str = 'o') -> Order:\n    return {call}\n\n\ndef test_total() -> None:\n    assert _order().total == 1\n"
_KEYWORDS = "Order(id='o', customer='c', total=1)"


def test_documented_examples() -> None:
    verify_native_rule(NoDuplicateTestRecordFactory, analyze)


def _findings(root: Path, modules: dict[str, str]) -> list[str]:
    files = {
        "pyproject.toml": '[project]\nname = "example"\n',
        "app/__init__.py": "",
        "app/orders.py": _RECORD,
        "tests/__init__.py": "",
        **modules,
    }
    paths: list[Path] = []
    for name, source in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
        paths.append(path)
    return sorted(item.path.relative_to(root).as_posix() for item in analyze([NoDuplicateTestRecordFactory.id], paths))


def test_reports_every_private_copy_once_three_modules_hold_one(tmp_path: Path) -> None:
    modules = {f"tests/test_{n}.py": _PRIVATE.format(call=_KEYWORDS) for n in range(3)}

    assert _findings(tmp_path, modules) == sorted(modules)


@pytest.mark.parametrize(
    ("call", "names"),
    [
        pytest.param(_KEYWORDS, ("test_0", "test_1"), id="two-modules"),
        pytest.param("Order('o', 'c', 1)", ("test_0", "test_1", "test_2"), id="positional-construction"),
        pytest.param("Order(id='o', total=1)", ("test_0", "test_1", "test_2"), id="two-keywords"),
        pytest.param(
            "Order(**{'id': 'o', 'customer': 'c', 'total': 1})", ("test_0", "test_1", "test_2"), id="unpacked"
        ),
        pytest.param(_KEYWORDS, ("conftest", "test_1", "test_2"), id="conftest-copy-not-counted"),
        pytest.param(_KEYWORDS, ("support", "test_1", "test_2"), id="support-module-not-counted"),
        pytest.param("Order(id=_ID, customer=_ID, total=1)", ("test_0", "test_1", "test_2"), id="one-fixed-keyword"),
    ],
)
def test_ignores_factories_below_the_duplication_contract(tmp_path: Path, call: str, names: tuple[str, ...]) -> None:
    modules = {f"tests/{name}.py": _PRIVATE.format(call=call) for name in names}

    assert _findings(tmp_path, modules) == []


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        pytest.param("    total = 1\n    return Order(id='o', customer='c', total=total)", 3, id="local-value"),
        pytest.param(
            "    total: int = 1\n    return Order(id='o', customer=_ID, total=total)", 3, id="annotated-local"
        ),
        pytest.param(
            "    key = _ID\n    key = 'k'\n    return Order(id=key, customer='c', total=_ID)", 3, id="rebound"
        ),
        pytest.param(
            "    key = _ID.strip()\n    name = key\n    return Order(id=key, customer=name, total=1)",
            0,
            id="parameter-derived-locals",
        ),
        pytest.param(
            "    now = 'n'\n    return Order(id=now, customer=now, total=_ID)", 0, id="one-local-passed-twice"
        ),
        pytest.param(
            "    total = 1\n    if _ID:\n        total = 2\n    return Order(id='o', customer='c', total=total)",
            0,
            id="branching-setup",
        ),
        pytest.param(
            "    left, right = 'o', 'c'\n    return Order(id=left, customer=right, total=1)", 0, id="unpacked-local"
        ),
    ],
)
def test_resolves_factories_that_name_a_value_before_returning(tmp_path: Path, body: str, expected: int) -> None:
    source = _PRIVATE.replace("    return {call}", body)
    modules = {f"tests/test_{n}.py": source for n in range(3)}

    assert len(_findings(tmp_path, modules)) == expected


def test_ignores_a_third_party_record(tmp_path: Path) -> None:
    source = "from httpx import Response\n\n\ndef _ok() -> Response:\n    return Response(status_code=200, json={}, headers={})\n"
    modules = {f"tests/test_{n}.py": source for n in range(3)}

    assert _findings(tmp_path, modules) == []


def test_ignores_public_shared_factories_and_setup_helpers(tmp_path: Path) -> None:
    public = _PRIVATE.format(call=_KEYWORDS).replace("_order", "make_order")
    setup = _PRIVATE.format(call=_KEYWORDS).replace("    return", "    print('setup')\n    return")
    modules = {"tests/test_0.py": public, "tests/test_1.py": setup, "tests/test_2.py": _PRIVATE.format(call=_KEYWORDS)}

    assert _findings(tmp_path, modules) == []


def test_ignores_a_service_without_annotated_fields(tmp_path: Path) -> None:
    service = "class Client:\n    def __init__(self, *, url: str, retries: int, timeout: float) -> None:\n        self.url = url\n"
    source = "from app.client import Client\n\n\ndef _client() -> Client:\n    return Client(url='u', retries=1, timeout=2.0)\n"
    modules = {"app/client.py": service, **{f"tests/test_{n}.py": source for n in range(3)}}

    assert _findings(tmp_path, modules) == []


@pytest.mark.parametrize("focus_name", ["service.py", "test_service.py"])
def test_skips_other_test_units_when_focus_has_no_factory(tmp_path: Path, focus_name: str) -> None:
    focus = SourceUnit.lazy(tmp_path / focus_name, "focus", "value = 1\n")
    other = SourceUnit.lazy(tmp_path / "test_other.py", "test_other", _PRIVATE.format(call=_KEYWORDS))
    rule = NoDuplicateTestRecordFactory()
    rule.prepare(ProjectIndexSet({focus.path: focus, other.path: other}))

    assert rule.check(focus.path, focus.source) == []
    assert other.parsed_tree_if_loaded() is None


def test_duplicate_factory_scan_leaves_unrelated_application_unit_unparsed(tmp_path: Path) -> None:
    record = SourceUnit.lazy(tmp_path / "orders.py", "app.orders", _RECORD)
    unrelated = SourceUnit.lazy(tmp_path / "service.py", "app.service", "value = 1\n")
    tests = [
        SourceUnit.lazy(tmp_path / f"test_{n}.py", f"tests.test_{n}", _PRIVATE.format(call=_KEYWORDS)) for n in range(3)
    ]
    rule = NoDuplicateTestRecordFactory()
    rule.prepare(ProjectIndexSet({unit.path: unit for unit in [record, unrelated, *tests]}))
    focus = tests[0]

    assert len(rule.check(focus.path, focus.source)) == 1
    assert unrelated.parsed_tree_if_loaded() is None


@pytest.mark.parametrize(
    "header",
    [
        pytest.param("def _order(", id="plain"),
        pytest.param("\fdef _order(", id="form-feed"),
        pytest.param("def \t _order(", id="blanks"),
        pytest.param("def \\\n_order(", id="continued-line"),
    ],
)
@pytest.mark.parametrize("newline", ["\n", "\r\n", "\r"], ids=["lf", "crlf", "cr"])
def test_finds_unusually_spelled_factories_without_keeping_other_trees(
    tmp_path: Path, header: str, newline: str
) -> None:
    odd = _PRIVATE.format(call=_KEYWORDS).replace("def _order(", header, 1).replace("\n", newline)
    (tmp_path / "app").mkdir()
    (tmp_path / "tests").mkdir()
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "example"\n', encoding="utf-8")
    (tmp_path / "app/orders.py").write_text(_RECORD, encoding="utf-8")
    for index in range(3):
        (tmp_path / f"tests/test_{index}.py").write_bytes(odd.encode())
    focus = tmp_path / "tests/test_0.py"
    source = _PRIVATE.format(call=_KEYWORDS)
    focus.write_text(source, encoding="utf-8")
    project = ProjectIndexSet.build([focus], {focus: source})
    rule = NoDuplicateTestRecordFactory()
    rule.prepare(project)

    findings = rule.check(focus, source)

    assert [finding.line for finding in findings] == [4]
    assert "like 2 other test modules" in findings[0].message
    others = [unit for unit in project.source_units if unit.path.name in {"test_1.py", "test_2.py"}]
    assert [unit.parsed_tree_if_loaded() for unit in others] == [None, None]


def test_finds_a_factory_on_the_first_line_after_a_byte_order_mark(tmp_path: Path) -> None:
    factory = "\ufeffdef _order() -> Order:\n    return Order(id='o', customer='c', total=1)\n\n\nfrom app.orders import Order\n"
    modules = {f"tests/test_{n}.py": factory for n in range(3)}

    assert _findings(tmp_path, modules) == sorted(modules)


@dataclass(frozen=True, slots=True)
class _FactoryScanProject:
    project: ProjectIndexSet
    focus: SourceUnit
    unrelated: SourceUnit


@pytest.fixture
def factory_scan_project(tmp_path: Path) -> _FactoryScanProject:
    record = SourceUnit.lazy(tmp_path / "orders.py", "app.orders", _RECORD + _RECORD.replace("Order", "Customer"))
    source = _PRIVATE.format(call=_KEYWORDS)
    aliases = (
        source,
        source.replace("from app.orders import Order", "from app.orders import Order as Purchase")
        .replace("-> Order", "-> Purchase")
        .replace("return Order(", "return Purchase("),
        source.replace("from app.orders import Order", "import app.orders as orders")
        .replace("-> Order", "-> orders.Order")
        .replace("return Order(", "return orders.Order("),
        source.replace(
            "from app.orders import Order", "from app.orders import \uff2f\uff52\uff44\uff45\uff52 as Purchase"
        )
        .replace("-> Order", "-> Purchase")
        .replace("return Order(", "return Purchase("),
    )
    tests = [
        SourceUnit.lazy(tmp_path / f"test_{index}.py", f"tests.test_{index}", text)
        for index, text in enumerate(aliases)
    ]
    unrelated = SourceUnit.lazy(
        tmp_path / "test_customer.py", "tests.test_customer", source.replace("Order", "Customer")
    )
    project = ProjectIndexSet({unit.path: unit for unit in [record, unrelated, *tests]})
    return _FactoryScanProject(project, tests[0], unrelated)


def test_single_file_factory_scan_preserves_direct_imports_and_skips_unrelated_record(
    factory_scan_project: _FactoryScanProject,
) -> None:
    focus = factory_scan_project.focus
    unrelated = factory_scan_project.unrelated
    session = AnalysisSession()
    session.single_file_analysis = True
    rule = NoDuplicateTestRecordFactory()
    rule.prepare_session(session)
    rule.prepare(factory_scan_project.project)

    partial = rule.check(focus.path, focus.source)
    assert len(partial) == 1
    assert "like 3 other test modules (`tests.test_1`, `tests.test_2`, `tests.test_3`)" in partial[0].message
    assert "imports" not in vars(unrelated)

    session.single_file_analysis = False
    assert rule.check(focus.path, focus.source) == partial
    assert "imports" in vars(unrelated)
    assert unrelated.parsed_tree_if_loaded() is None


def test_single_file_entrypoint_matches_full_analysis(tmp_path: Path) -> None:
    source = _PRIVATE.format(call=_KEYWORDS)
    modules = {f"tests/test_{index}.py": source for index in range(3)}
    assert _findings(tmp_path, modules) == sorted(modules)
    paths = [tmp_path / name for name in modules]
    focus = paths[0]
    full = [item for item in analyze([NoDuplicateTestRecordFactory.id], paths) if item.path == focus]

    assert len(full) == 1
    assert analyze([NoDuplicateTestRecordFactory.id], [focus]) == full
