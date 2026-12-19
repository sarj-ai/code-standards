from pathlib import Path
from textwrap import indent

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.prefer_unique_collection_type import PreferUniqueCollectionType


_PATH = Path("tests/test_service.py")
_RAISE = "raise ValueError('duplicate')\n"


def test_documented_examples() -> None:
    verify_native_rule(PreferUniqueCollectionType, analyze)


@pytest.mark.parametrize(
    ("comparison", "branch", "message"),
    [
        ("len(set(xs)) != len(xs)", "if", "frozenset[T]"),
        ("len({*xs}) < len(xs)", "if", "frozenset[T]"),
        ("len(xs) > len({x.name for x in xs})", "if", "by `name`"),
        ("len({language for language, _ in xs}) != len(xs)", "if", "by `item[0]`"),
        ("len({record.name for [_, record] in xs}) != len(xs)", "if", "by `item[1].name`"),
        ("len(xs) != len({x for x in xs}) or unavailable()", "if", "frozenset[T]"),
        ("len(xs) == len({x.name for x in xs})", "else", "by `name`"),
    ],
)
def test_duplicate_branch(comparison: str, branch: str, message: str) -> None:
    prefix = f"def check(xs, /):\n    if {comparison}:\n"
    source = prefix + ("        return\n    else:\n" if branch == "else" else "") + indent(_RAISE, " " * 8)
    [diagnostic] = PreferUniqueCollectionType().check(_PATH, source)
    assert (diagnostic.line, diagnostic.code, diagnostic.severity) == (2, "SARJ781", Severity.ERROR)
    assert message in diagnostic.message


@pytest.mark.parametrize(
    "body",
    [
        "keys = [record.key for record in request.records]\n",
        (
            "keys: list[str] = []\nfor record in request.records:\n"
            "    if not record.active:\n        raise ValueError('inactive')\n"
            "    keys.append(record.key)\n"
        ),
    ],
)
def test_projected_local_keys_recommend_keying_the_records(body: str) -> None:
    source = "async def check(*, request):\n" + indent(
        body + "if len(set(keys)) != len(keys):\n    message = 'duplicate'\n    raise ValueError(message)\n", " " * 4
    )
    [diagnostic] = PreferUniqueCollectionType().check(_PATH, source)
    assert "by `key`" in diagnostic.message


def test_parameter_field_and_alias() -> None:
    source = (
        "class Request:\n"
        "    approvals: list[str]\n"
        "    def check(self):\n"
        "        approvals = self.approvals\n"
        "        if len(set(approvals)) != len(approvals):\n"
        "            raise ValueError('duplicate')\n"
    )
    [diagnostic] = PreferUniqueCollectionType().check(_PATH, source)
    assert "frozenset[T]" in diagnostic.message


@pytest.mark.parametrize(
    "body",
    [
        "if len(set(xs)) != len(other):\n    " + _RAISE,
        "if len(set(xs)) > len(xs):\n    " + _RAISE,
        "if len(set(xs)) == len(xs):\n    " + _RAISE,
        "if len(xs) == len(set(xs)) or disabled:\n    return\nelse:\n    " + _RAISE,
        "if len(set(xs)) != len(xs) and strict:\n    " + _RAISE,
        "if len({x.key for x in xs if x.active}) != len(xs):\n    " + _RAISE,
        "if len({x.key for x in xs for y in x.parts}) != len(xs):\n    " + _RAISE,
        "if len({y.key for x in xs}) != len(xs):\n    " + _RAISE,
        "if len({name for name, name in xs}) != len(xs):\n    " + _RAISE,
        "if len({name for name, *rest in xs}) != len(xs):\n    " + _RAISE,
        "if len({other for name, value in xs}) != len(xs):\n    " + _RAISE,
        "if len({x.key, y.key}) != len(xs):\n    " + _RAISE,
        "if len(set(xs)) != len(xs):\n    return True\n",
        "return len(set(xs)) != len(xs)\n",
        "if len(set(xs)) != len(xs):\n    " + _RAISE + "return xs\n",
        "if len(set(xs)) != len(xs):\n    " + _RAISE + "return [by_id[x] for x in xs]\n",
        "if len(set(xs)) != len(xs):\n    if strict:\n        " + _RAISE,
        "rows = list(csv.DictReader(xs))\nif len(set(rows)) != len(rows):\n    " + _RAISE,
        "xs = read_rows()\nif len(set(xs)) != len(xs):\n    " + _RAISE,
        "set = build_lookup\nif len(set(xs)) != len(xs):\n    " + _RAISE,
        "if len(set(xs)) != len(xs):  # sarj-noqa: SARJ781\n    " + _RAISE,
        "keys = []\nfor key in keys:\n    keys.append(key)\nif len(set(keys)) != len(keys):\n    " + _RAISE,
    ],
)
def test_abstains_when_duplicate_rejection_or_provenance_is_missing(body: str) -> None:
    source = "def check(xs):\n" + indent(body, " " * 4)
    assert PreferUniqueCollectionType().check(_PATH, source) == []


@pytest.mark.parametrize(
    ("imports", "hook"),
    [
        ("from pydantic import field_validator as hook", "@hook('names')"),
        ("import pydantic as pd", "@pd.model_validator(mode='after')"),
        ("from pydantic.v1 import root_validator", "@root_validator"),
    ],
)
def test_pydantic_hooks_are_excluded(imports: str, hook: str) -> None:
    source = (
        f"{imports}\nclass Model:\n    {hook}\n    def check(self, names):\n"
        "        if len(set(names)) != len(names):\n            raise ValueError('duplicate')\n"
    )
    assert PreferUniqueCollectionType().check(_PATH, source) == []


def test_other_decorator_does_not_hide_duplicate_check() -> None:
    source = (
        "from helpers import field_validator\n"
        "@field_validator('names')\n"
        "def check(names):\n"
        "    if len(set(names)) != len(names):\n"
        "        raise ValueError('duplicate')\n"
    )
    assert len(PreferUniqueCollectionType().check(_PATH, source)) == 1


def test_unique_type_needs_no_guard() -> None:
    source = (
        "from collections.abc import Mapping\n"
        "def use_unique(ids: frozenset[str], approvals: Mapping[str, object]) -> int:\n"
        "    return len(ids) + len(approvals)\n"
    )
    assert PreferUniqueCollectionType().check(_PATH, source) == []
