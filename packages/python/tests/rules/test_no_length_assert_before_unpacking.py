from dataclasses import replace
from typing import TYPE_CHECKING, Final

import pytest

from sarj_python_lint.__main__ import analyze
from sarj_python_lint._fixes import apply_fixes
from sarj_python_lint.autofix import fix_source
from sarj_python_lint.rule_base import AutofixPolicy, Severity
from sarj_python_lint.rules.no_length_assert_before_unpacking import NoLengthAssertBeforeUnpacking


if TYPE_CHECKING:
    from pathlib import Path

    from sarj_python_lint.rule_base import Diagnostic


_HEAD: Final = "def test_search(store, found) -> None:\n"


def _analyze(root: Path, source: str, *, filename: str = "tests/test_search.py") -> list[Diagnostic]:
    target = root / filename
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(source, encoding="utf-8")
    return analyze([NoLengthAssertBeforeUnpacking.id], [target])


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("assert len(found) == 1\n    match = found[0]", "[match] = found"),
        ("assert len(store.rows) == 1\n    row = store.rows[0]", "[row] = store.rows"),
        ("assert len(found['tea']) == 1\n    row = found['tea'][0]", "[row] = found['tea']"),
        ("assert len(found) == 2\n    first, second = found", "first, second = found"),
        ("assert len(found) == 1\n    (match,) = found", "(match,) = found"),
        ("assert len(found) == 1\n    [match] = found", "[match] = found"),
        ("assert len(found) == 2\n    (name, score), store.last = found", "(name, score), store.last = found"),
        ("if store:\n        assert len(found) == 1\n        m = found[0]", "if store:\n        [m] = found"),
        (
            "if store:\n        pass\n    else:\n        assert len(found) == 1\n        m = found[0]",
            "if store:\n        pass\n    else:\n        [m] = found",
        ),
        (
            "for _ in store:\n        assert len(found) == 1\n        m = found[0]",
            "for _ in store:\n        [m] = found",
        ),
        ("while store:\n        assert len(found) == 1\n        m = found[0]", "while store:\n        [m] = found"),
        ("with store:\n        assert len(found) == 1\n        m = found[0]", "with store:\n        [m] = found"),
        ("with store():\n        assert len(found) == 1\n        m = found[0]", "with store():\n        [m] = found"),
        (
            "match store:\n        case _:\n            assert len(found) == 1\n            m = found[0]",
            "match store:\n        case _:\n            [m] = found",
        ),
        (
            "def read():\n        assert len(found) == 1\n        m = found[0]\n        return m",
            "def read():\n        [m] = found\n        return m",
        ),
        ("assert len(\n        store\n        .rows\n    ) == 1\n    row = store.rows[0]", "[row] = store.rows"),
        ("assert len((store\n    .rows)) == 1\n    row = store.rows[0]", "[row] = store.rows"),
        ("assert len(found) == 2\n    (\n        first,\n        last,\n    ) = found", "(first, last) = found"),
        ("assert len(found) == 1\n    match = found[\n        0\n    ]", "[match] = found"),
        (
            "found: list[dict[str, int]]\n    assert len(found) == 1\n    m = found[0]",
            "found: list[dict[str, int]]\n    [m] = found",
        ),
        (
            "found = store.predict()\n    assert len(found) == 1\n    m = found[0]",
            "found = store.predict()\n    [m] = found",
        ),
        ("other = {}\n    assert len(found) == 1\n    m = found[0]", "other = {}\n    [m] = found"),
        ("print('شاي')\n    assert len(found) == 1\n    m = found[0]", "print('شاي')\n    [m] = found"),
    ],
)
def test_unpacks_instead_of_counting(tmp_path: Path, before: str, after: str) -> None:
    source = f"{_HEAD}    {before}\n"
    [finding] = _analyze(tmp_path, source)
    fixed = apply_fixes(source, finding.fixes)

    assert (finding.code, finding.severity) == ("SARJ815", Severity.WARNING)
    assert fixed == f"{_HEAD}    {after}\n"
    assert _analyze(tmp_path, fixed) == []


def test_reports_async_blocks_and_methods(tmp_path: Path) -> None:
    source = """\
class TestSearch:
    async def test_search(self, store, found):
        assert len(found) == 1
        zeroth = found[0]
        async with store:
            assert len(found) == 1
            first = found[0]
        async for _ in store:
            assert len(found) == 1
            second = found[0]
        async with pytest.raises(ValueError):
            assert len(found) == 1
            third = found[0]
"""

    assert [(finding.line, finding.col) for finding in _analyze(tmp_path, source)] == [(3, 9), (6, 13), (9, 13)]


@pytest.mark.parametrize(
    "statements",
    [
        "assert len(found) == 1  # one title matches\n    match = found[0]",
        "assert len(found) == 1\n    # The best match.\n    match = found[0]",
        "assert len(found) == 1\n    match = found[0]  # the best match",
        "assert len(found) == 1\n    match = found[\n        0  # the best match\n    ]",
    ],
)
def test_keeps_comments(tmp_path: Path, statements: str) -> None:
    [finding] = _analyze(tmp_path, f"{_HEAD}    {statements}\n")

    assert finding.fixes == ()


@pytest.mark.parametrize(
    "statements",
    [
        "assert len(found) == 1, store.log\n    match = found[0]",
        "assert len(found) == 1\n    store.close()\n    match = found[0]",
        "assert len(found) == 1\n    assert found[0].score == 1",
        "assert len(found) == 1\n    score = found[0].score",
        "assert len(found) == 1\n    match = found[-1]",
        "assert len(found) == 1\n    match = found[1]",
        "assert len(found) == 1\n    match = found[False]",
        "assert len(store.take().rows) == 1\n    match = store.take().rows[0]",
        "assert len(found) == True\n    match = found[0]",
        "assert len(found) == 1\n    match = store[0]",
        "assert len(found) == 2\n    match = found[0]",
        "assert len(found) == 1\n    match: str = found[0]",
        "assert len(found) == 1\n    match = other = found[0]",
        "assert len(found) == 1\n    store.match = found[0]",
        "assert len(found) >= 1\n    match = found[0]",
        "assert len(found) == store.size\n    first, second = found",
        "assert len(found) == 3\n    first, second = found",
        "assert len(found) == 2\n    first, *rest = found",
        "assert len(found) == 2\n    first, second = store",
        "assert len(found) == 2\n    pair = found",
        "assert len(store.take()) == 1\n    match = store.take()[0]",
        "assert len(found[store.pop()]) == 1\n    match = found[store.pop()][0]",
        "assert found.size == 1\n    match = found[0]",
        "assert sum(found) == 1\n    match = found[0]",
        "match = found[0]\n    assert len(found) == 1",
        "found = {0: 'tea'}\n    assert len(found) == 1\n    match = found[0]",
        "found = {key: key for key in store}\n    assert len(found) == 1\n    match = found[0]",
        "found = dict(store)\n    assert len(found) == 1\n    match = found[0]",
        "found = Counter(store)\n    assert len(found) == 1\n    match = found[0]",
        "found = collections.defaultdict(int, {0: 7})\n    assert len(found) == 1\n    match = found[0]",
        "found = dict.fromkeys(store)\n    assert len(found) == 1\n    match = found[0]",
        "found = {0: 'tea'} | store\n    assert len(found) == 1\n    match = found[0]",
        "found = store | {0: 'tea'}\n    assert len(found) == 1\n    match = found[0]",
        "found = other = {0: 'tea'}\n    assert len(found) == 1\n    match = found[0]",
        "store.rows = {0: 'tea'}\n    assert len(store.rows) == 1\n    match = store.rows[0]",
        "print(found := {0: 'tea'})\n    assert len(found) == 1\n    match = found[0]",
        "store.rows = (found := {0: 'tea'})\n    assert len(store.rows) == 1\n    match = store.rows[0]",
        "found: dict = store.load()\n    assert len(found) == 1\n    match = found[0]",
        "found: 'dict[int, str]' = store.load()\n    assert len(found) == 1\n    match = found[0]",
        "found: dict[int, str] | None = store.load()\n    assert len(found) == 1\n    match = found[0]",
        "found: None | dict[int, str] = store.load()\n    assert len(found) == 1\n    match = found[0]",
        "found: dict[int, str] = store.load()\n    assert len(found) == 1\n    match = found[0]",
        "found: Mapping[int, str] = store.load()\n    assert len(found) == 1\n    match = found[0]",
        "try:\n        assert len(found) == 1\n        match = found[0]\n    finally:\n        store.close()",
        "try:\n        if store:\n            assert len(found) == 1\n            m = found[0]\n    finally:\n        store.close()",
        "try:\n        if store:\n            assert len(found) == 1\n            m = found[0]\n    except* ValueError:\n        pass",
        "with store, pytest.raises(ValueError):\n        assert len(found) == 1\n        match = found[0]",
        "with pytest.raises(ValueError):\n        assert len(found) == 1\n        match = found[0]",
        "with raises(ValueError):\n        assert len(found) == 1\n        match = found[0]",
        "with suppress(Exception):\n        assert len(found) == 1\n        match = found[0]",
        "with pytest.RaisesGroup(ValueError):\n        assert len(found) == 1\n        match = found[0]",
        "with self.assertRaises(ValueError):\n        assert len(found) == 1\n        match = found[0]",
        "with self.assertRaisesRegex(ValueError, 'x'):\n        assert len(found) == 1\n        match = found[0]",
        "retry(store, AssertionError)\n    assert len(found) == 1\n    match = found[0]",
    ],
)
def test_ignores_checks_that_unpacking_does_not_replace(tmp_path: Path, statements: str) -> None:
    assert _analyze(tmp_path, f"{_HEAD}    {statements}\n") == []


def test_ignores_a_mapping_parameter(tmp_path: Path) -> None:
    source = "def check(found: dict[int, str]) -> None:\n    assert len(found) == 1\n    match = found[0]\n"

    assert _analyze(tmp_path, source) == []


@pytest.mark.parametrize("filename", ["app/search.py", "tests/helpers.py"])
def test_ignores_other_modules(tmp_path: Path, filename: str) -> None:
    source = f"{_HEAD}    assert len(found) == 1\n    match = found[0]\n"

    assert _analyze(tmp_path, source, filename=filename) == []


_REPEATED: Final = """\
async def test_search(store):
    results = [row async for row in store if row.active]
    assert len(results) == 1
    assert results[0].name == "شاي"
    assert results[0].metadata["region"] is None
"""


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            _REPEATED,
            """\
async def test_search(store):
    [only_match] = [row async for row in store if row.active]
    assert only_match.name == "شاي"
    assert only_match.metadata["region"] is None
""",
        ),
        (
            """\
async def test_search(store):
    results = await store.search()
    assert len(results) == 1
    assert results[0].name == "شاي"
    assert results[0].score == 0.5
""",
            """\
async def test_search(store):
    [only_match] = await store.search()
    assert only_match.name == "شاي"
    assert only_match.score == 0.5
""",
        ),
        (
            """\
async def test_search(store):
    async with store:
        results = store.rows
        assert len(results) == 1
        assert results[0].name == "شاي"
        assert results[0].score == 0.5
""",
            """\
async def test_search(store):
    async with store:
        [only_match] = store.rows
        assert only_match.name == "شاي"
        assert only_match.score == 0.5
""",
        ),
        (
            """\
def test_search(store):
    results = store.rows
    assert len(results) == 1
    assert isinstance(results[0], Item)
    assert "شاي" in results[0].name
    assert (results[0].name, results[0].score) == ("شاي", 0.5)
    assert results[0].active
""",
            """\
def test_search(store):
    [only_match] = store.rows
    assert isinstance(only_match, Item)
    assert "شاي" in only_match.name
    assert (only_match.name, only_match.score) == ("شاي", 0.5)
    assert only_match.active
""",
        ),
        (
            """\
def test_search(store):
    results = store.rows
    assert len(results) == 1
    assert results[0].name == results[0].other, "keep message"
    assert results[0].call_id.startswith("call_"), f"bad {results[0].call_id}"
""",
            """\
def test_search(store):
    [only_match] = store.rows
    assert only_match.name == only_match.other, "keep message"
    assert only_match.call_id.startswith("call_"), f"bad {only_match.call_id}"
""",
        ),
    ],
)
def test_suggests_naming_the_only_match(tmp_path: Path, source: str, expected: str) -> None:
    [finding] = _analyze(tmp_path, source)
    [fix] = finding.fixes
    assert (finding.code, fix.safety) == ("SARJ815", AutofixPolicy.SUGGESTION)
    fixed = apply_fixes(source, [replace(fix, safety=AutofixPolicy.SAFE)])
    assert fixed == expected
    assert _analyze(tmp_path, fixed) == []


@pytest.mark.parametrize(
    "source",
    [
        _REPEATED.replace("active]", "active]  # retained"),
        _REPEATED.replace("assert results[0].name", "assert(results)[0].name"),
        _REPEATED.replace("assert results[0].name", "assert not(results)[0].name"),
        _REPEATED.replace("results[0].name", "results[0]in store"),
        _REPEATED.replace("store):", "store, only_match):"),
        _REPEATED.replace("store):", "store, \uff4f\uff4e\uff4c\uff59_\uff4d\uff41\uff54\uff43\uff48):"),
        _REPEATED.replace("active]\n    ", "active]; "),
        _REPEATED.replace("assert len(results) == 1\n    ", "assert len(results) == 1; "),
        _REPEATED.replace("assert len(results) == 1", "assert (\n        len(results) == 1\n    )"),
        _REPEATED.replace(
            'assert results[0].metadata["region"] is None',
            'assert (\n        results[0].metadata["region"]\n        is None  # trailing note\n    )',
        ),
    ],
)
def test_preserves_comments_bindings_and_shared_lines(tmp_path: Path, source: str) -> None:
    [finding] = _analyze(tmp_path, source)
    assert finding.fixes == ()


def test_safe_autofix_only_rewrites_direct_unpacking(tmp_path: Path) -> None:
    source = """\
def test_mixed(store, found):
    assert len(found) == 1
    match = found[0]
    assert match.score == 0.5
    results = store.get()
    assert len(results) == 1
    assert results[0].name == "شاي"
    assert results[0].score == 0.5
"""
    findings = _analyze(tmp_path, source)
    assert len(findings) == 2
    fixed = fix_source(tmp_path / "tests/test_search.py", source, rule_ids=[NoLengthAssertBeforeUnpacking.id])
    assert (
        fixed
        == """\
def test_mixed(store, found):
    [match] = found
    assert match.score == 0.5
    results = store.get()
    assert len(results) == 1
    assert results[0].name == "شاي"
    assert results[0].score == 0.5
"""
    )


@pytest.mark.parametrize(
    "source",
    [
        _REPEATED.replace("[row async for row in store if row.active]", "{0: store}"),
        _REPEATED.replace("[row async for row in store if row.active]", "dict(store)"),
        _REPEATED.replace("[row async for row in store if row.active]", "Counter(store)"),
        _REPEATED.replace("results = ", "results: dict[int, str]\n    results = "),
        _REPEATED.replace("results = ", "results: dict[int, str] = "),
        _REPEATED.replace("store):", "store, results):"),
        _REPEATED.replace("== 1", "== 2"),
        _REPEATED.replace("== 1", "== 1, store"),
        _REPEATED.replace("== 1", "== True"),
        _REPEATED.replace("len(results)", "len(store)"),
        _REPEATED.replace("results[0].name", "store[0].name"),
        _REPEATED.replace("results[0].name", "results[False].name"),
        _REPEATED.replace("results[0].name", "results[-1].name"),
        _REPEATED.replace("results[0].name", "results[0:1]"),
        _REPEATED.replace("results[0].name", 'f"{results[0].name = }"'),
        _REPEATED.replace("results[0].name", 't"{results[0].name}"'),
        _REPEATED.replace("is None", "is None, results"),
        """\
def test_search(store):
    results = store.get()
    assert len(results) == 1
    assert results[0].name == "شاي"
    assert store.ok, results[0]
""",
        """\
def test_search(store):
    results = store.get()
    assert len(results) == 1
    assert results[0].name == "شاي" and results[0].score == 0.5
""",
        """\
def test_search(store):
    results = store.get()
    assert len(results) == 1
    assert results[0].name == "شاي"
    assert (lambda results: results[0])(store)
""",
        """\
def test_search(store):
    results = [0]
    assert len(results) == 1
    assert [1 for results[0] in [2]]
    assert results[0] == 2
""",
        """\
def test_search(store):
    results = store.get()
    assert len(results) == 1
    assert results[0].name == "شاي"
    assert [results[0] for results in store]
""",
        """\
def test_search(store):
    results = store.get()
    assert len(results) == 1
    assert results[0].name == "شاي"
    assert (results := store)[0]
""",
        """\
def test_search(store):
    try:
        store.check()
    except ValueError as results:
        pass
    results = store.get()
    assert len(results) == 1
    assert results[0].name == "شاي"
    assert results[0].score == 0.5
""",
        """\
def test_search(store):
    match store:
        case results:
            pass
    results = store.get()
    assert len(results) == 1
    assert results[0].name == "شاي"
    assert results[0].score == 0.5
""",
        """\
def test_search(store):
    match store:
        case [*results]:
            pass
    results = store.get()
    assert len(results) == 1
    assert results[0].name == "شاي"
    assert results[0].score == 0.5
""",
        """\
def test_search(store):
    match store:
        case {**results}:
            pass
    results = store.get()
    assert len(results) == 1
    assert results[0].name == "شاي"
    assert results[0].score == 0.5
""",
        _REPEATED + "    assert store.ok, results[0]\n",
        _REPEATED.replace("assert len", "store.close()\n    assert len"),
        _REPEATED.replace("store):", "store, len):"),
        _REPEATED.replace("results = ", "len = store.count\n    results = "),
        _REPEATED.replace("results = ", "from custom import len\n    results = "),
        "from .custom import len\n" + _REPEATED,
        _REPEATED.replace("test_search", "helper"),
        _REPEATED.replace("results = ", "global results\n    results = "),
        """\
def outer():
    results = []
    def test_search(store):
        nonlocal results
        results = store.get()
        assert len(results) == 1
        assert results[0].name == "شاي"
        assert results[0].score == 0.5
    return test_search
""",
        """\
try:
    def test_inside_try(store):
        results = store.get()
        assert len(results) == 1
        assert results[0].name == "شاي"
        assert results[0].score == 0.5
finally:
    pass
""",
        """\
with pytest.raises(ValueError):
    def test_inside_raises(store):
        results = store.get()
        assert len(results) == 1
        assert results[0].name == "شاي"
        assert results[0].score == 0.5
""",
        _REPEATED + "    consume(results)\n",
        _REPEATED + "    results = []\n",
        _REPEATED + "    def later():\n        return results\n",
        """\
def test_search(store):
    try:
        results = store.get()
        assert len(results) == 1
        assert results[0].name == "شاي"
        assert results[0].score == 0.5
    finally:
        store.close()
""",
        """\
def test_search(store):
    with pytest.raises(ValueError):
        results = store.get()
        assert len(results) == 1
        assert results[0].name == "شاي"
        assert results[0].score == 0.5
""",
        """\
def test_search(store):
    def check():
        results = store.get()
        assert len(results) == 1
        assert results[0].name == "شاي"
        assert results[0].score == 0.5
    check()
""",
        """\
def test_search(store):
    results = store.get()
    assert len(results) == 1
    assert results[0].name == "شاي"
""",
    ],
)
def test_requires_a_local_sequence_used_only_in_indexed_assertions(tmp_path: Path, source: str) -> None:
    assert _analyze(tmp_path, source) == []
