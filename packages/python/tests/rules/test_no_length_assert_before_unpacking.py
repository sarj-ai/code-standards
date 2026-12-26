from typing import TYPE_CHECKING, Final

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint._fixes import apply_fixes
from sarj_python_lint.rule_base import Severity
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


def test_documented_examples() -> None:
    assert verify_native_rule(NoLengthAssertBeforeUnpacking, analyze) == 3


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
