from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rules.no_guarded_flag_pair import NoGuardedFlagPair


_HEADER = """\
from dataclasses import dataclass
from typing import Self

from pydantic import BaseModel, model_validator

"""


def _check(body: str, path: str = "app/shipping.py") -> list[str]:
    return [item.message for item in NoGuardedFlagPair().check(Path(path), _HEADER + body)]


def test_documented_examples() -> None:
    assert verify_native_rule(NoGuardedFlagPair, analyze) == 3


@pytest.mark.parametrize(
    ("body", "count"),
    [
        pytest.param(
            "class Parcel(BaseModel):\n"
            "    dispatch_started: bool = False\n"
            "    dispatch_pending: bool = False\n"
            "    @model_validator(mode='after')\n"
            "    def check(self) -> Self:\n"
            "        if self.dispatch_pending and not self.dispatch_started:\n"
            "            raise ValueError('pending requires started')\n"
            "        return self\n",
            1,
            id="pending-requires-started",
        ),
        pytest.param(
            "class Courier(BaseModel):\n"
            "    signs: bool = False\n"
            "    vetted: bool = False\n"
            "    @model_validator(mode='after')\n"
            "    def check(self) -> Self:\n"
            "        if self.signs and not self.vetted:\n"
            "            msg = 'only a vetted courier signs'\n"
            "            raise ValueError(msg)\n"
            "        return self\n",
            1,
            id="capability-implies-other",
        ),
        pytest.param(
            "@dataclass\n"
            "class Route:\n"
            "    open: bool = False\n"
            "    sealed: bool = False\n"
            "    def __post_init__(self) -> None:\n"
            "        if self.open and self.sealed:\n"
            "            raise ValueError('open and sealed')\n",
            1,
            id="mutually-exclusive-dataclass",
        ),
        pytest.param(
            "class Gate:\n"
            "    def __init__(self) -> None:\n"
            "        self._armed = False\n"
            "        self._fired = False\n"
            "    def fire(self) -> None:\n"
            "        self._fired = True\n"
            "    def check(self) -> None:\n"
            "        if self._fired and not self._armed:\n"
            "            raise RuntimeError('fired before armed')\n",
            1,
            id="init-flags",
        ),
        pytest.param(
            "class Parcel(BaseModel):\n"
            "    dispatch_started: bool = False\n"
            "    dispatch_pending: bool = False\n"
            "    def check(self) -> None:\n"
            "        if self.dispatch_pending and not self.dispatch_started:\n"
            "            raise ValueError('a')\n"
            "    def again(self) -> None:\n"
            "        if not self.dispatch_started and self.dispatch_pending:\n"
            "            raise ValueError('b')\n",
            1,
            id="one-finding-per-pair",
        ),
    ],
)
def test_reports_guarded_flag_pairs(body: str, count: int) -> None:
    assert len(_check(body)) == count


@pytest.mark.parametrize(
    "body",
    [
        pytest.param(
            "@dataclass\nclass Ledger:\n    room_created: bool = False\n    rule_created: bool = False\n"
            "    def cleanup(self) -> None:\n"
            "        if self.room_created:\n"
            "            raise RuntimeError('room')\n",
            id="independent-flags",
        ),
        pytest.param(
            "class Webhook(BaseModel):\n    enabled: bool = False\n    url: str | None = None\n"
            "    @model_validator(mode='after')\n    def check(self) -> Self:\n"
            "        if self.enabled and self.url is None:\n            raise ValueError('url')\n        return self\n",
            id="flag-and-nullable",
        ),
        pytest.param(
            "class Parcel(BaseModel):\n    a: bool = False\n    b: bool = False\n    c: bool = False\n"
            "    def check(self) -> None:\n"
            "        if self.a and self.b and not self.c:\n            raise ValueError('abc')\n",
            id="three-term-chain",
        ),
        pytest.param(
            "class Parcel(BaseModel):\n    started: bool = False\n    pending: bool = False\n"
            "    @property\n    def passed(self) -> bool:\n"
            "        if self.pending and not self.started:\n            return False\n        return True\n",
            id="returns-not-raises",
        ),
        pytest.param(
            "class Parcel(BaseModel):\n    started: bool = False\n    count: int = 0\n"
            "    def check(self, pending: bool) -> None:\n"
            "        if pending and not self.started:\n            raise ValueError('x')\n",
            id="parameter-not-field",
        ),
        pytest.param(
            "class Parcel(BaseModel):\n    started: bool = False\n    pending: bool = False\n"
            "    def check(self, other: 'Parcel') -> None:\n"
            "        if other.pending and not other.started:\n            raise ValueError('x')\n",
            id="other-receiver",
        ),
    ],
)
def test_ignores_other_shapes(body: str) -> None:
    assert _check(body) == []


def test_skips_tests() -> None:
    body = (
        "class Parcel(BaseModel):\n    started: bool = False\n    pending: bool = False\n"
        "    def check(self) -> None:\n        if self.pending and not self.started:\n            raise ValueError('x')\n"
    )
    assert _check(body, "tests/test_parcel.py") == []
