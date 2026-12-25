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
        ("timedelta | None", "timedelta(minutes=5)", "`timedelta(0)`"),
        ("Optional[timedelta]", "DEFAULT_TIMEOUT", "`timedelta(0)`"),
    ],
)
def test_flags_optional_scalar_or_fallback(annotation: str, fallback: str, expected_falsy: str) -> None:
    source = f"""\
from datetime import timedelta
from decimal import Decimal
from typing import Annotated, Optional


def choose(value: {annotation}, default_limit: int = 5) -> object:
    return value or {fallback}
"""
    findings = _check(source)
    assert len(findings) == 1
    assert findings[0].code == "SARJ729"
    assert findings[0].severity is Severity.ERROR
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


def test_flags_init_and_post_init_self_annotations_and_chained_attrs() -> None:
    source = """\
class InnerConfig:
    timeout_s: float | None = None


class Bridge:
    def __init__(self, cfg: InnerConfig) -> None:
        self._ended_at_ms: float | None = None
        self._cfg = cfg

    def __post_init__(self) -> None:
        self._retries: int | None = None

    def submit(self, now_ms: float, default_s: float) -> float:
        ended = self._ended_at_ms or now_ms
        timeout = self._cfg.timeout_s or default_s
        retries = self._retries or 2
        return ended + timeout + retries
"""
    findings = _check(source)
    assert [f.line for f in findings] == [14, 15, 16]


def test_flags_nested_ann_assign_and_outer_closure_while_respecting_shadowing() -> None:
    source = """\
def outer(flag: bool, outer_limit: int | None, shadowed: int | None) -> int:
    if flag:
        local_delay: float | None = None
        _ = local_delay or 1.5
    try:
        retry_count: int | None = None
        _ = retry_count or 2
    except RuntimeError:
        pass

    def inner() -> int:
        shadowed = "text"
        _ = shadowed or "fallback"
        return outer_limit or 10

    return inner()
"""
    findings = _check(source)
    assert [f.line for f in findings] == [4, 7, 14]


def test_flags_same_file_inheritance_and_wrapped_receivers() -> None:
    source = """\
from typing import Annotated


class BaseConfig:
    timeout_s: float | None = None


class ChildConfig(BaseConfig):
    def effective(self, default_s: float) -> float:
        return self.timeout_s or default_s


def run(
    annotated_cfg: Annotated[ChildConfig, "dep"],
    maybe_cfg: ChildConfig | None,
    default_s: float,
) -> float:
    first = annotated_cfg.timeout_s or default_s
    second = maybe_cfg.timeout_s or default_s
    return first + second
"""
    findings = _check(source)
    assert [f.line for f in findings] == [10, 18, 19]


def test_flags_non_first_chained_or_operand_with_accurate_message() -> None:
    source = """\
class Settings:
    timeout_s: float | None = None

    def effective(self, raw: str | None) -> object:
        return raw or self.timeout_s or 5.0
"""
    findings = _check(source)
    assert len(findings) == 1
    assert findings[0].line == 5
    assert "check `self.timeout_s is None` explicitly" in findings[0].message
    assert "default if" not in findings[0].message


def test_parenthesizes_ternary_rhs_in_binary_diagnostic_message() -> None:
    source = """\
def choose(x: int | None, cond: bool, a: int, b: int) -> int:
    return x or (a if cond else b)
"""
    findings = _check(source)
    assert len(findings) == 1
    assert "use `(a if cond else b) if x is None else x`" in findings[0].message


def test_pydantic_zero_inclusive_vs_strictly_positive_scalars() -> None:
    source = """\
from pydantic import FiniteFloat, NonNegativeDecimal, NonNegativeFloat, NonNegativeInt, PositiveFloat, PositiveInt


def resolve(
    nn_int: NonNegativeInt | None,
    nn_float: NonNegativeFloat | None,
    fin_float: FiniteFloat | None,
    nn_dec: NonNegativeDecimal | None,
    pos_int: PositiveInt | None,
    pos_float: PositiveFloat | None,
) -> object:
    return (
        nn_int or 1,
        nn_float or 1.0,
        fin_float or 2.0,
        nn_dec or 1,
        pos_int or 1,
        pos_float or 1.0,
    )
"""
    findings = _check(source)
    assert [f.line for f in findings] == [13, 14, 15, 16]


def test_flags_timedelta_whose_bound_allows_zero_or_is_unknown() -> None:
    source = """\
import datetime as dt

from pydantic import BaseModel, Field


class Timeouts(BaseModel):
    connect: dt.timedelta | None = Field(default=None, ge=dt.timedelta(0))
    read: dt.timedelta | None = Field(default=None, gt=dt.timedelta(seconds=MINIMUM))
    write: dt.timedelta | None = Field(default=None, gt=dt.timedelta(days=10**12))

    def values(self, default: dt.timedelta) -> tuple[dt.timedelta, dt.timedelta, dt.timedelta]:
        return (self.connect or default, self.read or default, self.write or default)


def zero_is_not_the_fallback(wait: dt.timedelta | None) -> dt.timedelta:
    return wait or dt.timedelta(seconds=0, milliseconds=5)
"""
    findings = _check(source)
    assert [f.line for f in findings] == [12, 12, 12, 16]


def test_flags_reassignment_to_none_after_guard_and_shadowed_bool() -> None:
    source = """\
def reset_after_guard(x: int | None) -> int:
    if x is None:
        return 0
    x = None
    return x or 5


def shadowed_bool(x: int | None) -> int:
    def bool(v: int) -> int:
        return v

    return bool(x or 5)
"""
    findings = _check(source)
    assert [f.line for f in findings] == [5, 12]


def test_accepts_safe_patterns_and_exclusions(subtests: pytest.Subtests) -> None:
    for source in [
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
from datetime import timedelta


def zero_timedelta(wait: timedelta | None, delay: timedelta | None) -> tuple[timedelta, timedelta]:
    return (wait or timedelta(), delay or timedelta(seconds=0))
""",
        """\
import datetime as dt
from typing import Annotated

from annotated_types import Gt
from pydantic import BaseModel, Field


class Timeouts(BaseModel):
    connect: dt.timedelta | None = Field(default=None, gt=dt.timedelta(0))
    read: Annotated[dt.timedelta | None, Gt(dt.timedelta())] = None
    write: Annotated[dt.timedelta | None, Field(ge=dt.timedelta(milliseconds=1))] = None

    def values(self, default: dt.timedelta) -> tuple[dt.timedelta, dt.timedelta, dt.timedelta]:
        return (self.connect or default, self.read or default, self.write or default)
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
        """\
def narrowed_by_reassignment(*, flag: bool | None = None, fallback: bool = True) -> bool:
    if flag is None:
        flag = fallback
    result = flag or (fallback and True)
    return flag or fallback or result
""",
        """\
def narrowed_by_early_return(value: int | None) -> int:
    if value is None:
        return 0
    return value or 10
""",
        """\
def narrowed_in_if_body(value: int | None) -> int:
    if value is not None:
        return value or 10
    return 0
""",
        """\
def narrowed_in_else_body(value: int | None) -> int:
    if value is None:
        return 0
    else:
        return value or 10
""",
        """\
def narrowed_by_assert(value: int | None) -> int:
    assert value is not None
    return value or 10
""",
        """\
def match_guard(x: int | None, y: int | None) -> int:
    match x:
        case _ if x or y:
            return 1
        case _:
            return 0
""",
        """\
from typing import Annotated
from annotated_types import Ge, Gt
from pydantic import BaseModel, Field


class BoundsModel(BaseModel):
    count: int | None = Field(default=None, ge=1)
    ratio: Annotated[float | None, Field(gt=0)] = None
    limit: Annotated[int | None, Gt(0)] = None
    minimum: Annotated[int | None, Ge(1)] = None

    def values(self) -> tuple[int, float, int, int]:
        return (self.count or 2, self.ratio or 0.5, self.limit or 3, self.minimum or 4)
""",
    ]:
        with subtests.test(source=source):
            assert _check(source) == []


def test_skips_test_files() -> None:
    source = """\
def choose(within: float | None, default: float) -> float:
    return within or default
"""
    assert _check(source, path="tests/test_logic.py") == []
