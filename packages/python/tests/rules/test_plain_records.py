from pathlib import Path
import subprocess
from typing import TYPE_CHECKING

import pytest

from sarj_python_lint.autofix import fix_source


if TYPE_CHECKING:
    from collections.abc import Mapping


_RULE = "inline-single-use-local"
_USE = """\
from pathlib import Path

from acme.rows import {names}


async def run(client: Client, path: Path, table: dict[str, int], other):
    value = {value}
    return {consumer}
"""
_ROWS = """\
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import StrEnum
from functools import cached_property
from typing import NewType

from pydantic import BaseModel, ConfigDict

RowId = NewType("RowId", str)
type Json = dict[str, Json] | list[Json] | str | None


class Kind(StrEnum):
    A = "a"


class Base(BaseModel):
    model_config = ConfigDict(frozen=True)


class Row(Base):
    id: RowId
    kind: Kind

    @property
    def label(self) -> str:
        return self.id


@dataclass(frozen=True, slots=True)
class Refusal:
    extra: Json = field(default_factory=dict)


@dataclass
class Holder:
    client: Client


@dataclass
class Opened:
    name: str

    def __post_init__(self) -> None:
        self.file = open(self.name)


@dataclass
class Later:
    name: str

    def start(self) -> None:
        self.file = open(self.name)


@dataclass
class Cached:
    name: str

    @cached_property
    def file(self): ...


class Client(ABC):
    @abstractmethod
    async def rows(self) -> list[Row] | Refusal: ...

    async def holders(self) -> list[Holder]: ...

    def send(self, *values) -> int: ...

    @property
    def late(self): ...


def make() -> {returns}: ...


@cached
def wrapped() -> str: ...


def use(*values): ...
"""


def _checkout(root: Path, files: Mapping[str, str]) -> None:
    for name, source in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    subprocess.run(["git", "-C", str(root), "add", "."], check=True)


def _is_inlined(
    root: Path, value: str, *, returns: str = "str", consumer: str = "use(value, other)", more: str = ""
) -> bool:
    source = _USE.format(names="Client, make, use, wrapped", value=value, consumer=consumer)
    _checkout(root, {"acme/rows.py": _ROWS.replace("{returns}", returns) + more, "acme/run.py": source})
    fixed = fix_source(root / "acme/run.py", source, rule_ids=[_RULE])
    if fixed == source:
        return False
    assert fixed == source.replace(f"    value = {value}\n", "").replace("value", value)
    return True


def test_inlines_plain_records_from_another_file(tmp_path: Path, subtests: pytest.Subtests) -> None:
    for returns in (
        "str",
        "RowId",
        "Row",
        "Kind",
        "Json",
        "Refusal",
        "tuple[Row, ...] | None",
        "dict[RowId, list[Row]]",
    ):
        with subtests.test(returns):
            assert _is_inlined(tmp_path, "make()", returns=returns)
    for value in ("await client.rows()", "path.resolve().parents[1]"):
        with subtests.test(value):
            assert _is_inlined(tmp_path, value)


def test_keeps_records_that_may_hold_a_resource(tmp_path: Path, subtests: pytest.Subtests) -> None:
    for returns in ("Holder", "Opened", "Later", "Cached", "Client", "object", "Iterator[str]", "list[Holder]"):
        with subtests.test(returns):
            assert not _is_inlined(tmp_path, "make()", returns=returns)
    for value in ("await client.holders()", "client.rows()", "wrapped()", "other.rows()", "path.open()"):
        with subtests.test(value):
            assert not _is_inlined(tmp_path, value)


def test_inlines_behind_a_method_the_type_declares(tmp_path: Path, subtests: pytest.Subtests) -> None:
    for consumer, fixable in (
        ("client.send(value)", True),
        ("table.get(value)", True),
        ("path.joinpath(value)", True),
        ("client.late(value)", False),
        ("client.missing(value)", False),
        ("other.send(value)", False),
    ):
        with subtests.test(consumer):
            assert _is_inlined(tmp_path, "make()", consumer=consumer) is fixable


def test_keeps_records_that_their_file_extends(tmp_path: Path, subtests: pytest.Subtests) -> None:
    for more, fixable in (
        ("\n\nclass Other(BaseModel):\n    client: Client\n", True),
        ("\n\nclass Wide(Row):\n    client: Client\n", False),
        ("\n\nclass Outer:\n    class Row:\n        pass\n", False),
        ("\n\nclass Freed:\n    def __del__(self) -> None: ...\n", False),
    ):
        with subtests.test(more):
            assert _is_inlined(tmp_path, "make()", returns="Row", more=more) is fixable


def test_keeps_a_method_that_may_be_replaced(tmp_path: Path, subtests: pytest.Subtests) -> None:
    for more, fixable in (
        ("\n\nclass Fake(Client):\n    async def rows(self) -> list[Row] | Refusal: ...\n", True),
        ("\n\nclass Fake(Client):\n    @property\n    def rows(self): ...\n", False),
        ("\n\ndef patch(client, rows):\n    client.rows = rows\n", False),
    ):
        with subtests.test(more):
            assert _is_inlined(tmp_path, "await client.rows()", more=more) is fixable


def test_judges_recursive_records_alike_in_any_order(tmp_path: Path) -> None:
    rows = "from dataclasses import dataclass\n\n\n@dataclass\nclass A:\n    b: 'B | None'\n    file: Handle\n\n\n"
    rows += "@dataclass\nclass B:\n    a: A | None\n\n\ndef make_a() -> A: ...\n\n\ndef make_b() -> B: ...\n"
    function = "\n\ndef get_{0}(use, other):\n    value = make_{0}()\n    return print(other, use(value))\n"
    source = "".join(("from acme.rows import make_a, make_b\n", function.format("a"), function.format("b")))
    _checkout(tmp_path, {"acme/rows.py": rows, "acme/run.py": source})
    assert fix_source(tmp_path / "acme/run.py", source, rule_ids=[_RULE]) == source


def test_keeps_a_lookup_that_another_file_may_reassign(tmp_path: Path, subtests: pytest.Subtests) -> None:
    state = "handler = None\n\n\nclass Registry:\n    hook = None\n\n    @staticmethod\n    def send(value): ...\n\n\n"
    state += "def keep(value): ...\n\n\ndef load() -> str:\n    global handler\n    handler = print\n"
    for callee, more, fixable in (
        ("state.handler", "", False),
        ("Registry.hook", "", False),
        ("Registry.send", "    Registry.send = print\n", False),
        ("state.keep", "", True),
        ("state.keep", "\n\nglobals()['keep'] = print\n", False),
        ("Registry.send", "", True),
    ):
        source = "import acme.state as state\nfrom acme.state import Registry, load\n\n\n"
        source += f"def run():\n    value = load()\n    return {callee}(value)\n"
        fixed = source.replace("    value = load()\n", "").replace("(value)", "(load())")
        _checkout(tmp_path, {"acme/state.py": state + more, "acme/run.py": source})
        with subtests.test(callee, more=more):
            assert fix_source(tmp_path / "acme/run.py", source, rule_ids=[_RULE]) == (fixed if fixable else source)


def _is_record_inlined(root: Path, record: str, more: str, caller: str) -> bool:
    head = "import enum\nimport typing\nfrom dataclasses import dataclass\nfrom typing import ClassVar, NewType\n\n"
    head += "from pydantic import BaseModel, ConfigDict\n\n"
    rows = f"{head}\n{record}\n\n\ndef make() -> R:\n    return R()\n{more}"
    source = f"from acme.rows import R, make, use\n{caller}\n\ndef run(other):\n    value = make()\n    return use(value, other)\n"
    _checkout(root, {"acme/rows.py": rows, "acme/run.py": source})
    fixed = source.replace("    value = make()\n", "").replace("use(value", "use(make()")
    result = fix_source(root / "acme/run.py", source, rule_ids=[_RULE])
    assert result in {source, fixed}
    return result == fixed


def test_reads_every_part_of_a_record(tmp_path: Path, subtests: pytest.Subtests) -> None:
    plain = "class R(BaseModel):\n    a: int"
    config = "class R(BaseModel):\n    model_config{0} = {1}\n    a: int"
    shared = "SHARED = ConfigDict(extra='{0}')\n\n\n" + config.format("", "SHARED")
    for case, record, more, caller, fixable in (
        ("plain", plain, "", "", True),
        ("closed", config.format("", "ConfigDict(extra='forbid')"), "", "", True),
        ("closed by a constant", shared.format("forbid"), "", "", True),
        ("open", config.format("", "ConfigDict(extra='allow')"), "", "", False),
        ("open and declared", config.format(": ClassVar[ConfigDict]", "ConfigDict(extra='allow')"), "", "", False),
        ("open by a constant", shared.format("allow"), "", "", False),
        ("class keyword", "class R(BaseModel, extra='allow'):\n    a: int", "", "", False),
        ("decorator", "def wrap(c): ...\n\n\n@wrap\nclass R(BaseModel):\n    a: int", "", "", False),
        ("two bases", "class B:\n    pass\n\n\nclass R(BaseModel, B):\n    a: int", "", "", False),
        ("parent", "class B(BaseModel):\n    c: Handle\n\n\nclass R(B):\n    a: int", "", "", False),
        ("enum", "class R(enum.Enum):\n    A = 1", "", "", True),
        ("enum with a hook", "class R(enum.Enum):\n    A = 1\n\n    def __del__(self): ...", "", "", False),
        ("new type", "R = NewType('R', Handle)", "", "", False),
        (
            "hidden write",
            f"{plain}\n\n    def b(self):\n        object.__setattr__(self, 'c', open('x'))",
            "",
            "",
            False,
        ),
        ("write to an item", plain, "\n\ndef more(rows):\n    rows[0].file = open('x')\n", "", False),
        ("write in the maker", plain, "\n\ndef more(row):\n    row.file = open('x')\n", "", False),
        ("weak reference", plain, "\n\nimport weakref\n", "", False),
        ("extended by the caller", plain, "", "\n\nclass S(R):\n    file: Handle\n", False),
    ):
        with subtests.test(case):
            assert _is_record_inlined(tmp_path, record, more, caller) is fixable


def test_keeps_a_record_that_the_file_of_the_maker_extends(tmp_path: Path) -> None:
    source = "from acme.make import make, use\n\n\ndef run(other):\n    value = make()\n    return use(value, other)\n"
    make = "from acme.row import Row\n\n{0}\n\ndef make() -> Row: ...\n"
    row = "from pydantic import BaseModel\n\n\nclass Row(BaseModel):\n    a: int\n"
    for extended, fixable in (("", True), ("\nclass Open(Row):\n    file: Handle\n", False)):
        _checkout(tmp_path, {"acme/row.py": row, "acme/make.py": make.format(extended), "acme/run.py": source})
        assert (fix_source(tmp_path / "acme/run.py", source, rule_ids=[_RULE]) != source) is fixable


def test_keeps_a_lookup_that_the_called_file_or_a_base_changes(tmp_path: Path, subtests: pytest.Subtests) -> None:
    load = "def load() -> str:\n    {0}\n    return 'x'\n"
    base = "class Base:\n    {0}\n\n\nclass Other:\n    pass\n"
    hook = "def hook(self, value): ..."
    static = f"@staticmethod\n    {hook}"
    for case, member, bases, body, write, callee, fixable in (
        ("own method", "pass", "", hook, "pass", "client.hook", True),
        ("method set by the call", "pass", "", hook, "client.hook = print", "client.hook", False),
        ("method set by name", "pass", "", hook, "setattr(client, 'hook', print)", "client.hook", False),
        (
            "intercepted",
            "pass",
            "",
            f"{hook}\n\n    def __getattribute__(self, name): ...",
            "pass",
            "client.hook",
            False,
        ),
        ("static method", "pass", "", static, "pass", "Client.hook", True),
        ("inherited", static, "(Base)", "pass", "pass", "Client.hook", True),
        ("inherited value", "hook = None", "(Base)", "pass", "pass", "Client.hook", False),
        ("two bases", static, "(Base, Other)", "pass", "pass", "Client.hook", False),
        ("base behind a module", static, "(base.Base)", "pass", "pass", "Client.hook", False),
        ("computed", "pass", "", f"@classproperty\n    {hook}", "pass", "Client.hook", False),
        ("metaclass", "pass", "(metaclass=Meta)", static, "pass", "Client.hook", False),
        ("base by another name", "hook = None\n\n\nAlias = Base", "(Alias)", "pass", "pass", "Client.hook", False),
        ("written to the instance", "pass", "", hook, "client.__dict__['hook'] = print", "client.hook", False),
    ):
        source = "from acme.client import Client\nfrom acme.load import load\n\n\n"
        source += f"def run(client: Client):\n    value = load()\n    return {callee}(value)\n"
        client = f"import acme.base as base\nfrom acme.base import Alias, Base, Other\n\n\nclass Client{bases}:\n    {body}\n"
        _checkout(
            tmp_path,
            {
                "acme/base.py": base.format(member),
                "acme/client.py": client,
                "acme/load.py": load.format(write),
                "acme/run.py": source,
            },
        )
        with subtests.test(case):
            assert (fix_source(tmp_path / "acme/run.py", source, rule_ids=[_RULE]) != source) is fixable


def test_keeps_a_lookup_through_a_package_that_a_dotted_import_names(tmp_path: Path) -> None:
    source = (
        "import acme.state\nfrom acme import load\n\n\ndef run():\n    value = load()\n    return acme.handler(value)\n"
    )
    package = "handler = None\n\n\ndef load() -> str: ...\n"
    files = {"acme/__init__.py": package, "acme/state.py": "def handler(value): ...\n", "main.py": source}
    _checkout(tmp_path, files)
    assert fix_source(tmp_path / "main.py", source, rule_ids=[_RULE]) == source
