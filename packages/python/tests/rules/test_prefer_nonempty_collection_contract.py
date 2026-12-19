from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.prefer_nonempty_collection_contract import PreferNonemptyCollectionContract


if TYPE_CHECKING:
    from pathlib import Path


_RULE = PreferNonemptyCollectionContract.id


def _run(tmp_path: Path, source: str, *, rel: str = "app/batch.py") -> list[tuple[int, str]]:
    path = tmp_path / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")
    return [(d.line, d.code) for d in analyze([_RULE], [path])]


def test_documented_examples() -> None:
    verify_native_rule(PreferNonemptyCollectionContract, analyze)


@pytest.mark.parametrize(
    "source",
    [
        "def head(items: list[str]) -> str:\n    return items[0]\n",
        "from collections.abc import Sequence\n\ndef tail(items: Sequence[int]) -> int:\n    return items[-1]\n",
        "def head_var_tuple(items: tuple[str, ...]) -> str:\n    return items[0]\n",
        (
            "from collections.abc import Sequence\n\n"
            "def process(items: Sequence[str]) -> str:\n"
            "    if not items:\n"
            "        raise ValueError('empty')\n"
            "    return items[0]\n"
        ),
        (
            "def summarize(values: list[int]) -> int:\n"
            "    if len(values) == 0:\n"
            "        raise ValueError('empty')\n"
            "    return values[-1]\n"
        ),
        (
            "ZERO = 0\n\n"
            "def head_zero_const(items: list[str]) -> str:\n"
            "    if len(items) < ZERO:\n"
            "        return ''\n"
            "    return items[0]\n"
        ),
        (
            "def head_runtime_threshold(items: list[str], threshold: int) -> str:\n"
            "    if len(items) < threshold:\n"
            "        return ''\n"
            "    return items[0]\n"
        ),
    ],
    ids=[
        "unguarded-list-head",
        "unguarded-sequence-tail",
        "unguarded-variadic-tuple",
        "entry-if-not-raise",
        "entry-len-zero-raise",
        "len-less-than-zero-constant",
        "len-less-than-runtime-param",
    ],
)
def test_flags_unguarded_index_and_entry_raise(tmp_path: Path, source: str) -> None:
    path = tmp_path / "app/batch.py"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")
    findings = analyze([_RULE], [path])
    assert len(findings) == 1
    assert findings[0].code == "SARJ726"
    assert findings[0].severity is Severity.WARNING


@pytest.mark.parametrize(
    "source",
    [
        "def head(items: list[str]) -> str | None:\n    if not items:\n        return None\n    return items[0]\n",
        "def head(items: list[str]) -> str | None:\n    return items[0] if items else None\n",
        "def check(items: list[str]) -> bool:\n    return bool(items) and items[-1] == 'ok'\n",
        "def pair_first(pair: tuple[str, int]) -> str:\n    return pair[0]\n",
        "def decrement(budget: list[int]) -> int:\n    budget[0] -= 1\n    return budget[0]\n",
        "def safe(items: list[str]) -> str:\n    try:\n        return items[0]\n    except IndexError:\n        return ''\n",
        (
            "from typing import Annotated\nfrom pydantic import Field\n\n"
            "def first(items: Annotated[list[str], Field(min_length=1)]) -> str:\n"
            "    return items[0]\n"
        ),
        (
            "def parse_items(items: list[str]) -> tuple[str, ...]:\n"
            "    if not items:\n"
            "        raise ValueError('empty')\n"
            "    return tuple(items)\n"
        ),
        ("def checked_len(items: list[str]) -> str:\n    if len(items) < 2:\n        return ''\n    return items[0]\n"),
        (
            "_MIN_ITEMS = 2\n\n"
            "def checked_named_const(items: list[str]) -> str:\n"
            "    if len(items) < _MIN_ITEMS:\n"
            "        return ''\n"
            "    return items[0]\n"
        ),
        (
            "EXPECTED_LEN = 2\n\n"
            "def checked_or_not_equal_const(items: list[str], flag: bool) -> str:\n"
            "    if flag:\n"
            "        if len(items) != EXPECTED_LEN or not flag:\n"
            "            raise ValueError('bad')\n"
            "        return items[0]\n"
            "    return ''\n"
        ),
        (
            "def checked_literal_tuple_len(items: list[str]) -> str:\n"
            "    if len(items) != len(('start', 'end')):\n"
            "        return ''\n"
            "    return items[0]\n"
        ),
    ],
    ids=[
        "early-return-guard",
        "ternary-guard",
        "bool-and-guard",
        "fixed-length-tuple",
        "mutable-single-cell",
        "index-error-handler",
        "annotated-min-length",
        "boundary-parser-exempt",
        "len-less-than-two-guard",
        "len-less-than-named-constant-guard",
        "len-not-equal-named-constant-or-guard",
        "len-not-equal-literal-tuple-length-guard",
    ],
)
def test_allows_guarded_and_constrained_collections(tmp_path: Path, source: str) -> None:
    assert _run(tmp_path, source) == []


def test_skips_tests_and_respects_suppression(tmp_path: Path) -> None:
    source = "def head(items: list[str]) -> str:\n    return items[0]\n"
    assert _run(tmp_path, source, rel="tests/test_batch.py") == []

    suppressed = (
        "def head(items: list[str]) -> str:\n    return items[0]  # sarj-noqa: SARJ726 -- invariant guaranteed\n"
    )
    assert _run(tmp_path, suppressed) == []
