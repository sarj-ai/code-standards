from typing import TYPE_CHECKING

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Diagnostic, Severity
from sarj_python_lint.rules.prefer_read_only_container_parameter import PreferReadOnlyContainerParameter


if TYPE_CHECKING:
    from pathlib import Path


_RULE = "prefer-read-only-container-parameter"
_HEADER = "import typing\nfrom typing import Optional, Protocol, override\n\nfrom fastapi import APIRouter\n\nrouter = APIRouter()\n\n\n"


def _check(tmp_path: Path, body: str, name: str = "app/replies.py") -> list[int]:
    path = tmp_path / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_HEADER + body, encoding="utf-8")
    return [finding.line - _HEADER.count("\n") for finding in analyze([_RULE], [path])]


def test_documented_examples() -> None:
    def analyze_examples(rule_ids: list[str], paths: list[Path]) -> list[Diagnostic]:
        findings = analyze(rule_ids, paths)
        assert all(finding.severity is Severity.WARNING for finding in findings)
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
        "def isinstance_check(words: list[str]) -> bool:\n    return isinstance(words, list)\n",
    ],
)
def test_ignores_a_parameter_that_is_written_escapes_or_is_not_a_container(tmp_path: Path, body: str) -> None:
    assert _check(tmp_path, body) == []


def test_ignores_tests(tmp_path: Path) -> None:
    body = "def first(items: list[str]) -> str:\n    return items[0]\n"
    assert _check(tmp_path, body, name="tests/test_replies.py") == []


_COUNTERS = """\
from collections.abc import Iterable, Mapping, Sequence
from typing import AbstractSet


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

    def forward(self, words: list[str]) -> int:
        return self.count(words)

    def keep(self, words: list[str]) -> None:
        self.grow(words)

    def grow(self, words: list[str]) -> None:
        words.append("x")
"""


def _check_forwarding(tmp_path: Path, body: str) -> list[int]:
    (tmp_path / "app").mkdir(parents=True, exist_ok=True)
    (tmp_path / "app" / "__init__.py").write_text("", encoding="utf-8")
    (tmp_path / "app" / "counters.py").write_text(_COUNTERS, encoding="utf-8")
    header = "from app.counters import Counter, count, count_maybe, grow, known, lookup, total, wrapped\n\n\n"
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
        "def forward(names: set[str]) -> bool:\n    return known('a', names)\n",
        "def forward(values: list[int]) -> int:\n    return total(values) + len(values)\n",
        "def forward(words: list[str]) -> int:\n    return Counter(words).size\n",
        "def forward(words: list[str]) -> int:\n    return count(words[1:])\n",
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
        "def forward(words: list[str], counter: Counter) -> int:\n    return counter.count(words)\n",
    ],
)
def test_ignores_a_container_parameter_forwarded_to_a_mutable_or_unknown_parameter(tmp_path: Path, body: str) -> None:
    assert _check_forwarding(tmp_path, body) == []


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
