from typing import TYPE_CHECKING

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Diagnostic, Severity
from sarj_python_lint.rules.prefer_read_only_mapping_constant import PreferReadOnlyMappingConstant


if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path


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


def test_bare_final_dict_literal_is_a_warning(project: Path) -> None:
    path = _write(project, "app/table.py", _HEADER + _BARE + _LABEL)
    [finding] = analyze([_RULE], [path])
    assert finding.severity is Severity.WARNING
    assert finding.message == (
        "`_LABELS` is a bare `Final` dict literal that the project only reads; the type checker infers `dict`, so "
        "in-place writes stay legal. Annotate it `Final[Mapping[K, V]]` with its key and value types so the type "
        "checker rejects writes."
    )


def test_bare_class_var_dict_literal_is_not_reported(project: Path) -> None:
    body = _CLASS_HEADER + "class Grouped:\n    _groups: ClassVar = {'a': 'b'}\n\n"
    body += "    def first(self) -> str:\n        return self._groups['a']\n"
    assert _check(project, body) == []
