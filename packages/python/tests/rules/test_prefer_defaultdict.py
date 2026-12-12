from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.prefer_defaultdict import PreferDefaultdict


if TYPE_CHECKING:
    from sarj_python_lint.rule_base import Rule


_SPLIT_GROUP = """\
def group(rows: list[tuple[str, int]]) -> dict[str, list[int]]:
    groups: dict[str, list[int]] = {}
    for key, value in rows:
        bucket = groups.setdefault(key, [])
        bucket.append(value)
    return dict(groups)
"""


@pytest.fixture
def rule() -> Rule:
    return PreferDefaultdict()


def test_documented_examples() -> None:
    verify_native_rule(PreferDefaultdict, analyze)


@pytest.mark.parametrize("header", ["groups = {}", "groups: dict[str, list[int]] = {}"])
def test_owned_grouping_dictionary(rule: Rule, header: str) -> None:
    source = f"def group(rows):\n    {header}\n    for key, value in rows:\n        groups.setdefault(key, []).append(value)\n    return sorted(groups.items())\n"
    findings = rule.check(Path("app/group.py"), source)
    assert len(findings) == 1
    assert findings[0].line == 4
    assert findings[0].severity is Severity.ERROR


def test_split_grouping_keeps_blocking_inline_advice(tmp_path: Path) -> None:
    path = tmp_path / "group.py"
    rules = ["prefer-defaultdict", "inline-single-use-local"]
    path.write_text(_SPLIT_GROUP, encoding="utf-8")
    findings = analyze(rules, [path])
    assert [(item.code, item.line, item.col, item.severity) for item in findings] == [
        ("SARJ579", 4, 9, Severity.WARNING),
        ("SARJ592", 4, 9, Severity.ERROR),
    ]

    leaked = _SPLIT_GROUP.replace("return dict(groups)", "return groups")
    path.write_text(leaked, encoding="utf-8")
    assert [item.code for item in analyze(rules, [path])] == ["SARJ592"]


def test_annotated_bucket_extends_with_materialized_values(rule: Rule) -> None:
    source = """\
def group(rows: list[tuple[str, list[int]]]) -> dict[str, list[int]]:
    groups: dict[str, list[int]] = {}
    for key, values in rows:
        bucket: list[int] = groups.setdefault(key, [])
        bucket.extend(values)
    return dict(groups)
"""
    findings = rule.check(Path("app/group.py"), source)
    assert [(item.line, item.severity) for item in findings] == [(4, Severity.WARNING)]


@pytest.mark.parametrize(
    ("original", "replacement"),
    [
        ("bucket.append(value)", "bucket = [value]\n        bucket.append(value)"),
        ("bucket.append(value)", "for bucket in [[value]]:\n            bucket.append(value)"),
        ("bucket.append(value)", "bucket.append(value)\n        bucket.append(value + 1)"),
        ("bucket.append(value)", "bucket.append(value)\n        remember(lambda: bucket)"),
        ("bucket.append(value)", "remember(value)\n        bucket.append(value)"),
        (
            "bucket = groups.setdefault(key, [])",
            "bucket = groups.setdefault(key, [])  # sarj-noqa: SARJ579 -- deliberate local mapping policy",
        ),
        ("dict[str, list[int]] = {}", "CustomMapping = CustomMapping()"),
        ("return dict(groups)", "return groups.get('missing', {})"),
        ("return dict(groups)", "return groups"),
        ("setdefault(key, [])", "setdefault(key, [0])"),
    ],
)
def test_split_grouping_requires_a_single_owned_bucket(rule: Rule, original: str, replacement: str) -> None:
    source = _SPLIT_GROUP.replace(original, replacement)
    assert rule.check(Path("app/group.py"), source) == []


@pytest.mark.parametrize(
    "source",
    [
        "def group(rows):\n    groups = {}\n    for key, value in rows:\n        groups.setdefault(key, []).append(value)\n    return groups\n",
        "def group(rows):\n    groups = {}\n    other = groups\n    for key, value in rows:\n        groups.setdefault(key, []).append(value)\n",
        "def group(rows):\n    groups = {}\n    for key, value in rows:\n        groups.setdefault(key, []).append(value)\n    return groups['missing']\n",
        "def group(rows):\n    groups = {}\n    for key, value in rows:\n        groups.setdefault(key, []).append(value)\n    consume(groups)\n",
        "def group(rows):\n    groups = {}\n    def later():\n        return groups.items()\n    for key, value in rows:\n        groups.setdefault(key, []).append(value)\n",
        "def group(rows):\n    groups = {}\n    groups = other\n    for key, value in rows:\n        groups.setdefault(key, []).append(value)\n",
        "def group(rows, groups):\n    for key, value in rows:\n        groups.setdefault(key, []).append(value)\n",
        "def group(rows):\n    groups = Custom()\n    for key, value in rows:\n        groups.setdefault(key, []).append(value)\n",
        "def group(rows):\n    groups = {}\n    groups.setdefault(key, []).append(value)\n",
        "def group(rows):\n    groups = {}\n    for key, value in rows:\n        groups.setdefault(key, [initial]).append(value)\n",
        "def group(rows):\n    groups = {}\n    for key, value in rows:\n        groups.setdefault(key, build()).append(value)\n",
        "def group(rows):\n    groups = {}\n    for key, value in rows:\n        groups.setdefault(key, [])\n",
        "def group(rows):\n    groups = {}\n    for key, value in rows:\n        groups.setdefault(key, []).append(value)  # sarj-noqa: SARJ579 -- deliberate local mapping policy\n",
        "# Generated by tool. Do not edit.\ndef group(rows):\n    groups = {}\n    for key, value in rows:\n        groups.setdefault(key, []).append(value)\n",
        "def group(:",
    ],
)
def test_mapping_ownership_and_behavior_boundaries(rule: Rule, source: str) -> None:
    assert rule.check(Path("app/group.py"), source) == []


def test_multiple_updates_are_one_accumulator_warning(rule: Rule) -> None:
    source = "def group(rows):\n    groups = {}\n    for key, value in rows:\n        groups.setdefault(key, []).append(value)\n        groups.setdefault(key, []).append(value + 1)\n    return dict(groups)\n"
    assert len(rule.check(Path("tests/test_group.py"), source)) == 1


def test_nested_control_flow_and_async_loop_keep_the_owner(rule: Rule) -> None:
    source = "async def group(rows):\n    groups = {}\n    async for key, value in rows:\n        if value:\n            groups.setdefault(key, []).append(value)\n    return dict(groups)\n"
    assert len(rule.check(Path("app/group.py"), source)) == 1


@pytest.mark.parametrize("header", ["for row in rows", "async for row in rows", "while rows"])
def test_loop_else_runs_once_on_normal_completion(rule: Rule, header: str) -> None:
    source = f"async def group(rows):\n    groups = {{}}\n    {header}:\n        pass\n    else:\n        groups.setdefault('one', []).append(1)\n    return dict(groups)\n"
    assert rule.check(Path("app/group.py"), source) == []


def test_counter_frequency_accumulation_warns(rule: Rule) -> None:
    source = """\
def tally(items: list[str]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for item in items:
        counts[item] = counts.get(item, 0) + 1
    return dict(counts)
"""
    findings = rule.check(Path("app/tally.py"), source)
    assert [(f.line, f.severity) for f in findings] == [(4, Severity.WARNING)]
    assert "Counter" in findings[0].message


def test_float_sum_accumulation_warns(rule: Rule) -> None:
    source = """\
def sum_totals(rows: list[tuple[str, float]]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for category, amount in rows:
        totals[category] = totals.get(category, 0.0) + amount
    return dict(totals)
"""
    findings = rule.check(Path("app/totals.py"), source)
    assert [(f.line, f.severity) for f in findings] == [(4, Severity.WARNING)]
    assert "defaultdict(float)" in findings[0].message


def test_setdefault_set_and_dict_grouping_warn(rule: Rule) -> None:
    set_source = """\
def collect_tags(rows: list[tuple[str, str]]) -> dict[str, set[str]]:
    grouped: dict[str, set[str]] = {}
    for key, tag in rows:
        grouped.setdefault(key, set()).add(tag)
    return dict(grouped)
"""
    set_findings = rule.check(Path("app/tags.py"), set_source)
    assert [(f.line, f.severity) for f in set_findings] == [(4, Severity.WARNING)]
    assert "defaultdict(set)" in set_findings[0].message

    dict_source = """\
def collect_nested(rows: list[tuple[str, str, int]]) -> dict[str, dict[str, int]]:
    nested: dict[str, dict[str, int]] = {}
    for outer, inner, value in rows:
        nested.setdefault(outer, {})[inner] = value
    return dict(nested)
"""
    dict_findings = rule.check(Path("app/nested.py"), dict_source)
    assert [(f.line, f.severity) for f in dict_findings] == [(4, Severity.WARNING)]
    assert "defaultdict(dict)" in dict_findings[0].message


@pytest.mark.parametrize(
    "source",
    [
        "def tally(items):\n    counts = {}\n    for item in items:\n        counts[item] = counts.get(item, 0) + 1\n    return counts\n",
        "def tally(items):\n    counts = {}\n    for item in items:\n        counts[item] = counts.get(other, 0) + 1\n    return dict(counts)\n",
        "def tally(items, counts):\n    for item in items:\n        counts[item] = counts.get(item, 0) + 1\n    return dict(counts)\n",
        "def group(rows, schema):\n    for key, val in rows:\n        schema.setdefault(key, {})['x'] = val\n",
    ],
)
def test_widened_shapes_respect_ownership_boundaries(rule: Rule, source: str) -> None:
    assert rule.check(Path("app/tally.py"), source) == []
