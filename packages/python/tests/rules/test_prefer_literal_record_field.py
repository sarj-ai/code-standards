from pathlib import Path

import pytest

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rules.prefer_literal_record_field import PreferLiteralRecordField


_IMPORTS = """\
import contextlib
from collections.abc import Callable
import dataclasses
from dataclasses import dataclass, field
from typing import Annotated, ClassVar, NamedTuple, TypedDict, cast, final, override

from fastapi import Query
from pydantic import BaseModel, ConfigDict, TypeAdapter


"""
_RECORD = """\
@dataclass
class Berth:
    side: str


"""
_BUILD = """\
def pick(wide):
    return Berth("port") if wide else Berth("starboard")


"""
_PICK_UP = "def pick_up(berth: Berth): ...\n"
_SAIL = """\
class Sail:
    def __init__(self, side):
        self.side = side
"""


def _findings(root: Path, files: dict[str, str]) -> list[str]:
    for name, source in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source)
    return [item.message for item in analyze([PreferLiteralRecordField.id], sorted(root.rglob("*.py")))]


def _check(root: Path, body: str, name: str = "app/berths.py") -> list[str]:
    return _findings(root, {"app/__init__.py": "", name: _IMPORTS + body})


@pytest.mark.parametrize(
    "body",
    [
        pytest.param(_RECORD + _BUILD, id="dataclass-positional"),
        pytest.param(
            "class Berth(BaseModel):\n    side: str\n\n\n"
            "def pick(wide):\n    return Berth(side='port' if wide else 'starboard')\n",
            id="model-conditional",
        ),
        pytest.param(
            "class Berth(NamedTuple):\n    side: str\n\n\n"
            "def pick(wide):\n"
            "    if wide:\n        side = 'port'\n    else:\n        side = 'starboard'\n"
            "    return Berth(side)\n",
            id="named-tuple-local",
        ),
        pytest.param(
            "@dataclass\nclass Berth:\n    side: str | None = 'port'\n\n\n"
            "def pick(wide):\n    return [Berth(), Berth('starboard'), Berth(None)]\n",
            id="default-and-none",
        ),
        pytest.param(
            "HOME = [Berth('port')]\n" + _RECORD + "def pick():\n    return Berth('starboard')\n", id="half-table"
        ),
        pytest.param(
            _RECORD + _BUILD + "@contextlib.contextmanager\ndef held(berth: Berth):\n    yield berth\n\n\n"
            "@contextlib.asynccontextmanager\nasync def lent(berth: Berth) -> Berth:\n    yield berth\n",
            id="context-manager-parameters",
        ),
        pytest.param(
            _RECORD + _BUILD + "class Dock:\n    @staticmethod\n    def moor(berth: Berth): ...\n\n"
            "    @classmethod\n    def turn(cls, berth: Berth): ...\n\n"
            "    @override\n    def leave(self, berth: Berth): ...\n",
            id="plain-method-parameters",
        ),
        pytest.param(
            _RECORD
            + _BUILD
            + "type Place = Berth | None\n\n\n"
            + "class Visit(BaseModel):\n    berths: list[Berth]\n    place: Place\n\n\n"
            + "def find(visit: Visit, place) -> Berth | None:\n"
            + "    held: Berth = visit.berths[0]\n"
            + "    moor: Callable[[Berth], None] = print\n"
            + "    held.length = len(held.side)\n"
            + "    held = dataclasses.replace(held, length=1)\n"
            + "    match place:\n        case Berth():\n            return place\n"
            + "    return held if isinstance(place, (Berth, Visit)) else None\n",
            id="annotated-and-tested",
        ),
        pytest.param(
            _RECORD.replace("@dataclass", "@final\n@dataclass(frozen=True)") + _BUILD + _SAIL, id="frozen-dataclass"
        ),
        pytest.param(
            "class Berth(NamedTuple):\n    side: str\n\n\n" + _BUILD + _SAIL, id="named-tuple-beside-an-assignment"
        ),
        pytest.param(
            "class Berth(BaseModel):\n    model_config = ConfigDict(frozen=True)\n    side: str\n\n\n"
            "def pick(wide):\n    return Berth(side='port' if wide else 'starboard')\n\n\n" + _SAIL,
            id="frozen-model",
        ),
        pytest.param(
            "class Berth(BaseModel):\n    model_config: ClassVar[ConfigDict] = ConfigDict(frozen=True)\n    side: str\n\n\n"
            "def pick(wide):\n    return Berth(side='port' if wide else 'starboard')\n\n\n" + _SAIL,
            id="frozen-model-annotated",
        ),
        pytest.param(
            _RECORD + _BUILD + "def turn(berth):\n    return berth.model_copy(update={'length': 1})\n",
            id="another-field-copied",
        ),
        pytest.param(
            "class Place: ...\n\n\n"
            + _RECORD.replace("Berth:", "Berth(Place):")
            + "def pick():\n    return [Berth(side='port'), Berth(side='starboard')]\n",
            id="plain-base",
        ),
        pytest.param(
            _RECORD.replace("side: str", "side: str\n    rig: int = 1")
            + _BUILD
            + "def turn(berth):\n    return dataclasses.replace(berth, rig=2)\n",
            id="another-field-replaced",
        ),
        pytest.param(
            _RECORD
            + _BUILD
            + "def moor(berth: Berth, side=Query(), last: Berth = max(BERTHS)): ...\n\n\n"
            + "def install(app):\n    app.on_close(moor)\n    app.add_api_route('/', close)\n",
            id="ordinary-parameters",
        ),
        pytest.param(
            _RECORD + _BUILD + "def find(name: 'Berth') -> 'Berth | None':\n    print('Berth', name)\n",
            id="quoted-types",
        ),
        pytest.param(_RECORD + _BUILD + "@app.post('/')\ndef moor(dock: 'Dock'): ...\n", id="another-quoted-type"),
        pytest.param(_RECORD + _BUILD + "KIND = type(Berth('port'))\n", id="type-outside-the-class"),
    ],
)
def test_reports_a_field_every_constructor_gives_a_fixed_word(tmp_path: Path, body: str) -> None:
    [message] = _check(tmp_path, body)
    assert message == (
        "`Berth.side` is `str`, but every constructor call outside tests passes one of 'port', 'starboard'; "
        "declare a named `Literal` alias or `StrEnum` with these values and annotate the field with it."
    )


@pytest.mark.parametrize(
    "body",
    [
        pytest.param(
            _RECORD + "def pick(side):\n    return Berth('port') if side else Berth(side)\n", id="open-argument"
        ),
        pytest.param(
            _RECORD + "def pick(row):\n    return [Berth('port'), Berth('bow'), Berth(**row)]\n", id="unpacked"
        ),
        pytest.param(_RECORD + "def pick():\n    return Berth('port')\n", id="one-value"),
        pytest.param(
            _RECORD + "def pick():\n    return [" + ", ".join(f"Berth('b{n}')" for n in range(9)) + "]\n",
            id="vocabulary",
        ),
        pytest.param(_RECORD + "def pick(wide):\n    return Berth('Port side' if wide else 'Bow')\n", id="prose"),
        pytest.param(
            _RECORD + "BERTHS = [Berth('port'), Berth('bow')]\n\n\ndef pick():\n    return Berth('port')\n", id="table"
        ),
        pytest.param(
            (_RECORD + _BUILD).replace("side: str", "rate_table: str"),
            id="names-a-table",
        ),
        pytest.param(
            _RECORD
            + "def pick(wide, side):\n    if wide:\n        side = 'port'\n    else:\n        side = 'bow'\n    return Berth(side)\n",
            id="local-also-a-parameter",
        ),
        pytest.param(
            _RECORD
            + "def pick(wide, row):\n    side = 'port' if wide else 'bow'\n    if row:\n        side = row.side\n    return Berth(side)\n",
            id="local-also-open",
        ),
        pytest.param(
            _RECORD + "def pick():\n    return [Berth('port'), Berth('bow'), Berth(input)]\n", id="unassigned-name"
        ),
        pytest.param(
            _RECORD + "SIDE = 'bow'\n\n\ndef pick():\n    return [Berth('port'), Berth(SIDE)]\n", id="module-variable"
        ),
        pytest.param(
            "@dataclass\nclass Berth:\n    side: str = field(default_factory=input)\n\n\n" + _BUILD,
            id="default-factory",
        ),
        pytest.param(
            "class Berth(BaseModel):\n    side: str\n\n\n"
            "def pick(row):\n    return [Berth(side='port'), Berth(side='bow'), Berth(Side=row)]\n",
            id="field-not-passed",
        ),
        pytest.param(
            "class Berth(BaseModel):\n    side: str = 'port'\n\n\n"
            "def pick(row):\n    return [Berth(side='bow'), Berth(row)]\n",
            id="unknown-position",
        ),
        pytest.param(
            "class Berth(TypedDict):\n    side: str\n\n\n"
            "def pick():\n    return [Berth(side='port'), Berth(side='bow')]\n",
            id="typed-dict",
        ),
        pytest.param(_RECORD + _BUILD + "class Quay(Berth): ...\n", id="subclass"),
        pytest.param(
            _RECORD + "class Quay(Berth): ...\n\n\ndef pick():\n    return [Quay(side='port'), Quay(side='bow')]\n",
            id="inherited-field",
        ),
        pytest.param(_RECORD + _BUILD + "FACTORY: type = Berth\n", id="assigned-as-value"),
        pytest.param(
            _RECORD + _BUILD + "def turn(berth, side):\n    return berth._replace(side=side)\n", id="tuple-replace"
        ),
        pytest.param(_RECORD + _BUILD + "ADAPTER = TypeAdapter(list[Berth])\n", id="passed-as-value"),
        pytest.param(
            _RECORD + _BUILD + "def load(row):\n    return Berth.from_row(row)\n", id="alternative-constructor"
        ),
        pytest.param(_RECORD + _BUILD + _SAIL, id="assigned"),
        pytest.param(
            (_RECORD + _BUILD).replace("@dataclass", "@dataclass(slots=True, frozen=False)") + _SAIL, id="not-frozen"
        ),
        pytest.param(
            _RECORD + "    def turn(self, side):\n        return type(self)(side)\n\n\n" + _BUILD,
            id="rebuilds-its-type",
        ),
        pytest.param(
            _RECORD + "    def turn(self, side):\n        return self.__class__(side)\n\n\n" + _BUILD,
            id="rebuilds-its-class",
        ),
        pytest.param(
            _RECORD + "    @classmethod\n    def read(cls, side):\n        return cls(side)\n\n\n" + _BUILD,
            id="builds-through-cls",
        ),
        pytest.param("@register\n" + _RECORD + _BUILD, id="registering-decorator"),
        pytest.param(
            "class Place:\n    def __init_subclass__(cls):\n        PLACES.append(cls)\n\n\n"
            + _RECORD.replace("Berth:", "Berth(Place):")
            + "def pick():\n    return [Berth(side='port'), Berth(side='bow')]\n",
            id="registering-base",
        ),
        pytest.param(
            _RECORD
            + _BUILD
            + "def turn(berth, side):\n    return berth.model_copy(update={'side': side}, deep=True)\n",
            id="deep-model-copy",
        ),
        pytest.param(_RECORD + _BUILD + "@app.post('/')\ndef moor(berth: 'Berth'): ...\n", id="quoted-request-body"),
        pytest.param(
            _RECORD + _BUILD + "def moor(berth: 'Annotated[Berth, Query()]'): ...\n", id="quoted-request-parameter"
        ),
        pytest.param(
            _RECORD
            + _BUILD
            + "class Visit(BaseModel):\n    berths: list['Berth']\n\n\n"
            + "def load(text):\n    return Visit.model_validate_json(text)\n",
            id="quoted-inside-a-parsed-record",
        ),
        pytest.param(_RECORD + _BUILD + "def load(row):\n    return cast('Berth', row)\n", id="quoted-cast"),
        pytest.param(_RECORD + _BUILD + "def moor(berth: Berth = Query()): ...\n", id="request-default"),
        pytest.param(
            _RECORD + _BUILD + "def moor(berth: Berth): ...\n\n\ndef install(app):\n    app.add_api_route('/', moor)\n",
            id="route-handler",
        ),
        pytest.param(_RECORD + _BUILD + "def moor(berth: Annotated[Berth, Query()]): ...\n", id="request-parameter"),
        pytest.param(
            _RECORD + _BUILD + "def turn(berth, side):\n    return berth.model_copy(update={'side': side})\n",
            id="model-copy-of-the-field",
        ),
        pytest.param(
            _RECORD + _BUILD + "def turn(berth, row):\n    return berth.model_copy(update={**row})\n",
            id="model-copy-unpacked",
        ),
        pytest.param(
            _RECORD + _BUILD + "def turn(berth, side):\n    return dataclasses.replace(berth, side=side)\n",
            id="replaced",
        ),
        pytest.param(
            _RECORD + _BUILD + "def turn(berth, row):\n    return dataclasses.replace(berth, **row)\n",
            id="replaced-unpacked",
        ),
        pytest.param(
            _RECORD + _BUILD + "def turn(berth, row):\n    return berth.model_copy(update=row)\n", id="model-copy"
        ),
        pytest.param(_RECORD + _BUILD + "@app.post('/')\nasync def moor(berth: Berth): ...\n", id="request-body"),
        pytest.param(
            _RECORD
            + _BUILD
            + "class Visit(BaseModel):\n    berth: Berth\n\n\n"
            + "def load(text):\n    return Visit.model_validate_json(text)\n",
            id="parsed-inside-another-record",
        ),
        pytest.param(
            _RECORD + _BUILD + "type Place = Berth | None\nADAPTER = TypeAdapter(Place)\n", id="parsed-through-an-alias"
        ),
    ],
)
def test_ignores_a_field_that_is_open_or_filled_elsewhere(tmp_path: Path, body: str) -> None:
    assert _check(tmp_path, body) == []


@pytest.mark.parametrize(
    ("caller", "reported"),
    [
        pytest.param("from app.berths import Berth\n\n\ndef bow():\n    return Berth('bow')\n", ["bow"], id="word"),
        pytest.param("from app.berths import Berth\n\n\ndef bow(side):\n    return Berth(side)\n", [], id="open-text"),
        pytest.param("from app.berths import Berth as B\n\n\nload = B.from_row\n", [], id="renamed"),
        pytest.param("import app.berths\n\nload = app.berths.Berth.from_row\n", [], id="qualified"),
        pytest.param("from app.berths import Berth\nfrom os import *\n\nload = Berth.from_row\n", [], id="unreadable"),
        pytest.param("def bow(yard, side):\n    return yard.Berth(side)\n", [], id="unresolved"),
        pytest.param(
            _IMPORTS + "@dataclass\nclass Berth:\n    side: str\n\n\ndef bow(side):\n    return Berth(side)\n",
            ["port"],
            id="another-record-of-that-name",
        ),
        pytest.param("import app\n\n\ndef turn(berth, side):\n    berth.side = side\n", [], id="assigned-unnamed"),
        pytest.param(
            "import dataclasses\n\n\ndef turn(berth, side):\n    return dataclasses.replace(berth, side=side)\n",
            [],
            id="replaced-unnamed",
        ),
        pytest.param("import app\n\n\ndef turn(berth):\n    berth.side = 'bow'\n", [], id="another-word-assigned"),
        pytest.param(
            "import dataclasses\n\n\ndef turn(berth, row):\n    return dataclasses.replace(berth, side='bow', **row)\n",
            [],
            id="replaced-and-unpacked-unnamed",
        ),
        pytest.param(
            "import app\n\n\ndef install(server):\n    server.add_api_route('/', endpoint=app.pick_up)\n",
            [],
            id="routed-elsewhere",
        ),
        pytest.param("import app\n\n\ndef clear(sail):\n    sail.side = None\n", ["port"], id="cleared-unnamed"),
        pytest.param(
            "import dataclasses\n\n\ndef turn(sail, side):\n    return dataclasses.replace(sail, side=side, rig=1)\n",
            ["port"],
            id="another-record-replaced",
        ),
        pytest.param('"""Berth"""\nfrom os import *\n', ["port"], id="unreadable-mention-in-prose"),
    ],
)
def test_reads_the_other_modules(tmp_path: Path, caller: str, reported: list[str]) -> None:
    files = {"app/__init__.py": "", "app/berths.py": _IMPORTS + _RECORD + _BUILD + _PICK_UP, "app/quay.py": caller}
    messages = _findings(tmp_path, files)
    assert len(messages) == len(reported)
    assert all(word in message for word, message in zip(reported, messages, strict=True))


@pytest.mark.parametrize(
    ("name", "record"),
    [
        pytest.param("tests/test_berths.py", _RECORD, id="test"),
        pytest.param(
            "app/berths.py",
            _RECORD.replace("side: str", "side: str  # sarj-noqa: SARJ850 -- Open list."),
            id="suppressed",
        ),
    ],
)
def test_skips_tests_and_suppressed_fields(tmp_path: Path, name: str, record: str) -> None:
    assert _check(tmp_path, record + _BUILD, name) == []


def test_leaves_a_field_compared_with_the_same_words_to_sarj006(tmp_path: Path) -> None:
    path = tmp_path / "berths.py"
    path.write_text(
        _IMPORTS
        + _RECORD
        + _BUILD
        + "def left(berth: Berth) -> bool:\n    return berth.side == 'port'\n\n\n"
        + "def right(berth: Berth) -> bool:\n    return berth.side == 'starboard'\n"
    )
    assert [item.code for item in analyze([PreferLiteralRecordField.id], [path])] == ["SARJ850"]
    assert [item.code for item in analyze(["prefer-str-enum", PreferLiteralRecordField.id], [path])] == ["SARJ006"]


def test_ignores_what_tests_do_with_the_record(tmp_path: Path) -> None:
    files = {"app/__init__.py": "", "app/berths.py": _IMPORTS + _RECORD + _BUILD + _PICK_UP}
    files["tests/test_berths.py"] = (
        "from app.berths import Berth\n\n\ndef test_load():\n    Berth.from_row('bow').side = 'bow'\n    app.add_api_route('/', pick_up)\n"
    )
    assert len(_findings(tmp_path, files)) == 1
