from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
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
