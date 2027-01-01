from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.autofix import fix_source
from sarj_python_lint.rule_base import Diagnostic, Severity
from sarj_python_lint.rules.prefer_read_only_container_attribute import PreferReadOnlyContainerAttribute


if TYPE_CHECKING:
    from collections.abc import Mapping


_RULE = "prefer-read-only-container-attribute"


pytestmark = pytest.mark.usefixtures("outside_this_repository")


@pytest.fixture
def outside_this_repository(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)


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
        (_NAMES, "self._names < ['x']", 0),
        (_NAMES, "self._names <= ['x']", 0),
        (_NAMES, "self._names > ['x']", 0),
        (_NAMES, "self._names >= ['x']", 0),
        (_NAMES, "self._names in (['x'], ['y'])", 1),
        (_TAGS, "self._tags.isdisjoint(['other'])", 1),
        (_TAGS, "self._tags <= {'other'}", 1),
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


def test_list_ordering_in_another_module_preserves_concrete_type(project: Path) -> None:
    body = _NAMES + "    def size(self) -> int:\n        return len(self._names)\n"
    reader = (
        "from app.catalog import Catalog\n\ndef before(catalog: Catalog) -> bool:\n    return catalog._names < ['x']\n"
    )
    assert _check(project, body, {"app/reader.py": reader}) == []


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


def _fix(source: str) -> str:
    return fix_source(Path("app/catalog.py"), source, rule_ids=[_RULE])


_AUTOFIX_CASES = [
    pytest.param(
        (
            "from collections.abc import Mapping\n\n\n"
            "class Router:\n"
            "    def __init__(self, routes: Mapping[str, str]) -> None:\n"
            "        self._routes: dict[str, str] = dict(routes)\n\n"
            "    def target(self, path: str) -> str | None:\n"
            "        return self._routes.get(path)\n"
        ),
        (
            "from collections.abc import Mapping\n\n\n"
            "class Router:\n"
            "    def __init__(self, routes: Mapping[str, str]) -> None:\n"
            "        self._routes: Mapping[str, str] = dict(routes)\n\n"
            "    def target(self, path: str) -> str | None:\n"
            "        return self._routes.get(path)\n"
        ),
        id="init-dict-to-mapping",
    ),
    pytest.param(
        (
            "from collections.abc import Sequence\n\n\n"
            "class Catalog:\n"
            "    def __init__(self, names: Sequence[str]) -> None:\n"
            "        self._names: list[str] = list(names)\n\n"
            "    def first(self) -> str:\n"
            "        return self._names[0]\n"
        ),
        (
            "from collections.abc import Sequence\n\n\n"
            "class Catalog:\n"
            "    def __init__(self, names: Sequence[str]) -> None:\n"
            "        self._names: Sequence[str] = list(names)\n\n"
            "    def first(self) -> str:\n"
            "        return self._names[0]\n"
        ),
        id="init-list-to-sequence",
    ),
    pytest.param(
        (
            "from collections.abc import Set as AbstractSet\n\n\n"
            "class Flags:\n"
            "    def __init__(self, tags: AbstractSet[str]) -> None:\n"
            "        self._tags: set[str] = set(tags)\n\n"
            "    def has(self, tag: str) -> bool:\n"
            "        return tag in self._tags\n"
        ),
        (
            "from collections.abc import Set as AbstractSet\n\n\n"
            "class Flags:\n"
            "    def __init__(self, tags: AbstractSet[str]) -> None:\n"
            "        self._tags: AbstractSet[str] = set(tags)\n\n"
            "    def has(self, tag: str) -> bool:\n"
            "        return tag in self._tags\n"
        ),
        id="init-set-to-abc-set-alias",
    ),
    pytest.param(
        (
            "from typing import AbstractSet\n\n\n"
            "class Flags:\n"
            "    def __init__(self, tags: AbstractSet[str]) -> None:\n"
            "        self._tags: set[str] = set(tags)\n\n"
            "    def has(self, tag: str) -> bool:\n"
            "        return tag in self._tags\n"
        ),
        (
            "from typing import AbstractSet\n\n\n"
            "class Flags:\n"
            "    def __init__(self, tags: AbstractSet[str]) -> None:\n"
            "        self._tags: AbstractSet[str] = set(tags)\n\n"
            "    def has(self, tag: str) -> bool:\n"
            "        return tag in self._tags\n"
        ),
        id="init-set-to-typing-abstract-set",
    ),
    pytest.param(
        (
            "from collections.abc import Mapping\n"
            "from typing import final\n\n\n"
            "@final\n"
            "class Store(object):\n"
            "    _settings: dict[str, int]\n\n"
            "    def __init__(self) -> None:\n"
            "        self._settings = {'timeout': 2}\n\n"
            "    def options(self) -> Mapping[str, int]:\n"
            "        return self._settings\n"
        ),
        (
            "from collections.abc import Mapping\n"
            "from typing import final\n\n\n"
            "@final\n"
            "class Store(object):\n"
            "    _settings: Mapping[str, int]\n\n"
            "    def __init__(self) -> None:\n"
            "        self._settings = {'timeout': 2}\n\n"
            "    def options(self) -> Mapping[str, int]:\n"
            "        return self._settings\n"
        ),
        id="class-body-plain-final-object-base",
    ),
    pytest.param(
        (
            "from __future__ import annotations\n"
            "from typing import TYPE_CHECKING\n\n"
            "if TYPE_CHECKING:\n"
            "    from collections.abc import Mapping\n\n\n"
            "class Router:\n"
            "    def __init__(self, routes: Mapping[str, str]) -> None:\n"
            "        self._routes: dict[str, str] = dict(routes)\n\n"
            "    def target(self, path: str) -> str | None:\n"
            "        return self._routes.get(path)\n"
        ),
        (
            "from __future__ import annotations\n"
            "from typing import TYPE_CHECKING\n\n"
            "if TYPE_CHECKING:\n"
            "    from collections.abc import Mapping\n\n\n"
            "class Router:\n"
            "    def __init__(self, routes: Mapping[str, str]) -> None:\n"
            "        self._routes: Mapping[str, str] = dict(routes)\n\n"
            "    def target(self, path: str) -> str | None:\n"
            "        return self._routes.get(path)\n"
        ),
        id="type-checking-with-future-annotations",
    ),
    pytest.param(
        (
            "from collections.abc import Mapping\n"
            "from typing import Dict, Final\n\n\n"
            "class Router:\n"
            "    def __init__(self, routes: Dict[str, str]) -> None:\n"
            "        self._routes: Final[Dict[str, str]] = dict(routes)\n\n"
            "    def target(self, path: str) -> str | None:\n"
            "        return self._routes.get(path)\n"
        ),
        (
            "from collections.abc import Mapping\n"
            "from typing import Dict, Final\n\n\n"
            "class Router:\n"
            "    def __init__(self, routes: Dict[str, str]) -> None:\n"
            "        self._routes: Final[Mapping[str, str]] = dict(routes)\n\n"
            "    def target(self, path: str) -> str | None:\n"
            "        return self._routes.get(path)\n"
        ),
        id="typing-dict-with-retained-use-and-final",
    ),
    pytest.param(
        (
            "import typing\n\n\n"
            "class Router:\n"
            "    def __init__(self, routes: list[tuple[str, str]]) -> None:\n"
            "        self._routes: typing.Dict[str, str] = dict(routes)\n\n"
            "    def target(self, path: str) -> str | None:\n"
            "        return self._routes.get(path)\n"
        ),
        (
            "import typing\n\n\n"
            "class Router:\n"
            "    def __init__(self, routes: list[tuple[str, str]]) -> None:\n"
            "        self._routes: typing.Mapping[str, str] = dict(routes)\n\n"
            "    def target(self, path: str) -> str | None:\n"
            "        return self._routes.get(path)\n"
        ),
        id="qualified-typing-dict-retains-module-import",
    ),
    pytest.param(
        (
            "from collections.abc import Mapping, Sequence\n\n\n"
            "class Router:\n"
            "    def __init__(self, routes: Mapping[str, str], names: Sequence[str]) -> None:\n"
            "        self._routes: dict[\n"
            "            str,  # key\n"
            "            str,\n"
            "        ] = dict(routes)  # keep table\n"
            "        self._names: list[str] = list(names)\n\n"
            "    def target(self, path: str) -> str | None:\n"
            "        return self._routes.get(path)\n\n"
            "    def matches(self, other: Sequence[str]) -> bool:\n"
            "        return self._names == other\n"
        ),
        (
            "from collections.abc import Mapping, Sequence\n\n\n"
            "class Router:\n"
            "    def __init__(self, routes: Mapping[str, str], names: Sequence[str]) -> None:\n"
            "        self._routes: Mapping[\n"
            "            str,  # key\n"
            "            str,\n"
            "        ] = dict(routes)  # keep table\n"
            "        self._names: Sequence[str] = list(names)\n\n"
            "    def target(self, path: str) -> str | None:\n"
            "        return self._routes.get(path)\n\n"
            "    def matches(self, other: Sequence[str]) -> bool:\n"
            "        return self._names == other\n"
        ),
        id="multiline-trailing-comments-multiple-findings",
    ),
]


@pytest.mark.parametrize(("source", "expected"), _AUTOFIX_CASES)
def test_autofix_rewrites_safe_annotations(project: Path, source: str, expected: str) -> None:
    assert len(_check(project, source)) >= 1
    fixed = _fix(source)
    assert fixed == expected
    assert _fix(fixed) == fixed
    assert _check(project, fixed) == []
    assert fix_source(Path("app/catalog.py"), source, rule_ids=[]) == source


def test_autofix_preserves_crlf_line_endings(project: Path) -> None:
    source = (
        "from collections.abc import Mapping\r\n\r\n\r\n"
        "class Router:\r\n"
        "    def __init__(self, routes: Mapping[str, str]) -> None:\r\n"
        "        self._routes: dict[str, str] = dict(routes)\r\n\r\n"
        "    def target(self, path: str) -> str | None:\r\n"
        "        return self._routes.get(path)\r\n"
    )
    expected = source.replace("dict[str, str]", "Mapping[str, str]")
    fixed = _fix(source)
    assert fixed == expected
    assert _fix(fixed) == fixed
    assert _check(project, fixed) == []


def test_autofix_skips_suppressed_finding() -> None:
    source = (
        "from collections.abc import Mapping\n\n\n"
        "class Router:\n"
        "    def __init__(self, routes: Mapping[str, str]) -> None:\n"
        "        self._routes: dict[str, str] = dict(routes)  # sarj-noqa: SARJ746 -- fixture\n\n"
        "    def target(self, path: str) -> str | None:\n"
        "        return self._routes.get(path)\n"
    )
    assert _fix(source) == source


_BAILOUT_CASES = [
    pytest.param(
        (
            "from collections.abc import Mapping\n\n\n"
            "class Router:\n"
            "    def __init__(self, routes: Mapping[str, str]) -> None:\n"
            "        self._routes = dict(routes)\n\n"
            "    def target(self, path: str) -> str | None:\n"
            "        return self._routes.get(path)\n"
        ),
        id="unannotated-assign",
    ),
    pytest.param(
        (
            "from collections.abc import Mapping\n\n\n"
            "class Base:\n"
            "    pass\n\n\n"
            "class Store(Base):\n"
            "    _settings: dict[str, int]\n\n"
            "    def __init__(self) -> None:\n"
            "        self._settings = {'timeout': 2}\n\n"
            "    def options(self) -> Mapping[str, int]:\n"
            "        return self._settings\n"
        ),
        id="class-body-with-base",
    ),
    pytest.param(
        (
            "from collections.abc import Mapping\n"
            "from dataclasses import dataclass\n\n\n"
            "@dataclass\n"
            "class Store:\n"
            "    _settings: dict[str, int]\n\n"
            "    def __init__(self) -> None:\n"
            "        self._settings = {'timeout': 2}\n\n"
            "    def options(self) -> Mapping[str, int]:\n"
            "        return self._settings\n"
        ),
        id="class-body-with-decorator",
    ),
    pytest.param(
        (
            "from collections.abc import Mapping\n\n\n"
            "class Meta(type):\n"
            "    pass\n\n\n"
            "class Store(metaclass=Meta):\n"
            "    _settings: dict[str, int]\n\n"
            "    def __init__(self) -> None:\n"
            "        self._settings = {'timeout': 2}\n\n"
            "    def options(self) -> Mapping[str, int]:\n"
            "        return self._settings\n"
        ),
        id="class-body-with-metaclass",
    ),
    pytest.param(
        (
            "from collections.abc import Mapping\n\n\n"
            "class Router:\n"
            "    def __init__(self, routes: Mapping[str, str]) -> None:\n"
            "        self._routes: dict[str, str] = dict(routes)\n\n"
            "    def target(self, path: str) -> str | None:\n"
            "        return self._routes.get(path)\n\n\n"
            "class ChildRouter(Router):\n"
            "    pass\n"
        ),
        id="locally-subclassed",
    ),
    pytest.param(
        (
            "class Router:\n"
            "    def __init__(self, routes: list[tuple[str, str]]) -> None:\n"
            "        self._routes: dict[str, str] = dict(routes)\n\n"
            "    def target(self, path: str) -> str | None:\n"
            "        return self._routes.get(path)\n"
        ),
        id="abc-not-imported",
    ),
    pytest.param(
        (
            "from typing import TYPE_CHECKING\n\n"
            "if TYPE_CHECKING:\n"
            "    from collections.abc import Mapping\n\n\n"
            "class Router:\n"
            "    def __init__(self, routes: list[tuple[str, str]]) -> None:\n"
            "        self._routes: dict[str, str] = dict(routes)\n\n"
            "    def target(self, path: str) -> str | None:\n"
            "        return self._routes.get(path)\n"
        ),
        id="type-checking-without-future-annotations",
    ),
    pytest.param(
        (
            "from collections.abc import Mapping\n\n\n"
            "class Router:\n"
            "    def __init__(self, Mapping: list[tuple[str, str]]) -> None:\n"
            "        self._routes: dict[str, str] = dict(Mapping)\n\n"
            "    def target(self, path: str) -> str | None:\n"
            "        return self._routes.get(path)\n"
        ),
        id="target-abc-shadowed-by-param",
    ),
    pytest.param(
        (
            "from collections.abc import Mapping\n\n\n"
            "class Router[Mapping]:\n"
            "    def __init__(self, routes: list[tuple[str, str]]) -> None:\n"
            "        self._routes: dict[str, str] = dict(routes)\n\n"
            "    def target(self, path: str) -> str | None:\n"
            "        return self._routes.get(path)\n"
        ),
        id="target-abc-shadowed-by-type-param",
    ),
    pytest.param(
        (
            "from collections.abc import Set\n\n\n"
            "class Flags:\n"
            "    def __init__(self, tags: list[str]) -> None:\n"
            "        self._tags: set[str] = set(tags)\n\n"
            "    def has(self, tag: str) -> bool:\n"
            "        return tag in self._tags\n"
        ),
        id="unaliased-abc-set",
    ),
    pytest.param(
        (
            "from collections.abc import Mapping\n"
            "from typing import Dict\n\n\n"
            "class Router:\n"
            "    def __init__(self, routes: Mapping[str, str]) -> None:\n"
            "        self._routes: Dict[str, str] = dict(routes)\n\n"
            "    def target(self, path: str) -> str | None:\n"
            "        return self._routes.get(path)\n"
        ),
        id="typing-dict-no-retained-use",
    ),
    pytest.param(
        (
            "from collections.abc import Mapping\n"
            "from typing import Dict\n\n\n"
            "class Router:\n"
            "    def __init__(self, routes: Mapping[str, str]) -> None:\n"
            "        self._routes: Dict[str, str] = dict(routes)\n"
            "        self._fallback: Dict[str, str] = dict(routes)\n\n"
            "    def target(self, path: str) -> str | None:\n"
            "        return self._routes.get(path) or self._fallback.get(path)\n"
        ),
        id="typing-dict-two-attrs-no-retained-use",
    ),
    pytest.param(
        (
            "import typing\n"
            "from collections.abc import Mapping\n\n\n"
            "class Router:\n"
            "    def __init__(self, routes: Mapping[str, str]) -> None:\n"
            "        self._routes: (\n"
            "            typing  # keep module comment\n"
            "            .Dict\n"
            "        )[str, str] = dict(routes)\n\n"
            "    def target(self, path: str) -> str | None:\n"
            "        return self._routes.get(path)\n\n"
            "    def marker(self) -> typing.Any:\n"
            "        return None\n"
        ),
        id="comment-inside-replaced-head",
    ),
    pytest.param(
        (
            "from collections.abc import Mapping\n\n\n"
            "class Router:\n"
            "    def __init__(self, routes: Mapping[str, str]) -> None:\n"
            "        self._routes: dict[str, str] = dict(routes)\n\n"
            "    def target(self, path: str) -> str | None:\n"
            "        return self._routes.get(path)\n\n\n"
            "HINTS = Router.__annotations__\n"
        ),
        id="dunder-annotations-inspection",
    ),
    pytest.param(
        (
            "from collections.abc import Mapping\n"
            "from typing import get_type_hints\n\n\n"
            "class Router:\n"
            "    def __init__(self, routes: Mapping[str, str]) -> None:\n"
            "        self._routes: dict[str, str] = dict(routes)\n\n"
            "    def target(self, path: str) -> str | None:\n"
            "        return self._routes.get(path)\n\n\n"
            "HINTS = get_type_hints(Router)\n"
        ),
        id="get-type-hints-inspection",
    ),
]


@pytest.mark.parametrize("source", _BAILOUT_CASES)
def test_autofix_bails_out_preserving_diagnostic(project: Path, source: str) -> None:
    assert len(_check(project, source)) >= 1
    assert _fix(source) == source


def test_autofix_bails_out_when_subclassed_in_project(project: Path) -> None:
    router = (
        "from collections.abc import Mapping\n\n\n"
        "class Router:\n"
        "    def __init__(self, routes: Mapping[str, str]) -> None:\n"
        "        self._routes: dict[str, str] = dict(routes)\n\n"
        "    def target(self, path: str) -> str | None:\n"
        "        return self._routes.get(path)\n"
    )
    child = "from app.catalog import Router\n\n\nclass ChildRouter(Router):\n    pass\n"
    paths = [_write(project, "app/catalog.py", router), _write(project, "app/child.py", child)]
    findings = [finding for finding in analyze([_RULE], paths) if finding.path == paths[0]]
    assert len(findings) == 1
    assert findings[0].fixes == ()
