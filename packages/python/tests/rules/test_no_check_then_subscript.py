from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.autofix import fix_source
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_check_then_subscript import NoCheckThenSubscript


if TYPE_CHECKING:
    from pathlib import Path


_RULE = NoCheckThenSubscript.id


def _run(tmp_path: Path, source: str, *, rel: str = "app/lookup.py") -> list[tuple[int, str]]:
    path = tmp_path / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")
    return [(d.line, d.code) for d in analyze([_RULE], [path])]


@pytest.mark.parametrize(
    ("source", "expected_fixed"),
    [
        (
            (
                "def get_header(headers: dict[str, str], key: str) -> str:\n"
                "    if key in headers:\n"
                "        return headers[key]\n"
                '    return ""\n'
            ),
            (
                "def get_header(headers: dict[str, str], key: str) -> str:\n"
                "    if (value := headers.get(key)) is not None:\n"
                "        return value\n"
                '    return ""\n'
            ),
        ),
        (
            (
                "def handle(registry: dict[str, int], name: str) -> int:\n"
                "    if name in registry:\n"
                "        count = registry[name]\n"
                "        return count + 1\n"
                "    return 0\n"
            ),
            (
                "def handle(registry: dict[str, int], name: str) -> int:\n"
                "    if (count := registry.get(name)) is not None:\n"
                "        return count + 1\n"
                "    return 0\n"
            ),
        ),
    ],
    ids=["single-return-read", "leading-assignment-read"],
)
def test_flags_and_autofixes_typed_non_none_mapping(tmp_path: Path, source: str, expected_fixed: str) -> None:
    path = tmp_path / "app/lookup.py"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")
    [finding] = analyze([_RULE], [path])
    assert finding.code == "SARJ724"
    assert finding.severity is Severity.ERROR
    fixed = fix_source(path, source, rule_ids=[_RULE])
    assert fixed == expected_fixed
    path.write_text(fixed, encoding="utf-8")
    assert analyze([_RULE], [path]) == []


@pytest.mark.parametrize(
    ("header", "key", "fixable"),
    [
        ("def f(names: Mapping[str, int], key: str) -> int:", "key", True),
        ("def f(names: Mapping[str, int]) -> int:", '"a"', True),
        ("def f(names: Mapping[str | None, int], key: str | None) -> int:", "key", True),
        ("def f(names: Mapping[str, int], key: str | None) -> int:", "key", False),
        ("def f(names: Mapping[Literal['a'], int], key: str) -> int:", "key", False),
        ("def f(names: Mapping[str, int], key) -> int:", "key", False),
        ("def f(names: Mapping[str, int], *key: str) -> int:", "key", False),
        ("def f(names: Mapping[str, int], row: Row) -> int:", "row.key", False),
        ("def f(names: Mapping[Color, int]) -> int:", '"a"', False),
    ],
)
def test_fixes_only_a_key_that_get_accepts(tmp_path: Path, header: str, key: str, *, fixable: bool) -> None:
    path = tmp_path / "lookup.py"
    source = f"from collections.abc import Mapping\n\nkey: str = load()\n{header}\n    if {key} in names:\n        return names[{key}]\n    return 0\n"
    path.write_text(source, encoding="utf-8")
    findings = analyze([_RULE], [path])
    assert len(findings) == 1
    assert bool(findings[0].fixes) is fixable


def test_flags_unannotated_mapping_without_unsafe_autofix(tmp_path: Path) -> None:
    source = (
        "def read_header(headers, name: str) -> str | None:\n"
        "    if name in headers:\n"
        "        return headers[name]\n"
        "    return None\n"
    )
    path = tmp_path / "app/headers.py"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")
    findings = analyze([_RULE], [path])
    assert len(findings) == 1
    assert findings[0].fixes == ()


@pytest.mark.parametrize(
    "source",
    [
        (
            "def get_cached(cache: dict[str, str | None], key: str) -> str | None:\n"
            "    if key in cache:\n"
            "        return cache[key]\n"
            "    return None\n"
        ),
        (
            "from typing import Optional\n\n"
            "def get_cached(cache: dict[str, Optional[int]], key: str) -> int | None:\n"
            "    if key in cache:\n"
            "        return cache[key]\n"
            "    return None\n"
        ),
        (
            "def memo(cache: dict[str, object], key: str) -> object:\n"
            "    if key in cache:\n"
            "        return cache[key]\n"
            "    return None\n"
        ),
        (
            "def memo_untyped(cache, key: str):\n"
            "    if key in cache:\n"
            "        return cache[key]\n"
            "    cache[key] = None\n"
            "    return None\n"
        ),
        ("def bump(counts: dict[str, int], key: str) -> None:\n    if key in counts:\n        counts[key] += 1\n"),
        (
            "def remove(items: dict[str, str], key: str) -> str | None:\n"
            "    if key in items:\n"
            "        val = items[key]\n"
            "        del items[key]\n"
            "        return val\n"
            "    return None\n"
        ),
        (
            "def pop_item(items: dict[str, str], key: str) -> str | None:\n"
            "    if key in items:\n"
            "        val = items[key]\n"
            "        items.pop(key)\n"
            "        return val\n"
            "    return None\n"
        ),
    ],
    ids=[
        "nullable-value-union",
        "optional-value",
        "opaque-object-value",
        "none-write-in-scope",
        "augassign-mutation",
        "delete-in-body",
        "pop-in-body",
    ],
)
def test_skips_nullable_and_mutating_patterns(tmp_path: Path, source: str) -> None:
    assert _run(tmp_path, source) == []


_CHECKED_RETURN = "    if key in rows:\n        return rows[key]\n    return None\n"
_CHECKED_ATTRIBUTE = "    if key in rows:\n        return rows[key].name\n    return None\n"
_CHECKED_SELF = "        if key in self.rows:\n            return self.rows[key]\n        return None\n"


@pytest.mark.parametrize(
    ("setup", "check", "expected"),
    [
        pytest.param(
            ("def read(body: Mapping[str, JsonValue] | None, key):\n    rows = body or {}\n"),
            _CHECKED_RETURN,
            0,
            id="alias-of-nullable-parameter",
        ),
        pytest.param(
            ("def read(body: Optional[dict[str, int | None]], key):\n    rows = body or {}\n"),
            _CHECKED_RETURN,
            0,
            id="alias-of-optional-parameter",
        ),
        pytest.param(
            ("def read(body: Mapping[str, str] | None, key):\n    rows = body or {}\n"),
            _CHECKED_RETURN,
            1,
            id="alias-of-non-none-parameter",
        ),
        pytest.param(
            ("def read(rows: dict[str, int | None] | None, key):\n"),
            _CHECKED_RETURN,
            0,
            id="nullable-parameter-in-union",
        ),
        pytest.param(
            ("from app.rows import load\n\ndef read(key):\n    rows = load()\n"),
            _CHECKED_RETURN,
            0,
            id="imported-call-returned",
        ),
        pytest.param(
            ("from app.rows import load\n\ndef read(key):\n    rows = load()\n"),
            _CHECKED_ATTRIBUTE,
            1,
            id="imported-call-dereferenced",
        ),
        pytest.param(
            ("def read(body, key):\n    rows = body.rows or {}\n"),
            _CHECKED_RETURN,
            0,
            id="other-object-attribute",
        ),
        pytest.param(
            ("from collections import defaultdict\n\ndef read(key):\n    rows = defaultdict(list)\n"),
            _CHECKED_RETURN,
            1,
            id="defaultdict-origin",
        ),
        pytest.param(
            ("def read(key):\n    rows = dict(a=1, b=2)\n"),
            _CHECKED_RETURN,
            1,
            id="dict-origin",
        ),
        pytest.param(
            ("def read(key):\n    rows = {'a': 1, 'b': 2}\n"),
            _CHECKED_RETURN,
            1,
            id="literal-origin",
        ),
        pytest.param(
            ("def read(key, rows):\n    rows = rows or {}\n    rows = rows or {}\n    rows = rows or {}\n"),
            _CHECKED_RETURN,
            1,
            id="reassigned-origin",
        ),
        pytest.param(
            (
                "from app.rows import load\n"
                "\n"
                "def read(key):\n"
                "    rows = {'a': 1}\n"
                "    def other():\n"
                "        rows = load()\n"
                "        return rows\n"
            ),
            _CHECKED_RETURN,
            1,
            id="nested-function-origin",
        ),
        pytest.param(
            ("def read[T](rows: Mapping[str, T], key: str) -> T | None:\n"),
            _CHECKED_RETURN,
            0,
            id="open-type-parameter",
        ),
        pytest.param(
            ("def read[T: str](rows: Mapping[str, T], key: str) -> T | None:\n"),
            _CHECKED_RETURN,
            1,
            id="bounded-type-parameter",
        ),
        pytest.param(
            ("def other[T](value: T) -> T: ...\n\ndef read(rows: Mapping[str, T], key: str):\n"),
            _CHECKED_RETURN,
            1,
            id="type-parameter-of-another-function",
        ),
        pytest.param(
            (
                "class Pins:\n"
                "    def __init__(self, admission=None) -> None:\n"
                "        self.rows = dict(admission.rows) if admission is not None else {}\n"
                "\n"
                "    def read(self, key):\n"
            ),
            _CHECKED_SELF,
            0,
            id="attribute-from-another-object",
        ),
        pytest.param(
            (
                "class Pins:\n"
                "    def __init__(self, rows: dict[str, int | None]) -> None:\n"
                "        self.rows = rows\n"
                "\n"
                "    def read(self, key):\n"
            ),
            _CHECKED_SELF,
            0,
            id="attribute-from-nullable-init-parameter",
        ),
        pytest.param(
            (
                "class Pins:\n"
                "    def __init__(self, rows: dict[str, int]) -> None:\n"
                "        self.rows = rows\n"
                "\n"
                "    def read(self, rows: dict[str, int | None], key):\n"
            ),
            _CHECKED_SELF,
            1,
            id="attribute-ignores-reader-parameter",
        ),
        pytest.param(
            (
                "from app.rows import load\n"
                "\n"
                "class Pins:\n"
                "    rows: dict[str, int]\n"
                "    def __init__(self) -> None:\n"
                "        self.rows = load()\n"
                "\n"
                "    def read(self, key):\n"
            ),
            _CHECKED_SELF,
            1,
            id="annotated-attribute-wins-over-its-origin",
        ),
        pytest.param(
            "from typing import cast\n\ndef read(raw, key):\n    rows = cast(dict[str, int], raw)\n",
            _CHECKED_RETURN,
            1,
            id="cast-origin",
        ),
    ],
)
def test_follows_the_mapping_to_where_its_values_are_typed(
    tmp_path: Path, setup: str, check: str, expected: int
) -> None:
    assert len(_run(tmp_path, setup + check)) == expected


@pytest.mark.parametrize(
    ("annotation", "expected"),
    [("", 0), (": Row", 0), (": dict", 0), (": dict[str, str]", 1)],
    ids=["unannotated", "named-type", "bare-dict", "non-none-values"],
)
def test_string_literal_key_needs_proven_non_none_values(tmp_path: Path, annotation: str, expected: int) -> None:
    source = f'def validate(row{annotation}) -> None:\n    if "text" in row:\n        require_text(row["text"])\n'
    assert len(_run(tmp_path, source)) == expected


@pytest.mark.parametrize(
    ("before", "after"),
    [('    found = "default"\n', "    return found\n"), ("    global found\n", "    return None\n")],
    ids=["default-read-after-branch", "global-binding"],
)
def test_leading_assignment_fix_keeps_binding_used_outside_branch(tmp_path: Path, before: str, after: str) -> None:
    source = (
        "def label(names: dict[str, str], key: str) -> object:\n"
        f"{before}"
        "    if key in names:\n"
        "        found = names[key]\n"
        "        record(found)\n"
        f"{after}"
    )
    path = tmp_path / "lookup.py"
    path.write_text(source, encoding="utf-8")
    findings = analyze([_RULE], [path])
    assert len(findings) == 1
    assert findings[0].fixes == ()


def test_skips_tests_and_respects_suppression(tmp_path: Path) -> None:
    source = "def f(d: dict[str, int], k: str) -> int:\n    if k in d:\n        return d[k]\n    return 0\n"
    assert _run(tmp_path, source, rel="tests/test_lookup.py") == []

    suppressed = (
        "def f(d: dict[str, int], k: str) -> int:\n"
        "    if k in d:  # sarj-noqa: SARJ724 -- intentional check\n"
        "        return d[k]\n"
        "    return 0\n"
    )
    assert _run(tmp_path, suppressed) == []


@pytest.mark.parametrize(
    ("value", "fixable"),
    [
        ("json.loads(raw)", False),
        ("dict.fromkeys(raw)", False),
        ("dict(json.loads(raw))", False),
        ("{}", True),
        ("dict(a='b')", True),
        ("defaultdict(str)", True),
        ("declared()", True),
        ("{k: v for k, v in json.loads(raw).items()}", False),
        ("{**json.loads(raw)}", False),
        ("{}\n    names |= json.loads(raw)", False),
        ("{}\n    payload = json.loads(raw)\n    names.update(payload)", False),
        ("{}\n    names = json.loads(raw)", False),
        ("{}\n    names.update(json.loads(raw))", False),
        ("{}\n    names[raw] = json.loads(raw)", False),
        ("{}\n    other: dict[str, str] = json.loads(raw)\n    names = other", False),
        ("dict(zip('ab', 'cd'))", True),
        ("{'a': 'b'} if raw else declared()", True),
        ("{'a': 'b'} if raw else json.loads(raw)", False),
        ("declared() | json.loads(raw)", False),
    ],
)
def test_fixes_an_annotated_mapping_only_when_its_values_are_known(
    tmp_path: Path, value: str, *, fixable: bool
) -> None:
    path = tmp_path / "lookup.py"
    path.write_text(
        "import json\nfrom collections import defaultdict\n\ndef declared() -> dict[str, str]:\n    return {}\n\n"
        f"def f(raw: str, key: str) -> str:\n    names: dict[str, str] = {value}\n"
        "    if key in names:\n        return names[key]\n    return ''\n",
        encoding="utf-8",
    )
    [finding] = analyze([_RULE], [path])
    assert bool(finding.fixes) is fixable
