from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_mutable_module_state import NoMutableModuleState


def _check(source: str, path: str = "app/state.py"):
    return NoMutableModuleState().check(Path(path), source)


def test_documented_examples() -> None:
    verify_native_rule(NoMutableModuleState, analyze)


@pytest.mark.parametrize(
    ("source", "expected_lines"),
    [
        (
            """\
_engine: object | None = None


def init_engine(engine: object) -> None:
    global _engine
    _engine = engine
""",
            [5],
        ),
        (
            """\
_cache: dict[str, int] = {}
_seen: set[str] = set()
_items: list[str] = []


def record(key: str) -> None:
    _cache[key] = 1
    _seen.add(key)
    _items.append(key)
""",
            [1, 2, 3],
        ),
        (
            """\
from collections import defaultdict

_buckets: defaultdict[str, list[int]] = defaultdict(list)


def push(key: str, value: int) -> None:
    _buckets[key].append(value)
""",
            [3],
        ),
    ],
)
def test_flags_global_and_mutated_module_containers(source: str, expected_lines: list[int]) -> None:
    findings = _check(source)
    assert [f.line for f in findings] == expected_lines
    assert all(f.code == "SARJ733" and f.severity is Severity.WARNING for f in findings)


@pytest.mark.parametrize(
    "source",
    [
        """\
from weakref import WeakKeyDictionary, WeakValueDictionary

_WEAK_KEYS: WeakKeyDictionary[object, int] = WeakKeyDictionary()
_WEAK_VALUES: WeakValueDictionary[str, object] = WeakValueDictionary()


def remember(owner: object, key: str) -> None:
    _WEAK_KEYS[owner] = 1
    _WEAK_VALUES[key] = owner
""",
        """\
_CACHE: dict[str, int] = {}


def shadow_local() -> dict[str, int]:
    _CACHE: dict[str, int] = {}
    _CACHE["a"] = 1
    return _CACHE
""",
        """\
_EMPTY: dict[str, int] = {}


def read_only(key: str) -> int:
    return _EMPTY.get(key, 0)
""",
        """\
_STATE: object | None = None


def configure(value: object) -> None:
    global _STATE  # sarj-noqa: SARJ733 -- process bootstrap hook
    _STATE = value
""",
        """\
_CACHE: dict[str, int] = {}  # sarj-noqa: SARJ733 -- bounded by fixed enum keys


def put(key: str, value: int) -> None:
    _CACHE[key] = value
""",
        "# @generated\n_X = None\ndef f():\n    global _X\n    _X = 1\n",
        "def broken(:\n",
    ],
)
def test_accepts_weak_caches_local_shadows_readonly_and_exclusions(source: str) -> None:
    assert _check(source) == []


def test_skips_test_files() -> None:
    source = "_X = None\ndef f() -> None:\n    global _X\n    _X = 1\n"
    assert _check(source, path="tests/test_state.py") == []
