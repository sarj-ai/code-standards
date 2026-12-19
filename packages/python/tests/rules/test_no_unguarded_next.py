from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_unguarded_next import NoUnguardedNext


def _check(source: str, path: str = "app/service.py"):
    return NoUnguardedNext().check(Path(path), source)


def test_documented_examples() -> None:
    verify_native_rule(NoUnguardedNext, analyze)


@pytest.mark.parametrize(
    ("source", "expected_snippet"),
    [
        pytest.param(
            """
def pick(items):
    return next(x for x in items if x > 0)
""",
            "filtered generator expression",
            id="filtered-genexp",
        ),
        pytest.param(
            """
def first_id(items):
    return next(x.id for x in items)
""",
            "generator expression",
            id="unfiltered-genexp",
        ),
        pytest.param(
            """
def first_item(items):
    return next(iter(items))
""",
            "next(iter(...))",
            id="unguarded-iter",
        ),
        pytest.param(
            """
def first_match(pred, items):
    return next(filter(pred, items))
""",
            "next(filter(...))",
            id="unguarded-filter",
        ),
        pytest.param(
            """
def last_item(items):
    return next(reversed(items))
""",
            "next(reversed(...))",
            id="unguarded-reversed",
        ),
        pytest.param(
            """
def first_pair(items):
    return next(enumerate(items))
""",
            "next(enumerate(...))",
            id="unguarded-enumerate",
        ),
        pytest.param(
            """
def first_mapped(fn, items):
    return next(map(fn, items))
""",
            "next(map(...))",
            id="unguarded-map",
        ),
        pytest.param(
            """
def first_zipped(left, right):
    return next(zip(left, right))
""",
            "next(zip(...))",
            id="unguarded-zip",
        ),
        pytest.param(
            """
from contextlib import contextmanager

@contextmanager
def managed(stream):
    first = next(stream)
    yield first
""",
            "PEP 479",
            id="next-inside-generator",
        ),
        pytest.param(
            """
def stream_head(stream):
    if stream:
        yield next(stream)
""",
            "PEP 479",
            id="bare-iterator-truthy-inside-generator",
        ),
        pytest.param(
            """
def heads(streams):
    return list(next(s) for s in streams)
""",
            "PEP 479",
            id="next-inside-genexp",
        ),
        pytest.param(
            """
def outer_iter_source(sources):
    return (x for x in next(iter(sources)))
""",
            "next(iter(...))",
            id="next-in-genexp-first-iter",
        ),
        pytest.param(
            """
async def forward(stream):
    yield await anext(stream)
""",
            "PEP 525",
            id="await-anext-inside-async-generator",
        ),
        pytest.param(
            """
async def find_async(items):
    return await anext(x async for x in items if x)
""",
            "StopAsyncIteration",
            id="filtered-async-genexp-anext",
        ),
        pytest.param(
            """
async def first_async(items):
    return await anext(aiter(items))
""",
            "anext(aiter(...))",
            id="unguarded-aiter-anext",
        ),
        pytest.param(
            """
def exhaustible_any(items):
    it = iter(items)
    if any(x > 0 for x in it):
        return next(x for x in it if x > 0)
    return None
""",
            "filtered generator expression",
            id="any-guard-exhaustible-iterator",
        ),
        pytest.param(
            """
def invalidated_any(items):
    if not any(x > 0 for x in items):
        return None
    items.clear()
    return next(x for x in items if x > 0)
""",
            "filtered generator expression",
            id="any-guard-invalidated",
        ),
        pytest.param(
            """
import itertools

def empty_cycle():
    yield next(itertools.cycle([]))
""",
            "PEP 479",
            id="cycle-empty-inside-generator",
        ),
        pytest.param(
            """
import itertools

def repeat_kwargs(kw):
    yield next(itertools.repeat("x", **kw))
""",
            "PEP 479",
            id="repeat-kwargs-inside-generator",
        ),
        pytest.param(
            """
def spaced_call(items):
    return next (x for x in items if x)
""",
            "filtered generator expression",
            id="whitespace-before-paren",
        ),
    ],
)
def test_flags_unguarded_next(source: str, expected_snippet: str) -> None:
    [finding] = _check(source)

    assert finding.code == "SARJ717"
    assert finding.severity is Severity.ERROR
    assert expected_snippet in finding.message


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            """
def pick(items):
    return next((x for x in items if x > 0), None)
""",
            id="with-default",
        ),
        pytest.param(
            """
def pick(items):
    try:
        return next(x for x in items if x > 0)
    except StopIteration:
        return None
""",
            id="try-except-stop-iteration",
        ),
        pytest.param(
            """
import contextlib

def suppressed_and_base(items):
    with contextlib.suppress(StopIteration):
        next(iter(items))
    try:
        return next(iter(items))
    except BaseException:
        return None
""",
            id="contextlib-suppress-and-base-exception",
        ),
        pytest.param(
            """
def first_if_present(items):
    if items:
        return next(iter(items))
    return None
""",
            id="if-truthy-guard",
        ),
        pytest.param(
            """
def only_item(items):
    return next(iter(items)) if len(items) == 1 else None
""",
            id="ifexp-len-guard",
        ),
        pytest.param(
            """
MAX_ITEMS = 64

def evict_oldest(cache: dict[str, int]):
    if len(cache) >= MAX_ITEMS:
        cache.pop(next(iter(cache)))
""",
            id="constant-len-threshold-guard",
        ),
        pytest.param(
            """
def early_exit(items):
    if not items:
        return None
    return next(iter(items))
""",
            id="early-return-guard",
        ),
        pytest.param(
            """
def guarded_by_any(flag, items):
    if flag and any(item.kind in {"a", "b"} for item in items):
        return next(item.kind for item in items if item.kind in {"a", "b"})
    return None
""",
            id="any-guard-if",
        ),
        pytest.param(
            """
def guarded_by_any_early_exit(items):
    if not any(x > 0 for x in items):
        return None
    return next(x for x in items if x > 0)
""",
            id="any-guard-early-exit",
        ),
        pytest.param(
            """
def fallback_tuple(a):
    return next(x for x in (a, 1) if x is not None)
""",
            id="filtered-not-none-tuple",
        ),
        pytest.param(
            """
import itertools

def gen(xs):
    counter = itertools.count(1)
    yield next(counter)
    yield next(itertools.repeat("x"))
    yield next(itertools.repeat("x", None))
    yield next(itertools.repeat("x", times=None))
    yield next(itertools.cycle((1, 2)))
    yield next(x for x in (1, 2))
    yield next(itertools.chain(xs, (0,)))
    if xs:
        yield next(reversed(xs))
""",
            id="infinite-itertools-and-nonempty-in-generator",
        ),
        pytest.param(
            """
def lambda_in_generator(stream):
    pull = lambda it: next(it)
    yield pull(stream)
""",
            id="lambda-inside-generator",
        ),
        pytest.param(
            """
import asyncio

async def schedule_anext(frames):
    task = asyncio.ensure_future(anext(frames))
    yield task
""",
            id="non-awaited-anext-in-async-generator",
        ),
        pytest.param(
            """
from contextlib import suppress

async def guarded_anext(stream, items):
    try:
        yield await anext(stream)
    except StopAsyncIteration:
        return
    with suppress(StopAsyncIteration):
        yield await anext(stream)
    yield await anext((x async for x in items if x), None)
""",
            id="guarded-anext-and-default",
        ),
        pytest.param(
            """
def guarded_genexp_first_iter(sources):
    if sources:
        return (x for x in next(iter(sources)))
    return ()
""",
            id="genexp-first-iter-guarded",
        ),
        pytest.param(
            """
def guarded_wrappers(left, right):
    if left and right:
        return (
            next(reversed(left)),
            next(enumerate(left)),
            next(map(str, left, right)),
            next(zip(left, right)),
            next(x.id for x in left),
        )
    return None
""",
            id="guarded-wrappers-and-unfiltered-genexp",
        ),
        pytest.param(
            """
def literal_iter():
    return next(iter((1, 2, 3)))
""",
            id="nonempty-literal",
        ),
        pytest.param(
            """
from itertools import groupby

def dedupe(items):
    return tuple(next(group) for _, group in groupby(items, key=lambda item: item[0]))
""",
            id="single-next-on-fresh-groupby-genexp",
        ),
        pytest.param(
            """
import itertools

def first_per_group(items):
    for _, group in itertools.groupby(items):
        yield next(group)
""",
            id="single-next-on-fresh-groupby-generator-loop",
        ),
        pytest.param(
            """
def custom_next(stream):
    next = lambda it: 0
    return next(x for x in stream if x)
""",
            id="shadowed-next",
        ),
    ],
)
def test_allows_guarded_or_total_next(source: str) -> None:
    assert _check(source) == []


def test_flags_second_next_on_groupby_iterator() -> None:
    source = """
from itertools import groupby

def pairs(items):
    for _, group in groupby(items):
        yield (next(group), next(group))
"""
    assert [(d.line, d.code) for d in _check(source)] == [(6, "SARJ717"), (6, "SARJ717")]


def test_flags_groupby_next_inside_nested_loop() -> None:
    source = """
from itertools import groupby

def repeated(items):
    for _, group in groupby(items):
        for _ in range(2):
            yield next(group)
"""
    assert [(d.line, d.code) for d in _check(source)] == [(7, "SARJ717")]


def test_skips_tests_generated_and_malformed_files() -> None:
    bad = "def f(xs):\n    return next(x for x in xs if x)\n"
    assert _check(bad, path="tests/test_service.py") == []
    assert _check("# Generated by tool. Do not edit.\n" + bad, path="app/service.py") == []
    assert _check("def f(:\n", path="app/bad.py") == []


def test_inline_noqa_suppression(tmp_path: Path) -> None:
    target = tmp_path / "app" / "service.py"
    target.parent.mkdir(parents=True)
    target.write_text("def pick(items):\n    return next(x for x in items if x > 0)  # sarj-noqa: SARJ717\n")

    assert analyze(["no-unguarded-next"], [target]) == []


def test_cross_module_imported_nonempty_enum_and_constant(tmp_path: Path) -> None:
    pkg = tmp_path / "app"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("")
    (pkg / "constants.py").write_text(
        "from enum import StrEnum\n"
        "\n"
        "class Role(StrEnum):\n"
        "    USER = 'user'\n"
        "    ASSISTANT = 'assistant'\n"
        "\n"
        "class EmptyRole(StrEnum):\n"
        "    pass\n"
        "\n"
        "DEFAULT_ROLES = ('user', 'assistant')\n"
        "EMPTY_ROLES: tuple[str, ...] = ()\n"
    )
    consumer = pkg / "consumer.py"
    consumer.write_text(
        "from app.constants import DEFAULT_ROLES, EMPTY_ROLES, EmptyRole, Role\n"
        "\n"
        "def first_role() -> Role:\n"
        "    return next(iter(Role))\n"
        "\n"
        "def first_default() -> str:\n"
        "    return next(r for r in DEFAULT_ROLES)\n"
        "\n"
        "def first_empty_enum():\n"
        "    return next(iter(EmptyRole))\n"
        "\n"
        "def first_empty_tuple() -> str:\n"
        "    return next(r for r in EMPTY_ROLES)\n"
    )

    findings = analyze(["no-unguarded-next"], [pkg])
    assert [(d.path.name, d.line, d.code) for d in findings] == [
        ("consumer.py", 10, "SARJ717"),
        ("consumer.py", 13, "SARJ717"),
    ]
