import subprocess
from typing import TYPE_CHECKING

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint._fixes import apply_fixes
from sarj_python_lint.autofix import fix_source
from sarj_python_lint.rule_base import Diagnostic, Severity
from sarj_python_lint.rules.prefer_read_only_container_parameter import PreferReadOnlyContainerParameter


if TYPE_CHECKING:
    from pathlib import Path


_RULE = "prefer-read-only-container-parameter"
_HEADER = "import typing\nfrom typing import Optional, Protocol, override\n\nfrom fastapi import APIRouter\n\nrouter = APIRouter()\n\n\n"


def _findings(tmp_path: Path, body: str, name: str = "app/replies.py") -> list[Diagnostic]:
    path = tmp_path / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_HEADER + body, encoding="utf-8")
    return analyze([_RULE], [path])


def _check(tmp_path: Path, body: str, name: str = "app/replies.py") -> list[int]:
    return [finding.line - _HEADER.count("\n") for finding in _findings(tmp_path, body, name)]


_BUILTIN_CALLS = """\
from builtins import bool as present
from builtins import reversed as backwards


def has_items(items: list[str]) -> bool:
    return present(items)


def last_keys(labels: dict[str, int]) -> tuple[str, ...]:
    return tuple(backwards(labels))


def last_items(items: list[str]) -> tuple[str, ...]:
    return tuple(backwards(items))
"""


def test_builtin_truthiness_import_alias(tmp_path: Path) -> None:
    assert 5 in _check(tmp_path, _BUILTIN_CALLS)


def test_builtin_reversed_import_alias(tmp_path: Path) -> None:
    lines = _check(tmp_path, _BUILTIN_CALLS)
    assert [line for line in lines if line >= 9] == [13]


def test_builtin_truthiness_bare_and_qualified(tmp_path: Path) -> None:
    body = """\
import builtins


def sample(items: Optional[list[str]], labels: dict[str, int], keys: set[str], changed: list[str]) -> bool:
    changed.append("x")
    return bool(items) or builtins.bool(labels) or bool(keys) or bool(changed)
"""
    assert [(finding.line - _HEADER.count("\n"), finding.col) for finding in _findings(tmp_path, body)] == [
        (4, 12),
        (4, 40),
        (4, 64),
    ]


@pytest.mark.parametrize("callee", ["reversed", "builtins.reversed"])
def test_builtin_reversed_bare_and_qualified(tmp_path: Path, callee: str) -> None:
    body = f"""\
import builtins


def sample(labels: dict[str, int], items: list[str] | None) -> tuple[str, ...]:
    return tuple({callee}(labels)) + (tuple({callee}(items[1:])) if items is not None else ())
"""
    assert [(finding.line - _HEADER.count("\n"), finding.col) for finding in _findings(tmp_path, body)] == [(4, 36)]


@pytest.mark.parametrize("callee", ["bool", "reversed"])
def test_builtin_truthiness_and_builtin_reversed_shadowed(tmp_path: Path, callee: str) -> None:
    body = f"""\
def {callee}(items: list[str], *, labels: dict[str, int]) -> int:
    items.append("x")
    labels["x"] = 1
    return len(items)


def sample(items: list[str], labels: dict[str, int]) -> int:
    return {callee}(items, labels=labels)
"""
    assert _check(tmp_path, body) == []


def test_documented_examples() -> None:
    def analyze_examples(rule_ids: list[str], paths: list[Path]) -> list[Diagnostic]:
        findings = analyze(rule_ids, paths)
        assert all(finding.severity is Severity.ERROR for finding in findings)
        return findings

    verify_native_rule(PreferReadOnlyContainerParameter, analyze_examples)


@pytest.mark.parametrize(
    "body",
    [
        "def last(items: list[str]) -> str | None:\n    for item in reversed(items):\n        return item\n    return None\n",
        "def first(items: list[str]) -> str:\n    return items[0] if items else ''\n",
        "def joined(words: list[str]) -> str:\n    return ' '.join(words[1:])\n",
        "def head(words: list[str]) -> int:\n    return len(words[:3])\n",
        "def known(name: str, names: set[str]) -> bool:\n    return name not in names\n",
        "def label(key: str, labels: dict[str, str]) -> str | None:\n    return labels.get(key)\n",
        "def pairs(labels: typing.Dict[str, str]) -> list[str]:\n    return [k + v for k, v in labels.items()]\n",
        "def merged(labels: dict[str, str]) -> dict[str, str]:\n    return {**labels, 'a': 'b'}\n",
        "def spread(words: list[str]) -> tuple[str, ...]:\n    return (*words, 'end')\n",
        "def where(words: list[str], word: str) -> int:\n    return words.index(word)\n",
        "def any_long(words: list[str] | None) -> bool:\n    return words is not None and any(len(w) > 3 for w in words)\n",
        "def total(counts: Optional[list[int]]) -> int:\n    return sum(counts) if counts is not None else 0\n",
        "def nested(words: list[str]) -> list[str]:\n    return [w for w in words if not words or w]\n",
        "class Reader:\n    @override\n    def read(self, words: list[str]) -> int:\n        return len(words)\n",
        "def outer(words: list[str]) -> int:\n    def inner() -> int:\n        return len(words)\n    return inner()\n",
        "def split(words: list[str]) -> str:\n    first, *rest = words\n    return first\n",
        "def once(words: list[str]) -> list[str]:\n    return list(dict.fromkeys(words))\n",
        "def steps(words: list[str]) -> int:\n    import itertools\n    return len(list(itertools.pairwise(words)))\n",
        "def pick(words: list[str]) -> str:\n    import random\n    return random.choice(words)\n",
        "def slot(ends: list[int], start: int) -> int:\n    import bisect\n    return bisect.bisect_right(ends, start)\n",
        "def p95(values: list[float]) -> float:\n    import statistics\n    return statistics.quantiles(values, n=100)[94]\n",
        "def top(values: list[int]) -> list[int]:\n    import heapq\n    return heapq.nlargest(3, values)\n",
        "def polite(words: list[str]) -> bool:\n    match words:\n        case ['please', *_] | [_, 'please']:\n            return True\n        case _:\n            return False\n",
        "def kind(labels: dict[str, str]) -> str | None:\n    match labels:\n        case {'kind': name}:\n            return name\n        case _:\n            return None\n",
    ],
)
def test_reports_a_container_parameter_that_is_only_read(tmp_path: Path, body: str) -> None:
    assert _check(tmp_path, body) == [1 if not body.startswith("class") else 3]


@pytest.mark.parametrize(
    "body",
    [
        "def add(words: list[str]) -> None:\n    words.append('x')\n",
        "def put(labels: dict[str, str]) -> None:\n    labels['a'] = 'b'\n",
        "def drop(labels: dict[str, str]) -> None:\n    del labels['a']\n",
        "def grow(names: set[str]) -> None:\n    names.add('x')\n",
        "def keep(words: list[str]) -> list[str]:\n    return words\n",
        "def forward(words: list[str]) -> int:\n    return count_words(words)\n",
        "def same(words: list[str], other: list[str]) -> bool:\n    return words[1:] == other\n",
        "def equal(words: list[str]) -> bool:\n    return words == ['a']\n",
        "def first_or(words: list[str]) -> list[str]:\n    return words or ['a']\n",
        "def text(words: list[str]) -> str:\n    return f'{words}'\n",
        "def rebound(words: list[str]) -> int:\n    words = sorted(words)\n    return len(words)\n",
        "def unused(words: list[str]) -> int:\n    return 1\n",
        "def copied(labels: dict[str, str]) -> dict[str, str]:\n    return labels.copy()\n",
        "def united(names: set[str]) -> set[str]:\n    return names | {'x'}\n",
        "def shadow(words: list[str]) -> int:\n    def inner(words: list[int]) -> None:\n        words.append(1)\n    inner([1])\n    return 1\n",
        "def defaulted(words: list[str] = []) -> int:\n    return len(words)\n",
        "def stub(words: list[str]) -> int:\n    raise NotImplementedError\n",
        "def read_tuple(words: tuple[str, ...]) -> int:\n    return len(words)\n",
        "def read_sequence(words: typing.Sequence[str]) -> int:\n    return len(words)\n",
        "@router.get('/words')\ndef route(words: list[str]) -> int:\n    return len(words)\n",
        "class Reader(Protocol):\n    def read(self, words: list[str]) -> int:\n        return len(words)\n",
        "def largest(words: list[str], others: list[str]) -> list[str]:\n    return max(words, others)\n",
        "def flatten(rows: typing.Sequence[list[str]], start: list[str]) -> list[str]:\n    return sum(rows, start)\n",
        "def until_stop(read_next: typing.Callable[[], list[str]], stop: list[str]) -> list[list[str]]:\n    return list(iter(read_next, stop))\n",
        "def search_target(haystack: typing.Sequence[list[int]], needle: list[int]) -> int:\n    import bisect\n    return bisect.bisect_left(haystack, needle)\n",
        "def bisect_mapping(labels: dict[int, str], key: int) -> int:\n    import bisect\n    return bisect.bisect_left(labels, key)\n",
        "def reverse_items(labels: dict[str, int]) -> list[str]:\n    return [key for key, _ in reversed(labels.items())]\n",
        "def reverse_keys(labels: dict[str, int]) -> list[str]:\n    import builtins\n    return list(builtins.reversed(labels.keys()))\n",
        "def reverse_values(labels: dict[str, int]) -> list[int]:\n    return list(reversed(labels.values()))\n",
        "def chained(words: list[str]) -> str:\n    first, second = kept = words\n    return kept[0]\n",
        "def filled(words: list[str]) -> dict[str, list[str]]:\n    return dict.fromkeys(['a'], words)\n",
        "def pick(names: dict[int, str]) -> str:\n    import random\n    return random.choice(names)\n",
        "def whole(words: list[str]) -> list[str]:\n    match words:\n        case [_, *_] as kept:\n            return kept\n        case _:\n            return []\n",
        "def named(words: list[str]) -> list[str]:\n    match words:\n        case []:\n            return ['a']\n        case other:\n            return other\n",
        "def typed(words: list[str]) -> int:\n    match words:\n        case list():\n            return 1\n        case _:\n            return 0\n",
        "def open_ended(words: list[str]) -> int:\n    match words:\n        case []:\n            return 0\n        case [_, *_]:\n            return 1\n",
        "def isinstance_check(words: list[str]) -> bool:\n    return isinstance(words, list)\n",
    ],
)
def test_ignores_a_parameter_that_is_written_escapes_or_is_not_a_container(tmp_path: Path, body: str) -> None:
    assert _check(tmp_path, body) == []


@pytest.mark.parametrize(
    ("expression", "locations"),
    [
        pytest.param("other is items == ['x']", [], id="identity-then-equality"),
        pytest.param("'x' in items == ['x']", [], id="membership-then-equality"),
        pytest.param("'x' in items not in others", [(1, 45)], id="membership-on-both-sides"),
        pytest.param("'x' in items is other", [(1, 12)], id="membership-then-identity"),
    ],
)
def test_checks_both_operators_for_a_comparison_operand(
    tmp_path: Path, expression: str, locations: list[tuple[int, ...]]
) -> None:
    body = f"""\
def sample(items: list[str], other: object, others: list[list[str]]) -> bool:
    return {expression}
"""
    assert [(finding.line - _HEADER.count("\n"), finding.col) for finding in _findings(tmp_path, body)] == locations


def test_ignores_tests(tmp_path: Path) -> None:
    body = "def first(items: list[str]) -> str:\n    return items[0]\n"
    assert _check(tmp_path, body, name="tests/test_replies.py") == []


_COUNTERS = """\
from abc import ABC, abstractmethod
from collections.abc import Collection, Iterable, Mapping, Sequence
from typing import AbstractSet, final


def count(words: Sequence[str]) -> int:
    return len(words)


def count_maybe(words: Sequence[str] | None = None) -> int:
    return len(words or ())


def lookup(key: str, *, labels: Mapping[str, str]) -> str | None:
    return labels.get(key)


def known(name: str, names: AbstractSet[str]) -> bool:
    return name in names


def total(values: Iterable[int]) -> int:
    return sum(values)


def size(values: Collection[str]) -> int:
    return len(values)


def grow(words: list[str]) -> None:
    words.append("x")


def wrap(func: object) -> object:
    return func


@wrap
def wrapped(words: Sequence[str]) -> int:
    return len(words)


class Counter:
    def __init__(self, words: Sequence[str]) -> None:
        self.size = len(words)

    def count(self, words: Sequence[str]) -> int:
        return len(words)

    def rebound(self, words: Sequence[str]) -> int:
        return len(words)

    rebound = grow

    def forward(self, words: list[str]) -> int:
        return self.count(words)

    @final
    def last(self, words: Sequence[str]) -> str:
        return words[-1]

    @staticmethod
    def longest(words: Sequence[str]) -> str:
        return max(words)

    @wrap
    def wrapped(self, words: Sequence[str]) -> int:
        return len(words)

    def keep(self, words: list[str]) -> None:
        self.grow(words)

    def grow(self, words: list[str]) -> None:
        words.append("x")


class Tally(ABC):
    @abstractmethod
    def add(self, words: Sequence[str]) -> int: ...


class Report:
    tally: Tally

    def __init__(self, tally: Tally) -> None:
        self.tally = tally
"""


def _check_forwarding(tmp_path: Path, body: str) -> list[int]:
    (tmp_path / "app").mkdir(parents=True, exist_ok=True)
    (tmp_path / "app" / "__init__.py").write_text("", encoding="utf-8")
    (tmp_path / "app" / "counters.py").write_text(_COUNTERS, encoding="utf-8")
    header = "from app.counters import Counter, Report, Tally, count, count_maybe, grow, known, lookup, size, total, wrapped\n\n\n"
    path = tmp_path / "app" / "replies.py"
    path.write_text(header + body, encoding="utf-8")
    findings = analyze([_RULE], [path, tmp_path / "app" / "counters.py"])
    return [finding.line - header.count("\n") for finding in findings if finding.path == path]


@pytest.mark.parametrize(
    "body",
    [
        "def forward(words: list[str]) -> int:\n    return count(words)\n",
        "def forward(words: list[str] | None) -> int:\n    return count_maybe(words)\n",
        "def forward(labels: dict[str, str]) -> str | None:\n    return lookup('a', labels=labels)\n",
        "def forward(values: list[int]) -> int:\n    return total(values) + len(values)\n",
        "def forward(names: set[str]) -> int:\n    return size(names)\n",
        "def forward(labels: dict[str, int]) -> int:\n    return size(labels)\n",
        "def forward(words: list[str]) -> int:\n    return Counter(words).size\n",
        "def forward(words: list[str]) -> int:\n    return count(words[1:])\n",
        "def forward(words: list[str], counter: Counter) -> int:\n    return counter.count(words)\n",
        "def forward(words: list[str], counter: Counter) -> str:\n    return counter.last(words=words)\n",
        "def forward(words: list[str]) -> int:\n    counter = Counter([])\n    return counter.count(words)\n",
        "def forward(words: list[str], tally: Tally) -> int:\n    return tally.add(words)\n",
        "def forward(words: list[str], report: Report) -> int:\n    return report.tally.add(words)\n",
    ],
)
def test_reports_a_container_parameter_forwarded_to_a_read_only_parameter(tmp_path: Path, body: str) -> None:
    assert _check_forwarding(tmp_path, body) == [1]


@pytest.mark.parametrize(
    "body",
    [
        "def forward(words: list[str]) -> None:\n    grow(words)\n",
        "def forward(words: list[str]) -> int:\n    return wrapped(words)\n",
        "def forward(words: list[str]) -> int:\n    return count(words) + unknown(words)\n",
        "def forward(words: list[str], counter: Counter) -> None:\n    counter.grow(words)\n",
        "def forward(words: list[str], counter: Counter) -> int:\n    return counter.wrapped(words)\n",
        "def forward(words: list[str], counter: Counter) -> str:\n    return counter.longest(words)\n",
        "def forward(words: list[str], counter: Counter) -> int:\n    return counter.missing(words)\n",
        "def forward(words: list[str], counter: Counter) -> int:\n    return counter.forward(words)\n",
        "def forward(words: list[str], counter: Counter) -> int:\n    return counter.rebound(words)\n",
        "def forward(words: list[str], counter: Counter | Tally) -> int:\n    return counter.count(words)\n",
        pytest.param("def forward(names: set[str]) -> bool:\n    return known('a', names)\n", id="abstract-set-slot"),
    ],
)
def test_ignores_a_container_parameter_forwarded_to_a_mutable_or_unknown_parameter(tmp_path: Path, body: str) -> None:
    assert _check_forwarding(tmp_path, body) == []


_CHAIN_BOTTOM = """\
def build_notice(kinds: list[str]) -> str:
    return ", ".join(kinds)


def pick_kinds(labels: dict[str, str], *, kinds: list[str]) -> list[str]:
    return [kind for kind in kinds if kind in labels]


def stamp(kinds: list[str]) -> None:
    kinds.append("seen")


def quiet(kinds: list[str]) -> str:  # sarj-noqa: SARJ738
    return ", ".join(kinds)
"""


def _check_chain(tmp_path: Path, middle: str, bottom: str = _CHAIN_BOTTOM) -> list[str]:
    (tmp_path / "app").mkdir(parents=True, exist_ok=True)
    (tmp_path / "app" / "__init__.py").write_text("", encoding="utf-8")
    (tmp_path / "app" / "notices.py").write_text(bottom, encoding="utf-8")
    header = "from app.notices import build_notice, pick_kinds, quiet, stamp\n\n\n"
    path = tmp_path / "app" / "replies.py"
    path.write_text(header + middle, encoding="utf-8")
    findings = analyze([_RULE], [path, tmp_path / "app" / "notices.py"])
    offset = header.count("\n")
    return sorted(
        f"{finding.path.name}:{finding.line - offset if finding.path == path else finding.line}" for finding in findings
    )


def test_reports_a_whole_forwarding_chain_in_one_run(tmp_path: Path) -> None:
    middle = """\
class Reminder:
    def write(self, labels: dict[str, str], kinds: list[str]) -> str:
        return self._render(pick_kinds(labels, kinds=kinds))

    def _render(self, kinds: list[str]) -> str:
        return build_notice(kinds)

    def cut(self, kinds: list[str], labels: dict[str, str]) -> str:
        return self.write(labels, kinds) if kinds else ""
"""
    assert _check_chain(tmp_path, middle) == [
        "notices.py:1",
        "notices.py:5",
        "notices.py:5",
        "replies.py:2",
        "replies.py:2",
        "replies.py:5",
        "replies.py:8",
        "replies.py:8",
    ]


@pytest.mark.parametrize(
    "middle",
    [
        pytest.param(
            "def write(kinds: list[str]) -> None:\n    stamp(kinds)\n\n\n"
            "def cut(kinds: list[str]) -> None:\n    write(kinds)\n\n\n"
            "def outer(kinds: list[str]) -> None:\n    cut(kinds)\n",
            id="mutated-at-the-bottom",
        ),
        pytest.param("def cut(kinds: list[str]) -> str:\n    return quiet(kinds)\n", id="suppressed-callee"),
        pytest.param("def cut(kinds: set[str]) -> str:\n    return build_notice(kinds)\n", id="other-container-kind"),
        pytest.param(
            "def walk(kinds: list[str], depth: int) -> None:\n"
            "    if depth:\n        walk(kinds, depth - 1)\n    else:\n        stamp(kinds)\n",
            id="recursion-with-a-write",
        ),
        pytest.param(
            "def ping(kinds: list[str], depth: int) -> int:\n    return pong(kinds, depth - 1) if depth else 0\n\n\n"
            "def pong(kinds: list[str], depth: int) -> int:\n    kinds.clear()\n    return ping(kinds, depth)\n",
            id="mutual-recursion-with-a-write",
        ),
    ],
)
def test_ignores_a_forwarding_chain_that_reaches_a_write(tmp_path: Path, middle: str) -> None:
    assert [found for found in _check_chain(tmp_path, middle) if found.startswith("replies.py")] == []


@pytest.mark.parametrize(
    ("middle", "lines"),
    [
        pytest.param(
            "def walk(kinds: list[str], depth: int) -> int:\n    return walk(kinds, depth - 1) if depth else len(kinds)\n",
            [1],
            id="self-recursion",
        ),
        pytest.param(
            "def ping(kinds: list[str], depth: int) -> int:\n    return pong(kinds, depth - 1) if depth else 0\n\n\n"
            "def pong(kinds: list[str], depth: int) -> int:\n    return ping(kinds, depth) + len(kinds)\n\n\n"
            "def start(kinds: list[str]) -> int:\n    return ping(kinds, 3) + pong(kinds, 3)\n",
            [1, 5, 9],
            id="mutual-recursion",
        ),
    ],
)
def test_reports_recursion_without_writes(tmp_path: Path, middle: str, lines: list[int]) -> None:
    assert [found for found in _check_chain(tmp_path, middle) if found.startswith("replies.py")] == [
        f"replies.py:{line}" for line in lines
    ]


def test_forwarding_checks_suggested_interface_in_optional_slot(tmp_path: Path) -> None:
    body = """\
from builtins import dict as Table, list as Items
from collections.abc import Sequence
from typing import Optional as Maybe


def count(words: Maybe[Sequence[str]]) -> int:
    return len(words) if words is not None else 0


def sample(words: Items[str] | None, labels: Table[str, str]) -> int:
    return count(words) + count(list(labels))
"""
    assert [(finding.line - _HEADER.count("\n"), finding.col) for finding in _findings(tmp_path, body)] == [
        (10, 12),
        (10, 38),
    ]


def test_reports_forwarding_to_an_own_method_with_a_read_only_parameter(tmp_path: Path) -> None:
    path = tmp_path / "app" / "counters.py"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_COUNTERS, encoding="utf-8")
    forward = _COUNTERS.splitlines().index("    def forward(self, words: list[str]) -> int:") + 1
    assert [finding.line for finding in analyze([_RULE], [path])] == [forward]


_TURNS = """\
import ast
from collections.abc import Sequence
from dataclasses import dataclass


@dataclass(frozen=True)
class Turn:
    index: int | None
    order: int


def guard(node: ast.expr) -> str | None:
    return node.id if isinstance(node, ast.Name) else None


def label(node: ast.expr) -> str:
    return type(node).__name__


"""


@pytest.mark.parametrize(
    "body",
    [
        "def pick(name: str | None, names: set[str]) -> str:\n    return name if name in names else ''\n",
        "def pick(node: ast.expr, names: set[str]) -> str:\n    name = guard(node)\n    return name if name in names else ''\n",
        "def pick(node: ast.expr, names: set[str]) -> str:\n    if (name := guard(node)) not in names:\n        return ''\n    return name\n",
        "def pick(nodes: Sequence[ast.expr], names: set[str]) -> list[str]:\n    return [name for node in nodes if (name := guard(node)) in names]\n",
        "def pick(key: str, raw: typing.Mapping[str, str], names: set[str]) -> str:\n    name = raw.get(key)\n    return name if name in names else ''\n",
        "def pick(node: ast.ImportFrom, modules: dict[str, int]) -> int:\n    return modules[node.module] if node.module in modules else 0\n",
        "def pick(turns: Sequence[Turn], numbers: dict[int, int]) -> list[int]:\n    return [numbers[turn.index] for turn in turns if turn.index in numbers]\n",
    ],
)
def test_ignores_a_container_that_narrows_a_nullable_membership_operand(tmp_path: Path, body: str) -> None:
    assert _check(tmp_path, _TURNS + body) == []


@pytest.mark.parametrize(
    "body",
    [
        "def pick(name: str, names: set[str]) -> str:\n    return name if name in names else ''\n",
        "def pick(node: ast.expr, names: set[str]) -> str:\n    name = label(node)\n    return name if name in names else ''\n",
        "def pick(node: ast.ImportFrom, names: set[str]) -> int:\n    return node.level if node.level in names else 0\n",
        "def pick(turns: Sequence[Turn], numbers: dict[int, int]) -> list[int]:\n    return [numbers[turn.order] for turn in turns if turn.order in numbers]\n",
        "def pick(raw, names: set[str]) -> bool:\n    return raw.name in names\n",
        "def pick(name: str | None, names: set[str]) -> bool:\n    return name in names\n",
        "def pick(name: str | None, names: set[str]) -> str:\n    return name if name is not None and name in names else ''\n",
        "def pick(node: ast.expr, names: set[str]) -> str:\n    if isinstance(name := guard(node), str) and name in names:\n        return name\n    return ''\n",
        "def pick(name: str | None, names: set[str]) -> bool:\n    if name not in names:\n        return False\n    return name == 'a'\n",
    ],
)
def test_reports_a_container_whose_membership_operand_is_not_nullable(tmp_path: Path, body: str) -> None:
    assert _check(tmp_path, _TURNS + body) == [_TURNS.count("\n") + 1]


_STOP_WORDS = """\
from dataclasses import dataclass

_STOPS = frozenset({"stop"})
_WAITS: typing.Final = {"wait"}
_HELD: typing.AbstractSet[str] = frozenset()


@dataclass(frozen=True)
class WordList:
    words: frozenset[str]
    skills: set[str] | None


class Judge:
    def __init__(self, declines: frozenset[str]) -> None:
        self._declines = declines

"""


@pytest.mark.parametrize(
    "body",
    [
        pytest.param(
            "def stopped(words: list[str]) -> bool:\n    return not _STOPS.isdisjoint(words)\n", id="constant"
        ),
        pytest.param(
            "def waited(words: list[str]) -> bool:\n    return _WAITS.issuperset(words)\n", id="final-literal"
        ),
        pytest.param("def held(words: list[str]) -> bool:\n    return _HELD.isdisjoint(words)\n", id="abstract-set"),
        pytest.param(
            "def stopped(words: list[str], stops: WordList) -> bool:\n    return not stops.words.isdisjoint(words)\n",
            id="field",
        ),
        pytest.param(
            "def skilled(words: list[str], spec: WordList) -> bool:\n"
            "    return spec.skills is None or not spec.skills.isdisjoint(words)\n",
            id="optional-field",
        ),
        pytest.param(
            "def either(words: list[str]) -> frozenset[str]:\n    return (_STOPS | _WAITS).intersection(words)\n",
            id="set-operator",
        ),
        pytest.param(
            "def known(labels: dict[str, int]) -> set[str]:\n    return {'a'}.union(labels) - set().difference(labels)\n",
            id="literal-and-constructor",
        ),
        pytest.param(
            "def subset(names: set[str]) -> bool:\n    return frozenset(('a',)).issubset(names)\n",
            id="set-parameter",
        ),
    ],
)
def test_reports_a_container_passed_to_a_read_only_set_method(tmp_path: Path, body: str) -> None:
    assert _check(tmp_path, _STOP_WORDS + body) == [_STOP_WORDS.count("\n") + 1]


def test_reports_a_container_passed_to_a_read_only_method_of_an_own_set_attribute(tmp_path: Path) -> None:
    body = "    def declined(self, words: list[str]) -> bool:\n        return not self._declines.isdisjoint(words)\n"
    assert _check(tmp_path, _STOP_WORDS + body) == [_STOP_WORDS.count("\n") + 1]


@pytest.mark.parametrize(
    "body",
    [
        pytest.param("def remember(words: list[str]) -> None:\n    _HELD_SET.update(words)\n", id="update"),
        pytest.param(
            "def forget(words: list[str]) -> None:\n    _HELD_SET.difference_update(words)\n", id="difference-update"
        ),
        pytest.param(
            "def keep(words: list[str]) -> None:\n    _HELD_SET.intersection_update(words)\n", id="intersection-update"
        ),
        pytest.param(
            "def unknown(words: list[str], other) -> bool:\n    return other.isdisjoint(words)\n", id="untyped"
        ),
        pytest.param(
            "def joined(nodes: list[str], graph: Graph) -> None:\n    graph.union(nodes)\n", id="other-class-union"
        ),
        pytest.param(
            "def listed(words: list[str], items: list[str]) -> bool:\n    return items.isdisjoint(words)\n",
            id="list-receiver",
        ),
    ],
)
def test_ignores_a_container_passed_to_a_mutating_or_unknown_set_method(tmp_path: Path, body: str) -> None:
    support = """\
_HELD_SET: set[str] = set()


class Graph:
    def union(self, nodes: list[str]) -> None:
        nodes.append("x")


"""
    assert _check(tmp_path, support + body) == []


def test_reports_a_container_passed_to_a_set_field_of_an_imported_class(tmp_path: Path) -> None:
    (tmp_path / "app").mkdir(parents=True, exist_ok=True)
    (tmp_path / "app" / "__init__.py").write_text("", encoding="utf-8")
    words = tmp_path / "app" / "words.py"
    words.write_text(
        "from dataclasses import dataclass\n\n\n@dataclass(frozen=True)\nclass Stops:\n    words: frozenset[str]\n",
        encoding="utf-8",
    )
    judge = tmp_path / "app" / "judge.py"
    judge.write_text(
        "from app.words import Stops\n\n\ndef stopped(words: list[str], stops: Stops) -> bool:\n"
        "    return not stops.words.isdisjoint(words)\n",
        encoding="utf-8",
    )
    assert [(finding.path, finding.line) for finding in analyze([_RULE], [judge, words])] == [(judge, 4)]


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        pytest.param(
            "from collections.abc import Sequence\n\n\ndef first(turns: list[str] | None) -> str | None:\n    return turns[0] if turns else None\n",
            "from collections.abc import Sequence\n\n\ndef first(turns: Sequence[str] | None) -> str | None:\n    return turns[0] if turns else None\n",
            id="list-union-none",
        ),
        pytest.param(
            "from collections.abc import Mapping\n\n\ndef lookup(key: str, labels: None | dict[str, int]) -> int | None:\n    return labels.get(key) if labels is not None else None\n",
            "from collections.abc import Mapping\n\n\ndef lookup(key: str, labels: None | Mapping[str, int]) -> int | None:\n    return labels.get(key) if labels is not None else None\n",
            id="dict-none-left",
        ),
        pytest.param(
            "from collections.abc import Collection\nfrom typing import Optional\n\n\ndef known(name: str, names: Optional[set[str]]) -> bool:\n    return names is not None and name in names\n",
            "from collections.abc import Collection\nfrom typing import Optional\n\n\ndef known(name: str, names: Optional[Collection[str]]) -> bool:\n    return names is not None and name in names\n",
            id="set-optional",
        ),
        pytest.param(
            "from typing import Sequence\n\n\ndef count(items: list[str]) -> int:\n    return len(items)\n",
            "from typing import Sequence\n\n\ndef count(items: Sequence[str]) -> int:\n    return len(items)\n",
            id="typing-abc-import",
        ),
        pytest.param(
            "from __future__ import annotations\nfrom typing import TYPE_CHECKING\n\nif TYPE_CHECKING:\n    from collections.abc import Sequence\n\n\ndef count(items: list[str]) -> int:\n    return len(items)\n",
            "from __future__ import annotations\nfrom typing import TYPE_CHECKING\n\nif TYPE_CHECKING:\n    from collections.abc import Sequence\n\n\ndef count(items: Sequence[str]) -> int:\n    return len(items)\n",
            id="type-checking-with-future-annotations",
        ),
        pytest.param(
            "from collections.abc import Sequence\nfrom typing import List\n\n\ndef count(items: List[str]) -> int:\n    return len(items)\n\n\ndef append_one(items: List[str]) -> None:\n    items.append('x')\n",
            "from collections.abc import Sequence\nfrom typing import List\n\n\ndef count(items: Sequence[str]) -> int:\n    return len(items)\n\n\ndef append_one(items: List[str]) -> None:\n    items.append('x')\n",
            id="typing-list-with-retained-import",
        ),
        pytest.param(
            "from collections.abc import Mapping\nimport typing\n\n\ndef lookup(key: str, labels: typing.Dict[str, str], fallback: typing.Optional[str]) -> str | None:\n    return labels.get(key) or fallback\n",
            "from collections.abc import Mapping\nimport typing\n\n\ndef lookup(key: str, labels: Mapping[str, str], fallback: typing.Optional[str]) -> str | None:\n    return labels.get(key) or fallback\n",
            id="qualified-typing-dict-with-retained-module",
        ),
        pytest.param(
            "from collections.abc import Sequence\n\n\nclass PublicBox:\n    @staticmethod\n    def count(items: list[str]) -> int:\n        return len(items)\n\n    def _count_private(self, items: list[str]) -> int:\n        return len(items)\n",
            "from collections.abc import Sequence\n\n\nclass PublicBox:\n    @staticmethod\n    def count(items: Sequence[str]) -> int:\n        return len(items)\n\n    def _count_private(self, items: Sequence[str]) -> int:\n        return len(items)\n",
            id="staticmethod-and-private-method",
        ),
        pytest.param(
            "from collections.abc import Sequence\nfrom typing import final\n\n\n@final\nclass FinalBox:\n    def count(self, items: list[str]) -> int:\n        return len(items)\n\n\nclass _PrivateBox:\n    def count(self, items: list[str]) -> int:\n        return len(items)\n",
            "from collections.abc import Sequence\nfrom typing import final\n\n\n@final\nclass FinalBox:\n    def count(self, items: Sequence[str]) -> int:\n        return len(items)\n\n\nclass _PrivateBox:\n    def count(self, items: Sequence[str]) -> int:\n        return len(items)\n",
            id="final-and-private-class-methods",
        ),
        pytest.param(
            "from collections.abc import Mapping\n\n\ndef lookup(\n    key: str,\n    labels: dict[\n        str,  # key\n        int,  # value\n    ],  # trailing\n) -> int | None:\n    return labels.get(key)\n",
            "from collections.abc import Mapping\n\n\ndef lookup(\n    key: str,\n    labels: Mapping[\n        str,  # key\n        int,  # value\n    ],  # trailing\n) -> int | None:\n    return labels.get(key)\n",
            id="multiline-annotation-with-outer-comments",
        ),
        pytest.param(
            "from collections.abc import Sequence\n\n\ndef greet(π: int, items: list[str]) -> int:\n    return π + len(items)\n",
            "from collections.abc import Sequence\n\n\ndef greet(π: int, items: Sequence[str]) -> int:\n    return π + len(items)\n",
            id="unicode-prefix-utf8-byte-columns",
        ),
        pytest.param(
            "from collections.abc import Collection, Mapping, Sequence\n\n\ndef summary(items: list[str], labels: dict[str, int], keys: set[str]) -> int:\n    return len(items) + len(labels) + len(keys)\n",
            "from collections.abc import Collection, Mapping, Sequence\n\n\ndef summary(items: Sequence[str], labels: Mapping[str, int], keys: Collection[str]) -> int:\n    return len(items) + len(labels) + len(keys)\n",
            id="multiple-findings-in-one-function",
        ),
        pytest.param(
            "from collections.abc import Sequence\n\n\ndef outer() -> int:\n    def inner(items: list[str]) -> int:\n        return len(items)\n\n    return inner(['a'])\n",
            "from collections.abc import Sequence\n\n\ndef outer() -> int:\n    def inner(items: Sequence[str]) -> int:\n        return len(items)\n\n    return inner(['a'])\n",
            id="nested-function",
        ),
    ],
)
def test_autofix_rewrites_safe_container_heads(tmp_path: Path, source: str, expected: str) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    path = tmp_path / "app" / "service.py"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")
    fixed = fix_source(path, source, rule_ids=[_RULE])
    assert fixed == expected
    assert fix_source(path, fixed, rule_ids=[_RULE]) == fixed
    assert fix_source(path, source, rule_ids=[]) == source
    path.write_text(fixed, encoding="utf-8")
    assert analyze([_RULE], [path]) == []


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        pytest.param(
            "import ast\nfrom collections import Counter\nfrom dataclasses import dataclass\n\nimport httpx\n\n\ndef count(items: list[str]) -> int:\n    return len(items)\n",
            "import ast\nfrom collections import Counter\nfrom collections.abc import Sequence\nfrom dataclasses import dataclass\n\nimport httpx\n\n\ndef count(items: Sequence[str]) -> int:\n    return len(items)\n",
            id="sorted-among-standard-imports",
        ),
        pytest.param(
            "import os\nimport re\nfrom dataclasses import dataclass\n\n\ndef count(items: list[str]) -> int:\n    return len(items)\n",
            "import os\nimport re\nfrom collections.abc import Sequence\nfrom dataclasses import dataclass\n\n\ndef count(items: Sequence[str]) -> int:\n    return len(items)\n",
            id="from-imports-kept-apart",
        ),
        pytest.param(
            '"""Count."""\n\nimport re\n\n\ndef count(items: list[str]) -> int:\n    return len(items)\n',
            '"""Count."""\n\nfrom collections.abc import Sequence\nimport re\n\n\ndef count(items: Sequence[str]) -> int:\n    return len(items)\n',
            id="first-standard-import",
        ),
        pytest.param(
            "import httpx\n\n\ndef count(items: list[str]) -> int:\n    return len(items)\n",
            "from collections.abc import Sequence\n\nimport httpx\n\n\ndef count(items: Sequence[str]) -> int:\n    return len(items)\n",
            id="before-third-party",
        ),
        pytest.param(
            "from __future__ import annotations\n\nfrom app import x\n\n\ndef count(items: list[str]) -> int:\n    return len(items)\n",
            "from __future__ import annotations\n\nfrom collections.abc import Sequence\n\nfrom app import x\n\n\ndef count(items: Sequence[str]) -> int:\n    return len(items)\n",
            id="after-future-import",
        ),
        pytest.param(
            "from collections.abc import Callable, Set as AbstractSet  # used\n\n\ndef count(items: list[str]) -> int:\n    return len(items)\n",
            "from collections.abc import Callable, Sequence, Set as AbstractSet  # used\n\n\ndef count(items: Sequence[str]) -> int:\n    return len(items)\n",
            id="extends-existing-import",
        ),
        pytest.param(
            "from collections.abc import (\n    Callable,\n    Mapping,\n)\n\n\ndef count(items: list[str]) -> int:\n    return len(items)\n",
            "from collections.abc import (\n    Callable,\n    Mapping,\n    Sequence,\n)\n\n\ndef count(items: Sequence[str]) -> int:\n    return len(items)\n",
            id="extends-multi-line-import",
        ),
        pytest.param(
            "from collections.abc import (\n    Callable,\n    ValuesView,\n)\n\n\ndef count(items: list[str]) -> int:\n    return len(items)\n",
            "from collections.abc import (\n    Callable,\n    Sequence,\n    ValuesView,\n)\n\n\ndef count(items: Sequence[str]) -> int:\n    return len(items)\n",
            id="extends-multi-line-import-in-the-middle",
        ),
        pytest.param(
            "from typing import TYPE_CHECKING\n\nif TYPE_CHECKING:\n    from collections.abc import Mapping\n\n\ndef count(items: list[str]) -> int:\n    return len(items)\n",
            "from collections.abc import Sequence\nfrom typing import TYPE_CHECKING\n\nif TYPE_CHECKING:\n    from collections.abc import Mapping\n\n\ndef count(items: Sequence[str]) -> int:\n    return len(items)\n",
            id="type-checking-block-for-other-names",
        ),
        pytest.param(
            "import re\r\n\r\n\r\ndef count(items: list[str]) -> int:\n    return len(items)\n",
            "from collections.abc import Sequence\r\nimport re\r\n\r\n\r\ndef count(items: Sequence[str]) -> int:\n    return len(items)\n",
            id="carriage-returns",
        ),
        pytest.param(
            "from collections.abc import \\\n    Mapping\n\n\ndef count(items: list[str]) -> int:\n    return len(items)\n",
            "from collections.abc import \\\n    Mapping, Sequence\n\n\ndef count(items: Sequence[str]) -> int:\n    return len(items)\n",
            id="backslash-continued-import",
        ),
        pytest.param(
            "from collections.abc import \\\n    Set\n\n\ndef count(items: list[str]) -> int:\n    return len(items)\n",
            "from collections.abc import \\\n    Sequence, Set\n\n\ndef count(items: Sequence[str]) -> int:\n    return len(items)\n",
            id="backslash-continued-import-sorted-first",
        ),
        pytest.param(
            "from collections.abc import \\\n    Mapping; print()\n\n\ndef count(items: list[str]) -> int:\n    return len(items)\n",
            "from collections.abc import \\\n    Mapping, Sequence; print()\n\n\ndef count(items: Sequence[str]) -> int:\n    return len(items)\n",
            id="backslash-continued-import-before-a-call",
        ),
    ],
)
def test_autofix_adds_a_missing_import(tmp_path: Path, source: str, expected: str) -> None:
    path = tmp_path / "app" / "turns.py"
    fixed = fix_source(path, source, rule_ids=[_RULE])
    assert fixed == expected
    assert fix_source(path, fixed, rule_ids=[_RULE]) == fixed


def test_autofix_rewrites_a_whole_forwarding_chain(tmp_path: Path) -> None:
    source = (
        "import re\n\n\n"
        "def outer(items: list[str]) -> int:\n    return inner(items)\n\n\n"
        "def inner(items: list[str]) -> int:\n    return len(items)\n"
    )
    fixed = fix_source(tmp_path / "app" / "turns.py", source, rule_ids=[_RULE])
    assert fixed == "from collections.abc import Sequence\n" + source.replace("list[str]", "Sequence[str]")


def test_autofix_adds_every_missing_name(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    source = (
        "import re\n\n\n"
        "def count(items: list[str], labels: dict[str, int], known: set[str]) -> int:\n"
        "    return len(items) + len(labels) + len(known)\n"
    )
    expected = (
        "from collections.abc import Collection, Mapping, Sequence\nimport re\n\n\n"
        "def count(items: Sequence[str], labels: Mapping[str, int], known: Collection[str]) -> int:\n"
        "    return len(items) + len(labels) + len(known)\n"
    )
    assert fix_source(tmp_path / "app" / "turns.py", source, rule_ids=[_RULE]) == expected


def test_autofix_preserves_crlf_and_partial_fixes(tmp_path: Path) -> None:
    source = (
        "from collections.abc import Sequence\r\n\r\n\r\n"
        "def summary(items: list[str], labels: dict[str, dict]) -> int:\r\n"
        "    return len(items) + len(labels)\r\n"
    )
    expected = (
        "from collections.abc import Sequence\r\n\r\n\r\n"
        "def summary(items: Sequence[str], labels: dict[str, dict]) -> int:\r\n"
        "    return len(items) + len(labels)\r\n"
    )
    path = tmp_path / "app" / "crlf.py"
    fixed = fix_source(path, source, rule_ids=[_RULE])
    assert fixed == expected
    assert fix_source(path, fixed, rule_ids=[_RULE]) == fixed


def test_autofix_respects_suppression_and_unicode_separator(tmp_path: Path) -> None:
    suppressed = (
        "from collections.abc import Sequence\n\n\n"
        "def count(items: list[str]) -> int:  # sarj-noqa: SARJ738\n"
        "    return len(items)\n"
    )
    separated = (
        "from collections.abc import Sequence\n\n"
        "SENTINEL = 'a\u2028b'\n\n\n"
        "def count(items: list[str]) -> int:\n"
        "    return len(items)\n"
    )
    path = tmp_path / "app" / "guarded.py"
    assert fix_source(path, suppressed, rule_ids=[_RULE]) == suppressed
    assert fix_source(path, separated, rule_ids=[_RULE]) == separated


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            "def count(items: list[str]) -> int:\n    return len(items)\n\nfrom collections.abc import Sequence\n",
            id="runtime-import-after-function",
        ),
        pytest.param(
            "from collections.abc import Sequence as Seq\n\n\ndef count(items: list[str]) -> int:\n    return len(items)\n",
            id="aliased-abc-import",
        ),
        pytest.param(
            "from collections.abc import Sequence\nSequence = object\n\n\ndef count(items: list[str]) -> int:\n    return len(items)\n",
            id="module-shadowed-abc",
        ),
        pytest.param(
            "from collections.abc import Sequence\n\n\ndef count(Sequence: int, items: list[str]) -> int:\n    return Sequence + len(items)\n",
            id="parameter-shadowed-abc",
        ),
        pytest.param(
            "from collections.abc import Sequence\n\n\ndef count(items: list[str]) -> int:\n    Sequence = len(items)\n    return Sequence\n",
            id="local-shadowed-abc",
        ),
        pytest.param(
            "from collections.abc import Sequence\n\n\nclass _Box:\n    Sequence = int\n\n    def count(self, items: list[str]) -> int:\n        return len(items)\n",
            id="class-scope-shadowed-abc",
        ),
        pytest.param(
            "from collections.abc import Sequence\n\n\ndef count[Sequence](items: list[str]) -> int:\n    return len(items)\n",
            id="pep695-function-type-param-shadowed-abc",
        ),
        pytest.param(
            "from collections.abc import Sequence\n\n\nclass _Box[Sequence]:\n    def count(self, items: list[str]) -> int:\n        return len(items)\n",
            id="pep695-class-type-param-shadowed-abc",
        ),
        pytest.param(
            "from collections.abc import Sequence\n\n\nclass PublicBox:\n    def count(self, items: list[str]) -> int:\n        return len(items)\n",
            id="public-class-method-single-file",
        ),
        pytest.param(
            "from collections.abc import Sequence\n\n\nclass PublicBox:\n    def __call__(self, items: list[str]) -> int:\n        return len(items)\n",
            id="dunder-method-on-public-class",
        ),
        pytest.param(
            "from collections.abc import Sequence\n\n\nclass _Base:\n    def count(self, items: list[str]) -> int:\n        return len(items)\n\n\nclass _Child(_Base):\n    pass\n",
            id="locally-subclassed-private-class",
        ),
        pytest.param(
            "from collections.abc import Sequence\nfrom typing import List\n\n\ndef count(items: List[str]) -> int:\n    return len(items)\n",
            id="unused-typing-list-import",
        ),
        pytest.param(
            "from collections.abc import Sequence\nimport typing\n\n\ndef count(items: typing.List[str]) -> int:\n    return len(items)\n",
            id="unused-typing-module-import",
        ),
        pytest.param(
            "from collections.abc import Sequence\nfrom typing import List\n\n\ndef count(first: List[str], second: List[int]) -> int:\n    return len(first) + len(second)\n",
            id="unused-typing-list-across-multiple-candidates",
        ),
        pytest.param(
            "from collections.abc import Sequence\nItems = list\n\n\ndef count(items: Items[str]) -> int:\n    return len(items)\n",
            id="local-container-alias",
        ),
        pytest.param(
            "from collections.abc import Sequence\n\n\ndef count(items: list[str]) -> int:\n    return len(items) + len(count.__annotations__)\n",
            id="dunder-annotations-attribute",
        ),
        pytest.param(
            "from collections.abc import Sequence\n\n\ndef count(items: list[str]) -> int:\n    return len(items) + len(getattr(count, '__annotations__'))\n",
            id="dunder-annotations-getattr",
        ),
        pytest.param(
            "from collections.abc import Sequence\nfrom typing import get_type_hints\n\n\ndef count(items: list[str]) -> int:\n    return len(items) + len(get_type_hints(count))\n",
            id="get-type-hints-reference",
        ),
        pytest.param(
            "from collections.abc import Sequence\nfrom inspect import get_annotations\n\n\ndef count(items: list[str]) -> int:\n    return len(items) + len(get_annotations(count))\n",
            id="get-annotations-reference",
        ),
        pytest.param(
            "from collections.abc import Sequence\nimport inspect\n\n\ndef count(items: list[str]) -> int:\n    return len(items) + len(inspect.signature(count).parameters)\n",
            id="inspect-signature-reference",
        ),
        pytest.param(
            "from collections.abc import Callable, Sequence\n\n\ndef outer() -> list[Callable[[list[str]], int]]:\n    def inner(items: list[str]) -> int:\n        return len(items)\n\n    found = [inner]\n    return found\n",
            id="nested-function-stored",
        ),
        pytest.param(
            "from collections.abc import Mapping\nimport typing\n\n\ndef lookup(\n    key: str,\n    labels: typing  # keep\n    .Dict[str, str],\n    fallback: typing.Optional[str],\n) -> str | None:\n    return labels.get(key) or fallback\n",
            id="comment-inside-container-head",
        ),
        pytest.param(
            "# why re\nimport re\n\n\ndef count(items: list[str]) -> int:\n    return len(items)\n",
            id="comment-above-the-only-place",
        ),
        pytest.param(
            "from collections.abc import (\n    Callable,  # callbacks\n    Mapping,\n)\n\n\ndef count(items: list[str]) -> int:\n    return len(items)\n",
            id="comment-in-multi-line-import",
        ),
        pytest.param(
            "import re; import sys\n\n\ndef count(items: list[str]) -> int:\n    return len(items)\n",
            id="two-statements-on-a-line",
        ),
        pytest.param(
            "import re\n\n\ndef other(Sequence: int) -> int:\n    return Sequence\n\n\ndef count(items: list[str]) -> int:\n    return len(items)\n",
            id="name-bound-in-another-function",
        ),
        pytest.param(
            "import re\n\n\ndef other() -> object:\n    return Sequence\n\n\ndef count(items: list[str]) -> int:\n    return len(items)\n",
            id="unbound-name-already-read",
        ),
        pytest.param(
            "from fastapi import Depends\n\n\ndef count(items: list[str]) -> int:\n    return len(items)\n\n\nCOUNT = Depends(count)\n",
            id="function-passed-as-a-value",
        ),
        pytest.param(
            "from collections.abc import Sequence\n\n\ndef count(items: list[dict]) -> int:\n    return len(items)\n",
            id="bare-generic-type-argument",
        ),
        pytest.param(
            "from collections.abc import Mapping\n\n\n"
            "class Tool:\n"
            "    def _build(self, values: dict[str, str]) -> str | None:\n        return self.resolve(values)\n\n"
            "    def resolve(self, values: dict[str, str]) -> str | None:\n        return values.get('a')\n",
            id="forwarded-to-a-parameter-that-stays-mutable",
        ),
        pytest.param(
            "import re\n\n\ndef count(items: list[str]) -> int:\n    return len(items)\n\n\nfrom collections.abc import Set\n",
            id="abc-import-below-the-function",
        ),
        pytest.param(
            "import re\n\n\nclass Agent:\n    def __init__(self) -> None:\n        self.tools = [function_tool(self._pick)]\n\n    def _pick(self, ids: set[str]) -> int:\n        return len(ids)\n",
            id="method-passed-as-a-value",
        ),
        pytest.param(
            "import re\n\n\nclass Agent:\n    def _pick(self, ids: set[str]) -> int:\n        return len(ids)\n\n    tools = [function_tool(_pick)]\n",
            id="method-passed-as-a-value-in-the-class-body",
        ),
        pytest.param(
            "import re\n\n\nclass Agent:\n    @staticmethod\n    def pick(ids: set[str]) -> int:\n        return len(ids)\n\n    tools = {'pick': pick}\n",
            id="static-method-stored-in-the-class-body",
        ),
        pytest.param(
            "from collections.abc import (\n    Mapping as\n    M,\n)\n\n\ndef count(items: list[str]) -> int:\n    return len(items)\n",
            id="alias-split-over-lines",
        ),
        pytest.param(
            "import re\n\n\nclass Base:\n    def _hook(self, xs: list[str]) -> int:\n        return len(xs)\n\n\nclass Sub(Base):\n    def _hook(self, xs: list[str]) -> int:\n        xs.append('a')\n        return len(xs)\n",
            id="method-overridden-in-the-module",
        ),
    ],
)
def test_autofix_bails_out_while_keeping_diagnostic(tmp_path: Path, source: str) -> None:
    path = tmp_path / "app" / "bailout.py"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")
    findings = analyze([_RULE], [path])
    assert findings
    assert all(finding.fixes == () for finding in findings)
    assert fix_source(path, source, rule_ids=[_RULE]) == source


def test_project_analysis_fixes_non_subclassed_public_class_and_skips_subclassed(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'fixture'\nversion = '0.1.0'\n", encoding="utf-8")
    (tmp_path / "app").mkdir(parents=True, exist_ok=True)
    (tmp_path / "app" / "__init__.py").write_text("", encoding="utf-8")
    base_source = (
        "from collections.abc import Sequence\n\n\n"
        "class Subclassed:\n"
        "    def count(self, items: list[str]) -> int:\n"
        "        return len(items)\n\n\n"
        "class Leaf:\n"
        "    def count(self, items: list[str]) -> int:\n"
        "        return len(items)\n"
    )
    base_path = tmp_path / "app" / "base.py"
    child_path = tmp_path / "app" / "child.py"
    base_path.write_text(base_source, encoding="utf-8")
    child_path.write_text("from app.base import Subclassed\n\n\nclass Child(Subclassed):\n    pass\n", encoding="utf-8")
    findings = analyze([_RULE], [base_path, child_path])
    assert len(findings) == 2
    assert findings[0].fixes == ()
    assert len(findings[1].fixes) == 1
    assert "class Leaf:\n    def count(self, items: Sequence[str]) -> int:" in apply_fixes(
        base_source, findings[1].fixes
    )


def test_union_none_annotated_slot_yield_from_and_reversed_none_guard(tmp_path: Path) -> None:
    body = """\
from collections.abc import Iterator, Sequence
from typing import Annotated, Union


def helper(items: Annotated[Union[Sequence[str], None], "meta"]) -> int:
    return len(items) if items is not None else 0


def forwarder(items: Union[list[str], None]) -> int:
    return helper(items)


def stream(items: list[str]) -> Iterator[str]:
    yield from items


def guarded_lookup(key: str | None, table: dict[str, int]) -> int:
    if None is not key and key in table:
        return table[key]
    return 0
"""
    assert _check(tmp_path, body) == [9, 13, 17]
