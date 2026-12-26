from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from sarj_python_lint.autofix import fix_source


if TYPE_CHECKING:
    from collections.abc import Iterable


_RULE = "inline-single-use-local"
_MODULE = """\
import functools
import json
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import NewType
from uuid import UUID, uuid4

ItemId = NewType("ItemId", str)
WORD = re.compile("a")


@dataclass
class Draft:
    id: ItemId
    tags: list[str] = field(default_factory=list)


@dataclass
class Traced:
    id: str = field(default_factory=register)


class Store:
    name: str

    def __init__(self, sink, size: int) -> None:
        self.sink = sink
        self.size: int = size

    def save(self, *values): ...

    @property
    def lazy(self): ...


class Lazy:
    def __init__(self, sink: Store, size: int, sleep) -> None:
        self.sink: Store = sink
        self.sleep = sleep
        self.size: int = size

    @property
    def client(self): ...

    @property
    def label(self) -> str: ...

    def run(self, text: str, table: dict[str, str], folder: Path, store: Store, when: datetime, other):
        value = {value}
        return {consumer}
"""


def _fixes(value: str, consumer: str, module: str = _MODULE) -> bool:
    source = module.replace("{value}", value).replace("{consumer}", consumer)
    fixed = fix_source(Path("service.py"), source, rule_ids=[_RULE])
    if fixed == source:
        return False
    inlined = consumer.replace("value", value)
    assert fixed == source.replace(f"        value = {value}\n", "").replace(f"return {consumer}", f"return {inlined}")
    assert fix_source(Path("service.py"), fixed, rule_ids=[_RULE]) == fixed
    return True


def _check(subtests: pytest.Subtests, cases: Iterable[tuple[str, str]], *, fixable: bool) -> None:
    for value, consumer in cases:
        with subtests.test(value, consumer=consumer):
            assert _fixes(value, consumer) is fixable


def test_inlines_a_value_that_cannot_fail_behind_any_lookup(subtests: pytest.Subtests) -> None:
    _check(
        subtests,
        [
            (value, "self.client.send(value)")
            for value in (
                '{"text": text, "other": other}',
                "[text, other]",
                '{"key": [text, str(when)]}',
                'f"/items/{text}"',
                'f"/items/{other}"',
                "text.strip().lower()",
                "len(text)",
                "uuid4()",
                "datetime.now(UTC)",
                "when.isoformat()",
                "ItemId(text)",
                "Draft(ItemId(text))",
            )
        ],
        fixable=True,
    )


def test_inlines_a_value_that_runs_no_own_code_behind_a_plain_lookup(subtests: pytest.Subtests) -> None:
    _check(
        subtests,
        [
            (value, consumer)
            for value in (
                'table["a"]',
                'table.pop("a", None)',
                "json.dumps(table)",
                "int(text)",
                "UUID(text)",
                'f"{self.size:03d}"',
                "table[text[1:]]",
                "WORD.findall(text)",
                "dict.fromkeys(table)",
                "[*table]",
                "{**table}",
            )
            for consumer in ("self.sink.save(value)", "self.sleep(value)", '(folder / "a").write_text(value)')
        ],
        fixable=True,
    )


def test_keeps_a_value_that_a_property_in_the_lookup_may_change(subtests: pytest.Subtests) -> None:
    _check(
        subtests,
        [
            (value, consumer)
            for value in ('table["a"]', "json.dumps(table)", "int(text)", 'f"{self.size:03d}"', "str(self.size)")
            for consumer in (
                "self.client.send(value)",
                "store.lazy(value)",
                "store.missing(value)",
                "other.send(value)",
            )
        ],
        fixable=False,
    )


def test_keeps_a_value_that_runs_own_code_or_dies_early(subtests: pytest.Subtests) -> None:
    _check(
        subtests,
        [
            (value, "self.sink.save(value)")
            for value in (
                "self.label",
                'f"{self.label}"',
                "other.size",
                'other["a"]',
                "other.pop(text)",
                "json.dumps(other)",
                "json.dumps(table, default=other)",
                "sorted(table, key=other)",
                "str(other.name)",
                "Traced()",
                "load(text)",
                "await_(text)",
                "folder.open()",
                "[folder.open()]",
                "functools.partial(folder.open())",
                "dict.fromkeys(table, folder.open())",
                "map(other, folder.open())",
            )
        ],
        fixable=False,
    )


def test_inlines_data_from_the_standard_library_behind_parameters(subtests: pytest.Subtests) -> None:
    _check(
        subtests,
        [
            (value, "text.join(other, value)")
            for value in ("datetime.fromisoformat(text)", "zip(text, table)", "functools.partial(print, text)")
        ],
        fixable=True,
    )


@pytest.mark.parametrize(
    ("before", "after"),
    [
        pytest.param("class Lazy:", "class Lazy(Unknown):", id="unknown base"),
        pytest.param("class Lazy:", "class Lazy(Base):", id="property of a base"),
        pytest.param("    def run(", "    def __getattribute__(self, name): ...\n\n    def run(", id="intercepted"),
        pytest.param(
            "class Store:",
            "class Other(Lazy):\n    @property\n    def sink(self): ...\n\n\nclass Store:",
            id="property of a subclass",
        ),
        pytest.param("import json\n", "import json\nimport weakref\n", id="weak reference"),
    ],
)
def test_keeps_a_lookup_that_the_class_or_its_bases_may_compute(before: str, after: str) -> None:
    base = "class Base:\n    @property\n    def sink(self): ...\n\n\nItemId = "
    assert before in _MODULE
    module = _MODULE.replace(before, after, 1).replace("ItemId = ", base, 1)
    assert not _fixes("json.dumps(table)", "self.sink.save(value)", module)


def test_reads_the_fields_of_a_class_with_a_known_base() -> None:
    assert _fixes("json.dumps(table)", "self.sink.save(value)", _MODULE.replace("class Lazy:", "class Lazy(Store):"))


def test_keeps_f_strings_that_logging_or_translation_would_report(subtests: pytest.Subtests) -> None:
    _check(
        subtests,
        [('f"{text}"', consumer) for consumer in ("other.info(value)", "other.gettext(value)", "_(value)")],
        fixable=False,
    )
    assert _fixes('f"{text}"', "other.send(value)")


def test_reads_vars_of_an_object_as_harmless(subtests: pytest.Subtests) -> None:
    for more, fixable in (
        ("\n\ndef dump(item):\n    return vars(item)\n", True),
        ("\n\ndef dump(item):\n    return globals()\n", False),
        ("\n\ndef dump(item):\n    return locals()\n", False),
    ):
        with subtests.test(more):
            assert _fixes("text.strip()", "print(value)", _MODULE + more) is fixable
