from pathlib import Path

import pytest

from sarj_python_lint.rules.no_wide_interface import NoWideInterface


_ABC = "from abc import ABC, abstractmethod as abstract\n\nclass Contract(ABC):\n"
_PROTOCOL = "import typing_extensions as typing_ext\n\nclass Contract[T](typing_ext.Protocol[T]):\n"


def _methods(count: int, *, abstract: bool) -> str:
    decorator = "    @abstract\n" if abstract else ""
    prefix = "operation" if abstract else "helper"
    return "".join(f"{decorator}    def {prefix}_{index}(self) -> None: ...\n" for index in range(count))


@pytest.mark.parametrize(
    ("header", "methods", "expected_count"),
    [
        pytest.param(_ABC, _methods(13, abstract=True), 1, id="wide-abc"),
        pytest.param(_ABC, _methods(12, abstract=True), 0, id="abc-at-limit"),
        pytest.param(
            _ABC,
            _methods(11, abstract=True)
            + "    @abstract\n    def create(self) -> None: ...\n"
            + "    @abstract\n    def create_many(self) -> None: ...\n",
            0,
            id="bulk-pair-counts-once",
        ),
        pytest.param(
            _ABC, _methods(12, abstract=True) + _methods(5, abstract=False), 0, id="concrete-helpers-excluded"
        ),
        pytest.param(_PROTOCOL, _methods(13, abstract=False), 1, id="wide-generic-protocol"),
        pytest.param("class Contract:\n", _methods(13, abstract=False), 0, id="concrete-class"),
        pytest.param(
            _ABC,
            _methods(12, abstract=True) + "    @property\n    @abstract\n    def status(self) -> str: ...\n",
            0,
            id="abstract-property-excluded",
        ),
    ],
)
def test_interface_width(header: str, methods: str, expected_count: int) -> None:
    findings = NoWideInterface().check(Path("app/contract.py"), header + methods)
    assert len(findings) == expected_count
    if findings:
        assert "13 operations" in findings[0].message
