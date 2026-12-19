from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_unguarded_min_max import NoUnguardedMinMax


def _check(source: str, path: str = "app/metrics.py"):
    return NoUnguardedMinMax().check(Path(path), source)


def test_documented_examples() -> None:
    verify_native_rule(NoUnguardedMinMax, analyze)


@pytest.mark.parametrize(
    ("source", "expected_snippet"),
    [
        pytest.param(
            "def f(xs):\n    return min(x for x in xs if x > 0)\n",
            "filtered generator expression",
            id="filtered-min",
        ),
        pytest.param(
            "def f(xs):\n    return max(x for x in xs if x is not None)\n",
            "filtered generator expression",
            id="filtered-max",
        ),
        pytest.param(
            "def f(xs):\n    return min([x for x in xs if x > 0])\n",
            "filtered comprehension",
            id="filtered-list-comp",
        ),
        pytest.param(
            "def f(xs):\n    return min(xs)\n",
            "potentially empty iterable",
            id="unguarded-variable-min",
        ),
        pytest.param(
            "def f(xs):\n    return min (xs)\n",
            "potentially empty iterable",
            id="whitespace-before-paren",
        ),
        pytest.param(
            "def f(xs):\n    return max(len(x) for x in xs)\n",
            "potentially empty iterable",
            id="unfiltered-genexp-over-unguarded-var",
        ),
        pytest.param(
            "def f(xs: list[int]) -> int:\n"
            "    if not xs:\n"
            "        return 0\n"
            "    xs = [x for x in xs if x > 0]\n"
            "    return min(xs)\n",
            "potentially empty iterable",
            id="guard-invalidated-by-rebinding",
        ),
        pytest.param(
            "def f(xs: list[int]) -> int:\n    if xs:\n        xs.pop()\n        return min(xs)\n    return 0\n",
            "potentially empty iterable",
            id="guard-invalidated-by-pop",
        ),
        pytest.param(
            "def f(xs: list[int]) -> int:\n    if xs:\n        xs.clear()\n        return min(xs)\n    return 0\n",
            "potentially empty iterable",
            id="guard-invalidated-by-clear",
        ),
        pytest.param(
            "def f(xs: list[int]) -> int:\n    first, *xs = xs\n    return max(xs)\n",
            "potentially empty iterable",
            id="unpack-rebinding-target-to-starred",
        ),
        pytest.param(
            "def f(xs):\n    return [x for x in min(xs) if xs]\n",
            "potentially empty iterable",
            id="comp-iter-not-guarded-by-own-if",
        ),
        pytest.param(
            "def f(xs: list[int]) -> int:\n"
            "    if not xs:\n"
            "        return 0\n"
            "    gen = (x for x in xs)\n"
            "    _ = list(gen)\n"
            "    return max(gen)\n",
            "potentially empty iterable",
            id="multi-read-local-genexp",
        ),
        pytest.param(
            "def f(xs: list[int]) -> int:\n"
            "    if not xs:\n"
            "        return 0\n"
            "    gen = (x for x in xs)\n"
            "    total = 0\n"
            "    for _ in range(2):\n"
            "        total += max(gen)\n"
            "    return total\n",
            "potentially empty iterable",
            id="loop-read-local-genexp",
        ),
        pytest.param(
            "def f(raw: str) -> str:\n    return max(raw.split())\n",
            "potentially empty iterable",
            id="split-without-sep",
        ),
        pytest.param(
            "def f(raw: str) -> str:\n    return max(raw.split(None))\n",
            "potentially empty iterable",
            id="split-with-none-sep",
        ),
        pytest.param(
            "def f(a: int | None, b: int | None) -> int:\n    return min(pos for pos in (a, b) if pos is not None)\n",
            "filtered generator expression",
            id="filtered-not-none-all-nullable",
        ),
        pytest.param(
            "def _maybe_yield(flag: bool, x: int):\n"
            "    if flag:\n"
            "        yield x\n"
            "\n"
            "def f(flag: bool, x: int) -> int:\n"
            "    return max(_maybe_yield(flag, x))\n",
            "potentially empty iterable",
            id="conditional-yield-helper",
        ),
    ],
)
def test_flags_unguarded_min_max(source: str, expected_snippet: str) -> None:
    [finding] = _check(source)

    assert finding.code == "SARJ719"
    assert finding.severity is Severity.ERROR
    assert expected_snippet in finding.message


@pytest.mark.parametrize(
    "source",
    [
        pytest.param("def f(a, b):\n    return min(a, b)\n", id="two-positional-args"),
        pytest.param("def f(xs):\n    return min((x for x in xs if x > 0), default=None)\n", id="with-default"),
        pytest.param("def f(a, b):\n    return max([a, b])\n", id="nonempty-list-literal"),
        pytest.param("def f(xs):\n    return max(xs) if xs else 0\n", id="ifexp-guard"),
        pytest.param("def f(xs):\n    if not xs:\n        return 0\n    return min(xs)\n", id="early-return-guard"),
        pytest.param(
            "def f(xs):\n    if xs:\n        x = 1\n    else:\n        return 0\n    return min(xs)\n",
            id="else-return-guard",
        ),
        pytest.param(
            "def f(fetch):\n    if items := fetch():\n        return max(items)\n    return 0\n",
            id="walrus-if-guard",
        ),
        pytest.param(
            "def f(fetch):\n    if not (items := fetch()):\n        return 0\n    return min(items)\n",
            id="walrus-early-return-guard",
        ),
        pytest.param(
            "MIN_SAMPLES = 3\ndef f(xs):\n    if len(xs) < MIN_SAMPLES:\n        return 0\n    return min(xs)\n",
            id="constant-len-guard",
        ),
        pytest.param(
            'def f(rows):\n    if len(rows) < len(("a", "b")):\n        return ""\n    return max(rows)\n',
            id="literal-len-guard",
        ),
        pytest.param(
            "def f(rows):\n    first, *rest = rows\n    return max(map(len, rows))\n",
            id="sequence-unpacking-dominance",
        ),
        pytest.param(
            'MARKS = (".", "!", "?")\ndef f(line: str):\n    return max(line.rfind(m) for m in MARKS)\n',
            id="nonempty-module-constant",
        ),
        pytest.param(
            "def f(groups):\n"
            "    if not groups:\n"
            "        return None\n"
            "    scores = (g + 1 for g in groups)\n"
            "    return max(scores)\n",
            id="single-read-local-genexp",
        ),
        pytest.param(
            "WEIGHTS = (1, 2, 3)\n"
            "def pick(samples):\n"
            "    scores = [len(samples) + w for w in WEIGHTS]\n"
            "    return max(range(len(scores)), key=scores.__getitem__)\n",
            id="range-len-of-nonempty-local",
        ),
        pytest.param(
            "def earliest(text: str, a: int | None, b: int | None) -> int:\n"
            "    return min(pos for pos in (len(text), a, b) if pos is not None)\n",
            id="inline-not-none-guaranteed-genexp",
        ),
        pytest.param(
            "def earliest(text: str, a: int | None, b: int | None) -> int:\n"
            "    candidates = (len(text), a, b)\n"
            "    return min(pos for pos in candidates if pos is not None)\n",
            id="local-not-none-guaranteed-genexp",
        ),
        pytest.param(
            'def parse_rate(raw: str) -> float:\n    return max(float(p) for p in raw.split(":", 1))\n',
            id="explicit-sep-split",
        ),
        pytest.param(
            'def parse_tail(raw: str) -> int:\n    return max(len(p) for p in raw.rsplit(sep=","))\n',
            id="explicit-kwarg-sep-rsplit",
        ),
        pytest.param(
            'PREFIXES = ("un", "re")\n'
            "def _variants(word: str):\n"
            '    yield word, ""\n'
            "    for prefix in PREFIXES:\n"
            "        if word.startswith(prefix):\n"
            "            yield word[len(prefix):], prefix\n"
            "\n"
            "def longest(word: str) -> int:\n"
            "    return max(len(stem) for stem, _ in _variants(word))\n",
            id="unconditional-yield-helper",
        ),
        pytest.param(
            "def _metrics(a: int, b: int) -> tuple[int, int]:\n"
            "    return (a, b)\n"
            "\n"
            "def peak(a: int, b: int) -> int:\n"
            "    vals = _metrics(a, b)\n"
            "    return max(vals)\n",
            id="unconditional-nonempty-return-helper",
        ),
        pytest.param(
            "import itertools\ndef f(xs: list[int]) -> int:\n    return max(itertools.chain([0], xs))\n",
            id="itertools-chain-with-nonempty-arg",
        ),
        pytest.param(
            "def f(xs: list[int]) -> int:\n    return min(xs if xs else [0])\n",
            id="ifexp-both-branches-nonempty",
        ),
        pytest.param(
            "from enum import Enum\n"
            "class Priority(Enum):\n"
            "    LOW = 1\n"
            "    HIGH = 2\n"
            "def highest() -> Priority:\n"
            "    return max(Priority, key=lambda p: p.value)\n",
            id="nonempty-enum-class",
        ),
        pytest.param(
            "def f(xs):\n    try:\n        return min(xs)\n    except ValueError:\n        return None\n",
            id="try-except-value-error",
        ),
        pytest.param(
            "def f(xs):\n    min = lambda items: 0\n    return min(xs)\n",
            id="shadowed-min",
        ),
    ],
)
def test_allows_guarded_or_total_min_max(source: str) -> None:
    assert _check(source) == []


def test_skips_tests_generated_malformed_and_suppressed(tmp_path: Path) -> None:
    bad = "def f(xs):\n    return min(xs)\n"
    assert _check(bad, path="tests/test_metrics.py") == []
    assert _check("# Generated by tool. Do not edit.\n" + bad, path="app/metrics.py") == []
    assert _check("def broken(:\n    return min(xs)\n") == []
    target = tmp_path / "metrics.py"
    target.write_text("def f(xs):\n    return min(xs)  # sarj-noqa: SARJ719\n", encoding="utf-8")
    assert analyze(["no-unguarded-min-max"], [target], root=tmp_path) == []


def test_exempts_imported_nonempty_enum_and_constant_only(tmp_path: Path) -> None:
    pkg = tmp_path / "app"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    defs = pkg / "defs.py"
    defs.write_text(
        (
            "from enum import Enum\n"
            "class Priority(Enum):\n"
            "    LOW = 1\n"
            "    HIGH = 2\n"
            "class EmptyEnum(Enum):\n"
            "    pass\n"
            "WEIGHTS: dict[str, int] = {'a': 1, 'b': 2}\n"
            "EMPTY_WEIGHTS: dict[str, int] = {}\n"
        ),
        encoding="utf-8",
    )
    caller = pkg / "caller.py"
    caller.write_text(
        (
            "from app.defs import EMPTY_WEIGHTS, EmptyEnum, Priority, WEIGHTS\n"
            "def ok_enum() -> Priority:\n"
            "    return max(Priority, key=lambda p: p.value)\n"
            "def ok_const() -> int:\n"
            "    return max(WEIGHTS.values())\n"
            "def bad_enum() -> EmptyEnum:\n"
            "    return max(EmptyEnum, key=lambda p: p.value)\n"
            "def bad_const() -> int:\n"
            "    return max(EMPTY_WEIGHTS.values())\n"
        ),
        encoding="utf-8",
    )
    findings = analyze(["no-unguarded-min-max"], [defs, caller], root=tmp_path)
    assert [(finding.line, finding.severity) for finding in findings] == [
        (7, Severity.ERROR),
        (9, Severity.ERROR),
    ]
