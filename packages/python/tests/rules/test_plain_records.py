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
