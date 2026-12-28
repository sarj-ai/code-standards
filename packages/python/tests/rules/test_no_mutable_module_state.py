from pathlib import Path

import pytest

from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_mutable_module_state import NoMutableModuleState


def _check(source: str, path: str = "app/state.py"):
    return NoMutableModuleState().check(Path(path), source)


@pytest.mark.parametrize(
    ("source", "expected_lines"),
    [
        (
            """\
_cache: dict[str, int] = {}
_seen: set[str] = set()
_items: list[str] = []
_explicit_dict = dict()
_explicit_list = list()
_buf = bytearray()


def record(key: str) -> None:
    _cache[key] = 1
    _seen.add(key)
    _items.append(key)
    _explicit_dict[key] = 1
    _explicit_list.append(key)
    _buf.extend(b"x")
""",
            [1, 2, 3, 4, 5, 6],
        ),
        (
            """\
_env = {"mode": "base"}
_tags = ["a"]
_flags = {"x"}
_derived = dict(mode="worker")
_squares = {k: k for k in range(2)}


def configure(key: str) -> None:
    _env["path"] = key
    _tags.append(key)
    _flags.add(key)
    _derived["path"] = key
    _squares[3] = 9
""",
            [1, 2, 3, 4, 5],
        ),
        (
            """\
from collections import OrderedDict, defaultdict

_cache = dict[str, int]()
_items = list[str]()
_seen = set[str]()
_pending = OrderedDict[str, str]()
_buckets = defaultdict[str, list[int]](list)


def push(key: str, value: int) -> None:
    _cache[key] = value
    _items.append(key)
    _seen.add(key)
    _pending[key] = str(value)
    _buckets[key].append(value)
""",
            [3, 4, 5, 6, 7],
        ),
        (
            """\
from collections import Counter, OrderedDict, defaultdict, deque

_buckets: defaultdict[str, list[int]] = defaultdict(list)
_window: deque[int] = deque(maxlen=10)
_order: OrderedDict[str, int] = OrderedDict()
_counts: Counter[str] = Counter()
_dunder_set: dict[str, int] = {}
_dunder_del: dict[str, int] = {"a": 1}


def mutate(key: str, value: int) -> None:
    _buckets[key].append(value)
    _window.rotate(1)
    _order.move_to_end(key)
    _counts.subtract({key: 1})
    _dunder_set.__setitem__(key, value)
    _dunder_del.__delitem__("a")
""",
            [3, 4, 5, 6, 7, 8],
        ),
        (
            """\
_cache: dict[str, int] = {"a": 1}
_counts: dict[str, int] = {"a": 0}


def update(key: str) -> None:
    del _cache[key]
    _counts[key] += 1
""",
            [1, 2],
        ),
        (
            """\
_async_cache: dict[str, int] = {}
_method_cache: dict[str, int] = {}
_nested_cache: dict[str, int] = {}
_lambda_cache: dict[str, int] = {}
_comp_cache: list[int] = []


async def put_async(key: str) -> None:
    _async_cache[key] = 1


class Handler:
    def handle(self, key: str) -> None:
        _method_cache[key] = 1


def outer(key: str) -> None:
    def inner() -> None:
        _nested_cache[key] = 1
    inner()


reset = lambda: _lambda_cache.clear()


def fill(items: list[int]) -> list[None]:
    return [_comp_cache.append(item) for item in items]
""",
            [1, 2, 3, 4, 5],
        ),
        (
            """\
_cache: dict[str, int] = {}


def update(key: str, value: int) -> None:
    global _cache
    _cache[key] = value
""",
            [1],
        ),
        (
            """\
_cache: dict[str, int] = {}


class Service:
    _cache: dict[str, int] = {}

    def put(self, key: str, value: int) -> None:
        _cache[key] = value
""",
            [1],
        ),
        (
            """\
_items = [1]
_nested = [[]]
_lookup = {slice(1): []}
_shared = [[]]
_switch = []
if enabled:
    _switch = {slice(1): []}


def update() -> None:
    _items[:] = [2]
    _nested[:][0].append(1)
    _lookup[:1].append(1)
    _shared[:][0] += [1]
    _switch[:1].append(1)
""",
            [1, 2, 3, 4, 5],
        ),
        (
            """\
_a = _b = {}


def put(key: str, value: int) -> None:
    _b[key] = value
""",
            [1],
        ),
    ],
)
def test_flags_mutated_module_containers(source: str, expected_lines: list[int]) -> None:
    findings = _check(source)
    assert [f.line for f in findings] == expected_lines
    assert all(f.code == "SARJ733" and f.severity is Severity.ERROR for f in findings)


@pytest.mark.parametrize(
    "source",
    [
        """\
_items = [1]
_numbers = list[int]()
_names = [str(i) for i in range(2)]
_buffer = bytearray()


def update_copies() -> None:
    _items[:].append(2)
    _numbers[1:][:].sort()
    del _names[::-1][0]
    _buffer[:1].clear()
""",
        """\
_engine: object | None = None


def init_engine(engine: object) -> None:
    global _engine
    _engine = engine
""",
        """\
from weakref import WeakKeyDictionary, WeakSet, WeakValueDictionary

_WEAK_KEYS: WeakKeyDictionary[object, int] = WeakKeyDictionary()
_WEAK_VALUES: WeakValueDictionary[str, object] = WeakValueDictionary()
_WEAK_SET: WeakSet[object] = WeakSet()


def remember(owner: object, key: str) -> None:
    _WEAK_KEYS[owner] = 1
    _WEAK_VALUES[key] = owner
    _WEAK_SET.add(owner)
""",
        """\
_CACHE: dict[str, int] = {}


def shadow_local() -> dict[str, int]:
    _CACHE: dict[str, int] = {}
    _CACHE["a"] = 1
    return _CACHE
""",
        """\
_CACHE: dict[str, int] = {}


def shadow_param(_CACHE: dict[str, int]) -> None:
    _CACHE["a"] = 1
""",
        """\
_CACHE: dict[str, int] = {}


def outer() -> None:
    _CACHE: dict[str, int] = {}

    def inner() -> None:
        _CACHE["a"] = 1

    inner()
""",
        """\
_CACHE: dict[str, int] = {}


def make_cls() -> type:
    class Local:
        _CACHE: dict[str, int] = {}
        _CACHE["a"] = 1

    return Local
""",
        """\
_EMPTY: dict[str, int] = {}
_DATA: dict[str, int] = {"a": 1}


def read_only(key: str) -> int:
    return _EMPTY.get(key, 0) + _DATA.get(key, 0)
""",
        """\
def dict() -> object:
    return object()


_x = dict()


def mutate() -> None:
    _x.clear()
""",
        """\
_CACHE: dict[str, int] = {}
_CACHE["a"] = 1


def read_only(key: str) -> int:
    return _CACHE.get(key, 0)
""",
        """\
_CACHE: dict[str, int] = {}  # sarj-noqa: SARJ733 -- bounded by fixed enum keys


def put(key: str, value: int) -> None:
    _CACHE[key] = value
""",
        "# @generated\n_CACHE: dict[str, int] = {}\ndef f() -> None:\n    _CACHE['a'] = 1\n",
        "def broken(:\n",
    ],
)
def test_accepts_non_mutated_shadowed_weak_and_deferred_patterns(source: str) -> None:
    assert _check(source) == []


@pytest.mark.parametrize("path", ["tests/test_state.py", "app/fakes.py"])
def test_skips_test_and_test_support_files(path: str) -> None:
    source = "_CACHE: dict[str, int] = {}\ndef f() -> None:\n    _CACHE['a'] = 1\n"
    assert _check(source, path=path) == []
