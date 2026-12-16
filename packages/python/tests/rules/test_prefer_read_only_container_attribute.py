from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Diagnostic, Severity
from sarj_python_lint.rules.prefer_read_only_container_attribute import PreferReadOnlyContainerAttribute


if TYPE_CHECKING:
    from collections.abc import Mapping


_RULE = "prefer-read-only-container-attribute"


@pytest.fixture
def project(tmp_path: Path) -> Path:
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'fixture'\nversion = '0.1.0'\n", encoding="utf-8")
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "__init__.py").write_text("", encoding="utf-8")
    return tmp_path


def _write(project: Path, name: str, body: str) -> Path:
    path = project / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    return path


def _check(project: Path, body: str, others: Mapping[str, str] | None = None) -> list[str]:
    paths = [
        _write(project, "app/catalog.py", body),
        *(_write(project, name, text) for name, text in (others or {}).items()),
    ]
    return [finding.message for finding in analyze([_RULE], paths) if finding.path == paths[0]]


def test_documented_examples() -> None:
    def analyze_examples(rule_ids: list[str], paths: list[Path]) -> list[Diagnostic]:
        findings = analyze(rule_ids, paths)
        assert all(finding.severity is Severity.ERROR for finding in findings)
        return findings

    verify_native_rule(PreferReadOnlyContainerAttribute, analyze_examples)


_INIT = "class Catalog:\n    def __init__(self, items: list[tuple[str, int]]) -> None:\n"
_PRICES = _INIT + "        self._prices = {name: price for name, price in items}\n\n"
_NAMES = _INIT + "        self._names = [name for name, _ in items]\n\n"
_TAGS = _INIT + "        self._tags = {name for name, _ in items}\n\n"

_DECLARED_MAPPING = (
    "from collections.abc import Mapping\n\n\nclass Catalog:\n    _prices: Mapping[str, int]\n\n"
    "    def __init__(self) -> None:\n        self._prices = {}\n\n"
    "    def price(self, name: str) -> int:\n        return self._prices[name]\n"
)


@pytest.mark.parametrize(
    ("body", "count"),
    [
        (_PRICES + "    def price(self, name: str) -> int | None:\n        return self._prices.get(name)\n", 1),
        (_PRICES + "    def price(self, name: str) -> int:\n        return self._prices[name]\n", 1),
        (_PRICES + "    def known(self, name: str) -> bool:\n        return name in self._prices\n", 1),
        (_PRICES + "    def table(self) -> dict[str, int]:\n        return dict(self._prices)\n", 1),
        (_PRICES + "    def merged(self) -> dict[str, int]:\n        return {**self._prices, 'x': 1}\n", 1),
        (_NAMES + "    def render(self) -> str:\n        return ', '.join(self._names)\n", 1),
        (_NAMES + "    def first(self) -> str | None:\n        return next(iter(self._names), None)\n", 1),
        (_NAMES + "    def empty(self) -> bool:\n        return not self._names\n", 1),
        (
            _TAGS
            + "    def overlaps(self, other: set[str]) -> bool:\n        return not self._tags.isdisjoint(other)\n",
            1,
        ),
        (
            _TAGS + "    def shared(self, other: set[str]) -> bool:\n        if self._tags and other:\n"
            "            return True\n        return False\n",
            1,
        ),
        (
            _INIT + "        self._prices: dict[str, int] = dict(items)\n\n"
            "    def price(self, name: str) -> int:\n        return self._prices[name]\n",
            1,
        ),
        (_PRICES + "    def add(self, name: str) -> None:\n        self._prices[name] = 0\n", 0),
        (_PRICES + "    def drop(self, name: str) -> None:\n        del self._prices[name]\n", 0),
        (_PRICES + "    def reset(self) -> None:\n        self._prices.clear()\n", 0),
        (_PRICES + "    def reset(self) -> None:\n        self._prices = {}\n", 0),
        (_NAMES + "    def grow(self) -> None:\n        self._names += ['x']\n", 0),
        (_PRICES + "    def table(self) -> dict[str, int]:\n        return self._prices\n", 0),
        (_PRICES + "    def render(self, sink) -> None:\n        sink(self._prices)\n", 0),
        (_PRICES + "    def render(self, sink) -> None:\n        sink(prices=self._prices)\n", 0),
        (_PRICES + "    def alias(self) -> None:\n        table = self._prices\n        table['x'] = 1\n", 0),
        (
            _PRICES + "    def pick(self, other: dict[str, int]) -> None:\n"
            "        table = self._prices or other\n        table['x'] = 1\n",
            0,
        ),
        (
            _PRICES + "    def pick(self, flag: bool, other: dict[str, int]) -> None:\n"
            "        table = self._prices if flag else other\n        table['x'] = 1\n",
            0,
        ),
        (_INIT + "        self._prices = {}\n", 0),
        (
            "from collections import defaultdict\n\n\n" + _INIT + "        self._locks = defaultdict(list)\n\n"
            "    def lock(self, name: str) -> list[int]:\n        return self._locks[name]\n",
            0,
        ),
        (
            "from collections.abc import Mapping\n\n\n"
            + _INIT
            + "        self._prices: Mapping[str, int] = dict(items)\n\n"
            "    def price(self, name: str) -> int:\n        return self._prices[name]\n",
            0,
        ),
        (
            _DECLARED_MAPPING,
            0,
        ),
        (
            _INIT
            + "        self.prices = dict(items)\n\n    def price(self, n: str) -> int:\n        return self.prices[n]\n",
            0,
        ),
        (
            _INIT + "        self._prices = dict(items)\n\n    def load(self) -> None:\n        self._seen = {}\n"
            "        self._seen.update(self._prices)\n",
            1,
        ),
    ],
)
def test_init_containers(project: Path, body: str, count: int) -> None:
    assert len(_check(project, body)) == count


@pytest.mark.parametrize(
    ("declaration", "expression", "count"),
    [
        (_PRICES, "self._prices.get('x')", 1),
        (_PRICES, "self._prices.items()", 1),
        (_PRICES, "self._prices.keys()", 1),
        (_PRICES, "self._prices.values()", 1),
        (_PRICES, "self._prices.copy()", 0),
        (_PRICES, "dict(self._prices)", 1),
        (_PRICES, "tuple(reversed(self._prices))", 0),
        (_NAMES, "self._names.count('x')", 1),
        (_NAMES, "self._names.index('x')", 1),
        (_NAMES, "self._names.copy()", 0),
        (_NAMES, "list(self._names)", 1),
        (_NAMES, "tuple(reversed(self._names))", 1),
        (_TAGS, "self._tags.isdisjoint(['other'])", 1),
        (_TAGS, "self._tags.copy()", 0),
        (_TAGS, "self._tags.difference(['other'])", 0),
        (_TAGS, "self._tags.intersection(['other'])", 0),
        (_TAGS, "self._tags.issubset(['other'])", 0),
        (_TAGS, "self._tags.issuperset(['other'])", 0),
        (_TAGS, "self._tags.symmetric_difference(['other'])", 0),
        (_TAGS, "self._tags.union(['other'])", 0),
        (_TAGS, "set(self._tags)", 1),
        (_NAMES, "self._names.copy() if isinstance(self._names, list) else list(self._names)", 0),
    ],
)
def test_interface_compatible_reads(project: Path, declaration: str, expression: str, count: int) -> None:
    body = declaration + f"    def read(self) -> object:\n        return {expression}\n"
    assert len(_check(project, body)) == count


@pytest.mark.parametrize(("expression", "count"), [("catalog._prices.copy()", 0), ("dict(catalog._prices)", 1)])
def test_concrete_container_reader_in_other_module(project: Path, expression: str, count: int) -> None:
    body = _PRICES + "    def price(self, name: str) -> int:\n        return self._prices[name]\n"
    reader = f"from app.catalog import Catalog\n\ndef read(catalog: Catalog) -> object:\n    return {expression}\n"
    assert len(_check(project, body, {"app/reader.py": reader})) == count


@pytest.mark.parametrize(
    ("declaration", "count"),
    [
        ("    def __init__(self, /) -> None:\n        self._prices = {'x': 1}\n", 1),
        ("    def __init__(self, /, other: Catalog) -> None:\n        other._prices = {'x': 1}\n", 0),
        (
            (
                "    def __init__(self) -> None:\n        match True:\n            case True:\n"
                "                self._prices = {'x': 1}\n"
            ),
            1,
        ),
        (
            (
                "    def __init__(self, other: Catalog) -> None:\n        match other:\n            case self:\n"
                "                self._prices = {'x': 1}\n"
            ),
            0,
        ),
    ],
)
def test_interface_compatible_reads_in_constructor_suites(project: Path, declaration: str, count: int) -> None:
    body = "class Catalog:\n" + declaration + "\n    def price(self) -> int:\n        return self._prices['x']\n"
    assert len(_check(project, body)) == count


def test_interface_compatible_reads_with_concrete_slice_return(project: Path) -> None:
    body = _NAMES + "    def snapshot(self) -> list[str]:\n        return self._names[:]\n"
    assert _check(project, body) == []


@pytest.mark.parametrize(
    ("binding", "count"),
    [("from collections.abc import Mapping", 1), ("type Mapping[K, V] = dict[K, V]", 0)],
)
def test_interface_compatible_reads_check_return_annotation_binding(project: Path, binding: str, count: int) -> None:
    body = binding + "\n\n" + _PRICES + "    def table(self) -> Mapping[str, int]:\n        return self._prices\n"
    assert len(_check(project, body)) == count


def test_interface_compatible_reads_check_join_receiver(project: Path) -> None:
    body = (
        "class Sink:\n    def join(self, table: dict[str, int]) -> None:\n        table['y'] = 2\n\n"
        + _PRICES
        + "    def send(self, sink: Sink) -> None:\n        sink.join(self._prices)\n"
    )
    assert _check(project, body) == []


def test_class_body_dict_annotation_is_reported(project: Path) -> None:
    body = (
        "class Store:\n    _settings: dict[str, int]\n\n    def __init__(self) -> None:\n"
        "        self._settings = {'timeout': 2}\n\n    def options(self) -> dict[str, int]:\n"
        "        return dict(self._settings)\n"
    )
    assert len(_check(project, body)) == 1


def test_container_returned_as_mapping_is_read(project: Path) -> None:
    body = "from collections.abc import Mapping\n\n\n" + _PRICES
    body += "    def table(self) -> Mapping[str, int]:\n        return self._prices\n"
    assert len(_check(project, body)) == 1


def test_subclass_mutation_in_another_module_is_silent(project: Path) -> None:
    body = _PRICES + "    def price(self, name: str) -> int:\n        return self._prices[name]\n"
    child = "from app.catalog import Catalog\n\n\nclass Sale(Catalog):\n    def cut(self) -> None:\n"
    child += "        self._prices['x'] = 0\n"
    assert _check(project, body, {"app/sale.py": child}) == []


def test_test_mutation_keeps_attribute_silent(project: Path) -> None:
    body = _PRICES + "    def price(self, name: str) -> int:\n        return self._prices[name]\n"
    test = "from app.catalog import Catalog\n\n\ndef test_patch() -> None:\n    Catalog([])._prices['x'] = 1\n"
    assert _check(project, body, {"tests/test_catalog.py": test}) == []


def test_message_names_owner_and_read_only_type(project: Path) -> None:
    body = _NAMES + "    def first(self) -> str:\n        return self._names[0]\n"
    message = (
        "`Catalog._names` is a list built in `__init__` and only read afterwards; annotate it `Sequence[T]` "
        "(or store a tuple/frozenset) so the type checker rejects in-place writes."
    )
    assert _check(project, body) == [message]


def test_two_init_stores_are_silent(project: Path) -> None:
    body = _INIT + "        if items:\n            self._names = list(items)\n        else:\n"
    body += "            self._names = []\n\n    def first(self) -> object:\n        return self._names[0]\n"
    assert _check(project, body) == []


def test_suppressed_attribute_is_silent(project: Path) -> None:
    body = _INIT + "        self._prices = dict(items)  # sarj-noqa: SARJ746 -- fixture\n\n"
    body += "    def price(self, name: str) -> int:\n        return self._prices[name]\n"
    assert _check(project, body) == []


def test_test_modules_are_not_reported(project: Path) -> None:
    body = _PRICES + "    def price(self, name: str) -> int:\n        return self._prices[name]\n"
    path = _write(project, "tests/test_prices.py", body)
    assert analyze([_RULE], [path]) == []


def test_relative_paths_find_the_declaring_module(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    body = _PRICES + "    def price(self, name: str) -> int:\n        return self._prices[name]\n"
    _write(project, "app/catalog.py", body)
    monkeypatch.chdir(project)
    assert len(analyze([_RULE], [Path("app/catalog.py")])) == 1
