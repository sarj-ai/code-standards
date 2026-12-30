from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.autofix import fix_source
from sarj_python_lint.rule_base import Diagnostic, Severity
from sarj_python_lint.rules.prefer_read_only_mapping_constant import PreferReadOnlyMappingConstant


if TYPE_CHECKING:
    from collections.abc import Mapping


_FIX_PATH = Path("app/pricing.py")


_RULE = "prefer-read-only-mapping-constant"
_HEADER = "import typing\nfrom typing import Final\n\nfrom app.kinds import Kind\n\n"
_KINDS = "from enum import StrEnum\n\n\nclass Kind(StrEnum):\n    ONE = 'one'\n    TWO = 'two'\n"


@pytest.fixture
def project(tmp_path: Path) -> Path:
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'fixture'\nversion = '0.1.0'\n", encoding="utf-8")
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "__init__.py").write_text("", encoding="utf-8")
    (tmp_path / "app" / "kinds.py").write_text(_KINDS, encoding="utf-8")
    return tmp_path


def _write(project: Path, name: str, body: str) -> Path:
    path = project / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    return path


def _check(project: Path, body: str, others: Mapping[str, str] | None = None) -> list[str]:
    paths = [
        _write(project, "app/table.py", body),
        *(_write(project, name, text) for name, text in (others or {}).items()),
    ]
    return [finding.message for finding in analyze([_RULE], paths) if finding.path == paths[0]]


def test_documented_examples() -> None:
    def analyze_examples(rule_ids: list[str], paths: list[Path]) -> list[Diagnostic]:
        findings = analyze(rule_ids, paths)
        assert all(finding.severity is Severity.ERROR for finding in findings)
        return findings

    verify_native_rule(PreferReadOnlyMappingConstant, analyze_examples)


_LABELS = "_LABELS: Final[dict[Kind, str]] = {Kind.ONE: 'One', Kind.TWO: 'Two'}\n\n\n"


@pytest.mark.parametrize(
    ("body", "count"),
    [
        (_LABELS + "def label(kind: Kind) -> str:\n    return _LABELS[kind]\n", 1),
        (_LABELS + "def label(kind: Kind) -> str | None:\n    return _LABELS.get(kind)\n", 1),
        (_LABELS + "def labels() -> list[str]:\n    return [label for _, label in _LABELS.items()]\n", 1),
        (_LABELS + "def known(kind: Kind) -> bool:\n    return kind in _LABELS and len(_LABELS) > 1\n", 1),
        (_LABELS + "def merged() -> dict[Kind, str]:\n    return {**_LABELS, Kind.ONE: 'Uno'}\n", 1),
        (_LABELS + "def names() -> list[str]:\n    return sorted(str(kind) for kind in _LABELS)\n", 1),
        (
            "_LABELS: typing.Final[typing.Dict[Kind, str]] = {}\n\n\ndef label(k: Kind) -> str:\n    return _LABELS[k]\n",
            1,
        ),
        (_LABELS + "def names() -> str:\n    return ', '.join(map(str, _LABELS))\n", 1),
        (_LABELS + "def joined() -> str:\n    return ','.join(_LABELS)\n", 1),
        (
            _LABELS + "def pairs() -> list[tuple[Kind, int]]:\n    return list(zip(_LABELS, range(2), strict=False))\n",
            1,
        ),
        (_LABELS + "def same(other: dict[Kind, str]) -> bool:\n    return _LABELS == other or other != _LABELS\n", 1),
        (_LABELS + "def last() -> Kind:\n    return next(reversed(_LABELS))\n", 0),
        (_LABELS + "def same(other: dict[Kind, str]) -> bool:\n    return _LABELS is other\n", 0),
        (_LABELS + "def relabel(kind: Kind) -> None:\n    _LABELS[kind] = 'Other'\n", 0),
        (_LABELS + "def forget(kind: Kind) -> None:\n    del _LABELS[kind]\n", 0),
        (_LABELS + "def relabel() -> None:\n    _LABELS.update({Kind.ONE: 'Uno'})\n", 0),
        (_LABELS + "def table() -> dict[Kind, str]:\n    return _LABELS\n", 0),
        (_LABELS + "def render(sink) -> None:\n    sink(_LABELS)\n", 0),
        (_LABELS + "def copied() -> dict[Kind, str]:\n    return _LABELS | {Kind.ONE: 'Uno'}\n", 0),
        ("_LABELS: Final[typing.Mapping[Kind, str]] = {}\n\n\ndef label(k: Kind) -> str:\n    return _LABELS[k]\n", 0),
        ("_LABELS: dict[Kind, str] = {}\n\n\ndef label(kind: Kind) -> str:\n    return _LABELS[kind]\n", 0),
        ("def label(kind: Kind) -> str:\n    _LABELS: Final[dict[Kind, str]] = {}\n    return _LABELS[kind]\n", 0),
    ],
)
def test_module_dict_constants(project: Path, body: str, count: int) -> None:
    assert len(_check(project, _HEADER + body)) == count


_CLASS_HEADER = "from collections.abc import Mapping\nfrom typing import ClassVar\n\nimport typing\n\n\n"
_GROUPS = "class Grouped:\n    _groups: ClassVar[dict[str, dict[str, str]]] = {}\n\n"
_READER = "    @classmethod\n    def groups(cls) -> Mapping[str, Mapping[str, str]]:\n        return cls._groups\n\n\n"
_TYPING_GROUPS = (
    "class Grouped:\n    _groups: typing.ClassVar[typing.Dict[str, str]] = {}\n\n"
    "    def first(self) -> str:\n        return self._groups['a']\n"
)
_CHILD = "class Billing(Grouped):\n    _groups: ClassVar[dict[str, dict[str, str]]] = {'billing': {'plan': 'tier'}}\n"


@pytest.mark.parametrize(
    ("body", "count"),
    [
        (_GROUPS + _READER + _CHILD, 2),
        (_GROUPS + "    def has(self, name: str) -> bool:\n        return name in self._groups\n", 1),
        (_TYPING_GROUPS, 1),
        (_GROUPS + _READER + _CHILD + "\n\ndef register(name: str) -> None:\n    Billing._groups[name] = {}\n", 0),
        (_GROUPS + _READER + "def reset() -> None:\n    Grouped._groups = {}\n", 0),
        (_GROUPS + "    def load(self) -> None:\n        self._groups.update({'a': {}})\n", 0),
        (_GROUPS + "    def table(self) -> dict[str, dict[str, str]]:\n        return self._groups\n", 0),
        (_GROUPS + "    def render(self, sink) -> None:\n        sink(self._groups)\n", 0),
        ("class Grouped:\n    _groups: ClassVar[Mapping[str, str]] = {}\n", 0),
        ("class Grouped:\n    _names: ClassVar[set[str]] = set()\n", 0),
        ("class Grouped:\n    _groups: dict[str, str] = {}\n", 0),
    ],
)
def test_class_dict_constants(project: Path, body: str, count: int) -> None:
    assert len(_check(project, _CLASS_HEADER + body)) == count


_TWO = _LABELS.rstrip() + "\n_NAMES: Final[dict[Kind, str]] = {Kind.ONE: 'Name'}\n\n\n"


@pytest.mark.parametrize(
    ("body", "count"),
    [
        (_LABELS + "def plain(sink) -> None:\n    sink.translate(_LABELS)\n", 0),
        (_LABELS + "def last() -> list[str]:\n    return list(reversed(_LABELS.values()))\n", 0),
        (_LABELS + "def back(kind: Kind) -> str:\n    return ''.join(reversed(_LABELS.get(kind, '')))\n", 1),
        (_TWO + "def write(kind: Kind, *, full: bool) -> None:\n    (_LABELS if full else _NAMES)[kind] = 'x'\n", 0),
        (
            _LABELS + "def pick(kind: Kind, *, full: bool) -> str:\n    table = {kind: 'x'}\n"
            "    if full:\n        table = _LABELS\n    return table[kind]\n",
            0,
        ),
        (_TWO + "def pick(kind: Kind, *, full: bool) -> str:\n    return (_LABELS if full else _NAMES)[kind]\n", 2),
        (_TWO + "def pick(sink, *, full: bool) -> None:\n    sink(_LABELS if full else _NAMES)\n", 0),
        (_LABELS + "def pick() -> str:\n    return 'some' if _LABELS else 'none'\n", 0),
        (_LABELS + "def pick(kind: Kind) -> str:\n    table = _LABELS\n    return table[kind]\n", 1),
        (
            _TWO + "def pick(kind: Kind, *, full: bool) -> list[str]:\n"
            "    table = _LABELS if full else _NAMES\n    return [*table.values(), table[kind]]\n",
            2,
        ),
        (_LABELS + "def pick(kind: Kind) -> str:\n    a = _LABELS\n    b = a\n    return b[kind]\n", 0),
        (_LABELS + "def pick(kind: Kind) -> None:\n    table = _LABELS\n    table[kind] = 'Other'\n", 0),
        (_LABELS + "def pick(sink) -> None:\n    table = _LABELS\n    sink(table)\n", 0),
        (_LABELS + "def pick() -> None:\n    table = _LABELS\n    table |= {Kind.ONE: 'Uno'}\n", 0),
        (
            _LABELS + "def pick(kind: Kind) -> None:\n    table = _LABELS\n\n"
            "    def write() -> None:\n        table[kind] = 'Other'\n\n    write()\n",
            0,
        ),
        (
            _LABELS + "def pick(kind: Kind, table: dict[Kind, str] | None = None) -> str:\n"
            "    if table is None:\n        table = _LABELS\n    return table[kind]\n",
            0,
        ),
        (
            _LABELS + "def pick(kind: Kind) -> str:\n    table: dict[Kind, str]\n"
            "    table = _LABELS\n    return table[kind]\n",
            0,
        ),
        (_LABELS + "def pick() -> None:\n    global table\n    table = _LABELS\n", 0),
        (_LABELS + "table = _LABELS\n", 0),
        (_LABELS + "class Holder:\n    table = _LABELS\n", 0),
    ],
)
def test_constants_read_through_a_choice_or_alias(project: Path, body: str, count: int) -> None:
    assert len(_check(project, _HEADER + body)) == count


def test_constant_returned_as_mapping_is_read(project: Path) -> None:
    body = _HEADER + "from collections.abc import Mapping\n\n" + _LABELS
    body += "def table() -> Mapping[Kind, str]:\n    return _LABELS\n"
    assert len(_check(project, body)) == 1


def test_class_constant_written_by_another_module_is_silent(project: Path) -> None:
    body = _CLASS_HEADER + "class Grouped:\n    GROUPS: ClassVar[dict[str, str]] = {}\n"
    writer = "from app.table import Grouped\n\n\ndef register() -> None:\n    Grouped.GROUPS['a'] = 'b'\n"
    assert _check(project, body, {"app/writer.py": writer}) == []


def test_class_constant_message_names_the_owner(project: Path) -> None:
    body = _CLASS_HEADER + _GROUPS + _READER
    message = (
        "`Grouped._groups` is a `ClassVar` dict constant that the project only reads; `ClassVar` stops rebinding, "
        "not in-place writes. Annotate it `ClassVar[Mapping[K, V]]` so the type checker rejects writes."
    )
    assert _check(project, body) == [message]


def test_public_constant_written_by_another_module_is_silent(project: Path) -> None:
    body = _HEADER + "LABELS: Final[dict[Kind, str]] = {}\n"
    writer = "from app.kinds import Kind\nfrom app.table import LABELS\n\n\ndef rename() -> None:\n    LABELS[Kind.ONE] = 'Uno'\n"
    assert _check(project, body, {"app/writer.py": writer}) == []


def test_public_constant_written_through_module_attribute_is_silent(project: Path) -> None:
    body = _HEADER + "LABELS: Final[dict[Kind, str]] = {}\n"
    writer = "import app.table\n\n\ndef reset() -> None:\n    app.table.LABELS.clear()\n"
    assert _check(project, body, {"app/writer.py": writer}) == []


def test_public_constant_imported_under_alias_is_silent(project: Path) -> None:
    body = _HEADER + "LABELS: Final[dict[Kind, str]] = {}\n"
    reader = "from app.table import LABELS as NAMES\n\n\ndef first() -> str:\n    return NAMES['one']\n"
    assert _check(project, body, {"app/reader.py": reader}) == []


def test_test_mutation_keeps_public_constant_silent(project: Path) -> None:
    body = _HEADER + "LABELS: Final[dict[Kind, str]] = {}\n"
    test = "from app import table\n\n\ndef test_patch(monkeypatch) -> None:\n    monkeypatch.setitem(table.LABELS, 'x', 'y')\n"
    assert _check(project, body, {"tests/test_table.py": test}) == []


def test_public_constant_read_by_another_module_is_reported(project: Path) -> None:
    body = _HEADER + "LABELS: Final[dict[Kind, str]] = {}\n"
    reader = "from app.kinds import Kind\nfrom app.table import LABELS\n\n\ndef first() -> str:\n    return LABELS[Kind.ONE]\n"
    assert len(_check(project, body, {"app/reader.py": reader})) == 1


def test_suppressed_constant_is_silent(project: Path) -> None:
    body = _HEADER + "_LABELS: Final[dict[Kind, str]] = {}  # sarj-noqa: SARJ736 -- fixture\n"
    assert _check(project, body) == []


def test_test_modules_are_not_reported(project: Path) -> None:
    path = _write(project, "tests/test_labels.py", _HEADER + _LABELS)
    assert analyze([_RULE], [path]) == []


def test_same_private_name_in_another_module_is_a_different_binding(project: Path) -> None:
    other = "_LABELS = ['one']\n\n\ndef extend() -> None:\n    _LABELS.append('two')\n"
    assert (
        len(
            _check(
                project,
                _HEADER + _LABELS + "def label(kind: Kind) -> str:\n    return _LABELS[kind]\n",
                {"app/other.py": other},
            )
        )
        == 1
    )


def test_private_constant_written_by_an_importer_is_silent(project: Path) -> None:
    writer = "from app.table import _LABELS\n\n\ndef reset() -> None:\n    _LABELS.clear()\n"
    assert _check(project, _HEADER + _LABELS, {"app/writer.py": writer}) == []


_BARE = "_LABELS: Final = {Kind.ONE: 'One'}\n\n\n"
_LABEL = "def label(kind: Kind) -> str:\n    return _LABELS[kind]\n"


@pytest.mark.parametrize(
    ("body", "count"),
    [
        (_BARE + _LABEL, 1),
        ("_LABELS: typing.Final = {kind: str(kind) for kind in Kind}\n\n\n" + _LABEL, 1),
        (_BARE + "def relabel(kind: Kind) -> None:\n    _LABELS[kind] = 'Other'\n", 0),
        (_BARE + "def table() -> dict[Kind, str]:\n    return _LABELS\n", 0),
        ("_LABELS: Final = dict(one='One')\n\n\n" + _LABEL, 0),
        ("_NAMES: Final = ['one']\n\n\ndef first() -> str:\n    return _NAMES[0]\n", 0),
        ("_LABELS: Final = {Kind.ONE: 'One'}  # sarj-noqa: SARJ736 -- fixture\n\n\n" + _LABEL, 0),
    ],
)
def test_bare_final_dict_literals(project: Path, body: str, count: int) -> None:
    assert len(_check(project, _HEADER + body)) == count


def test_bare_final_dict_literal_is_an_error(project: Path) -> None:
    path = _write(project, "app/table.py", _HEADER + _BARE + _LABEL)
    [finding] = analyze([_RULE], [path])
    assert finding.severity is Severity.ERROR
    assert finding.message == (
        "`_LABELS` is a bare `Final` dict literal that the project only reads; the type checker infers `dict`, so "
        "in-place writes stay legal. Annotate it `Final[Mapping[K, V]]` with its key and value types so the type "
        "checker rejects writes."
    )


def test_bare_class_var_dict_literal_is_not_reported(project: Path) -> None:
    body = _CLASS_HEADER + "class Grouped:\n    _groups: ClassVar = {'a': 'b'}\n\n"
    body += "    def first(self) -> str:\n        return self._groups['a']\n"
    assert _check(project, body) == []


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        pytest.param(
            "from collections.abc import Mapping\nfrom typing import Final\n\n"
            "_RATES: Final[dict[str, float]] = {'a': 1.0}\n\n"
            "def rate(name: str) -> float | None:\n    return _RATES.get(name)\n",
            "from collections.abc import Mapping\nfrom typing import Final\n\n"
            "_RATES: Final[Mapping[str, float]] = {'a': 1.0}\n\n"
            "def rate(name: str) -> float | None:\n    return _RATES.get(name)\n",
            id="collections-abc-mapping",
        ),
        pytest.param(
            "from typing import Final, Mapping\n\n"
            "_RATES: Final[dict[str, float]] = {'a': 1.0}\n\n"
            "def rate(name: str) -> float | None:\n    return _RATES.get(name)\n",
            "from typing import Final, Mapping\n\n"
            "_RATES: Final[Mapping[str, float]] = {'a': 1.0}\n\n"
            "def rate(name: str) -> float | None:\n    return _RATES.get(name)\n",
            id="typing-mapping",
        ),
        pytest.param(
            "from __future__ import annotations\nfrom typing import TYPE_CHECKING, Final\n\n"
            "if TYPE_CHECKING:\n    from collections.abc import Mapping\n\n"
            "_RATES: Final[dict[str, float]] = {'a': 1.0}\n\n"
            "def rate(name: str) -> float | None:\n    return _RATES.get(name)\n",
            "from __future__ import annotations\nfrom typing import TYPE_CHECKING, Final\n\n"
            "if TYPE_CHECKING:\n    from collections.abc import Mapping\n\n"
            "_RATES: Final[Mapping[str, float]] = {'a': 1.0}\n\n"
            "def rate(name: str) -> float | None:\n    return _RATES.get(name)\n",
            id="type-checking-with-future-annotations",
        ),
        pytest.param(
            "from collections.abc import Mapping\nimport typing\n\n"
            "_RATES: typing.Final[typing.Dict[str, float]] = {'a': 1.0}\n\n"
            "def rate(name: str) -> float | None:\n    return _RATES.get(name)\n",
            "from collections.abc import Mapping\nimport typing\n\n"
            "_RATES: typing.Final[Mapping[str, float]] = {'a': 1.0}\n\n"
            "def rate(name: str) -> float | None:\n    return _RATES.get(name)\n",
            id="typing-dict-with-retained-typing-import",
        ),
        pytest.param(
            "from collections.abc import Mapping\nfrom typing import Dict, Final\n\n"
            "_RATES: Final[Dict[str, float]] = {'a': 1.0}\n"
            "MUTABLE: Dict[str, float] = {}\n\n"
            "def rate(name: str) -> float | None:\n    return _RATES.get(name)\n",
            "from collections.abc import Mapping\nfrom typing import Dict, Final\n\n"
            "_RATES: Final[Mapping[str, float]] = {'a': 1.0}\n"
            "MUTABLE: Dict[str, float] = {}\n\n"
            "def rate(name: str) -> float | None:\n    return _RATES.get(name)\n",
            id="dict-alias-with-retained-import-use",
        ),
        pytest.param(
            "from collections.abc import Mapping\nfrom typing import ClassVar\n\n"
            "class _Config:\n"
            "    _DEFAULTS: ClassVar[dict[str, str]] = {'mode': 'fast'}\n\n"
            "    def mode(self) -> str:\n        return self._DEFAULTS['mode']\n",
            "from collections.abc import Mapping\nfrom typing import ClassVar\n\n"
            "class _Config:\n"
            "    _DEFAULTS: ClassVar[Mapping[str, str]] = {'mode': 'fast'}\n\n"
            "    def mode(self) -> str:\n        return self._DEFAULTS['mode']\n",
            id="private-classvar",
        ),
        pytest.param(
            "from collections.abc import Mapping\nfrom typing import ClassVar\n\n"
            "class _Config(object):\n"
            "    _DEFAULTS: ClassVar[dict[str, str]] = {'mode': 'fast'}\n\n"
            "    def mode(self) -> str:\n        return self._DEFAULTS['mode']\n",
            "from collections.abc import Mapping\nfrom typing import ClassVar\n\n"
            "class _Config(object):\n"
            "    _DEFAULTS: ClassVar[Mapping[str, str]] = {'mode': 'fast'}\n\n"
            "    def mode(self) -> str:\n        return self._DEFAULTS['mode']\n",
            id="private-classvar-with-object-base",
        ),
        pytest.param(
            "from collections.abc import Mapping\nfrom typing import ClassVar, final\n\n"
            "@final\nclass Config:\n"
            "    _DEFAULTS: ClassVar[dict[str, str]] = {'mode': 'fast'}\n\n"
            "    def mode(self) -> str:\n        return self._DEFAULTS['mode']\n",
            "from collections.abc import Mapping\nfrom typing import ClassVar, final\n\n"
            "@final\nclass Config:\n"
            "    _DEFAULTS: ClassVar[Mapping[str, str]] = {'mode': 'fast'}\n\n"
            "    def mode(self) -> str:\n        return self._DEFAULTS['mode']\n",
            id="final-classvar",
        ),
        pytest.param(
            "from collections.abc import Mapping\nfrom typing import Final\n\n"
            "_RATES: Final[\n    dict[\n        str,\n        float,\n    ]\n] = {'a': 1.0}  # pricing table\n",
            "from collections.abc import Mapping\nfrom typing import Final\n\n"
            "_RATES: Final[\n    Mapping[\n        str,\n        float,\n    ]\n] = {'a': 1.0}  # pricing table\n",
            id="multiline-and-trailing-comment",
        ),
        pytest.param(
            "from collections.abc import Mapping\nfrom typing import Final\n\n"
            "_PRIX_É: Final[dict[str, float]] = {'café': 1.0}\n"
            "_SECOND: Final[dict[str, int]] = {'b': 2}\n",
            "from collections.abc import Mapping\nfrom typing import Final\n\n"
            "_PRIX_É: Final[Mapping[str, float]] = {'café': 1.0}\n"
            "_SECOND: Final[Mapping[str, int]] = {'b': 2}\n",
            id="utf8-columns-and-multiple-findings",
        ),
        pytest.param(
            "from collections.abc import Mapping\r\nfrom typing import Final\r\n\r\n"
            "_RATES: Final[dict[str, float]] = {'a': 1.0}\r\n",
            "from collections.abc import Mapping\r\nfrom typing import Final\r\n\r\n"
            "_RATES: Final[Mapping[str, float]] = {'a': 1.0}\r\n",
            id="crlf-preserved",
        ),
    ],
)
def test_safe_autofix_rewrites_supported_declarations(source: str, expected: str) -> None:
    fixed = fix_source(_FIX_PATH, source, rule_ids=[_RULE])
    assert fixed == expected
    assert fix_source(_FIX_PATH, fixed, rule_ids=[_RULE]) == fixed
    assert PreferReadOnlyMappingConstant().check(_FIX_PATH, fixed) == []


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            "from collections.abc import Mapping\nfrom typing import Final\n\n_RATES: Final = {'a': rate()}\n",
            id="bare-inferred-final",
        ),
        pytest.param(
            "from collections.abc import Mapping\nfrom typing import Final\n\n"
            "__all__ = ['_RATES']\n"
            "_RATES: Final[dict[str, float]] = {'a': 1.0}\n",
            id="dunder-all-exported-private",
        ),
        pytest.param(
            "from collections.abc import Mapping\nfrom typing import ClassVar\n\n"
            "class Config:\n"
            "    _DEFAULTS: ClassVar[dict[str, str]] = {'a': 'b'}\n",
            id="public-non-final-classvar",
        ),
        pytest.param(
            "from collections.abc import Mapping\nfrom typing import ClassVar, final\n\n"
            "class Base:\n    pass\n\n"
            "@final\nclass Config(Base):\n"
            "    _DEFAULTS: ClassVar[dict[str, str]] = {'a': 'b'}\n",
            id="classvar-with-base-class",
        ),
        pytest.param(
            "from abc import ABCMeta\nfrom collections.abc import Mapping\nfrom typing import ClassVar\n\n"
            "class _Config(metaclass=ABCMeta):\n"
            "    _DEFAULTS: ClassVar[dict[str, str]] = {'a': 'b'}\n",
            id="classvar-with-metaclass",
        ),
        pytest.param(
            "from collections.abc import Mapping\nfrom typing import ClassVar\n\n"
            "class _Base:\n"
            "    _DEFAULTS: ClassVar[dict[str, str]] = {'a': 'b'}\n\n"
            "class _Child(_Base):\n    pass\n",
            id="locally-subclassed-private-classvar",
        ),
        pytest.param(
            "import typing\nfrom typing import Final\n\n_RATES: Final[dict[str, float]] = {'a': 1.0}\n\n\n"
            "def scope(Mapping: int) -> int:\n    return Mapping\n",
            id="mapping-bound-in-another-scope",
        ),
        pytest.param(
            "from typing import TYPE_CHECKING, Final\n\n"
            "if TYPE_CHECKING:\n    from collections.abc import Mapping\n\n"
            "_RATES: Final[dict[str, float]] = {'a': 1.0}\n",
            id="type-checking-mapping-without-future-annotations",
        ),
        pytest.param(
            "from typing import Final\n\n"
            "_RATES: Final[dict[str, float]] = {'a': 1.0}\n\n"
            "from collections.abc import Mapping\n",
            id="mapping-imported-after-declaration",
        ),
        pytest.param(
            "from collections.abc import Mapping as Map\nfrom typing import Final\n\n"
            "_RATES: Final[dict[str, float]] = {'a': 1.0}\n",
            id="aliased-mapping-import",
        ),
        pytest.param(
            "from custom import Mapping\nfrom typing import Final\n\n_RATES: Final[dict[str, float]] = {'a': 1.0}\n",
            id="non-canonical-mapping-import",
        ),
        pytest.param(
            "from collections.abc import Mapping\nfrom typing import Final\n\n"
            "Mapping = dict\n"
            "_RATES: Final[dict[str, float]] = {'a': 1.0}\n",
            id="shadowed-mapping",
        ),
        pytest.param(
            "from collections.abc import Mapping\nfrom typing import Final\n\n"
            "class _Box[Mapping]:\n    pass\n\n"
            "_RATES: Final[dict[str, float]] = {'a': 1.0}\n",
            id="type-param-shadowed-mapping",
        ),
        pytest.param(
            "from collections.abc import Mapping\nfrom typing import Final\n\n"
            "dict = object\n"
            "_RATES: Final[dict[str, float]] = {'a': 1.0}\n",
            id="shadowed-builtin-dict",
        ),
        pytest.param(
            "from collections.abc import Mapping\nfrom typing import Dict, Final\n\n"
            "_RATES: Final[Dict[str, float]] = {'a': 1.0}\n",
            id="single-use-dict-import",
        ),
        pytest.param(
            "from collections.abc import Mapping\nfrom typing import Dict, Final\n\n"
            "_FIRST: Final[Dict[str, float]] = {'a': 1.0}\n"
            "_SECOND: Final[Dict[str, float]] = {'b': 2.0}\n",
            id="all-dict-import-uses-replaced",
        ),
        pytest.param(
            "from collections.abc import Mapping\nfrom typing import Final\nimport typing\n\n"
            "_RATES: Final[typing.Dict[str, float]] = {'a': 1.0}\n",
            id="single-use-typing-module-import",
        ),
        pytest.param(
            "from collections.abc import Mapping\nimport typing\n\n"
            "_RATES: typing.Final[\n    typing.  # keep comment\n    Dict[str, float]\n] = {'a': 1.0}\n",
            id="comment-inside-replaced-head",
        ),
        pytest.param(
            "from collections.abc import Mapping\nfrom typing import Final\n\n"
            "_RATES: Final[dict[str, float]] = {'a': 1.0}\n"
            "HINTS = __annotations__\n",
            id="dunder-annotations-introspection",
        ),
        pytest.param(
            "from collections.abc import Mapping\nfrom typing import Final, get_type_hints\n\n"
            "_RATES: Final[dict[str, float]] = {'a': 1.0}\n"
            "def inspect_hints() -> object:\n    return get_type_hints(inspect_hints)\n",
            id="get-type-hints-introspection",
        ),
        pytest.param(
            "from collections.abc import Mapping\nfrom typing import Final\n\n"
            "_RATES: Final[dict[str, float]] = {'a': 1.0}\n"
            "def scope() -> object:\n    return globals()\n",
            id="dynamic-namespace-globals",
        ),
        pytest.param(
            "from collections.abc import Mapping\nfrom other import *\nfrom typing import Final\n\n"
            "_RATES: Final[dict[str, float]] = {'a': 1.0}\n",
            id="wildcard-import",
        ),
    ],
)
def test_safe_autofix_bails_out_while_keeping_diagnostic(source: str) -> None:
    findings = PreferReadOnlyMappingConstant().check(_FIX_PATH, source)
    assert len(findings) >= 1
    assert all(not finding.fixes for finding in findings)
    assert fix_source(_FIX_PATH, source, rule_ids=[_RULE]) == source


def test_project_autofix_bails_out_on_public_final_and_project_subclassed_classvar(project: Path) -> None:
    public_final = (
        "from collections.abc import Mapping\nfrom typing import Final\n\nLABELS: Final[dict[str, str]] = {'a': 'b'}\n"
    )
    path = _write(project, "app/public_final.py", public_final)
    [finding] = analyze([_RULE], [path])
    assert finding.fixes == ()

    base_source = (
        "from collections.abc import Mapping\nfrom typing import ClassVar\n\n"
        "class _Base:\n"
        "    _DATA: ClassVar[dict[str, str]] = {'a': 'b'}\n"
    )
    child_source = "from app.base import _Base\n\nclass Child(_Base):\n    pass\n"
    base_path = _write(project, "app/base.py", base_source)
    child_path = _write(project, "app/child.py", child_source)
    base_findings = [item for item in analyze([_RULE], [base_path, child_path]) if item.path == base_path]
    assert len(base_findings) == 1
    assert base_findings[0].fixes == ()


def test_autofix_respects_suppression_and_empty_selection() -> None:
    source = (
        "from collections.abc import Mapping\nfrom typing import Final\n\n"
        "_RATES: Final[dict[str, float]] = {'a': 1.0}\n"
    )
    suppressed = (
        "from collections.abc import Mapping\nfrom typing import Final\n\n"
        "_RATES: Final[dict[str, float]] = {'a': 1.0}  # sarj-noqa: SARJ736 -- fixture\n"
    )
    assert fix_source(_FIX_PATH, suppressed, rule_ids=[_RULE]) == suppressed
    assert fix_source(_FIX_PATH, source, rule_ids=[]) == source


def test_autofix_adds_one_missing_import_for_every_constant() -> None:
    source = (
        "import re\nfrom typing import ClassVar, Final, final\n\n"
        "_RATES: Final[dict[str, float]] = {'a': 1.0}\n"
        "_NAMES: Final[dict[str, str]] = {'a': 'b'}\n\n\n"
        "@final\nclass Config:\n    _DATA: ClassVar[dict[str, str]] = {'a': 'b'}\n"
    )
    expected = (
        "from collections.abc import Mapping\nimport re\nfrom typing import ClassVar, Final, final\n\n"
        "_RATES: Final[Mapping[str, float]] = {'a': 1.0}\n"
        "_NAMES: Final[Mapping[str, str]] = {'a': 'b'}\n\n\n"
        "@final\nclass Config:\n    _DATA: ClassVar[Mapping[str, str]] = {'a': 'b'}\n"
    )
    fixed = fix_source(_FIX_PATH, source, rule_ids=[_RULE])
    assert fixed == expected
    assert fix_source(_FIX_PATH, fixed, rule_ids=[_RULE]) == fixed


def test_autofix_mixed_fixable_and_bailout_in_same_file() -> None:
    source = (
        "from collections.abc import Mapping\nfrom typing import Dict, Final\n\n"
        "_INFERRED: Final = {'a': unknown()}\n"
        "_SINGLE_DICT: Final[Dict[str, int]] = {'b': 2}\n"
        "_BUILTIN: Final[dict[str, int]] = {'c': 3}\n"
    )
    expected = (
        "from collections.abc import Mapping\nfrom typing import Dict, Final\n\n"
        "_INFERRED: Final = {'a': unknown()}\n"
        "_SINGLE_DICT: Final[Dict[str, int]] = {'b': 2}\n"
        "_BUILTIN: Final[Mapping[str, int]] = {'c': 3}\n"
    )
    fixed = fix_source(_FIX_PATH, source, rule_ids=[_RULE])
    assert fixed == expected
    assert fix_source(_FIX_PATH, fixed, rule_ids=[_RULE]) == fixed
