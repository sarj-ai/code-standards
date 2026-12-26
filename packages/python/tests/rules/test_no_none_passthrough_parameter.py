from pathlib import Path

import pytest

from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_none_passthrough_parameter import NoNonePassthroughParameter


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
        ("def f(x: int | None):\n    global y\n    n: int = 1\n    if x is None:\n        return\n    y = x + n\n", 1),
        ("def f(x: int | None):\n    if x is None:\n        return\n    def g():\n        yield x\n    use(g())\n", 1),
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
        ("        await self._apply(config)\n", "        count = 0\n        if config is None:\n", Severity.WARNING),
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


def test_skips_prior_work_and_rebinding(subtests: pytest.Subtests) -> None:
    for prefix in (
        "history.append(value)",
        "prior = record(value)",
        "history.last = None",
        "history[0] = None",
        "value = None",
        "value: int | None = 0",
        "value, prior = prior, value",
        "global seen\n    seen = True",
    ):
        with subtests.test(prefix=prefix):
            source = (
                "def save(value: int | None, prior: int, history: History) -> None:\n"
                f"    {prefix}\n"
                "    if value is None:\n        return\n"
                "    history.add(value)\n"
            )
            assert NoNonePassthroughParameter().check(Path("app/helpers.py"), source) == []


@pytest.mark.parametrize(
    ("prefix", "operation"),
    [("", "yield value"), ("", "yield from (value,)"), ("async ", "yield value")],
)
def test_skips_empty_generator_result(prefix: str, operation: str) -> None:
    source = f"{prefix}def values(value: int | None):\n    if value is None:\n        return\n    {operation}\n"
    assert NoNonePassthroughParameter().check(Path("app/helpers.py"), source) == []


@pytest.mark.parametrize(
    ("imports", "decorator", "count"),
    [
        ("from typing import override", "override", 0),
        ("from typing_extensions import override as inherited", "inherited", 0),
        ("import typing as t", "t.override", 0),
        ("from unrelated import override", "override", 1),
        ("import unrelated as t", "t.override", 1),
    ],
)
def test_override_uses_the_decorators_own_scope(imports: str, decorator: str, count: int) -> None:
    source = (
        f"{imports}\n"
        "def helper(override: str) -> str:\n    return override.strip()\n"
        "class Recorder(Base):\n"
        "    @classmethod\n"
        f"    @{decorator}\n"
        "    def save(cls, value: int | None) -> None:\n"
        "        if value is None:\n            return\n"
        "        cls.record(value)\n"
    )
    assert len(NoNonePassthroughParameter().check(Path("app/helpers.py"), source)) == count


@pytest.mark.parametrize(
    ("imports", "decorator", "count"),
    [
        ("from typing import overload", "overload", 1),
        ("import typing_extensions as t", "t.overload", 1),
        ("from unrelated import overload", "overload", 2),
    ],
)
def test_overloads_apply_only_in_the_same_scope(imports: str, decorator: str, count: int) -> None:
    source = (
        f"{imports}\n"
        f"@{decorator}\ndef magnitude(value: int) -> int: ...\n"
        f"@{decorator}\ndef magnitude(value: None) -> None: ...\n"
        "def magnitude(value: int | None) -> int | None:\n"
        "    if value is None:\n        return None\n"
        "    return abs(value)\n"
        "class Other:\n"
        "    def magnitude(self, value: int | None) -> int | None:\n"
        "        if value is None:\n            return None\n"
        "        return abs(value)\n"
    )
    diagnostics = NoNonePassthroughParameter().check(Path("app/helpers.py"), source)
    assert len(diagnostics) == count
    assert diagnostics[-1].line == 12


def test_alternate_branch_does_not_implement_the_overloads() -> None:
    source = (
        "import sys\nfrom typing import overload\n"
        "if sys.platform == 'darwin':\n"
        "    @overload\n    def send(x: int) -> int: ...\n"
        "    @overload\n    def send(x: None) -> None: ...\n"
        "    def send(x: int | None) -> int | None:\n"
        "        if x is None:\n            return None\n"
        "        return abs(x)\n"
        "else:\n"
        "    def send(x: int | None) -> None:\n"
        "        if x is None:\n            return\n"
        "        record(x)\n"
    )
    [diagnostic] = NoNonePassthroughParameter().check(Path("app/helpers.py"), source)
    assert diagnostic.line == 14
