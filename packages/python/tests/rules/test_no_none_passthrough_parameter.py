from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_none_passthrough_parameter import NoNonePassthroughParameter


def test_documented_examples() -> None:
    verify_native_rule(NoNonePassthroughParameter, analyze)


@pytest.mark.parametrize(
    ("source", "count"),
    [
        ("def f(x: int | None) -> int | None:\n    if x is None:\n        return None\n    return x + 1\n", 1),
        ("def f(x: None | str) -> None:\n    '''Doc.'''\n    if not x:\n        return\n    print(x)\n", 1),
        ("from typing import Optional\ndef f(x: Optional[int]) -> None:\n    if x is None:\n        return\n", 1),
        ("def f(*, x: int | None) -> None:\n    a = 1\n    b = 2\n    if x is None:\n        return\n", 1),
        ("def f(x: int | None) -> None:\n    a = 1\n    b = 2\n    c = 3\n    if x is None:\n        return\n", 0),
        ("def f(x: int | None) -> int:\n    if x is None:\n        return 0\n    return x\n", 0),
        ("def f(x: int | None) -> None:\n    if x is None:\n        return\n    else:\n        print(x)\n", 0),
        ("def f(x: int | None) -> None:\n    if x is None:\n        print(x)\n        return\n", 0),
        ("def f(x: int) -> None:\n    if x is None:\n        return\n", 0),
        ("def f(x: int | str | None) -> None:\n    if x is None:\n        return\n", 1),
    ],
)
def test_passthrough_guards(source: str, count: int) -> None:
    assert len(NoNonePassthroughParameter().check(Path("app/helpers.py"), source)) == count


def test_skips_pydantic_validators() -> None:
    source = (
        "from pydantic import BaseModel, field_validator\nclass M(BaseModel):\n    title: str | None\n"
        "    @field_validator('title', mode='before')\n    @classmethod\n"
        "    def strip(cls, v: str | None) -> str | None:\n        if v is None:\n            return None\n        return v.strip()\n"
    )
    assert NoNonePassthroughParameter().check(Path("app/models.py"), source) == []


def test_skips_tests_and_names_the_inner_type() -> None:
    source = "def f(x: int | None) -> None:\n    if x is None:\n        return\n"
    assert NoNonePassthroughParameter().check(Path("tests/test_helpers.py"), source) == []
    [diagnostic] = NoNonePassthroughParameter().check(Path("app/helpers.py"), source)
    assert diagnostic.severity is Severity.WARNING
    assert "type `x` as `int`" in diagnostic.message


@pytest.mark.parametrize(
    ("caller", "guard", "severity"),
    [
        ("        await self._apply(config)\n", "        if config is None:\n", Severity.ERROR),
        (
            "        async def save() -> None:\n            await self._apply(config)\n        await save()\n",
            "        if config is None:\n",
            Severity.ERROR,
        ),
        ("        await self._apply(config)\n", "        if not config:\n", Severity.WARNING),
        ("        await self._apply(config)\n", "        prepare()\n        if config is None:\n", Severity.WARNING),
        ("        await self._apply(load())\n", "        if config is None:\n", Severity.WARNING),
        ("        await self._apply(config=config)\n", "        if config is None:\n", Severity.WARNING),
        ("        return await self._apply(config)\n", "        if config is None:\n", Severity.WARNING),
        (
            "        register(self._apply)\n        await self._apply(config)\n",
            "        if config is None:\n",
            Severity.WARNING,
        ),
        (
            "        async def save(self: Other) -> None:\n            await self._apply(config)\n",
            "        if config is None:\n",
            Severity.WARNING,
        ),
    ],
)
def test_only_direct_standalone_awaits_raise_severity(caller: str, guard: str, severity: Severity) -> None:
    source = (
        "class Owner:\n"
        "    async def update(self, config: Config | None) -> None:\n"
        f"{caller}"
        "    async def _apply(self, config: Config | None) -> None:\n"
        f"{guard}"
        "            return\n"
        "        config.update()\n"
    )
    [diagnostic] = NoNonePassthroughParameter().check(Path("app/helpers.py"), source)
    assert diagnostic.severity is severity
