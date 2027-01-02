from pathlib import Path
from typing import TYPE_CHECKING, Final

import pytest

from sarj_python_lint.rules.no_reused_iterable_parameter import NoReusedIterableParameter


if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence


_ALLOWED = """\
def allowed(words: Iterable[str]) -> bool:
    return any(word == "no" for word in words)


"""


def _lines(body: str, annotation: str, path: str = "app/rows.py", before: str = "") -> list[int]:
    indented = "".join(f"    {line}\n" for line in body.splitlines())
    header = f"from collections.abc import Collection, Iterable, Iterator\n{before}"
    source = f"{header}def save(rows: {annotation}, others: list[str], *, quick: bool) -> object:\n{indented}"
    offset = header.count("\n") + 1
    return [finding.line - offset for finding in NoReusedIterableParameter().check(Path(path), source)]


_REPORTED: Final[Mapping[str, int]] = {
    "total = sum(rows)\nreturn [row for row in rows if total]": 2,
    "for row in rows:\n    print(row)\nfor row in rows:\n    print(row)": 3,
    "for row in rows:\n    print(row in rows)": 2,
    "known = (*rows, *others)\nif known:\n    return list(rows)\nreturn []": 3,
    "if quick:\n    print(list(rows))\nreturn set(rows)": 3,
    "return [other for other in others if other not in rows]": 1,
    "return [(a, b) for a in others for b in rows]": 1,
    "for other in others:\n    if other in rows:\n        continue\n    print(other)": 2,
    "while others.pop() in rows:\n    print('again')": 1,
    "if ', '.join(rows):\n    print(list(rows))": 2,
    "return len(list(rows)) if ', '.join(rows) else 0": 1,
    "try:\n    list(rows)\nfinally:\n    tuple(rows)": 4,
    "def one(row: str) -> str:\n    return row if row in rows else ', '.join(rows)\nreturn one": 2,
    "first, *_ = rows\nreturn first in rows": 2,
    "return any(other == 'x' or other in rows for other in others)": 1,
    "yield from rows\nyield from rows": 2,
}


def test_reports_the_second_read(subtests: pytest.Subtests) -> None:
    for body, line in _REPORTED.items():
        with subtests.test(body):
            assert _lines(body, "Iterable[str]") == [line]


_ALLOWED_READS: Final[Mapping[str, str]] = {
    "one-read": "return [row for row in rows]",
    "returns-in-between": "if quick:\n    return list(rows)\nreturn sorted(rows)",
    "either-branch": "if quick:\n    found = list(rows)\nelse:\n    found = sorted(rows)\nreturn found",
    "either-expression": "return list(rows) if quick else sorted(rows)",
    "two-conditions": "if quick:\n    print(list(rows))\nprint()\nif not quick:\n    print(set(rows))",
    "either-case": "match quick:\n    case True:\n        list(rows)\n    case _:\n        set(rows)",
    "handler": "try:\n    return list(rows)\nexcept OSError:\n    return sorted(rows)",
    "loop-runs-once": "for other in others:\n    print(list(rows))\n    break",
    "raises-in-loop": "for other in others:\n    if not other:\n        raise ValueError(list(rows))",
    "depends-on-the-round": "for other in others:\n    if quick:\n        print(list(rows))",
    "copied-into-the-same-name": "rows = tuple(rows)\nprint(list(rows))\nreturn set(rows)",
    "copied-once": "kept = tuple(rows)\nprint(list(kept))\nreturn set(kept)",
    "narrowed": "if isinstance(rows, list):\n    print(list(rows))\nreturn set(rows)",
    "unknown-function": "store(rows)\nstore(rows)",
    "none-check": "if rows is None:\n    return []\nreturn list(rows)",
    "default-for-none": "for row in rows or ():\n    print(row)",
    "branches-return": "if quick:\n    got = list(rows)\n    if got:\n        return 1\n    else:\n        return 2\nreturn sorted(rows)",
    "with-returns": "if quick:\n    got = list(rows)\n    with open(got):\n        return 1\nreturn sorted(rows)",
    "try-returns": "if quick:\n    got = list(rows)\n    try:\n        print()\n    except OSError:\n        raise\n    else:\n        return 1\nreturn sorted(rows)",
    "match-returns": "if quick:\n    got = list(rows)\n    match got:\n        case []:\n            return 1\n        case _:\n            return 2\nreturn sorted(rows)",
    "exits": "if quick:\n    print(list(rows))\n    sys.exit()\nreturn sorted(rows)",
    "either-operand": "return (quick and list(rows)) or (not quick and sorted(rows))",
    "operand-instead": "return quick and list(rows) or sorted(rows)",
    "else-returns": "try:\n    got = list(rows)\nexcept OSError:\n    return []\nelse:\n    return got\nreturn sorted(rows)",
    "iterator-check": "if iter(rows) is rows:\n    raise TypeError\nreturn sorted(rows)",
    "length-check": "if hasattr(rows, '__len__'):\n    print(list(rows))\nreturn sorted(rows)",
    "method-of-something-else": "client.update(rows)\nreturn list(rows)",
    "compared-as-a-whole": "print(max(rows, others))\nreturn list(rows)",
    "stored-as-a-value": "print(dict.fromkeys(others, rows))\nreturn list(rows)",
}


def test_allows_one_read_on_each_path(subtests: pytest.Subtests) -> None:
    for case, body in _ALLOWED_READS.items():
        with subtests.test(case):
            assert _lines(body, "Iterable[str]") == []


_ANNOTATIONS: Final[Mapping[str, Sequence[int]]] = {
    "Iterable": [2],
    "Iterable[str] | None": [2],
    "None | Iterable[str]": [2],
    "Collection[str]": [],
    "list[str]": [],
    "Iterator[str]": [],
    "Iterable[str] | str": [],
}


def test_only_reads_iterable_annotations(subtests: pytest.Subtests) -> None:
    for annotation, expected in _ANNOTATIONS.items():
        with subtests.test(annotation):
            assert _lines("print(list(rows))\nreturn set(rows)", annotation) == expected


@pytest.mark.parametrize("call", ["allowed(rows)", "allowed(words=rows)"], ids=["positional", "keyword"])
def test_counts_a_function_of_the_same_file_that_reads_its_iterable(call: str) -> None:
    assert _lines(f"print({call})\nreturn list(rows)", "Iterable[str]", before=_ALLOWED) == [2]
    stored = _ALLOWED.replace('any(word == "no" for word in words)', "words is None")
    assert _lines(f"print({call})\nreturn list(rows)", "Iterable[str]", before=stored) == []


def test_follows_the_import_of_a_reading_function() -> None:
    body = "print(Counter(rows))\nreturn deque(rows)"
    assert _lines(body, "Iterable[str]", before="from collections import Counter, deque\n") == [2]
    assert _lines(body, "Iterable[str]", before="from app.counters import Counter, deque\n") == []


def test_ignores_an_iterable_from_another_module() -> None:
    source = "from app.types import Iterable\n\ndef save(rows: Iterable) -> None:\n    list(rows)\n    list(rows)\n"
    assert NoReusedIterableParameter().check(Path("app/rows.py"), source) == []


def test_skips_tests_and_suppressed_lines() -> None:
    assert _lines("print(list(rows))\nreturn set(rows)", "Iterable[str]", path="tests/test_rows.py") == []
    assert _lines("print(list(rows))\nreturn set(rows)  # sarj-noqa: SARJ899 - a list", "Iterable[str]") == []


def test_a_generator_is_empty_at_the_second_read() -> None:
    rows = (row for row in ("first", "second"))
    assert list(rows) == ["first", "second"]
    assert list(rows) == []


def test_reads_an_iterable_imported_for_the_type_checker() -> None:
    source = (
        "from typing import TYPE_CHECKING\n\nif TYPE_CHECKING:\n    from collections.abc import Iterable\n\n"
        "def save(rows: Iterable[str]) -> None:\n    list(rows)\n    list(rows)\n"
    )
    assert [finding.line for finding in NoReusedIterableParameter().check(Path("app/rows.py"), source)] == [8]


@pytest.mark.parametrize("local", ["allowed = others.append", "from app.words import allowed", "allowed = quick"])
def test_does_not_follow_a_shadowed_function(local: str) -> None:
    assert _lines(f"{local}\nprint(allowed(rows))\nreturn list(rows)", "Iterable[str]", before=_ALLOWED) == []
