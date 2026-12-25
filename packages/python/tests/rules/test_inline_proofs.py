from pathlib import Path

import pytest

from sarj_python_lint.autofix import fix_source


_MODULE = """import os
import re
from dataclasses import dataclass
from typing import Literal, NamedTuple

PATTERN = re.compile("a")
LIMIT = 3

type Rows = dict[str, Rows] | list[int]

@dataclass(frozen=True)
class Reply:
    \"\"\"One reply.\"\"\"

    text: str
    parts: "tuple[int, ...]"

@dataclass
class Session:
    client: Client

def publish(*values):
    pass

def make() -> {returns}:
    pass

async def fetch() -> {returns}:
    pass

class Service:
    def check(self, *values):
        pass

    def tool(self, name) -> {returns}:
        pass

    @property
    def sender(self):
        pass

    async def run(self, source, path):
        kept = [1]
        other = source.load()
        value = {value}
        {consumer}
        publish(kept, other)
"""


def _fix(source: str) -> str:
    fixed = fix_source(Path("service.py"), source, rule_ids=["inline-single-use-local"])
    assert fix_source(Path("service.py"), fixed, rule_ids=["inline-single-use-local"]) == fixed
    return fixed


def _source(value: str, consumer: str, returns: str = "str") -> str:
    return _MODULE.format(value=value, consumer=consumer, returns=returns)


def test_inlines_values_whose_kind_the_file_declares(subtests: pytest.Subtests) -> None:
    for value, returns in [
        ("make()", "str"),
        ("make()", "dict[str, list[int]] | None"),
        ("make()", "tuple[str, ...]"),
        ("make()", "Rows"),
        ("make()", "Literal['a', 'b']"),
        ("self.tool('a')", "Rows"),
        ("await fetch()", "bytes"),
        ("max(1, LIMIT - len(source))", "str"),
        ("os.open(path, os.O_RDONLY)", "str"),
        ("source.text.split('a')[0]", "str"),
    ]:
        source = _source(value, "other_result = publish(value)", returns)
        with subtests.test(value, returns=returns):
            assert _fix(source) == source.replace(f"        value = {value}\n", "").replace(
                "publish(value)", f"publish({value})"
            )


def test_inlines_after_lookups_the_value_cannot_change(subtests: pytest.Subtests) -> None:
    for consumer in [
        "self.check('a', value)",
        "kept.append(value)",
        "publish(LIMIT, value)",
        "PATTERN.match(value)",
        "', '.join(value)",
    ]:
        source = _source("self.tool('a')", consumer)
        with subtests.test(consumer):
            assert _fix(source) == source.replace("        value = self.tool('a')\n", "").replace(
                "value)\n        publish(kept", "self.tool('a'))\n        publish(kept"
            )


def test_keeps_values_that_may_hold_a_resource(subtests: pytest.Subtests) -> None:
    for value, returns in [
        ("make()", "Session"),
        ("make()", "list[Session]"),
        ("make()", "list"),
        ("make()", "tuple | None"),
        ("make()", "dict[str, list]"),
        ("make()", "NamedTuple"),
        ("make()", "Iterator[str]"),
        ("make()", "object"),
        ("fetch()", "str"),
        ("self.tool('a')", "Session"),
        ("source.tool('a')", "str"),
        ("max(1, len(source) + source.build())", "str"),
        ("source.open(path)", "str"),
    ]:
        source = _source(value, "other_result = publish(value)", returns)
        with subtests.test(value, returns=returns):
            assert _fix(source) == source


def test_keeps_values_behind_lookups_that_may_change(subtests: pytest.Subtests) -> None:
    for consumer in ["self.sender(value)", "self.missing(value)", "other.append(value)", "source.check(value)"]:
        source = _source("self.tool('a')", consumer)
        with subtests.test(consumer):
            assert _fix(source) == source


def test_keeps_values_when_the_file_rebinds_the_earlier_name(subtests: pytest.Subtests) -> None:
    for consumer, change in [
        ("self.check('a', value)", "Service.check = print"),
        ("self.check('a', value)", "setattr(Service, 'check', print)"),
        ("publish(LIMIT, value)", "def swap():\n    global LIMIT\n    LIMIT = 4"),
        ("publish(LIMIT, value)", "LIMIT += 1"),
        ("PATTERN.match(value)", "def swap():\n    global PATTERN\n    PATTERN = None"),
        ("publish(value)", "def make():\n    return Session()"),
    ]:
        source = _source("make()" if consumer == "publish(value)" else "self.tool('a')", consumer)
        source = f"{source}\n{change}\n"
        with subtests.test(consumer, change=change):
            assert _fix(source) == source


def test_keeps_a_method_result_when_the_instance_replaces_the_method() -> None:
    source = (
        _source("self.tool('a')", "other_result = publish(value)") + "\ndef swap(service):\n    service.tool = print\n"
    )

    assert _fix(source) == source


def test_keeps_values_when_the_declared_type_may_be_something_else(subtests: pytest.Subtests) -> None:
    for returns, change in [
        ("Reply", "class Live(Reply):\n    client: Client"),
        ("Reply", "def __del__(self):\n    pass"),
        ("Reply", "class Outer:\n    class Reply:\n        client = 1"),
        ("Sequence[int]", "class Sequence[T]:\n    pass"),
        ("Mapping[str, int]", "from pool import Lease as Mapping"),
        ("Path", "from fastapi import Path"),
        ("Sample", "class BaseModel:\n    pass\n\nclass Sample(BaseModel):\n    text: str"),
        ("str", "from pool import *"),
    ]:
        source = _source("make()", "other_result = publish(value)", returns) + f"\n{change}\n"
        with subtests.test(returns, change=change):
            assert _fix(source) == source


def test_keeps_a_method_lookup_that_may_reach_another_object(subtests: pytest.Subtests) -> None:
    source = _source("self.tool('a')", "self.check('a', value)")
    for case, changed in [
        ("rebound", source.replace("        kept = [1]", "        self = source")),
        ("mixin", f"{source}\nclass Mixin:\n    @property\n    def check(self):\n        pass\n"),
        ("overridden", f"{source}\nclass Other(Service):\n    @property\n    def check(self):\n        pass\n"),
    ]:
        with subtests.test(case):
            assert _fix(changed) == changed


def test_keeps_shapes_ruff_would_ask_to_rewrite(subtests: pytest.Subtests) -> None:
    for body in [
        "for item in source:\n        value = clean(item)\n        kept.append(value)",
        "for item in source:\n        if item:\n            value = clean(item)\n            kept.append(value)",
        "for item in source:\n        value = clean(item)\n        table[item] = value",
        "value = [source, source]\n    kept.append(','.join(value))",
        "value = [source, source]\n    kept.append(1)\n    return LIMIT + value",
        "value = [source]\n    return LIMIT in value",
    ]:
        source = (
            "LIMIT = []\n\ndef clean(item) -> str:\n    pass\n\n"
            f"def run(source):\n    kept = []\n    table = {{}}\n    {body}\n    return kept, table\n"
        )
        with subtests.test(body):
            assert _fix(source) == source


def test_shared_types_are_read_once() -> None:
    aliases = "\n".join(f"type R{n} = dict[str, R{n + 1}] | list[R{n + 1}]" for n in range(60))
    source = _source("make()", "other_result = publish(value)", "R0") + f"\n{aliases}\ntype R60 = str\n"

    assert "publish(make())" in _fix(source)
