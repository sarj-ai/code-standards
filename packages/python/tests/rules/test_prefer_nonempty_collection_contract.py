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
        "def run(*argv: str) -> str:\n    return argv[0]\n",
        "def last_turn(turns: list[str]) -> str:\n    *_, last = turns\n    return last\n",
        (
            "def split(items: list[str]) -> str:\n"
            "    try:\n"
            "        first, *_ = items\n"
            "    except IndexError:\n"
            "        return ''\n"
            "    return first\n"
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
        "unguarded-varargs-head",
        "unguarded-starred-unpack",
        "starred-unpack-wrong-handler",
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
        (
            "def checked_derived_list_comp(items: list[str]) -> str:\n"
            "    active = [item for item in items if item]\n"
            "    if not active:\n"
            "        return ''\n"
            "    return items[0]\n"
        ),
        (
            "def checked_derived_tuple_genexp(items: list[str]) -> str:\n"
            "    active = tuple(item for item in items if item)\n"
            "    if active:\n"
            "        return items[0]\n"
            "    return ''\n"
        ),
        (
            "def checked_any_over_param(items: list[str]) -> str:\n"
            "    if not any(item.strip() for item in items):\n"
            "        return ''\n"
            "    return items[0]\n"
        ),
        (
            "def main(arguments: list[str]) -> str:\n"
            "    if len(arguments) != 6:\n"
            "        raise ValueError('expected six arguments')\n"
            "    return arguments[0]\n"
        ),
        (
            "def require_ready(items: list[str]) -> None:\n"
            "    if not any(item == 'ready' for item in items):\n"
            "        raise ValueError('nothing is ready')\n"
        ),
        "def offsets(items: list[int]) -> list[int]:\n    return [item - items[0] for item in items]\n",
        "def show(items: list[int]) -> None:\n    for item in items:\n        print(item - items[0])\n",
        "def record(items: list[int], item: int) -> int:\n    items.append(item)\n    return items[-1]\n",
        (
            "SHORT = 3\nLONG = 4\n\n"
            "def is_install(items: list[str]) -> bool:\n"
            "    return len(items) in {SHORT, LONG} and items[0] == 'install'\n"
        ),
        "def run(*argv: str) -> str:\n    return argv[0] if argv else ''\n",
        "def forward[**P](*args: P.args, **kwargs: P.kwargs) -> str:\n    return str(args[0])\n",
        "from typing import Unpack\n\ndef code(*args: Unpack[tuple[int, str]]) -> int:\n    return args[0]\n",
        "from typing import Any\n\ndef forward(*args: Any) -> str:\n    return str(args[0])\n",
        "def last(turns: list[str]) -> str:\n    if not turns:\n        return ''\n    *_, last = turns\n    return last\n",
        "def copy(items: list[str]) -> list[str]:\n    [*copied] = items\n    return copied\n",
        (
            "def split(items: list[str]) -> str:\n"
            "    try:\n"
            "        first, *_ = items\n"
            "    except ValueError:\n"
            "        return ''\n"
            "    return first\n"
        ),
        (
            "from typing import override\n\n"
            "class Client(Base):\n"
            "    @override\n"
            "    def subscribe(self, events: list[str]) -> None:\n"
            "        if not events:\n"
            "            raise ValueError('no events')\n"
        ),
        (
            "from app.sizes import PAIR_SIZE\n\n"
            "def first(items: list[str]) -> str:\n"
            "    if len(items) != PAIR_SIZE:\n"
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
        "derived-list-comp-early-return-guard",
        "derived-tuple-genexp-if-guard",
        "any-over-param-early-return-guard",
        "entry-exact-length",
        "entry-no-matching-item",
        "comprehension-over-param",
        "loop-over-param",
        "append-before-read",
        "length-in-positive-sizes",
        "guarded-varargs-head",
        "param-spec-forwarding",
        "unpacked-fixed-tuple",
        "untyped-forwarding",
        "guarded-starred-unpack",
        "starred-copy-of-any-length",
        "starred-unpack-value-error-handler",
        "override-cannot-narrow-signature",
        "exact-length-imported-constant",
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


@pytest.mark.parametrize(
    "source",
    [
        (
            "def mutated_derived_is_not_a_guard(items: list[str]) -> str:\n"
            "    active = [item for item in items if item]\n"
            "    active.append('fallback')\n"
            "    if not active:\n"
            "        return ''\n"
            "    return items[0]\n"
        ),
        (
            "def all_does_not_prove_nonempty(items: list[str]) -> str:\n"
            "    if not all(item.strip() for item in items):\n"
            "        return ''\n"
            "    return items[0]\n"
        ),
        (
            "def filter_iterator_is_always_truthy(items: list[str]) -> str:\n"
            "    active = filter(bool, items)\n"
            "    if not active:\n"
            "        return ''\n"
            "    return items[0]\n"
        ),
        "def pair(items: list[str], others: list[str]) -> list[str]:\n    return [items[0] + other for other in others]\n",
        "def last(items: list[str]) -> str:\n    for item in items:\n        print(item)\n    return items[-1]\n",
        "def last(items: list[str], add: bool) -> str:\n    if add:\n        items.append('x')\n    return items[-1]\n",
        "def first(items: list[str]) -> bool:\n    return len(items) in {0, 1} and items[0] == 'x'\n",
        (
            "def first(items: list[str]) -> str:\n"
            "    if not items or len(items) != 2:\n"
            "        raise ValueError('expected two')\n"
            "    return items[0]\n"
        ),
    ],
    ids=[
        "mutated-derived-witness",
        "vacuous-all-guard",
        "truthy-filter-iterator",
        "comprehension-over-other",
        "read-after-loop",
        "conditional-append",
        "length-in-sizes-with-zero",
        "entry-empty-or-wrong-length",
    ],
)
def test_still_flags_unsound_derived_guards(tmp_path: Path, source: str) -> None:
    findings = _run(tmp_path, source)
    assert [code for _, code in findings] == ["SARJ726"]
