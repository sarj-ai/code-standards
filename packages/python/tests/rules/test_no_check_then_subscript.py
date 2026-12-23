from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from sarj_rule_contracts.examples import verify_native_rule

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


def test_documented_examples() -> None:
    verify_native_rule(NoCheckThenSubscript, analyze)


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
    findings = analyze([_RULE], [path])
    assert len(findings) == 1
    assert findings[0].code == "SARJ724"
    assert findings[0].severity is Severity.ERROR
    fixed = fix_source(path, source, rule_ids=[_RULE])
    assert fixed == expected_fixed
    path.write_text(fixed, encoding="utf-8")
    assert analyze([_RULE], [path]) == []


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
