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

    assert (finding.code, finding.severity) == ("SARJ815", Severity.ERROR)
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
_GUARDED: Final = """\
def test_words(store):
    words = store.fetch()
    assert isinstance(words, list)
    assert len(words) == 1
    assert words[0].startswith("e")
    assert words[0].endswith("t")
"""
_PROJECTED: Final = """\
def test_search(store):
    rows = store.search()
    assert len(rows) == 1
    details = rows[0]["details"]
    assert rows[0]["status"].name == "active"
    assert details["score"] == 1
"""


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(_PROJECTED, id="literal-key-before-assertion"),
        pytest.param(_PROJECTED.replace("store.search()", "[store.row]"), id="list-literal"),
        pytest.param(_PROJECTED.replace("store.search()", "search(store)"), id="direct-function-call"),
        pytest.param(
            """\
async def test_search(store):
    rows = await store.search()
    assert len(rows) == 1
    assert rows[0].info.name == "tea"
    title = rows[0].info.title
    assert title == "Tea"
""",
            id="nested-attribute-after-assertion",
        ),
        pytest.param(
            """\
def test_search(store):
    rows = [row for row in store if row.active]
    assert len(rows) == 1
    assert rows[0]["score"] == 1
    details = rows[0].info["details"]
    assert rows[0].region is None
    assert details["title"] == "Tea"
""",
            id="mixed-field-between-assertions",
        ),
    ],
)
def test_warns_without_editing_a_field_assignment_and_an_indexed_assertion(tmp_path: Path, source: str) -> None:
    [finding] = _analyze(tmp_path, source)
    assert (finding.line, finding.severity, finding.fixes) == (3, Severity.WARNING, ())
    assert finding.message == (
        "unpack `rows` only if it is a stable sequence, length, iteration and indexing behave "
        "normally, and a wrong size may raise ValueError instead of AssertionError"
    )


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(_PROJECTED.replace("store.search()", "{0: store.row}"), id="mapping"),
        pytest.param(_PROJECTED.replace("store.search()", "dict(store)"), id="mapping-constructor"),
        pytest.param(_PROJECTED.replace("store.search()", "store.rows"), id="attribute-source"),
        pytest.param(_PROJECTED.replace("store.search()", "store.client().search()"), id="computed-receiver"),
        pytest.param(
            _PROJECTED.replace("store.search()", "store.search() or {0: store.row}"),
            id="mapping-fallback",
        ),
        pytest.param(
            "class Results[T](list[T]): pass\n" + _PROJECTED.replace("store.search()", "Results[object](store)"),
            id="generic-list-subclass",
        ),
        pytest.param(
            "class Results(list): pass\n"
            + _PROJECTED.replace("store.search()", "Results(store) if store.ready else [store.row]"),
            id="conditional-list-subclass",
        ),
        pytest.param(
            "async " + _PROJECTED.replace("store.search()", "await store.search[object]()"),
            id="awaited-generic-call",
        ),
        pytest.param(
            "async " + _PROJECTED.replace("store.search()", "await (store.search() or store.fallback())"),
            id="awaited-fallback",
        ),
        pytest.param(
            "async " + _PROJECTED.replace("store.search()", "await (store.get() if store.ready else store.other())"),
            id="awaited-conditional",
        ),
        pytest.param(
            "class Results(list): pass\n" + _PROJECTED.replace("store.search()", "Results(store)"),
            id="local-list-subclass",
        ),
        pytest.param(
            """\
def test_search(store):
    assert len(store.rows) == 1
    details = store.rows[0]["details"]
    assert store.rows[0].status == "ok"
    assert details["score"] == 1
""",
            id="attribute-container",
        ),
        pytest.param(
            """\
def test_search(store):
    rows = store.search()
    assert len(rows) == 1
    details = rows[0]["details"]
    status = rows[0]["status"]
    assert (details["score"], status) == (1, "ok")
""",
            id="two-assignments-without-indexed-assertion",
        ),
        pytest.param(
            _PROJECTED.replace("assert len", "assert isinstance(rows, list)\n    assert len"),
            id="intervening-list-guard",
        ),
        pytest.param(
            _PROJECTED.replace("details =", "store.details =").replace("assert details", "assert store.details"),
            id="attribute-target",
        ),
        pytest.param(_PROJECTED.replace("details =", "details = saved ="), id="multiple-targets"),
        pytest.param(_PROJECTED.replace('rows[0]["details"]', "rows[0][key]"), id="dynamic-key"),
        pytest.param(_PROJECTED.replace('rows[0]["details"]', "rows[0].details()"), id="method-call"),
        pytest.param(_PROJECTED.replace('rows[0]["details"]', 'rows[False]["details"]'), id="boolean-index"),
        pytest.param(_PROJECTED.replace('rows[0]["details"]', 'other[0]["details"]'), id="other-container"),
        pytest.param(_PROJECTED.replace("assert rows", "refresh()\n    assert rows"), id="intervening-call"),
        pytest.param(_PROJECTED.replace("assert rows", "assert refresh() and rows"), id="call-in-assertion"),
        pytest.param(_PROJECTED.replace("assert rows", "assert store.rows"), id="unrelated-assertion"),
        pytest.param(_PROJECTED + "    consume(rows)\n", id="later-use"),
    ],
)
def test_requires_a_plain_field_and_an_assertion_on_the_same_local_sequence(tmp_path: Path, source: str) -> None:
    assert _analyze(tmp_path, source) == []


@pytest.mark.parametrize(
    ("source", "line"),
    [
        (_GUARDED, 4),
        (
            """\
async def test_words(store):
    client = store.client(error=AssertionError("unexpected call"))
    if client.ready:
        words = store.requests[0].contents
        assert isinstance(words, list)
        assert len(words) == 1
        assert isinstance(words[0], str)
        assert "east" in words[0]
""",
            6,
        ),
        (
            """\
class TestSearch:
    def test_words(self):
        words = self.store.fetch()
        assert isinstance(words, list)
        assert len(words) == 1
        assert words[0]["text"] == "east"
        assert words[0]["language"] == "en"
""",
            5,
        ),
    ],
)
def test_keeps_the_list_guard_without_suggesting_an_edit(tmp_path: Path, source: str, line: int) -> None:
    [finding] = _analyze(tmp_path, source)
    assert (finding.line, finding.severity, finding.fixes) == (line, Severity.WARNING, ())
    assert finding.message == (
        "keep the list check and unpack `words` only if the list stays stable, length, iteration "
        "and indexing behave normally, and a wrong size may raise ValueError instead of AssertionError"
    )


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            _GUARDED.replace("assert len(words) == 1", "[word] = words").replace("words[0]", "word"),
            id="already-unpacked",
        ),
        pytest.param(_GUARDED.replace("words, list", "store, list"), id="guard-other-object"),
        pytest.param(_GUARDED.replace("words, list", "words, tuple"), id="guard-tuple"),
        pytest.param(_GUARDED.replace("words, list", "words, (list, tuple)"), id="guard-union"),
        pytest.param(_GUARDED.replace("words, list", "words, list, **options"), id="extra-keywords"),
        pytest.param(_GUARDED.replace("list)", "list), store"), id="guard-message"),
        pytest.param(_GUARDED.replace("isinstance", "store.isinstance"), id="custom-predicate"),
        pytest.param(_GUARDED.replace("store):", "store, list):"), id="list-parameter"),
        pytest.param(
            _GUARDED.replace("words = ", "from custom import isinstance\n    words = "),
            id="local-isinstance-import",
        ),
        pytest.param("from .custom import List as list\n" + _GUARDED, id="list-alias"),
        pytest.param("from custom import *\n" + _GUARDED, id="wildcard-import"),
        pytest.param(_GUARDED.replace("store):", "store, len):"), id="len-parameter"),
        pytest.param(_GUARDED.replace("store):", "store, words):"), id="existing-parameter"),
        pytest.param(_GUARDED.replace("store.fetch()", "{0: 'east'}"), id="mapping"),
        pytest.param(_GUARDED.replace("list)", "list)\n    words.sort()"), id="intervening-mutation"),
        pytest.param(_GUARDED.replace("== 1", "== 2"), id="more-than-one"),
        pytest.param(_GUARDED.replace("== 1", "== 1, words"), id="length-message"),
        pytest.param(_GUARDED.replace("words[0].endswith", "words[-1].endswith"), id="negative-index"),
        pytest.param(_GUARDED.replace("words[0].endswith", "store.endswith"), id="single-read"),
        pytest.param(_GUARDED.replace("words[0].endswith", "words.pop() and words[0].endswith"), id="list-pop"),
        pytest.param(_GUARDED.replace("words[0].endswith", "store.clear() or words[0].endswith"), id="external-call"),
        pytest.param(_GUARDED.replace("words[0].endswith", "words[0].pop"), id="item-pop"),
        pytest.param(_GUARDED.replace('words[0].startswith("e")', "words[0].ack()"), id="item-callback"),
        pytest.param(
            _GUARDED.replace('words[0].endswith("t")', 'f"{words[0]=}" == store.expected'),
            id="debug-expression",
        ),
        pytest.param(_GUARDED.replace('endswith("t")', 'endswith("t"), f"{words[0]=}"'), id="debug-message"),
        pytest.param(
            _GUARDED.replace("words[0].endswith", "all(word for word in words[0]) and words[0].endswith"),
            id="comprehension",
        ),
        pytest.param(_GUARDED + "    consume(words)\n", id="later-use"),
        pytest.param(
            _GUARDED + "    with pytest.raises(AssertionError):\n        store.run()\n",
            id="expected-assertion",
        ),
        pytest.param(_GUARDED + "    store.reject(AssertionError)\n", id="assertion-reference"),
        pytest.param("@pytest.mark.xfail(raises=type(AssertionError()), strict=True)\n" + _GUARDED, id="xfail-marker"),
        pytest.param(
            _GUARDED.replace("    words = ", "    with expect_failure(AssertionError()):\n        words = ").replace(
                "    assert", "        assert"
            ),
            id="exception-manager",
        ),
        pytest.param(
            """\
class Reversed(list):
    def __iter__(self):
        return iter(["west"])

"""
            + _GUARDED.replace("store.fetch()", "Reversed(['east'])"),
            id="custom-iterator",
        ),
        pytest.param(
            """\
class Counted(list):
    def __len__(self):
        return self.reported_size

"""
            + _GUARDED.replace("store.fetch()", "Counted(['east'])"),
            id="custom-length",
        ),
    ],
)
def test_requires_an_unshadowed_list_guard_and_stable_reads(tmp_path: Path, source: str) -> None:
    assert _analyze(tmp_path, source) == []


@pytest.mark.parametrize("name", ["list", "isinstance", "len"])
def test_skips_guarded_reads_after_a_global_rebinding(tmp_path: Path, name: str) -> None:
    setup = f"""\
def configure(replacement):
    global {name}
    {name} = replacement

configure(custom.{name})

"""
    assert _analyze(tmp_path, setup + _GUARDED) == []


def test_constructing_an_assertion_error_still_prevents_other_edits(tmp_path: Path) -> None:
    source = (
        _GUARDED.replace("store.fetch()", 'store.fetch(AssertionError("unexpected call"))')
        + """\
    assert len(store.items) == 1
    item = store.items[0]
    assert len(item.tags) == 1
    assert item.tags[0].active
    assert item.tags[0].score == 1
    rows = store.rows
    assert len(rows) == 1
    assert rows[0].active
    assert rows[0].score == 1
"""
    )
    [finding] = _analyze(tmp_path, source)
    assert (finding.line, finding.fixes) == (4, ())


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


@pytest.mark.parametrize(
    "source",
    [
        """\
def test_waits_for_one_event(eventually, snapshots) -> None:
    for index, attempt in enumerate(eventually()):
        with attempt:
            events = snapshots[index]
            assert len(events) == 1
            event = events[0]
            assert event == "done"
""",
        """\
def test_waits_for_one_event_repeated(eventually, snapshots) -> None:
    for index, attempt in enumerate(eventually()):
        with attempt:
            events = snapshots[index]
            assert len(events) == 1
            assert events[0].status == "done"
            assert events[0].code == 200
""",
        """\
def test_waits_for_attribute_chain(eventually, persist) -> None:
    for attempt in eventually():
        with attempt:
            assert len(persist.awaited) == 1
            assert persist.awaited[0].call_id == "c-1"
            assert persist.awaited[0].org_id == "o-1"
""",
    ],
)
def test_skips_diagnostics_inside_attempt_blocks(tmp_path: Path, source: str) -> None:
    assert _analyze(tmp_path, source) == []


@pytest.mark.parametrize(
    "source",
    [
        """\
from unittest.mock import patch


@patch("os.getcwd", return_value="/tmp")
def test_patched_function(_cwd: object) -> None:
    found = ["Green tea"]
    assert len(found) == 1
    match = found[0]
    assert match == "Green tea"
""",
        """\
from pytest import mark


@mark.parametrize("title", ["Green tea"])
def test_imported_mark(title: str) -> None:
    found = [title]
    assert len(found) == 1
    match = found[0]
    assert match == title
""",
        """\
def test_passed_check(eventually, store) -> None:
    def check():
        found = store.rows
        assert len(found) == 1
        first = found[0]
        assert first.done
    eventually(check)
""",
        """\
@retried
def test_decorated(store) -> None:
    found = store.rows
    assert len(found) == 1
    first = found[0]
    assert first.done
""",
        """\
@retried
def test_repeated(store) -> None:
    found = store.load()
    assert len(found) == 1
    assert found[0].done
    assert found[0].title
""",
    ],
)
def test_reports_without_autofix_in_non_attempt_awaited_blocks(tmp_path: Path, source: str) -> None:
    [finding] = _analyze(tmp_path, source)
    assert (finding.code, finding.severity, finding.fixes) == ("SARJ815", Severity.WARNING, ())


def test_assertion_error_in_one_test_does_not_silence_unrelated_tests(tmp_path: Path) -> None:
    source = """\
import pytest


def test_guard_rejects_bad_state() -> None:
    with pytest.raises(AssertionError):
        assert False


def test_unrelated_test() -> None:
    found = ["Green tea"]
    assert len(found) == 1
    match = found[0]
    assert match == "Green tea"


def test_unrelated_repeated(persist) -> None:
    assert len(persist.awaited) == 1
    assert persist.awaited[0].call_id == "c-1"
    assert persist.awaited[0].org_id == "o-1"


class TestSuite:
    def _helper(self, found) -> str:
        assert len(found) == 1
        match = found[0]
        return match

    def test_helper_raises(self) -> None:
        with pytest.raises(AssertionError):
            self._helper([])

    def test_sibling_still_checked(self) -> None:
        found = ["Green tea"]
        assert len(found) == 1
        match = found[0]
        assert match == "Green tea"
"""
    findings = _analyze(tmp_path, source)
    assert [(f.line, f.code, f.severity) for f in findings] == [
        (11, "SARJ815", Severity.ERROR),
        (34, "SARJ815", Severity.ERROR),
        (17, "SARJ815", Severity.ERROR),
    ]
    fixed = fix_source(tmp_path / "tests/test_search.py", source, rule_ids=[NoLengthAssertBeforeUnpacking.id])
    assert "[match] = found" in fixed
    assert "def _helper(self, found) -> str:\n        assert len(found) == 1" in fixed


@pytest.mark.parametrize(
    "source",
    [
        """\
import pytest


def _assert_one(found):
    assert len(found) == 1
    match = found[0]
    return match


def test_helper_raises() -> None:
    with pytest.raises(AssertionError):
        _assert_one([])
""",
        """\
import builtins


def test_builtins_assertion_error(found) -> None:
    try:
        pass
    except builtins.AssertionError:
        pass
    assert len(found) == 1
    match = found[0]
""",
        """\
import pytest


@pytest.mark.xfail(raises=AssertionError)
def test_xfail_function(found) -> None:
    assert len(found) == 1
    match = found[0]
""",
        """\
import pytest


@pytest.mark.xfail(raises=AssertionError)
class TestXfailClass:
    def test_method(self, found) -> None:
        assert len(found) == 1
        match = found[0]
""",
        """\
import pytest

pytestmark = pytest.mark.xfail(raises=AssertionError)


def test_module_xfail(found) -> None:
    assert len(found) == 1
    match = found[0]
""",
        """\
import pytest


def test_nested_helper_with_raises(found) -> None:
    def inner():
        assert len(found) == 1
        match = found[0]
        return match

    with pytest.raises(AssertionError):
        inner()
""",
    ],
)
def test_skips_scopes_and_helpers_when_assertion_error_applies(tmp_path: Path, source: str) -> None:
    assert _analyze(tmp_path, source) == []


@pytest.mark.parametrize(
    ("source", "expected_expr"),
    [
        (
            """\
def test_records_one_awaited_call(persist) -> None:
    assert len(persist.awaited) == 1
    assert persist.awaited[0].call_id == "c-1"
    assert persist.awaited[0].org_id == "o-1"
""",
            "persist.awaited",
        ),
        (
            """\
def test_nested_attribute_chain(factory) -> None:
    assert len(factory.state.players) == 1
    assert factory.state.players[0].name == "Alice"
    assert factory.state.players[0].ready
""",
            "factory.state.players",
        ),
        (
            """\
class TestRecorder:
    async def test_self_events(self) -> None:
        assert len(self.events) == 1
        assert self.events[0].kind == "start"
        assert self.events[0].ok
""",
            "self.events",
        ),
        (
            """\
def test_container_still_read_later(persist, expected) -> None:
    assert len(persist.awaited) == 1
    assert persist.awaited[0].call_id == "c-1"
    assert persist.awaited[0].org_id == "o-1"
    assert persist.awaited == [expected]
""",
            "persist.awaited",
        ),
    ],
)
def test_reports_repeated_reads_on_attribute_containers(tmp_path: Path, source: str, expected_expr: str) -> None:
    [finding] = _analyze(tmp_path, source)
    assert finding.code == "SARJ815"
    assert finding.severity == Severity.ERROR
    assert finding.message == f"unpack the one match instead of repeatedly reading `{expected_expr}[0]`"
    assert finding.fixes == ()


@pytest.mark.parametrize(
    "source",
    [
        """\
def test_single_read(persist) -> None:
    assert len(persist.awaited) == 1
    assert persist.awaited[0].call_id == "c-1"
""",
        """\
def test_assert_with_message(persist) -> None:
    assert len(persist.awaited) == 1, "expected one"
    assert persist.awaited[0].call_id == "c-1"
    assert persist.awaited[0].org_id == "o-1"
""",
        """\
def test_other_index(persist) -> None:
    assert len(persist.awaited) == 1
    assert persist.awaited[0].call_id == "c-1"
    assert persist.awaited[0].org_id == "o-1"
    assert persist.awaited[1].call_id == "c-2"
""",
        """\
def test_sliced(persist) -> None:
    assert len(persist.awaited) == 1
    assert persist.awaited[0].call_id == "c-1"
    assert persist.awaited[0].org_id == "o-1"
    assert persist.awaited[0:1]
""",
        """\
def test_mutated_with_method(persist, event) -> None:
    persist.awaited.append(event)
    assert len(persist.awaited) == 1
    assert persist.awaited[0].call_id == "c-1"
    assert persist.awaited[0].org_id == "o-1"
""",
        """\
def test_rebound_attribute(persist, event) -> None:
    persist.awaited = [event]
    assert len(persist.awaited) == 1
    assert persist.awaited[0].call_id == "c-1"
    assert persist.awaited[0].org_id == "o-1"
""",
        """\
def test_deleted_attribute(persist) -> None:
    assert len(persist.awaited) == 1
    assert persist.awaited[0].call_id == "c-1"
    assert persist.awaited[0].org_id == "o-1"
    del persist.awaited
""",
        """\
def test_index_written(persist, event) -> None:
    assert len(persist.awaited) == 1
    assert persist.awaited[0].call_id == "c-1"
    assert persist.awaited[0].org_id == "o-1"
    persist.awaited[0] = event
""",
        """\
class TestMapped:
    def setup_method(self) -> None:
        self.events: dict[int, str] = {0: "tea"}

    def test_mapping_attribute(self) -> None:
        assert len(self.events) == 1
        assert self.events[0] == "tea"
        assert self.events[0].startswith("t")
""",
        """\
def test_call_in_chain(persist) -> None:
    assert len(persist.get().awaited) == 1
    assert persist.get().awaited[0].call_id == "c-1"
    assert persist.get().awaited[0].org_id == "o-1"
""",
        """\
def test_shadowed_in_lambda(persist, other) -> None:
    assert len(persist.awaited) == 1
    assert persist.awaited[0].call_id == "c-1"
    assert (lambda persist: persist.awaited[0].org_id)(other) == "o-1"
""",
        """\
def test_shadowed_in_comprehension(persist, others) -> None:
    assert len(persist.awaited) == 1
    assert persist.awaited[0].call_id == "c-1"
    assert [persist.awaited[0].org_id for persist in others]
""",
        """\
def test_shadowed_len(persist, len) -> None:
    assert len(persist.awaited) == 1
    assert persist.awaited[0].call_id == "c-1"
    assert persist.awaited[0].org_id == "o-1"
""",
        """\
def test_inside_try(persist) -> None:
    try:
        assert len(persist.awaited) == 1
        assert persist.awaited[0].call_id == "c-1"
        assert persist.awaited[0].org_id == "o-1"
    finally:
        pass
""",
        """\
def helper_not_a_test(persist) -> None:
    assert len(persist.awaited) == 1
    assert persist.awaited[0].call_id == "c-1"
    assert persist.awaited[0].org_id == "o-1"
""",
        """\
def test_debug_fstring(persist) -> None:
    assert len(persist.awaited) == 1
    assert persist.awaited[0].call_id == "c-1"
    assert f"{persist.awaited[0].org_id = }"
""",
    ],
)
def test_ignores_unsafe_attribute_container_repeated_reads(tmp_path: Path, source: str) -> None:
    assert _analyze(tmp_path, source) == []


@pytest.mark.parametrize(
    "source",
    [
        """\
def _load_by_index() -> dict[int, str]:
    return {0: "Green tea"}


def test_reads_slot_zero_from_mapping() -> None:
    rows = _load_by_index()
    assert len(rows) == 1
    match = rows[0]
    assert match == "Green tea"
""",
        """\
from collections.abc import Mapping


def _load_by_index(store) -> Mapping[int, str]:
    return store.raw()


def test_annotated_mapping_return(store) -> None:
    rows = _load_by_index(store)
    assert len(rows) == 1
    match = rows[0]
    assert match == "Green tea"
""",
        """\
from collections import Counter, OrderedDict, defaultdict
from collections.abc import MutableMapping


def _load_counter(store) -> Counter[int]:
    return store.raw()


def _load_default(store) -> defaultdict[int, str]:
    return store.raw()


def _load_ordered(store) -> OrderedDict[int, str]:
    return store.raw()


def _load_mutable(store) -> MutableMapping[int, str]:
    return store.raw()


def test_various_mapping_annotations(store) -> None:
    for rows in (_load_counter(store),):
        pass
    a = _load_counter(store)
    assert len(a) == 1
    x = a[0]
    b = _load_default(store)
    assert len(b) == 1
    y = b[0]
    c = _load_ordered(store)
    assert len(c) == 1
    z = c[0]
    d = _load_mutable(store)
    assert len(d) == 1
    w = d[0]
""",
        """\
def _load_unannotated():
    return {0: "Green tea"}


def test_unannotated_dict_return() -> None:
    rows = _load_unannotated()
    assert len(rows) == 1
    match = rows[0]
    assert match == "Green tea"
""",
        """\
def _load_via_local():
    result = dict([(0, "Green tea")])
    return result


def _load_transitive():
    return _load_via_local()


def test_transitive_mapping_return() -> None:
    rows = _load_transitive()
    assert len(rows) == 1
    match = rows[0]
    assert match == "Green tea"
""",
        """\
async def _load_async() -> dict[int, str]:
    return {0: "Green tea"}


async def test_async_mapping_return() -> None:
    rows = await _load_async()
    assert len(rows) == 1
    match = rows[0]
    assert match == "Green tea"
""",
        """\
class _Store:
    def load(self) -> dict[int, str]:
        return {0: "Green tea"}


def test_method_mapping_return() -> None:
    store = _Store()
    rows = store.load()
    assert len(rows) == 1
    match = rows[0]
    assert match == "Green tea"
""",
        """\
def _load_by_index() -> dict[int, str]:
    return {0: "Green tea"}


def test_repeated_read_on_mapping_return() -> None:
    rows = _load_by_index()
    assert len(rows) == 1
    assert rows[0] == "Green tea"
    assert rows[0].startswith("Green")
""",
    ],
)
def test_ignores_function_returned_mappings(tmp_path: Path, source: str) -> None:
    assert _analyze(tmp_path, source) == []


def test_still_reports_list_of_dicts_return_and_unrelated_method_name(tmp_path: Path) -> None:
    source = """\
def _load_rows() -> list[dict[int, str]]:
    return [{0: "Green tea"}]


def get() -> dict[int, str]:
    return {0: "Green tea"}


def test_non_mapping_returns(store) -> None:
    rows = _load_rows()
    assert len(rows) == 1
    first = rows[0]
    other = store.get()
    assert len(other) == 1
    second = other[0]
    assert first and second
"""
    findings = _analyze(tmp_path, source)
    assert [(f.line, f.code) for f in findings] == [(11, "SARJ815"), (14, "SARJ815")]


def test_checks_suffix_test_modules(tmp_path: Path) -> None:
    source = """\
def test_single_event() -> None:
    sentry_events = [{"type": "RuntimeError"}]
    assert len(sentry_events) == 1
    event = sentry_events[0]
    assert event["type"] == "RuntimeError"
"""
    [finding] = _analyze(tmp_path, source, filename="tests/events_test.py")
    assert (finding.code, finding.severity) == ("SARJ815", Severity.ERROR)
    fixed = apply_fixes(source, finding.fixes)
    assert "[event] = sentry_events" in fixed
    assert _analyze(tmp_path, fixed, filename="tests/events_test.py") == []


def test_still_ignores_conftest_module(tmp_path: Path) -> None:
    source = f"{_HEAD}    assert len(found) == 1\n    match = found[0]\n"
    assert _analyze(tmp_path, source, filename="tests/conftest.py") == []


@pytest.mark.parametrize(
    "source",
    [
        """\
class Store:
    def __init__(self) -> None:
        self.by_index: dict[int, str] = {0: "Green tea"}


def test_store_mapping() -> None:
    store = Store()
    assert len(store.by_index) == 1
    match = store.by_index[0]
    assert match == "Green tea"
""",
        """\
class Store:
    def __init__(self) -> None:
        self.by_index: dict[int, object] = {0: object()}


def test_store_repeated_mapping() -> None:
    store = Store()
    assert len(store.by_index) == 1
    assert store.by_index[0].title == "Green tea"
    assert store.by_index[0].score == 0.5
""",
        """\
class Store:
    by_index: dict[int, str]


def test_annotated_store_parameter(store: Store) -> None:
    assert len(store.by_index) == 1
    match = store.by_index[0]
    assert match == "Green tea"
""",
        """\
class BaseStore:
    def __init__(self) -> None:
        self.by_index = {0: "Green tea"}


class ChildStore(BaseStore):
    pass


def test_inherited_store_mapping() -> None:
    store = ChildStore()
    rows = store.by_index
    assert len(rows) == 1
    match = rows[0]
    assert match == "Green tea"
""",
        """\
type IndexMap = dict[int, str]


def _load() -> IndexMap:
    return {0: "Green tea"}


def test_type_alias_copy_and_local_alias() -> None:
    base = _load()
    copied = base.copy()
    alias = copied
    assert len(alias) == 1
    match = alias[0]
    assert match == "Green tea"
""",
    ],
)
def test_ignores_class_mapping_attributes_aliases_copies_and_type_aliases(tmp_path: Path, source: str) -> None:
    assert _analyze(tmp_path, source) == []


def test_mapping_methods_are_scoped_per_class(tmp_path: Path) -> None:
    source = """\
class Metrics:
    def get(self) -> dict[str, int]:
        return {"hits": 1}


class Queue:
    def get(self) -> list[str]:
        return ["job-1"]


def test_unrelated_class_method_still_reported() -> None:
    items = Queue().get()
    assert len(items) == 1
    item = items[0]
    assert item == "job-1"

    metrics = Metrics()
    counts = metrics.get()
    assert len(counts) == 1
    hit = counts[0]
    assert hit == 1
"""
    [finding] = _analyze(tmp_path, source)
    assert (finding.line, finding.code) == (13, "SARJ815")
    fixed = apply_fixes(source, finding.fixes)
    assert "[item] = items" in fixed
    assert "assert len(counts) == 1" in fixed


def test_ignores_attribute_container_mutated_by_receiver_call_in_assertions(tmp_path: Path) -> None:
    source = """\
class Queue:
    def __init__(self) -> None:
        self.events = ["first"]

    def replace(self) -> str:
        self.events = ["second"]
        return "second"


def test_attr_mutated_between_assertions() -> None:
    q = Queue()
    assert len(q.events) == 1
    assert q.events[0] == "first"
    assert q.replace() == q.events[0]
"""
    assert _analyze(tmp_path, source) == []


@pytest.mark.parametrize(
    "source",
    [
        """\
import pytest


def test_check_single(found: list[str] | None = None) -> None:
    items = ["ok"] if found is None else found
    assert len(items) == 1
    item = items[0]
    assert item == "ok"


def test_caller_expects_assertion_error() -> None:
    with pytest.raises(AssertionError):
        test_check_single([])
""",
        """\
import pytest


def test_check_single(found: list[str] | None = None) -> None:
    items = ["ok"] if found is None else found
    assert len(items) == 1
    item = items[0]
    assert item == "ok"


def test_caller_passes_test_to_raises() -> None:
    pytest.raises(AssertionError, test_check_single, [])
""",
    ],
)
def test_skips_referenced_test_functions_when_file_mentions_assertion_error(tmp_path: Path, source: str) -> None:
    assert _analyze(tmp_path, source) == []


@pytest.mark.parametrize(
    "source",
    [
        """\
class Store:
    @property
    def by_index(self) -> dict[int, str]:
        return {0: "Green tea"}


def test_property_mapping() -> None:
    store = Store()
    assert len(store.by_index) == 1
    match = store.by_index[0]
    assert match == "Green tea"
""",
        """\
import functools


class Store:
    @functools.cached_property
    def by_index(self):
        return {0: "Green tea"}


def test_cached_property_repeated_mapping() -> None:
    store = Store()
    assert len(store.by_index) == 1
    assert store.by_index[0] == "Green tea"
    assert store.by_index[0].startswith("Green")
""",
        """\
class Store:
    def __init__(self) -> None:
        self.by_index: dict[int, str] = {0: "Green tea"}


class Harness:
    def __init__(self) -> None:
        self.store = Store()


def test_nested_class_attr_mapping() -> None:
    harness = Harness()
    assert len(harness.store.by_index) == 1
    match = harness.store.by_index[0]
    assert match == "Green tea"
""",
        """\
class Store:
    def __init__(self) -> None:
        self.by_index: dict[int, str] = {0: "Green tea"}


class Harness:
    @property
    def store(self) -> Store:
        return Store()


def test_nested_property_class_attr_mapping() -> None:
    harness = Harness()
    assert len(harness.store.by_index) == 1
    match = harness.store.by_index[0]
    assert match == "Green tea"
""",
        """\
import pytest


@pytest.fixture
def by_index() -> dict[int, str]:
    return {0: "Green tea"}


def test_fixture_mapping(by_index) -> None:
    assert len(by_index) == 1
    match = by_index[0]
    assert match == "Green tea"
""",
        """\
from pytest import fixture


@fixture
def by_index():
    yield {0: "Green tea"}


def test_yield_fixture_mapping(by_index) -> None:
    assert len(by_index) == 1
    match = by_index[0]
    assert match == "Green tea"
""",
        """\
import pytest


class Store:
    def __init__(self) -> None:
        self.by_index: dict[int, str] = {0: "Green tea"}


@pytest.fixture
def store():
    yield Store()


def test_fixture_class_mapping_attr(store) -> None:
    assert len(store.by_index) == 1
    match = store.by_index[0]
    assert match == "Green tea"
""",
        """\
import pytest


@pytest.fixture(name="indexed_rows")
def _make_indexed_rows() -> dict[int, str]:
    return {0: "Green tea"}


def test_named_fixture_mapping(indexed_rows) -> None:
    assert len(indexed_rows) == 1
    match = indexed_rows[0]
    assert match == "Green tea"
""",
    ],
)
def test_ignores_property_nested_class_and_fixture_mappings(tmp_path: Path, source: str) -> None:
    assert _analyze(tmp_path, source) == []


def test_explicit_list_annotation_overrides_same_named_fixture(tmp_path: Path) -> None:
    source = """\
import pytest


@pytest.fixture
def by_index() -> dict[int, str]:
    return {0: "Green tea"}


def test_explicit_list(by_index: list[str]) -> None:
    assert len(by_index) == 1
    match = by_index[0]
    assert match == "Green tea"
"""
    [finding] = _analyze(tmp_path, source)
    assert (finding.line, finding.code) == (10, "SARJ815")


@pytest.mark.parametrize(
    "source",
    [
        """\
class Queue:
    def __init__(self) -> None:
        self.events = ["first"]


def _replace(q: Queue) -> str:
    q.events = ["second"]
    return "second"


def test_helper_mutates_between_assertions() -> None:
    q = Queue()
    assert len(q.events) == 1
    assert q.events[0] == "first"
    assert _replace(q) == q.events[0]
""",
        """\
def test_helper_mutates_via_keyword_arg(q, replace) -> None:
    assert len(q.events) == 1
    assert q.events[0] == "first"
    assert replace(queue=q) == q.events[0]
""",
        """\
def test_helper_mutates_via_starred_arg(q, replace) -> None:
    assert len(q.events) == 1
    assert q.events[0] == "first"
    assert replace(*q.events) == q.events[0]
""",
    ],
)
def test_ignores_attribute_container_passed_to_call_in_assertions(tmp_path: Path, source: str) -> None:
    assert _analyze(tmp_path, source) == []


def test_still_reports_attribute_container_when_element_is_passed_to_call(tmp_path: Path) -> None:
    source = """\
def test_element_calls_allowed(persist, Event) -> None:
    assert len(persist.awaited) == 1
    assert isinstance(persist.awaited[0], Event)
    assert persist.awaited[0].call_id.startswith("c-")
"""
    [finding] = _analyze(tmp_path, source)
    assert finding.code == "SARJ815"
    assert finding.message == "unpack the one match instead of repeatedly reading `persist.awaited[0]`"


@pytest.mark.parametrize(
    "source",
    [
        """\
import pytest


class TestStore:
    @pytest.fixture
    def by_index(self) -> dict[int, str]:
        return {0: "Green tea"}

    def test_class_fixture(self, by_index) -> None:
        assert len(by_index) == 1
        match = by_index[0]
        assert match == "Green tea"
""",
        """\
import pytest


class Store:
    def __init__(self) -> None:
        self.by_index = {0: "Green tea"}


class TestSuite:
    @pytest.fixture
    def store(self):
        yield Store()

    def test_class_fixture_yield_class(self, store) -> None:
        assert len(store.by_index) == 1
        match = store.by_index[0]
        assert match == "Green tea"
""",
        """\
import unittest


class TestMapping(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.by_index = {0: "Green tea"}

    def test_lookup(self) -> None:
        assert len(self.by_index) == 1
        match = self.by_index[0]
        assert match == "Green tea"
""",
        """\
from types import SimpleNamespace


def _seed_store(store) -> None:
    store.by_index = {0: "Green tea"}


def test_reads_seeded_mapping() -> None:
    store = SimpleNamespace()
    _seed_store(store)
    assert len(store.by_index) == 1
    match = store.by_index[0]
    assert match == "Green tea"
""",
        """\
import pytest
from types import SimpleNamespace


@pytest.fixture
def store():
    s = SimpleNamespace()
    s.by_index = {0: "Green tea"}
    return s


def test_fixture_mutates_attr_to_dict(store) -> None:
    assert len(store.by_index) == 1
    match = store.by_index[0]
    assert match == "Green tea"
""",
        """\
class IndexedRows(dict[int, str]):
    pass


def test_dict_subclass() -> None:
    rows = IndexedRows({0: "Green tea"})
    assert len(rows) == 1
    match = rows[0]
    assert match == "Green tea"
""",
        """\
from collections import UserDict


def test_user_dict() -> None:
    rows = UserDict({0: "Green tea"})
    assert len(rows) == 1
    match = rows[0]
    assert match == "Green tea"
""",
        """\
from typing import ClassVar, Final


class Store:
    BY_INDEX: ClassVar[dict[int, str]] = load_map()


def test_final_and_classvar(store: Store) -> None:
    rows: Final[dict[int, str]] = load_map()
    assert len(rows) == 1
    match = rows[0]
    assert match == "Green tea"

    assert len(store.BY_INDEX) == 1
    second = store.BY_INDEX[0]
    assert second == "Green tea"
""",
        """\
def test_string_union() -> None:
    rows: "None | dict[int, str]" = load_map()
    assert rows is not None
    assert len(rows) == 1
    match = rows[0]
    assert match == "Green tea"
""",
        """\
class Store:
    def __init__(self) -> None:
        self.by_index: dict[int, str] = {0: "Green tea"}


def _make_store():
    store = Store()
    return store


def test_helper_returning_local_class_var() -> None:
    store = _make_store()
    assert len(store.by_index) == 1
    match = store.by_index[0]
    assert match == "Green tea"
""",
        """\
class Store:
    @classmethod
    def build(cls) -> "Store":
        return cls()

    def by_index(self) -> dict[int, str]:
        return {0: "Green tea"}


def test_classmethod_factory_and_chained_call() -> None:
    store = Store.build()
    rows = store.by_index()
    assert len(rows) == 1
    match = rows[0]
    assert match == "Green tea"
""",
        """\
import pytest


@pytest.mark.parametrize("rows", [{0: "Green tea"}])
def test_parametrized_dict(rows) -> None:
    assert len(rows) == 1
    match = rows[0]
    assert match == "Green tea"
""",
        """\
def test_closure_mutates_prefix() -> None:
    class State:
        def __init__(self, events):
            self.events = events

    class Harness:
        def __init__(self):
            self.state = State(["first"])

    harness = Harness()

    def advance():
        harness.state = State(["second"])
        return "second"

    assert len(harness.state.events) == 1
    assert harness.state.events[0] == "first"
    assert advance() == harness.state.events[0]
""",
    ],
)
def test_ignores_advanced_mapping_and_mutation_patterns(tmp_path: Path, source: str) -> None:
    assert _analyze(tmp_path, source) == []


@pytest.mark.parametrize(
    "source",
    [
        """\
from builtins import AssertionError as AE
import pytest


@pytest.mark.xfail(raises=AE)
def test_xfail_aliased(found) -> None:
    assert len(found) == 1
    match = found[0]
    assert match == "Green tea"
""",
        """\
import pytest


@pytest.fixture
def expect_assertion():
    with pytest.raises(AssertionError):
        yield


def test_wrapped_by_fixture(expect_assertion, found) -> None:
    assert len(found) == 1
    match = found[0]
    assert match == "Green tea"
""",
        """\
import pytest


@pytest.fixture
def expect_assertion():
    with pytest.raises(AssertionError):
        yield


@pytest.mark.usefixtures("expect_assertion")
def test_wrapped_by_usefixtures(found) -> None:
    assert len(found) == 1
    match = found[0]
    assert match == "Green tea"
""",
        """\
import pytest


@pytest.fixture(autouse=True)
def expect_assertion():
    with pytest.raises(AssertionError):
        yield


def test_wrapped_by_autouse_fixture(found) -> None:
    assert len(found) == 1
    match = found[0]
    assert match == "Green tea"
""",
        """\
import pytest


class TestAutoFixture:
    @pytest.fixture(autouse=True)
    def expect_assertion(self):
        with pytest.raises(AssertionError):
            yield

    def test_in_class(self, found) -> None:
        assert len(found) == 1
        match = found[0]
        assert match == "Green tea"
""",
    ],
)
def test_skips_aliased_assertion_error_and_assertion_error_fixtures(tmp_path: Path, source: str) -> None:
    assert _analyze(tmp_path, source) == []


def test_fixture_catching_assertion_error_does_not_silence_unrelated_test(tmp_path: Path) -> None:
    source = """\
import pytest


@pytest.fixture
def expect_assertion():
    with pytest.raises(AssertionError):
        yield


def test_uses_it(expect_assertion, found) -> None:
    assert len(found) == 1
    match = found[0]
    assert match == "Green tea"


def test_unrelated(found) -> None:
    assert len(found) == 1
    match = found[0]
    assert match == "Green tea"
"""
    [finding] = _analyze(tmp_path, source)
    assert (finding.line, finding.code) == (17, "SARJ815")


def test_module_mapping_shadowed_by_typed_list_param_is_still_reported(tmp_path: Path) -> None:
    source = """\
rows = {0: "Green tea"}


def test_shadowed_param(rows: list[str]) -> None:
    assert len(rows) == 1
    match = rows[0]
    assert match == "Green tea"
"""
    [finding] = _analyze(tmp_path, source)
    assert (finding.line, finding.code) == (5, "SARJ815")


@pytest.mark.parametrize(
    ("prefix", "manager", "exception", "statements"),
    [
        ("", "contextmanager", "AssertionError", "match = found[0]"),
        ("async ", "asynccontextmanager", "AssertionError", "(match,) = found"),
        ("", "contextmanager", "ValueError", "match = found[0]"),
        ("", "contextmanager", "AssertionError", "assert found[0].title\n        assert found[0].score"),
    ],
)
def test_keeps_failure_type_inside_local_manager(
    tmp_path: Path, prefix: str, manager: str, exception: str, statements: str
) -> None:
    source = f"""\
from contextlib import {manager}


@{manager}
{prefix}def tolerate_empty():
    try:
        yield
    except {exception}:
        pass


{prefix}def test_lookup():
    guard = tolerate_empty()
    {prefix}with guard:
        found = []
        assert len(found) == 1
        {statements}
"""
    [finding] = _analyze(tmp_path, source)
    assert (finding.code, finding.severity, finding.fixes) == ("SARJ815", Severity.WARNING, ())
    assert "context manager" in finding.format()
    assert "AssertionError" in finding.format()
    assert "ValueError" in finding.format()
    assert fix_source(finding.path, source, rule_ids=[NoLengthAssertBeforeUnpacking.id]) == source


@pytest.mark.parametrize("prefix", ["", "async "])
def test_manager_with_custom_exit_keeps_fix_outside_block(tmp_path: Path, prefix: str) -> None:
    marker = "a" if prefix else ""
    source = f"""\
class Guard:
    {prefix}def __{marker}enter__(self):
        return self

    {prefix}def __{marker}exit__(self, kind, error, traceback):
        return kind is AssertionError


{prefix}def test_lookup(found, other):
    {prefix}with Guard():
        if other:
            assert len(found) == 1
            match = found[0]
    assert len(other) == 1
    second = other[0]
"""
    fixed = fix_source(tmp_path / "test_search.py", source, rule_ids=[NoLengthAssertBeforeUnpacking.id])
    assert fixed == source.replace("assert len(other) == 1\n    second = other[0]", "[second] = other")
    assert fix_source(tmp_path / "test_search.py", fixed, rule_ids=[NoLengthAssertBeforeUnpacking.id]) == fixed


def test_keeps_assertion_when_local_manager_suppresses_around_yield(tmp_path: Path) -> None:
    source = """\
from contextlib import contextmanager, suppress


@contextmanager
def tolerate_empty():
    with suppress(AssertionError):
        yield


def test_lookup():
    found = []
    with tolerate_empty():
        assert len(found) == 1
        match = found[0]
"""
    [finding] = _analyze(tmp_path, source)
    assert finding.fixes == ()
    assert finding.message == "unpacking already checks the length; write `[match] = found` without the assertion"
    assert "context manager" in finding.format()


def test_unrelated_exception_and_plain_manager_still_allow_fix(tmp_path: Path) -> None:
    source = """\
from contextlib import contextmanager


def fail():
    raise AssertionError


@contextmanager
def store():
    yield


def test_lookup(found):
    with store():
        assert len(found) == 1
        match = found[0]
"""
    [finding] = _analyze(tmp_path, source)
    assert "[match] = found" in apply_fixes(source, finding.fixes)
    assert "context manager" not in finding.format()


_UNITTEST_SEARCH: Final = """\
from unittest import TestCase


class TestSearch(TestCase):
    def test_only_match(self):
        found = [row for row in search() if row.matches]
        self.assertEqual(len(found), 1)
        match = found[0]
        self.assertEqual(match.title, "tea")
"""


@pytest.mark.parametrize(
    ("suite", "base", "target"),
    [
        ("from unittest import TestCase", "TestCase", "match"),
        ("from ..shared import ReportSuite as TestCase", "TestCase", "found"),
        ("import unittest", "unittest.TestCase", "match"),
        ("from unittest import TestCase", "TestCase", "\N{FULLWIDTH LATIN SMALL LETTER I}f"),
    ],
)
def test_warns_without_rewriting_unittest_singleton(tmp_path: Path, suite: str, base: str, target: str) -> None:
    source = (
        _UNITTEST_SEARCH.replace("from unittest import TestCase", suite)
        .replace("(TestCase)", f"({base})")
        .replace("match =", f"{target} =")
        .replace("match.title", f"{target}.title")
    )
    [finding] = _analyze(tmp_path, source)
    assert (finding.line, finding.col, finding.severity, finding.fixes) == (7, 9, Severity.WARNING, ())
    assert finding.message == (
        f"write `[{target}] = found` if len and assertEqual behave normally without side effects "
        "on lookup or call, and a wrong size may raise ValueError"
    )
    unpacked = source.replace(f"self.assertEqual(len(found), 1)\n        {target} = found[0]", f"[{target}] = found")
    assert _analyze(tmp_path, unpacked) == []


@pytest.mark.parametrize(
    ("original", "changed"),
    [
        ("[row for row in search() if row.matches]", "{0: search()}"),
        ("[row for row in search() if row.matches]", "search()"),
        ("found = [row", "unrelated = [row"),
        ("len(found)", "len(other)"),
        ("len(found)", "len(found, other)"),
        ("len(found), 1", "len(found), True"),
        ("len(found), 1", "len(found), 2"),
        ("len(found), 1", "len(found), 1, 'expected one'"),
        ("len(found), 1", "len(found), 1, msg='expected one'"),
        ("found[0]", "other[0]"),
        ("found[0]", "found[1]"),
        ("found[0]", "found[False]"),
        ("match =", "self.match ="),
        ("match =", "record(found)\n        match ="),
        ("self.assertEqual(len", "other.assertEqual(len"),
        ("self.assertEqual(len", "self.assertNotEqual(len"),
        ("found =", "len = count_valid\n        found ="),
        ("found =", "self = other\n        found ="),
        ("found =", "self.assertEqual = log_comparison\n        found ="),
        ("found =", "self._baseAssertEqual = compare\n        found ="),
        ("found =", "self._getAssertEqualityFunc = choose\n        found ="),
        ("found =", "self.enterContext(patch.object(self, '_baseAssertEqual', compare))\n        found ="),
        ("found =", "self.enterContext(patch.object(self, '_getAssertEqualityFunc', choose))\n        found ="),
        ("found =", "self.enterContext(patch.dict(globals(), len=min))\n        found ="),
        ("found =", "self.enterContext(patch.multiple(self, assertEqual=compare))\n        found ="),
        ('match.title, "tea")', 'match.title, "tea")\n\nTestSearch.assertEqual = compare'),
        ("found =", "builtins.len = count_valid\n        found ="),
        ("found =", "setattr(self, 'assertEqual', log_comparison)\n        found ="),
        ("found =", "self.enterContext(patch(__name__ + '.len', count_valid))\n        found ="),
        ("found =", "self.enterContext(patch.object(self, 'assertEqual', wraps=self.assertEqual))\n        found ="),
        ("def test_only_match", "__getattribute__ = log_lookups\n\n    def test_only_match"),
        ("found =", "self.addTypeEqualityFunc(int, almost_equal)\n        found ="),
        ("found =", "self._type_equality_funcs[int] = almost_equal\n        found ="),
        ("found =", "expect(self.failureException)\n        found ="),
        ("found =", "expect(AssertionError)\n        found ="),
        ("def test_only_match", "assertEqual = log_comparison\n\n    def test_only_match"),
        ("def test_only_match", "__test__ = False\n\n    def test_only_match"),
        ("def test_only_match", "def __init__(self): pass\n\n    def test_only_match"),
        ("def test_only_match", "@retry\n    def test_only_match"),
        ("def test_only_match", "def helper"),
        ("class TestSearch", "@retry\nclass TestSearch"),
        ("class TestSearch", "class Helper"),
        ("(TestCase)", "(AuditMixin, TestCase)"),
        ("(TestCase)", ""),
        ("from unittest import TestCase", "class TestCase:\n    assertEqual = log_comparison"),
    ],
)
def test_requires_an_ordinary_unittest_singleton(tmp_path: Path, original: str, changed: str) -> None:
    assert _analyze(tmp_path, _UNITTEST_SEARCH.replace(original, changed)) == []


@pytest.mark.parametrize("manager", ["self.assertRaises(ValueError)", "self.subTest(case='tea')"])
def test_preserves_unittest_failure_handling(tmp_path: Path, manager: str) -> None:
    header, body = _UNITTEST_SEARCH.split("        found =")
    nested = body.replace("\n        ", "\n            ")
    assert _analyze(tmp_path, f"{header}        with {manager}:\n            found ={nested}") == []


def test_unittest_checks_remain_independent_of_other_suites_and_safe_edits(tmp_path: Path) -> None:
    source = _UNITTEST_SEARCH.replace(
        "        found =",
        "        assert len(groups) == 1\n        group = groups[0]\n        found =",
    ).replace("search()", "group")
    source += """
        prices = [price for price in match.prices if price.active]
        self.assertEqual(len(prices), 1)
        price = prices[0]
        self.assertGreater(price.amount, 0)


class TestAudit(TestCase):
    def setUp(self):
        self.enterContext(patch.object(self, "assertEqual", wraps=self.assertEqual))


TestAudit.assertEqual = log_comparison
"""
    first, rows, prices = _analyze(tmp_path, source)
    assert apply_fixes(source, first.fixes) == source.replace(
        "assert len(groups) == 1\n        group = groups[0]", "[group] = groups"
    )
    assert [(item.line, item.fixes) for item in (rows, prices)] == [(9, ()), (14, ())]


_UNITTEST_FIELDS: Final = _UNITTEST_SEARCH.replace(
    'match = found[0]\n        self.assertEqual(match.title, "tea")',
    'self.assertEqual(found[0]["title"], "tea")\n        self.assertEqual(7, found[0]["score"])',
)


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(_UNITTEST_FIELDS, id="literal-keys-on-either-side"),
        pytest.param(
            _UNITTEST_FIELDS.replace("[row for row in search() if row.matches]", '[("tea", 7)]')
            .replace('["title"]', "[0]")
            .replace('["score"]', "[1]"),
            id="list-literal",
        ),
        pytest.param(
            _UNITTEST_FIELDS.replace("from unittest import TestCase", "from ..suite import ReportSuite as TestCase")
            .replace('["title"], "tea"', ".title, expected")
            .replace('7, found[0]["score"]', "found[0].details.score, report.items[1].score"),
            id="nested-attributes",
        ),
    ],
)
def test_requires_preserving_both_unittest_field_checks(tmp_path: Path, source: str) -> None:
    [finding] = _analyze(tmp_path, source)
    assert (finding.line, finding.col, finding.severity, finding.fixes) == (7, 9, Severity.WARNING, ())
    assert finding.message == (
        "keep both field checks. Unpack `found` into a fresh name only if the list stays stable, "
        "nothing observes the new local, len and assertEqual behave normally without side effects "
        "on lookup or call, and a wrong size may raise ValueError instead of AssertionError"
    )
    unpacked = source.replace("self.assertEqual(len(found), 1)", "[match] = found").replace("found[0]", "match")
    assert _analyze(tmp_path, unpacked) == []


@pytest.mark.parametrize(
    ("original", "changed"),
    [
        ("[row for row in search() if row.matches]", "search()"),
        ("[row for row in search() if row.matches]", "{0: result}"),
        ("found =", "global found\n        found ="),
        ("found =", "from results import found\n        found ="),
        pytest.param(
            "found =",
            "def advance():\n            nonlocal found\n            from fallback import found\n        found =",
            id="nonlocal-rebinding-without-name-node",
        ),
        pytest.param(
            "found =",
            "def redirect():\n            nonlocal self\n            self = Spy()\n        redirect()\n        found =",
            id="nonlocal-receiver",
        ),
        ("found =", "match data:\n            case {**found}: pass\n        found ="),
        ("found =", "def later(): return found\n        found ="),
        ("found =", "found = alias ="),
        ("found =", "self.assertEqual = compare\n        found ="),
        ("found =", "len = count\n        found ="),
        ("len(found), 1", "len(found), True"),
        ("len(found), 1", "len(found), 1, msg='one'"),
        ("len(found), 1", "len(other), 1"),
        ('found[0]["title"]', "found[0]"),
        ('found[0]["title"]', 'found[1]["title"]'),
        ('found[0]["title"]', 'other[0]["title"]'),
        ('found[0]["title"]', "found[0][key]"),
        ('found[0]["title"]', "found[0].title()"),
        ('found[0]["score"]', 'found[False]["score"]'),
        ('found[0]["score"]', 'found[0]["score"], msg="score"'),
        ('found[0]["score"]', 'found[0]["score"], "score"'),
        ("self.assertEqual(7,", "other.assertEqual(7,"),
        ("self.assertEqual(7,", "self.assertGreater(7,"),
        ("self.assertEqual(7,", "refresh()\n        self.assertEqual(7,"),
        ("self.assertEqual(7,", "self.assertEqual(refresh(),"),
        ("self.assertEqual(7,", "self.assertEqual(found[0].score,"),
        ('self.assertEqual(7, found[0]["score"])', ""),
        ('self.assertEqual(7, found[0]["score"])', 'self.assertEqual(7, found[0]["score"])\n        consume(found)'),
    ],
)
def test_requires_plain_unittest_fields_on_an_unshared_list(tmp_path: Path, original: str, changed: str) -> None:
    assert _analyze(tmp_path, _UNITTEST_FIELDS.replace(original, changed)) == []


@pytest.mark.parametrize(
    ("name", "alias"),
    [("__rows", "_TestSearch__rows"), ("_TestSearch__rows", "__rows")],
)
def test_skips_unittest_fields_with_mangled_aliases(tmp_path: Path, name: str, alias: str) -> None:
    source = _UNITTEST_FIELDS.replace(
        "found =",
        f"def reset():\n            {alias}.clear()\n        found =",
    ).replace("found", name)
    assert _analyze(tmp_path, source) == []


@pytest.mark.parametrize("name", ["_rows", "__rows__", "rows__active"])
def test_unittest_fields_keep_non_mangled_names(tmp_path: Path, name: str) -> None:
    [finding] = _analyze(tmp_path, _UNITTEST_FIELDS.replace("found", name))
    assert f"Unpack `{name}`" in finding.message


def test_unrelated_nonlocal_does_not_hide_unittest_fields(tmp_path: Path) -> None:
    source = (
        _UNITTEST_FIELDS
        + """
        def advance():
            nonlocal count
            count += 1

        count = 0
        advance()
        self.assertEqual(count, 1)
"""
    )
    [finding] = _analyze(tmp_path, source)
    assert (finding.line, finding.fixes) == (7, ())


def test_unittest_field_warning_uses_the_source_identifier(tmp_path: Path) -> None:
    name = "\N{FULLWIDTH LATIN SMALL LETTER I}f"
    [finding] = _analyze(tmp_path, _UNITTEST_FIELDS.replace("found", name))
    assert f"Unpack `{name}`" in finding.message


def test_list_literal_does_not_extend_the_unittest_assignment_case(tmp_path: Path) -> None:
    source = _UNITTEST_SEARCH.replace("[row for row in search() if row.matches]", "[result]")
    assert _analyze(tmp_path, source) == []


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(_UNITTEST_FIELDS + "        self.assertEqual(dir(), ['found', 'self'])\n", id="dir"),
        pytest.param(_UNITTEST_FIELDS + "        inspect_names(dir(*()))\n", id="dir-starred"),
        pytest.param(_UNITTEST_FIELDS + "        inspect_names(dir(**{}))\n", id="dir-keywords"),
        pytest.param(_UNITTEST_FIELDS + "        names = dir\n        inspect_names(names())\n", id="dir-value"),
        pytest.param(_UNITTEST_FIELDS + "        inspect_names(dir)\n", id="dir-callback"),
        pytest.param(
            "from builtins import dir as names\n" + _UNITTEST_FIELDS + "        inspect_names(names())\n",
            id="dir-alias",
        ),
        pytest.param(
            "import builtins as api\n" + _UNITTEST_FIELDS + "        inspect_names(api.dir())\n", id="builtins-dir"
        ),
        pytest.param(_UNITTEST_FIELDS + "        self.assertEqual(set(locals()), {'found', 'self'})\n", id="locals"),
        pytest.param(_UNITTEST_FIELDS + "        self.assertEqual(sorted(vars()), ['found', 'self'])\n", id="vars"),
        pytest.param(
            "from builtins import locals as scope\n" + _UNITTEST_FIELDS + "        inspect_names(scope())\n",
            id="locals-alias",
        ),
        pytest.param(_UNITTEST_FIELDS + "\nsetattr(TestSearch, 'assertEqual', compare)\n", id="replace-assert-equal"),
        pytest.param(_UNITTEST_FIELDS + "\nTestCase.assertEqual = compare\n", id="override-base"),
        pytest.param(
            _UNITTEST_FIELDS.replace("from unittest import TestCase", "import unittest").replace(
                "(TestCase)", "(unittest.TestCase)"
            )
            + "\nunittest.TestCase.assertEqual = compare\n",
            id="override-qualified-base",
        ),
        pytest.param(
            _UNITTEST_FIELDS + "\nsetattr(TestCase, '_baseAssertEqual', compare)\n", id="replace-base-comparison"
        ),
        pytest.param(
            _UNITTEST_FIELDS + "\npatch.object(TestSearch, 'assertEqual', compare).start()\n", id="patch-assert-equal"
        ),
        pytest.param(_UNITTEST_FIELDS + "\nglobals()['len'] = count\n", id="global-len"),
        pytest.param(
            _UNITTEST_FIELDS.replace("found =", "globals()['len'] = count\n        found ="), id="global-len-in-method"
        ),
        pytest.param(
            _UNITTEST_FIELDS.replace("found =", "self.__dict__['assertEqual'] = compare\n        found ="),
            id="instance-comparison",
        ),
        pytest.param(
            _UNITTEST_FIELDS.replace("found =", "self.__dict__['_getAssertEqualityFunc'] = select\n        found ="),
            id="instance-dispatch",
        ),
        pytest.param(
            _UNITTEST_FIELDS.replace(
                "def test_only_match",
                "def setUp(self):\n        self.__dict__.update(assertEqual=compare)\n\n    def test_only_match",
            ),
            id="setup-comparison",
        ),
    ],
)
def test_skips_unittest_fields_with_dynamic_names_or_assertions(tmp_path: Path, source: str) -> None:
    assert _analyze(tmp_path, source) == []


def test_other_suite_namespace_access_does_not_hide_unittest_fields(tmp_path: Path) -> None:
    source = (
        _UNITTEST_FIELDS
        + """


class TestAudit(TestCase):
    def test_audit(self):
        record(locals(), dir())


setattr(TestAudit, "assertEqual", compare)
setattr(TestSearch, "label", "search")
TestAudit.assertEqual = TestCase.assertEqual
TestCase.label = "base"
"""
    )
    [finding] = _analyze(tmp_path, source)
    assert (finding.line, finding.fixes) == (7, ())


@pytest.mark.parametrize("inspection", ["dir(self)", "dir(self, *())", "dir = get_names\n        dir()", "self.dir()"])
def test_unittest_fields_ignore_unrelated_dir_calls(tmp_path: Path, inspection: str) -> None:
    [finding] = _analyze(tmp_path, _UNITTEST_FIELDS + f"        {inspection}\n")
    assert (finding.line, finding.fixes) == (7, ())


def test_unittest_assignment_keeps_existing_namespace_policy(tmp_path: Path) -> None:
    [finding] = _analyze(tmp_path, _UNITTEST_SEARCH + "        record(locals(), dir())\n")
    assert finding.message.startswith("write `[match] = found`")


_UNRELATED: Final = """\
state: dict[str, int] = {"jobs": 0, **other}
state["jobs"] = other[0]
pair: tuple[int, str] = (1, "a")
state[1] = pytest.mark.parametrize("name", ["ValueError"], ids=["known"])
"""


@pytest.mark.parametrize(
    "check", ["match = found[0]", "assert found[0].title\n    assert found[0].score"], ids=["named", "repeated"]
)
@pytest.mark.parametrize(
    "evidence",
    [
        'state = {"jobs": {0: "a"}}',
        "class Ring:\n    def __len__(self) -> int:\n        return 7",
        "class Ring:\n    def __getitem__(self, index: int) -> str:\n        return self.rows[index]",
        "class Ring:\n    def __iter__(self):\n        yield from self.rows",
        "class Ring:\n    __len__ = lambda ring: 7",
        "rows.__len__.return_value = 1",
        'retried = pytest.mark.flaky(reruns=5, only_rerun=["AssertionError"])',
        'retried = pytest.mark.flaky(reruns=5, rerun_except="ValueError")',
        "class State(BaseModel):\n    jobs: dict[int, str]",
        "class State(BaseModel):\n    jobs: Mapping[int, str]",
        'jobs, done = {}, []\njobs[0] = "a"',
        "pytestmark = pytest.mark.xfail(raises=ValueError)",
    ],
    ids=[
        "zero-key",
        "own-length",
        "own-index",
        "own-iteration",
        "assigned-length",
        "mocked-length",
        "retried-failure",
        "unretried-failure",
        "integer-keys",
        "integer-mapping",
        "stored-first",
        "expected-failure",
    ],
)
def test_warns_without_an_edit_when_the_module_shows_unpacking_may_differ(
    tmp_path: Path, evidence: str, check: str
) -> None:
    body = f"def test_search(search) -> None:\n    found = search()\n    assert len(found) == 1\n    {check}\n"

    [finding] = _analyze(tmp_path, f"{evidence}\n\n\n{body}")
    [control] = _analyze(tmp_path, f"{_UNRELATED}\n\n\n{body}")

    assert (finding.severity, finding.fixes) == (Severity.WARNING, ())
    assert "no fix because this module" in finding.format()
    assert control.severity is Severity.ERROR
    assert "no fix" not in control.format()
    assert control.fixes
