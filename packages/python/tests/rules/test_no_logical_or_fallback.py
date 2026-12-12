from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_logical_or_fallback import NoLogicalOrFallback


def _check(source: str, path: str = "app/logic.py"):
    return NoLogicalOrFallback().check(Path(path), source)


def test_documented_examples() -> None:
    verify_native_rule(NoLogicalOrFallback, analyze)


@pytest.mark.parametrize(
    ("annotation", "fallback", "expected_falsy"),
    [
        ("int | None", "10", "`0`"),
        ("Optional[int]", "default_limit", "`0`"),
        ("float | None", "5.0", "`0.0`"),
        ("Decimal | None", "Decimal('1.0')", "`Decimal(0)`"),
        ("bool | None", "True", "`False`"),
        ("Annotated[int | None, 'ms']", "100", "`0`"),
    ],
)
def test_flags_optional_scalar_or_fallback(annotation: str, fallback: str, expected_falsy: str) -> None:
    source = f"""\
from decimal import Decimal
from typing import Annotated, Optional


def choose(value: {annotation}, default_limit: int = 5) -> object:
    return value or {fallback}
"""
    findings = _check(source)
    assert len(findings) == 1
    assert findings[0].code == "SARJ729"
    assert findings[0].severity is Severity.WARNING
    assert expected_falsy in findings[0].message


def test_flags_annotated_local_and_class_attributes() -> None:
    source = """\
class Config:
    timeout_s: float | None = None

    def effective(self, default_s: float) -> float:
        return self.timeout_s or default_s


def use_config(cfg: Config, default_s: float) -> float:
    override: int | None = None
    retries = override or 3
    return (cfg.timeout_s or default_s) + retries
"""
    findings = _check(source)
    assert len(findings) == 3
    assert [f.line for f in findings] == [5, 10, 11]


@pytest.mark.parametrize(
    "source",
    [
        """\
def choose(value: int | None) -> int:
    return 10 if value is None else value
""",
        """\
def zero_fallback(value: int | None, rate: float | None, flag: bool | None) -> tuple[int, float, bool]:
    return (value or 0, rate or 0.0, flag or False)
""",
        """\
from decimal import Decimal


def zero_decimal(amount: Decimal | None) -> Decimal:
    return amount or Decimal("0")
""",
        """\
def predicate_contexts(a: int | None, b: int | None) -> bool:
    if a or b:
        assert a or b
        return bool(a or b)
    items = [x for x in (1, 2) if a or b]
    return bool(items)
""",
        """\
def non_scalar_optionals(name: str | None, mapping: dict[str, int] | None, items: list[float] | None) -> object:
    return (name or "anon", mapping or {}, items or [])
""",
        """\
def bool_return_disjunction(cached: bool | None, flag: bool, other: bool) -> bool:
    return cached or (flag and other)
""",
        """\
def suppressed(within: float | None, default: float) -> float:
    return within or default  # sarj-noqa: SARJ729 -- zero means inherit default
""",
        "# @generated\ndef f(x: int | None) -> int:\n    return x or 1\n",
        "def broken(:\n",
    ],
)
def test_accepts_safe_patterns_and_exclusions(source: str) -> None:
    assert _check(source) == []


def test_skips_test_files() -> None:
    source = """\
def choose(within: float | None, default: float) -> float:
    return within or default
"""
    assert _check(source, path="tests/test_logic.py") == []
