from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_unimplemented_test_double import NoUnimplementedTestDouble


def test_documented_examples() -> None:
    verify_native_rule(NoUnimplementedTestDouble, analyze)


_STUB = "    def {name}(self):\n        raise NotImplementedError\n"


@pytest.mark.parametrize(
    ("source", "count"),
    [
        ("class Fake(Store):\n" + _STUB.format(name="get") + _STUB.format(name="put"), 1),
        (
            "class Fake(Store):\n"
            + _STUB.format(name="get")
            + "    def put(self):\n        '''Unused.'''\n        raise NotImplementedError('put')\n",
            1,
        ),
        ("class Fake(Store):\n" + _STUB.format(name="get") + "    def put(self):\n        return None\n", 0),
        (
            "class Fake(Store):\n"
            + _STUB.format(name="get")
            + "    def put(self, x):\n        if x:\n            raise NotImplementedError\n",
            0,
        ),
        ("class Fake:\n" + _STUB.format(name="get") + _STUB.format(name="put"), 0),
        ("from abc import ABC\nclass Contract(ABC):\n" + _STUB.format(name="get") + _STUB.format(name="put"), 0),
        ("import typing\nclass Contract(typing.Protocol):\n" + _STUB.format(name="get") + _STUB.format(name="put"), 0),
        (
            "class NotImplementedError(Exception): ...\nclass Fake(Store):\n"
            + _STUB.format(name="get")
            + _STUB.format(name="put"),
            0,
        ),
    ],
)
def test_stubbed_doubles(source: str, count: int) -> None:
    findings = NoUnimplementedTestDouble().check(Path("tests/test_store.py"), source)
    assert [item.severity for item in findings] == [Severity.ERROR] * count


def test_skips_production_code() -> None:
    source = "class Fake(Store):\n" + _STUB.format(name="get") + _STUB.format(name="put")
    assert NoUnimplementedTestDouble().check(Path("app/store.py"), source) == []
