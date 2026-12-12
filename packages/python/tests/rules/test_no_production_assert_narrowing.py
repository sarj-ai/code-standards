from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_production_assert_narrowing import NoProductionAssertNarrowing


if TYPE_CHECKING:
    from pathlib import Path


_RULE = NoProductionAssertNarrowing.id


def _run(tmp_path: Path, source: str, *, rel: str = "app/users.py") -> list[tuple[int, str]]:
    path = tmp_path / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")
    return [(d.line, d.code) for d in analyze([_RULE], [path])]


def test_documented_examples() -> None:
    verify_native_rule(NoProductionAssertNarrowing, analyze)


@pytest.mark.parametrize(
    "source",
    [
        "def f(x: str | None) -> str:\n    assert x is not None\n    return x\n",
        "def f(x: str | None) -> str:\n    assert None is not x\n    return x\n",
        "def f(x: object) -> str:\n    assert isinstance(x, str)\n    return x\n",
        "def f(x: object) -> object:\n    assert not isinstance(x, bytes)\n    return x\n",
        "def f(x: str | None, y: int) -> str:\n    assert y > 0 and x is not None\n    return x\n",
    ],
    ids=[
        "is-not-none",
        "reversed-is-not-none",
        "isinstance-check",
        "not-isinstance-check",
        "conjunction-is-not-none",
    ],
)
def test_flags_production_assert_narrowing(tmp_path: Path, source: str) -> None:
    path = tmp_path / "app/service.py"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")
    findings = analyze([_RULE], [path])
    assert len(findings) == 1
    assert findings[0].code == "SARJ727"
    assert findings[0].severity is Severity.WARNING


@pytest.mark.parametrize(
    ("source", "rel"),
    [
        ("def f(n: int) -> int:\n    assert n > 0\n    return n\n", "app/math.py"),
        (
            "def f(x: str | None) -> str:\n    if x is None:\n        raise ValueError('missing')\n    return x\n",
            "app/users.py",
        ),
        ("def test_x(x: str | None) -> None:\n    assert x is not None\n", "tests/test_users.py"),
        ("def run(x: str | None) -> str:\n    assert x is not None\n    return x\n", "scripts/migrate.py"),
        (
            "def f(x: str | None) -> str:\n    assert x is not None  # sarj-noqa: SARJ727 -- proven externally\n    return x\n",
            "app/users.py",
        ),
    ],
    ids=[
        "value-invariant-assert",
        "explicit-raise-narrowing",
        "test-file-excluded",
        "script-path-excluded",
        "suppressed-assert",
    ],
)
def test_allows_non_narrowing_and_excluded_paths(tmp_path: Path, source: str, rel: str) -> None:
    assert _run(tmp_path, source, rel=rel) == []
