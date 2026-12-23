from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.autofix import fix_source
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
        ("return dict(groups)", "return groups['missing']"),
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


_HARMLESS_READS = [
    "return groups.get('missing')",
    "return groups.get('missing', ())",
    "return 'missing' in groups",
    "return 'missing' not in groups",
    "return [key for key in groups]",
    "return {key: value for key, value in groups.items()}",
    "return [row for row in rows if row[0] in groups]",
    "return tuple(groups.get(row[0]) for row in rows)",
    "for key in groups:\n        print(key)",
    "if groups:\n        print('some')",
    "if not groups:\n        print('none')",
    "return 'some' if groups else 'none'",
    *(f"return {name}(groups)" for name in ("bool", "frozenset", "len", "list", "set", "sorted", "tuple")),
]


@pytest.mark.parametrize("read", _HARMLESS_READS)
@pytest.mark.parametrize(
    ("update", "fixed_update", "factory"),
    [
        ("groups.setdefault(key, []).append(value)", "groups[key].append(value)", "list"),
        ("groups[key] = groups.get(key, 0) + 1", "groups[key] += 1", "int"),
    ],
)
def test_reads_that_never_call_the_factory_keep_ownership(
    rule: Rule, read: str, update: str, fixed_update: str, factory: str
) -> None:
    path = Path("app/group.py")
    source = f"from collections import defaultdict\ndef group(rows):\n    groups = {{}}\n    for key, value in rows:\n        {update}\n    {read}\n"
    assert len(rule.check(path, source)) == 1
    assert fix_source(path, source, rule_ids=[PreferDefaultdict.id]) == source.replace(
        "groups = {}", f"groups = defaultdict({factory})"
    ).replace(update, fixed_update)


@pytest.mark.parametrize(
    "read",
    [
        "return groups or None",
        "return groups == {}",
        "return groups in seen",
        "return groups.get",
        "return groups.copy()",
        "return groups.pop('missing', None)",
        "return {**groups}['missing'], groups['missing']",
        "return repr(groups)",
        "return [groups[row[0]] for row in rows]",
        "return lambda: groups.get('missing')",
        "return [groups]",
        "sorted = consume\n    return sorted(groups)",
    ],
)
def test_reads_that_expose_the_mapping_abstain(rule: Rule, read: str) -> None:
    source = f"def group(rows, seen):\n    groups = {{}}\n    for key, value in rows:\n        groups.setdefault(key, []).append(value)\n    {read}\n"
    assert rule.check(Path("app/group.py"), source) == []


@pytest.mark.parametrize(
    ("update", "fixed_update", "factory", "severity"),
    [
        ("groups.setdefault(key, []).extend(value)", "groups[key].extend(value)", "list", Severity.ERROR),
        ("groups.setdefault(key, list()).append(value)", "groups[key].append(value)", "list", Severity.ERROR),
        ("groups.setdefault((key, 1), []).append(value)", "groups[key, 1].append(value)", "list", Severity.ERROR),
        ("groups.setdefault((key,), []).append(value)", "groups[key,].append(value)", "list", Severity.ERROR),
        ("groups.setdefault((*key, 1), []).append(value)", "groups[(*key, 1)].append(value)", "list", Severity.ERROR),
        (
            "groups.setdefault(((key), (1)), []).append(value)",
            "groups[(key), (1)].append(value)",
            "list",
            Severity.ERROR,
        ),
        ("groups.setdefault((), []).append(value)", "groups[()].append(value)", "list", Severity.ERROR),
        ("groups.setdefault(key, dict()).update(value)", "groups[key].update(value)", "dict", Severity.WARNING),
    ],
)
def test_equivalent_updates_share_one_fix(
    rule: Rule, update: str, fixed_update: str, factory: str, severity: Severity
) -> None:
    path = Path("app/group.py")
    source = f"from collections import defaultdict\ndef group(rows):\n    groups = {{}}\n    for key, value in rows:\n        {update}\n    return dict(groups)\n"
    assert [(item.line, item.severity) for item in rule.check(path, source)] == [(5, severity)]
    assert fix_source(path, source, rule_ids=[PreferDefaultdict.id]) == source.replace(
        "groups = {}", f"groups = defaultdict({factory})"
    ).replace(update, fixed_update)


@pytest.mark.parametrize("default", ["list(value)", "list", "make()"])
def test_nonempty_or_unknown_defaults_abstain(rule: Rule, default: str) -> None:
    source = f"def group(rows):\n    groups = {{}}\n    for key, value in rows:\n        groups.setdefault(key, {default}).append(value)\n    return dict(groups)\n"
    assert rule.check(Path("app/group.py"), source) == []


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


@pytest.mark.parametrize("step", ["len(counts)", "(1 if item in counts else 5)", "counts.get(item, 5)"])
def test_counter_step_reading_its_accumulator_abstains(rule: Rule, step: str) -> None:
    source = f"def tally(items):\n    counts = {{}}\n    for item in items:\n        counts[item] = counts.get(item, 0) + {step}\n    return dict(counts)\n"
    assert rule.check(Path("app/tally.py"), source) == []


_AUTOFIX_CASES = [
    pytest.param(
        "from collections import defaultdict\n"
        "def group(rows):\n"
        "    groups = {}\n"
        "    for key, value in rows:\n"
        "        groups.setdefault(key, []).append(value)\n"
        "    return dict(groups)\n",
        "from collections import defaultdict\n"
        "def group(rows):\n"
        "    groups = defaultdict(list)\n"
        "    for key, value in rows:\n"
        "        groups[key].append(value)\n"
        "    return dict(groups)\n",
        id="list-grouping",
    ),
    pytest.param(
        "from collections import defaultdict\n"
        "def group(rows: list[tuple[str, int]]) -> dict[str, list[int]]:\n"
        "    groups: dict[str, list[int]] = {}\n"
        "    for key, value in rows:\n"
        "        bucket = groups.setdefault(key, [])\n"
        "        bucket.append(value)\n"
        "    return dict(groups)\n",
        "from collections import defaultdict\n"
        "def group(rows: list[tuple[str, int]]) -> dict[str, list[int]]:\n"
        "    groups: dict[str, list[int]] = defaultdict(list)\n"
        "    for key, value in rows:\n"
        "        bucket = groups[key]\n"
        "        bucket.append(value)\n"
        "    return dict(groups)\n",
        id="annotated-split-list-grouping",
    ),
    pytest.param(
        "from collections import defaultdict\n"
        "def index_tags(rows):\n"
        "    tags = {}\n"
        "    for key, tag in rows:\n"
        "        tags.setdefault(key, set()).add(tag)\n"
        "    return dict(tags)\n",
        "from collections import defaultdict\n"
        "def index_tags(rows):\n"
        "    tags = defaultdict(set)\n"
        "    for key, tag in rows:\n"
        "        tags[key].add(tag)\n"
        "    return dict(tags)\n",
        id="set-grouping",
    ),
    pytest.param(
        "from collections import defaultdict\n"
        "def collect_nested(rows):\n"
        "    nested = {}\n"
        "    for outer, inner, value in rows:\n"
        "        nested.setdefault(outer, {})[inner] = value\n"
        "    return dict(nested)\n",
        "from collections import defaultdict\n"
        "def collect_nested(rows):\n"
        "    nested = defaultdict(dict)\n"
        "    for outer, inner, value in rows:\n"
        "        nested[outer][inner] = value\n"
        "    return dict(nested)\n",
        id="dict-grouping",
    ),
    pytest.param(
        "from collections import defaultdict as dd\n"
        "def group(rows):\n"
        "    groups = {}\n"
        "    for key, value in rows:\n"
        "        groups.setdefault(key, []).append(value)\n"
        "        groups.setdefault(key, []).append(value + 1)\n"
        "    return dict(groups)\n",
        "from collections import defaultdict as dd\n"
        "def group(rows):\n"
        "    groups = dd(list)\n"
        "    for key, value in rows:\n"
        "        groups[key].append(value)\n"
        "        groups[key].append(value + 1)\n"
        "    return dict(groups)\n",
        id="aliased-import-multiple-updates",
    ),
    pytest.param(
        "import collections\n"
        "def group(rows):\n"
        "    groups = {}\n"
        "    for key, value in rows:\n"
        "        groups.setdefault(key, []).append(value)\n"
        "    return dict(groups)\n",
        "import collections\n"
        "def group(rows):\n"
        "    groups = collections.defaultdict(list)\n"
        "    for key, value in rows:\n"
        "        groups[key].append(value)\n"
        "    return dict(groups)\n",
        id="module-import-collections",
    ),
    pytest.param(
        "from collections import defaultdict\n"
        "def tally(items):\n"
        "    counts = {}\n"
        "    for item in items:\n"
        "        counts[item] = counts.get(item, 0) + 1\n"
        "    return dict(counts)\n",
        "from collections import defaultdict\n"
        "def tally(items):\n"
        "    counts = defaultdict(int)\n"
        "    for item in items:\n"
        "        counts[item] += 1\n"
        "    return dict(counts)\n",
        id="int-counter",
    ),
    pytest.param(
        "from collections import defaultdict\n"
        "def sum_totals(rows):\n"
        "    totals: dict[str, float] = {}\n"
        "    for category, amount in rows:\n"
        "        totals[category] = totals.get(category, 0.0) + amount\n"
        "    return dict(totals)\n",
        "from collections import defaultdict\n"
        "def sum_totals(rows):\n"
        "    totals: dict[str, float] = defaultdict(float)\n"
        "    for category, amount in rows:\n"
        "        totals[category] += amount\n"
        "    return dict(totals)\n",
        id="float-counter",
    ),
    pytest.param(
        "from collections import defaultdict\n"
        "def group_and_count(rows):\n"
        "    groups = {}\n"
        "    counts = {}\n"
        "    for key, value in rows:\n"
        "        groups.setdefault(\n"
        "            key,\n"
        "            [],\n"
        "        ).append(value)\n"
        "        counts[key] = counts.get(key, 0) + (\n"
        "            value\n"
        "            + 1\n"
        "        )\n"
        "    return dict(groups), dict(counts)\n",
        "from collections import defaultdict\n"
        "def group_and_count(rows):\n"
        "    groups = defaultdict(list)\n"
        "    counts = defaultdict(int)\n"
        "    for key, value in rows:\n"
        "        groups[key].append(value)\n"
        "        counts[key] += (value\n"
        "            + 1)\n"
        "    return dict(groups), dict(counts)\n",
        id="multiple-findings-and-multiline",
    ),
    pytest.param(
        "from collections import defaultdict\r\n"
        "def group(rows):\r\n"
        "    groups = {}  # trailing\r\n"
        "    for key, value in rows:\r\n"
        "        groups.setdefault(key, []).append(value)  # update\r\n"
        "    return dict(groups)\r\n",
        "from collections import defaultdict\r\n"
        "def group(rows):\r\n"
        "    groups = defaultdict(list)  # trailing\r\n"
        "    for key, value in rows:\r\n"
        "        groups[key].append(value)  # update\r\n"
        "    return dict(groups)\r\n",
        id="crlf-and-trailing-comments",
    ),
]


@pytest.mark.parametrize(("source", "expected"), _AUTOFIX_CASES)
def test_safe_autofix_rewrites_and_converges(rule: Rule, source: str, expected: str) -> None:
    path = Path("app/group.py")
    assert rule.check(path, source)
    fixed = fix_source(path, source, rule_ids=[PreferDefaultdict.id])
    assert fixed == expected
    assert rule.check(path, fixed) == []
    assert fix_source(path, fixed, rule_ids=[PreferDefaultdict.id]) == fixed
    assert fix_source(path, source, rule_ids=[]) == source


_BAILOUT_CASES = [
    pytest.param(
        "from collections import defaultdict\n"
        "def group(rows):\n"
        "    groups = {}\n"
        "    for key, value in rows:\n"
        "        groups.setdefault(groups.setdefault(key, []).append(value), []).append(value)\n"
        "    return dict(groups)\n",
        id="key-updates-accumulator",
    ),
    pytest.param(
        "from collections import defaultdict\n"
        "from contextlib import suppress\n"
        "def tally(rows):\n"
        "    counts = {}\n"
        "    with suppress(ValueError):\n"
        "        for key, raw in rows:\n"
        "            counts[key] = counts.get(key, 0) + int(raw)\n"
        "    return counts.get('missing')\n",
        id="step-can-raise-inside-with",
    ),
    pytest.param(
        "from collections import defaultdict\n"
        "def tally(rows):\n"
        "    counts = {}\n"
        "    seen = (key in counts for key in rows)\n"
        "    for key in rows:\n"
        "        counts[key] = counts.get(key, 0) + next(seen)\n"
        "    return dict(counts)\n",
        id="step-observes-accumulator-lazily",
    ),
    pytest.param(
        "def group(rows):\n"
        "    groups = {}\n"
        "    for key, value in rows:\n"
        "        groups.setdefault(key, []).append(value)\n"
        "    return dict(groups)\n",
        id="missing-defaultdict-import",
    ),
    pytest.param(
        "from typing import TYPE_CHECKING\n"
        "if TYPE_CHECKING:\n"
        "    from collections import defaultdict\n"
        "def group(rows):\n"
        "    groups = {}\n"
        "    for key, value in rows:\n"
        "        groups.setdefault(key, []).append(value)\n"
        "    return dict(groups)\n",
        id="type-checking-only-import",
    ),
    pytest.param(
        "from custom_mod import defaultdict\n"
        "def group(rows):\n"
        "    groups = {}\n"
        "    for key, value in rows:\n"
        "        groups.setdefault(key, []).append(value)\n"
        "    return dict(groups)\n",
        id="non-collections-defaultdict",
    ),
    pytest.param(
        "from collections import defaultdict\n"
        "def group(rows, defaultdict=None):\n"
        "    groups = {}\n"
        "    for key, value in rows:\n"
        "        groups.setdefault(key, []).append(value)\n"
        "    return dict(groups)\n",
        id="defaultdict-shadowed-in-function",
    ),
    pytest.param(
        "from collections import defaultdict\n"
        "def group[defaultdict](rows):\n"
        "    groups = {}\n"
        "    for key, value in rows:\n"
        "        groups.setdefault(key, []).append(value)\n"
        "    return dict(groups)\n",
        id="defaultdict-shadowed-by-type-param",
    ),
    pytest.param(
        "from collections import defaultdict\n"
        "defaultdict = dict\n"
        "def group(rows):\n"
        "    groups = {}\n"
        "    for key, value in rows:\n"
        "        groups.setdefault(key, []).append(value)\n"
        "    return dict(groups)\n",
        id="defaultdict-rebound-at-module",
    ),
    pytest.param(
        "import collections\n"
        "collections.defaultdict = dict\n"
        "def group(rows):\n"
        "    groups = {}\n"
        "    for key, value in rows:\n"
        "        groups.setdefault(key, []).append(value)\n"
        "    return dict(groups)\n",
        id="collections-namespace-mutated",
    ),
    pytest.param(
        "from collections import defaultdict\n"
        "def group(rows, list=tuple):\n"
        "    groups = {}\n"
        "    for key, value in rows:\n"
        "        groups.setdefault(key, []).append(value)\n"
        "    return dict(groups)\n",
        id="factory-builtin-shadowed-in-function",
    ),
    pytest.param(
        "from collections import defaultdict\n"
        "list = tuple\n"
        "def group(rows):\n"
        "    groups = {}\n"
        "    for key, value in rows:\n"
        "        groups.setdefault(key, []).append(value)\n"
        "    return dict(groups)\n",
        id="factory-builtin-shadowed-at-module",
    ),
    pytest.param(
        "from collections import defaultdict\n"
        "int = float\n"
        "def tally(items):\n"
        "    counts = {}\n"
        "    for item in items:\n"
        "        counts[item] = counts.get(item, 0) + 1\n"
        "    return dict(counts)\n",
        id="counter-factory-builtin-shadowed",
    ),
    pytest.param(
        "import builtins\n"
        "from collections import defaultdict\n"
        "def group(rows):\n"
        "    groups = {}\n"
        "    for key, value in rows:\n"
        "        groups.setdefault(key, []).append(value)\n"
        "    return sorted(groups.items())\n",
        id="builtins-namespace-touched",
    ),
    pytest.param(
        "from collections import defaultdict\n"
        "def group(rows):\n"
        "    groups = {}\n"
        "    for key, value in rows:\n"
        "        groups.setdefault(key, []).append(value)\n"
        "        groups.setdefault(key, set()).add(value)\n"
        "    return dict(groups)\n",
        id="mixed-grouping-factories",
    ),
    pytest.param(
        "from collections import defaultdict\n"
        "def tally(items):\n"
        "    counts = {}\n"
        "    for item in items:\n"
        "        counts[item] = 1 + counts.get(item, 0)\n"
        "    return dict(counts)\n",
        id="counter-get-on-right-of-plus",
    ),
    pytest.param(
        "from collections import defaultdict\n"
        "def tally(rows):\n"
        "    counts = {}\n"
        "    for row in rows:\n"
        "        counts[row[0]] = counts.get(row[0], 0) + 1\n"
        "    return dict(counts)\n",
        id="counter-non-name-key",
    ),
    pytest.param(
        "from collections import defaultdict\n"
        "def tally(items, weights):\n"
        "    counts = {}\n"
        "    for item in items:\n"
        "        counts[item] = counts.get(item, 0) + 1\n"
        "    for item, weight in weights:\n"
        "        counts[item] = counts.get(item, 0.0) + weight\n"
        "    return dict(counts)\n",
        id="counter-mixed-numeric-kinds",
    ),
    pytest.param(
        "from collections import defaultdict\n"
        "def tally(rows):\n"
        "    counts = {}\n"
        "    for item, raw in rows:\n"
        "        try:\n"
        "            counts[item] = counts.get(item, 0) + int(raw)\n"
        "        except ValueError:\n"
        "            continue\n"
        "    return dict(counts)\n",
        id="counter-inside-try-with-raising-step",
    ),
    pytest.param(
        "import sys\n"
        "from collections import defaultdict\n"
        "def group(rows):\n"
        "    sys.settrace(None)\n"
        "    groups = {}\n"
        "    for key, value in rows:\n"
        "        groups.setdefault(key, []).append(value)\n"
        "    return dict(groups)\n",
        id="frame-metadata-observed",
    ),
    pytest.param(
        "from collections import defaultdict\n"
        "def group(rows):\n"
        "    groups = {\n"
        "        # preserve comment\n"
        "    }\n"
        "    for key, value in rows:\n"
        "        groups.setdefault(key, []).append(value)\n"
        "    return dict(groups)\n",
        id="comment-in-dict-literal",
    ),
    pytest.param(
        "from collections import defaultdict\n"
        "def group(rows):\n"
        "    groups = {}\n"
        "    for key, value in rows:\n"
        "        groups.setdefault(\n"
        "            key,  # key comment\n"
        "            [],\n"
        "        ).append(value)\n"
        "    return dict(groups)\n",
        id="comment-in-setdefault-span",
    ),
    pytest.param(
        "from collections import defaultdict\n"
        "def tally(items):\n"
        "    counts = {}\n"
        "    for item in items:\n"
        "        counts[item] = (\n"
        "            counts.get(item, 0)  # keep\n"
        "            + 1\n"
        "        )\n"
        "    return dict(counts)\n",
        id="comment-in-counter-span",
    ),
    pytest.param(
        "from collections import defaultdict\n"
        "def group(rows):\n"
        "    groups = {}\n"
        "    for pair, value in rows:\n"
        "        groups.setdefault(*pair, []).append(value)\n"
        "    return dict(groups)\n",
        id="starred-setdefault-key",
    ),
]


@pytest.mark.parametrize("source", _BAILOUT_CASES)
def test_autofix_bails_out_while_preserving_diagnostic(rule: Rule, source: str) -> None:
    path = Path("app/group.py")
    findings = rule.check(path, source)
    assert len(findings) == 1
    assert findings[0].fixes == ()
    assert fix_source(path, source, rule_ids=[PreferDefaultdict.id]) == source


def test_autofix_respects_suppression_and_physical_line_separators(rule: Rule) -> None:
    path = Path("app/group.py")
    suppressed = (
        "from collections import defaultdict\n"
        "def group(rows):\n"
        "    groups = {}\n"
        "    for key, value in rows:\n"
        "        groups.setdefault(key, []).append(value)  # sarj-noqa: SARJ579 -- intentional\n"
        "    return dict(groups)\n"
    )
    assert rule.check(path, suppressed) == []
    assert fix_source(path, suppressed, rule_ids=[PreferDefaultdict.id]) == suppressed

    with_unicode_sep = (
        "from collections import defaultdict\n"
        "LABEL = 'a\u2028b'\n"
        "def group(rows):\n"
        "    groups = {}\n"
        "    for key, value in rows:\n"
        "        groups.setdefault(key, []).append(value)\n"
        "    return dict(groups)\n"
    )
    assert len(rule.check(path, with_unicode_sep)) == 1
    assert fix_source(path, with_unicode_sep, rule_ids=[PreferDefaultdict.id]) == with_unicode_sep


@pytest.mark.parametrize("probe", ["locals()", "vars()"])
def test_autofix_skips_dynamic_locals_and_vars(rule: Rule, probe: str) -> None:
    path = Path("app/group.py")
    source = (
        "from collections import defaultdict\n"
        "def group(rows):\n"
        "    groups = {}\n"
        "    for key, value in rows:\n"
        "        groups.setdefault(key, []).append(value)\n"
        f"    return {probe}, dict(groups)\n"
    )
    assert rule.check(path, source) == []
    assert fix_source(path, source, rule_ids=[PreferDefaultdict.id]) == source
