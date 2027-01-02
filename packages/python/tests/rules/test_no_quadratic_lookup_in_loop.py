from pathlib import Path
import sys
from typing import TYPE_CHECKING

import pytest

from sarj_python_lint.autofix import fix_source
from sarj_python_lint.rule_base import AutofixPolicy, Severity
from sarj_python_lint.rules import DEFAULT_REGISTRY
from sarj_python_lint.rules.no_quadratic_lookup_in_loop import NoQuadraticLookupInLoop


if TYPE_CHECKING:
    from sarj_python_lint.rule_base import Diagnostic


def _check(body: str, path: str = "app/lookups.py") -> list[Diagnostic]:
    indented = "".join(f"    {line}\n" for line in body.splitlines())
    return NoQuadraticLookupInLoop().check(Path(path), f"def scan(rows, items, more):\n{indented}")


def test_error_with_safe_autofix_is_enabled_by_default() -> None:
    rule = DEFAULT_REGISTRY["no-quadratic-lookup-in-loop"]
    assert rule is NoQuadraticLookupInLoop
    assert rule.documentation is not None
    assert rule.documentation.default_level is Severity.ERROR
    assert rule.documentation.autofix is AutofixPolicy.SAFE


@pytest.mark.parametrize(
    ("body", "line"),
    [
        ("ids = [row.id for row in rows]\nreturn [item for item in items if item not in ids]", 3),
        ("ids = list(rows)\nfor item in items:\n    if item in ids:\n        use(item)", 4),
        ("ids = sorted(rows, key=str)\nreturn {item: ids.index(item) for item in items}", 3),
        ("names = tuple(rows)\nreturn [name for name in names if names.count(name) > 1]", 3),
        ("ids = []\nfor row in rows:\n    ids.append(row.id)\nreturn [item for item in items if item in ids]", 5),
        ("seen = []\nfor item in items:\n    if item not in seen:\n        seen.append(item)\nreturn seen", 4),
        ("ids = [*rows, *more]\nwhile items:\n    if items.pop() in ids:\n        return True\nreturn False", 4),
        ("ids: list[str] = [r.id for r in rows]\nasync for item in items:\n    keep(item in ids)", 4),
        ("ids = list(rows)\nreturn [b for a in items for b in a if b in ids]", 3),
        ("ids = list(rows)\nwhile items and items[-1] in ids:\n    items.pop()", 3),
        ("ids = list(rows)\nwhile ids.count(items[-1]) > 1:\n    items.pop()", 3),
        ("ids = list(rows)\nreturn [i for i in range(1, 10) if i in ids]", 3),
        ("ids = list(rows)\nreturn [i for i in range(2, 20, 2) if i in ids]", 3),
        ("ids = list(rows)\nreturn [i for i in range(9, 0, -1) if i in ids]", 3),
        ("ids = list(rows)\nreturn [i for i in range(1, more) if i in ids]", 3),
        ("ids = list(rows)\nreturn [i for i in range(1, 5, 0) if i in ids]", 3),
        ("ids = list(rows)\nfor item in items:\n    return [i for i in more if i in ids]", 4),
    ],
    ids=[
        "listcomp-not-in",
        "list-call-loop",
        "sorted-index",
        "tuple-count",
        "grown-empty-list",
        "dedupe-append",
        "starred-while",
        "annotated-async-for",
        "nested-generators",
        "while-condition-membership",
        "while-condition-count",
        "nine-item-range-start",
        "nine-item-range-step",
        "nine-item-range-negative-step",
        "dynamic-range-stop",
        "zero-range-step",
        "comprehension-in-returned-expression",
    ],
)
def test_reports_linear_scans_repeated_by_a_loop(body: str, line: int) -> None:
    [finding] = _check(body)
    assert (finding.line, finding.code, finding.severity) == (line, "SARJ657", Severity.ERROR)
    assert "before the loop" in finding.message


@pytest.mark.parametrize(
    "body",
    [
        "return [item for item in items if item in rows]",
        "ids = (1, 2, 3)\nreturn [item for item in items if item in ids]",
        "ids = {row.id for row in rows}\nreturn [item for item in items if item in ids]",
        "ids = list(rows)\nreturn [tag for tag in ('a', 'b') if tag in ids]",
        "ids = list(rows)\nfor _ in range(3):\n    use(1 in ids)",
        "ids = list(rows)\nfor item in items:\n    ids = list(more)\n    use(item in ids)",
        "ids = list(rows)\nfor item in items:\n    return item in ids",
        "ids = list(rows)\nfor item in items:\n    use(item in ids)\n    break",
        "ids = list(rows)\nreturn 1 in ids",
        "ids = list(rows)\nids = load()\nreturn [item for item in items if item in ids]",
        "ids = []\nreturn [item for item in items if item in ids]",
        "ids = list(rows)\nreturn [i for i in items if 'x' in i.name]",
        "ids = list(rows)\ndef inner():\n    return [item for item in items if item in ids]\nreturn inner",
        "ids = list(rows)\nfor item in items:\n    use(ids.index(item, 2))",
        "ids = list('ab')\nreturn [item for item in items if item in ids]",
        "for ids in rows:\n    use([i for i in items if i in ids])",
        "list = make\nids = list(rows)\nreturn [i for i in items if i in ids]",
        "ids = list(rows)\nreturn [i in ids for ids in groups for i in items]",
        "ids = list(rows)\nuse([(ids := 3) for _ in items])\nreturn [i for i in items if i in ids]",
        "ids = list(rows)\nwhile items[-1] in ids:\n    return items",
        "ids = list(rows)\nwhile items[-1] in ids:\n    ids = list(more)",
        "ids = set(rows)\nwhile items[-1] in ids:\n    items.pop()",
        "ids = list(rows)\nwhile items:\n    items.pop()\nelse:\n    use(1 in ids)",
        "ids = list(rows)\nreturn [i for i in range(2, 10) if i in ids]",
        "ids = list(rows)\nreturn [i for i in range(2, 18, 2) if i in ids]",
        "ids = list(rows)\nreturn [i for i in range(8, 0, -1) if i in ids]",
        "ids = list(range(2, 6))\nreturn [item for item in items if item in ids]",
    ],
    ids=[
        "parameter",
        "literal-tuple",
        "set",
        "small-literal-loop",
        "small-range",
        "rebound-in-loop",
        "return-exits-loop",
        "break-exits-loop",
        "outside-loop",
        "rebound-to-unknown",
        "never-grown-empty-list",
        "string-membership",
        "closure",
        "index-with-start",
        "string-literal-argument",
        "loop-target-binding",
        "shadowed-builtin",
        "comprehension-target-shadows",
        "comprehension-walrus-rebinds",
        "while-condition-checked-once",
        "while-condition-rebound",
        "while-condition-set",
        "while-else",
        "eight-item-range-start",
        "eight-item-range-step",
        "eight-item-range-negative-step",
        "small-range-container",
    ],
)
def test_ignores_bounded_or_unproven_lookups(body: str) -> None:
    assert _check(body) == []


def test_ignores_iteration_over_small_module_constant() -> None:
    source = "KEYS = ('a', 'b')\n\ndef scan(rows):\n    ids = list(rows)\n    return [key for key in KEYS if key not in ids]\n"
    assert NoQuadraticLookupInLoop().check(Path("app/keys.py"), source) == []


def test_reports_iteration_over_rebound_module_name() -> None:
    source = "KEYS = ('a', 'b')\nKEYS = load()\n\ndef scan(rows):\n    ids = list(rows)\n    return [key for key in KEYS if key not in ids]\n"
    [finding] = NoQuadraticLookupInLoop().check(Path("app/keys.py"), source)
    assert finding.line == 6


def test_ignores_tests() -> None:
    assert _check("ids = list(rows)\nreturn [i for i in items if i in ids]", "tests/test_lookups.py") == []


@pytest.mark.parametrize(
    ("body", "line", "needle"),
    [
        ("queue = list(rows)\nwhile queue:\n    use(queue.pop(0))", 4, "popleft()"),
        ("queue = [rows]\nwhile queue:\n    node = queue.pop(0)\n    queue.extend(node)", 4, "popleft()"),
        ("remaining = list(rows)\nfor item in items:\n    remaining.remove(item)", 4, "remove()"),
        ("remaining = []\nremaining.extend(rows)\nfor item in items:\n    remaining.remove(item)", 5, "remove()"),
        ("queue = list(rows)\nwhile queue.pop(0):\n    use(items)", 3, "popleft()"),
    ],
    ids=[
        "pop-zero-from-list-call",
        "pop-zero-from-grown-literal-bfs",
        "remove-from-list-call",
        "remove-from-grown-list",
        "pop-zero-in-while-condition",
    ],
)
def test_reports_pop_zero_and_remove_in_loop(body: str, line: int, needle: str) -> None:
    [finding] = _check(body)
    assert (finding.line, finding.code, finding.severity) == (line, "SARJ657", Severity.ERROR)
    assert needle in finding.message


@pytest.mark.parametrize(
    "body",
    [
        "queue = list(rows)\nwhile queue:\n    use(queue.pop())",
        "queue = list(rows)\nwhile queue:\n    use(queue.pop(-1))",
        "queue = list(rows)\nfor i in items:\n    use(queue.pop(i))",
        "queue = list(rows)\nuse(queue.pop(0))",
        "for item in items:\n    rows.remove(item)",
        "for item in items:\n    rows.pop(0)",
        "queue = [1, 2]\nwhile queue:\n    use(queue.pop(0))",
        "queue = list(rows)\nwhile queue:\n    use(queue.pop(False))",
    ],
    ids=[
        "pop-tail-stack",
        "pop-negative-one",
        "pop-dynamic-index",
        "pop-zero-outside-loop",
        "remove-on-parameter",
        "pop-zero-on-parameter",
        "never-grown-small-literal",
        "pop-bool-not-int-zero",
    ],
)
def test_ignores_safe_pop_and_unproven_remove(body: str) -> None:
    assert _check(body) == []


@pytest.mark.parametrize(
    ("source", "line", "needle"),
    [
        ("def drain(rows):\n    queue = list(rows)\n    while queue:\n        del queue[0]\n", 4, "popleft()"),
        ("def drain(queue: list[str]):\n    while queue:\n        use(queue.pop(0))\n", 3, "popleft()"),
        ("def drain(queue: list[str]):\n    while queue:\n        del queue[0]\n", 3, "popleft()"),
        (
            "def prune(items: list[str], drop: list[str]):\n    for item in drop:\n        items.remove(item)\n",
            3,
            "remove()",
        ),
        (
            "def positions(items: list[str], queries: list[str]):\n    return [items.index(q) for q in queries]\n",
            2,
            "index()",
        ),
    ],
    ids=[
        "del-zero-on-local-list",
        "pop-zero-on-list-param",
        "del-zero-on-list-param",
        "remove-on-list-param",
        "index-on-list-param",
    ],
)
def test_reports_del_zero_and_list_parameter_ops(source: str, line: int, needle: str) -> None:
    [finding] = NoQuadraticLookupInLoop().check(Path("app/ops.py"), source)
    assert (finding.line, finding.code, finding.severity) == (line, "SARJ657", Severity.ERROR)
    assert needle in finding.message


@pytest.mark.parametrize(
    "source",
    [
        "def keep(items: list[object], allowed: list[object]):\n    return [item for item in items if item in allowed]\n",
        "def drain(queue: list[str]):\n    queue = deque(queue)\n    while queue:\n        queue.pop(0)\n",
        "def drain(rows):\n    queue = list(rows)\n    while queue:\n        del queue[-1]\n",
    ],
    ids=[
        "membership-on-opaque-list-param-stays-out-of-scope",
        "rebound-list-param-skipped",
        "del-tail-is-o1",
    ],
)
def test_ignores_out_of_scope_list_param_and_tail_delete(source: str) -> None:
    assert NoQuadraticLookupInLoop().check(Path("app/ops.py"), source) == []


@pytest.mark.parametrize(
    ("body", "line", "container"),
    [
        ("ids = list(rows)\nreturn [i for i in range(len(items)) if i not in set(ids)]", 3, "set(ids)"),
        ("return [item for item in items if item in frozenset(rows)]", 2, "frozenset(rows)"),
        ("for item in items:\n    if item in list(rows):\n        use(item)", 3, "list(rows)"),
        ("while items:\n    use(items.pop() in sorted(rows))", 3, "sorted(rows)"),
        ("return [i for group in items for i in group if i in tuple(rows)]", 2, "tuple(rows)"),
        ("return [i for i in items if i in (\n    set(rows))]", 2, "set(rows)"),
        ("for item in items:\n    return [i for i in more if i in set(rows)]", 3, "set(rows)"),
    ],
    ids=[
        "local-list",
        "parameter",
        "list-copy",
        "while-body",
        "nested-generators",
        "wrapped",
        "comprehension-in-return",
    ],
)
def test_reports_container_rebuilt_for_each_membership_test(body: str, line: int, container: str) -> None:
    [finding] = _check(body)
    assert (finding.line, finding.code, finding.severity) == (line, "SARJ657", Severity.ERROR)
    assert finding.message == (
        f"`{container}` is rebuilt for every membership test; build a set (or frozenset) once before the loop."
    )


@pytest.mark.parametrize(
    "body",
    [
        "return 1 in set(rows)",
        "return [tag for tag in ('a', 'b') if tag in set(rows)]",
        "return [item for item in set(rows)]",
        "return [item for item in items if item.id in set(item.names)]",
        "return [i for group in items for i in more if i in set(group)]",
        "for item in items:\n    rows = load(item)\n    use(item in set(rows))",
        "for item in items:\n    return item in set(rows)",
        "return [item for item in items if item in set(KINDS)]",
        "set = make\nreturn [item for item in items if item in set(rows)]",
        "return [item for item in items if item in sorted(rows, key=str)]",
        "ids = (1, 2)\nreturn [item for item in items if item in set(ids)]",
        "seen = []\nfor item in items:\n    if item not in set(seen):\n        seen.append(item)",
        "for item in items:\n    if item in list(rows):\n        rows.discard(item)",
        "while rows:\n    if rows.pop() in set(rows):\n        use(items)",
        "for item in items:\n    if item not in set(rows):\n        visit(item, rows)",
        "for item in items:\n    if item in set(rows):\n        del rows[-1]",
        "for item in items:\n    if item in set(rows):\n        rows += more",
        "for item in items:\n    if item.id == more:\n        return item in set(rows)",
        "for item in items:\n    if item.id == more:\n        raise Missing(item in set(rows))",
        "ids = list(rows)\nfor item in items:\n    if item.id == more:\n        return item in ids",
    ],
    ids=[
        "outside-loop",
        "small-literal-loop",
        "loop-source-built-once",
        "depends-on-item",
        "depends-on-outer-loop",
        "rebound-in-loop",
        "return-exits-loop",
        "module-name",
        "shadowed-builtin",
        "builder-with-keywords",
        "small-literal-container",
        "grown-in-loop",
        "discarded-in-loop",
        "popped-in-condition",
        "passed-to-call-in-loop",
        "deleted-in-loop",
        "augmented-in-loop",
        "conditional-return",
        "conditional-raise",
        "conditional-return-direct-scan",
    ],
)
def test_ignores_container_built_once_or_per_item(body: str) -> None:
    assert _check(body) == []


_OWN_ITEM_SEARCHES = {
    "set-comprehension": ("return {row for row in rows if rows.count(row) > 1}", 2, "rows.count(row)"),
    "generator": ("return any(rows.count(row) > 1 for row in rows)", 2, "rows.count(row)"),
    "for": ("for row in rows:\n    if rows.count(row) > 1:\n        report(row)", 3, "rows.count(row)"),
    "async-for": ("async for row in rows:\n    report(rows.index(row))", 3, "rows.index(row)"),
    "unique-items": ("for row in set(rows):\n    report(rows.count(row))", 3, "rows.count(row)"),
    "nested-wrappers": (
        "for row in sorted(set(rows), reverse=True):\n    report(rows.count(row))",
        3,
        "rows.count(row)",
    ),
    "enumerate": ("for place, row in enumerate(rows, 1):\n    report(place, rows.count(row))", 3, "rows.count(row)"),
    "attribute": ("return {row: items.rows.index(row) for row in items.rows}", 2, "items.rows.index(row)"),
    "tuple-item": ("return {b for a, b in rows if rows.count((a, b)) > 1}", 2, "rows.count((a, b))"),
    "second-generator": ("return [row for item in items for row in item if item.count(row) > 1]", 2, "item.count(row)"),
    "outer-loop": (
        "for row in rows:\n    for item in items:\n        report(item, rows.index(row))",
        4,
        "rows.index(row)",
    ),
    "test-before-raise": (
        "for row in rows:\n    if rows.count(row) > 1:\n        raise ValueError(row)",
        3,
        "rows.count(row)",
    ),
    "branch-continues": (
        "for row in rows:\n    if row.id == more:\n        report(rows.index(row))\n        continue",
        4,
        "rows.index(row)",
    ),
    "source-of-inner-loop": (
        "for row in rows:\n    if (await rows_ready()) and rows.count(row) > 1:\n        report(row)",
        3,
        "rows.count(row)",
    ),
    "asserted-over-copy": (
        "for row in rows:\n    report(next(item for item in items if rows.count(row) > 1))",
        3,
        "rows.count(row)",
    ),
    "beside-await": ("for row in rows:\n    report(at=rows.index(row))", 3, "rows.index(row)"),
    "condition-of-next": ("return [part for row in rows for part in split(rows.index(row))]", 2, "rows.index(row)"),
    "argument-of-command": ("for row in list(rows):\n    assert rows.count(row) == 1", 3, "rows.count(row)"),
    "sliced-local": (
        "names = rows[::2]\nreturn {name for name in names if names.count(name) > 1}",
        3,
        "names.count(name)",
    ),
}


def test_warns_when_a_loop_searches_its_sequence_for_the_current_item(subtests: pytest.Subtests) -> None:
    for name, (body, line, call) in _OWN_ITEM_SEARCHES.items():
        with subtests.test(name):
            [finding] = _check(body)
            assert (finding.line, finding.severity) == (line, Severity.WARNING)
            assert f"`{call}`" in finding.message


_OTHER_SEARCHES = {
    "other-sequence": "return {row for row in rows if items.count(row) > 1}",
    "other-value": "return {row for row in rows if rows.count(more) > 1}",
    "field-of-item": "return {row.id for row in rows if rows.count(row.id) > 1}",
    "discarded-command": "for row in rows:\n    rows.index(row)",
    "awaited-command": "for row in rows:\n    await rows.index(row)",
    "return-exits-loop": "for row in rows:\n    if row.id == more:\n        return rows.index(row)",
    "rebound-item": "for row in rows:\n    row = row.strip()\n    report(rows.count(row))",
    "rebound-sequence": "for row in rows:\n    report(rows.index(row))\n    rows = trim(rows)",
    "call-receiver": "return {row for row in read() if read().count(row) > 1}",
    "unpacked-item": "for place, row in rows:\n    report(rows.count(row))",
    "shadowed-builtin": "sorted = more\nfor row in sorted(rows):\n    report(rows.count(row))",
    "shadowed-enumerate": "enumerate = more\nfor place, row in enumerate(rows):\n    report(rows.count(row))",
    "other-call": "for row in filter(rows):\n    report(rows.count(row))",
    "search-from-position": "for row in rows:\n    report(rows.index(row, 1))",
    "small-literal": "for row in ('a', 'b'):\n    report(rows.count(row))",
    "after-loop": "for row in rows:\n    pass\nreturn rows.index(row)",
    "deletes-from-sequence": "for row in tuple(rows):\n    if row.done:\n        del rows[rows.index(row)]",
    "inserts-into-sequence": "for row in list(rows):\n    rows.insert(rows.index(row), more)",
    "branch-breaks": "for row in rows:\n    if row.id == more:\n        place = rows.index(row)\n        break",
    "else-branch-breaks": "for row in rows:\n    if row.id != more:\n        skip(row)\n    else:\n        place = rows.index(row)\n        break",
    "inner-comprehension-item": "for row in rows:\n    report(row, [rows.index(row) for row in more])",
    "inner-loop-item": "for row in rows:\n    for row in row.parts:\n        report(rows.index(row))",
    "augmented-item": "for row in rows:\n    row += more\n    report(rows.index(row))",
    "context-manager-item": "for row in rows:\n    with open(row) as row:\n        report(rows.count(row))",
    "captured-item": "for row in rows:\n    match row.part:\n        case row:\n            report(rows.count(row))",
    "augmented-sequence": "for row in tuple(rows):\n    report(rows.index(row))\n    rows += [more]",
    "augmented-attribute": "for row in items.rows:\n    report(items.rows.index(row))\n    items.rows += more",
    "replaced-attribute": "for row in items.rows:\n    report(items.rows.index(row))\n    items.rows = more",
    "deque-rotated": "for row in tuple(rows):\n    if row.done:\n        rows.rotate(-rows.index(row))",
    "handler-raises": "for row in rows:\n    try:\n        parse(row)\n    except ValueError:\n        line = rows.index(row)\n        raise Bad(line)",
    "case-breaks": "for row in rows:\n    match row:\n        case 1:\n            place = rows.index(row)\n            break",
    "with-breaks": "for row in rows:\n    if row.ok:\n        with more:\n            place = rows.index(row)\n            break",
    "returned-from-try": "for row in rows:\n    try:\n        return rows.index(row)\n    except ValueError:\n        report(row)",
    "assert-message": "for row in rows:\n    assert row.ok, rows.index(row)",
    "first-match": "return next(rows.index(row) for row in rows if row.ok)",
    "first-match-with-default": "return next((rows.index(row) for row in rows if row.ok), next((item for item in items), None))",
    "try-breaks": "for row in rows:\n    if row.ok:\n        try:\n            place = rows.index(row)\n            break\n        except ValueError:\n            skip(row)",
    "small-literal-sorted": "names = ('b', 'a')\nreturn {name: names.index(name) for name in sorted(names)}",
    "small-local": "names = ('a', 'b')\nreturn {name: names.index(name) for name in names}",
    "loop-runs-once": "for row in rows:\n    place = rows.index(row)\n    return place",
    "in-lambda": "for row in rows:\n    later(lambda: rows.index(row))",
}


def test_ignores_searches_for_something_else(subtests: pytest.Subtests) -> None:
    for name, body in _OTHER_SEARCHES.items():
        with subtests.test(name):
            assert _check(body) == []


@pytest.mark.parametrize(
    ("body", "remedy"),
    [
        ("for row in rows:\n    report(rows.count(row))", "`collections.Counter`"),
        ("for row in rows:\n    report(rows.index(row))", "`enumerate()`"),
        ("return [row for at, row in enumerate(rows) if rows.index(row) == at]", "`dict.fromkeys()`"),
        ("for row in sorted(tuple(rows)):\n    report(rows.index(row))", "first position in a dict"),
    ],
    ids=["count", "index", "dedupe", "reordered"],
)
def test_names_the_one_pass_replacement(body: str, remedy: str) -> None:
    [finding] = _check(body)
    assert remedy in finding.message


def test_ignores_searches_of_a_small_module_constant() -> None:
    source = "ORDER = ('b', 'a')\ndef scan():\n    return {name: ORDER.index(name) for name in sorted(ORDER)}\n"
    assert NoQuadraticLookupInLoop().check(Path("app/lookups.py"), source) == []


def test_a_proven_list_keeps_its_error() -> None:
    [finding] = _check("names = list(rows)\nreturn {name for name in names if names.count(name) > 1}")
    assert finding.severity is Severity.ERROR


_SORT_KEYS = {
    "deduplicate": (
        (
            "def scan(rows):\n    names = [r.name for r in rows]\n"
            "    return sorted(set(names), key=lambda n: names.index(n))"
        ),
        "names",
    ),
    "grown-list": (
        (
            "def scan(rows):\n    names = []\n    for r in rows:\n        names.append(r.name)\n"
            "    return sorted(set(names), key=names.index)"
        ),
        "names",
    ),
    "bound-method": ("def scan(tags: tuple[str, ...]):\n    return sorted(set(tags), key=tags.index)", "tags"),
    "projected-key": (
        (
            "from collections.abc import Sequence\ndef scan(rows, *, order: Sequence[str]):\n"
            "    return sorted(rows, key=lambda r: order.index(r.group))"
        ),
        "order",
    ),
    "string-key": (
        (
            "from collections.abc import Sequence\ndef scan(rows, codes: Sequence[str]):\n"
            "    return sorted(rows, key=lambda r: codes.index(str(r.code)))"
        ),
        "codes",
    ),
    "tuple-key": (
        (
            "from collections.abc import Sequence\ndef scan(rows, sections: Sequence[str]):\n"
            "    return sorted(rows, key=lambda r: (sections.index(r.section), r.title))"
        ),
        "sections",
    ),
    "conditional-key": (
        (
            "from typing import Sequence as Seq\ndef scan(rows, order: Seq[str]):\n"
            "    known = frozenset(order)\n    pending = list(rows)\n"
            "    pending.sort(key=lambda r: order.index(r.group) if r.group in known else len(order))"
        ),
        "order",
    ),
    "bound-layout": (
        (
            "from collections.abc import Sequence\ndef scan(rows, layout: Sequence[str]):\n"
            "    return sorted(rows, key=layout.index)"
        ),
        "layout",
    ),
    "list-parameter": ("def scan(rows: list[str], order: list[str]):\n    rows.sort(key=order.index)", "order"),
    "input-copy": (
        "def scan(rows, names):\n    order = list(names)\n    return sorted(rows, key=lambda r: order.index(r[0]))",
        "order",
    ),
}


def test_warns_on_linear_sort_keys(subtests: pytest.Subtests) -> None:
    for name, (source, order) in _SORT_KEYS.items():
        with subtests.test(name):
            [finding] = NoQuadraticLookupInLoop().check(Path("app/lookups.py"), source)
            assert (finding.line, finding.severity) == (len(source.splitlines()), Severity.WARNING)
            assert f"`{order}.index()`" in finding.message
            assert "first position" in finding.message


_OTHER_SORT_KEYS = {
    "local-projection": "stages = (a, b)\nranks = [s.code for s in stages]\nreturn sorted(rows, key=ranks.index)",
    "fixed-ranking": "ranks = ('x', 'y')\nreturn sorted(rows, key=ranks.index)",
    "enum": "ranks = list(Group)\nreturn sorted(rows, key=lambda r: ranks.index(r.group))",
    "untyped-order": "return sorted(rows, key=items.index)",
    "shadowed-sorted": "sorted = more\nreturn sorted(rows, key=order.index)",
    "shadowed-str": "str = more\nreturn sorted(rows, key=lambda r: order.index(str(r.code)))",
    "other-string": "return sorted(rows, key=lambda r: order.index(str(more.code)))",
    "tuple-per-item": "return sorted(rows, key=lambda r: (r.tags.index(r.name), r.title))",
    "tuple-rank-map": "return sorted(rows, key=lambda r: (items[r.group], r.title))",
    "unproven-method": "rows.sort(key=order.index)",
    "in-place-self-search": "order.sort(key=order.index)",
    "rebound-order": "order = more\nreturn sorted(rows, key=order.index)",
    "shadowed-order": "return sorted(rows, key=lambda order: order.index(order.id))",
    "per-item-search": "return sorted(rows, key=lambda r: r.tags.index(order))",
    "bounded-search": "return sorted(rows, key=lambda r: order.index(r, 0, 2))",
    "tiny-input": "return sorted(('x', 'y'), key=order.index)",
    "tiny-local": "keys = ['x', 'y']\nreturn sorted(keys, key=order.index)",
    "rank-map": "return sorted(rows, key=lambda r: items[r.group])",
}


def test_skips_unproven_or_bounded_sort_keys(subtests: pytest.Subtests) -> None:
    for name, body in _OTHER_SORT_KEYS.items():
        with subtests.test(name):
            source = "def scan(rows, items, more, order: list[str]):\n    " + body.replace("\n", "\n    ")
            assert NoQuadraticLookupInLoop().check(Path("app/lookups.py"), source) == []


def test_sort_key_requires_a_standard_sequence_type() -> None:
    source = "from app import Sequence\ndef scan(rows, order: Sequence[str]):\n    return sorted(rows, key=order.index)"
    assert NoQuadraticLookupInLoop().check(Path("app/lookups.py"), source) == []


def test_ignores_a_ranking_projected_from_a_small_module_constant() -> None:
    source = """\
STAGES = (Stage("new"), Stage("done"))

def display(rows):
    order = [stage.name for stage in STAGES]
    return sorted(rows, key=lambda row: (order.index(row.stage), row.time))
"""
    assert NoQuadraticLookupInLoop().check(Path("app/lookups.py"), source) == []


def test_a_bound_sort_key_does_not_enable_unrelated_loop_errors() -> None:
    source = """\
def scan(rows: list[str], order: list[str]):
    ordered = sorted(rows, key=order.index)
    while rows:
        del(rows[0])
    return ordered
"""
    [finding] = NoQuadraticLookupInLoop().check(Path("app/lookups.py"), source)
    assert (finding.line, finding.severity) == (2, Severity.WARNING)


@pytest.mark.parametrize(
    ("expression", "column"),
    [
        ("[tuple(row for row in rows if row.parent == key.id) for key in keys]", 13),
        ("{key: [row for row in rows if key == row.parent] for key in keys}", 18),
        ("[wrap(items=pack(row for row in rows if row.parent == key.id)) for key in keys]", 24),
    ],
)
def test_warns_at_eager_grouping_in_a_variable_size_comprehension(expression: str, column: int) -> None:
    source = f"""\
from builtins import tuple as pack
from collections.abc import Sequence as Seq

def build(rows: Seq[Child], keys: tuple[Parent, ...]):
    return {expression}
"""
    [finding] = NoQuadraticLookupInLoop().check(Path("app/groups.py"), source)
    assert (finding.line, finding.col, finding.severity, finding.fixes) == (5, column, Severity.WARNING, ())
    assert "`rows` is scanned for every group" in finding.message


def test_warns_when_sequence_evidence_survives_a_local_alias() -> None:
    source = """\
from collections.abc import Sequence

async def build(keys: list[str]):
    fetched: Sequence[Child] = await fetch()
    rows = fetched
    return {key: summarize([row for row in rows if row.parent == key]) for key in keys}
"""
    [finding] = NoQuadraticLookupInLoop().check(Path("app/groups.py"), source)
    assert (finding.line, finding.severity) == (6, Severity.WARNING)


_GROUPING_NEAR_MISSES = (
    "return [tuple(row for row in rows if row.parent == key.id) for key in ('a', 'b')]",
    "known = ('a', 'b')\n    return [tuple(row for row in rows if row.parent == key) for key in known]",
    "rows = [first, last]\n    return [tuple(row for row in rows if row.parent == key) for key in keys]",
    "rows = [Entry(i) for i in range(100)]\n    return [tuple(row for row in rows if row.parent == key) for key in keys]",
    "rows = iter(rows)\n    return [tuple(row for row in rows if row.parent == key) for key in keys]",
    "rows = await fetch()\n    return [tuple(row for row in rows if row.parent == key) for key in keys]",
    "rows = []\n    return [tuple(row for row in rows if row.parent == key) for key in keys]",
    "tuple = next\n    return [tuple(row for row in rows if row.parent == key) for key in keys]",
    "return [next(row for row in rows if row.parent == key) for key in keys]",
    "return [(row for row in rows if row.parent == key) for key in keys]",
    "return [tuple(row for row in key.rows if row.parent == key.id) for key in keys]",
    "return [tuple(key for key in rows if key.parent == key.id) for key in keys]",
    "return [tuple(row for row in rows if row.parent == unrelated.id) for key in keys]",
    "return [tuple(row for row in rows if row.parent == key and row.active) for key in keys]",
    "return [tuple(row for row in rows if row.parent == key) for key in keys if only_once(key)]",
    "return [tuple(index.get(key, ())) for key in keys]",
    "return [(rows.pop(), tuple(row for row in rows if row.parent == key)) for key in keys]",
    "alias = rows\n    return [(alias.clear(), tuple(row for row in rows if row.parent == key)) for key in keys]",
)


def test_skips_grouping_without_independent_repeatable_scans(subtests: pytest.Subtests) -> None:
    for body in _GROUPING_NEAR_MISSES:
        with subtests.test(body):
            source = "async def build(rows: list[Child], keys: list[Parent]):\n    " + body
            assert NoQuadraticLookupInLoop().check(Path("app/groups.py"), source) == []


_LOOP_GROUPING = """\
from collections.abc import Mapping, Sequence

async def build(rows: list[Row], keys: Sequence[Parent], named: Mapping[str, Parent]):
    {setup}
    for {loop}:
        own = {own}
        deliver(own)
"""


@pytest.mark.parametrize(
    ("setup", "loop", "own"),
    [
        ("pass", "key in keys", "[row for row in rows if row.parent == key.id]"),
        ("pass", "key in keys", "tuple(row for row in rows if key.id == row.parent)"),
        ("pass", "name, parent in named.items()", "{row.id for row in rows if row.parent == name}"),
        ("pass", "key in sorted({row.parent for row in rows})", "[row.id for row in rows if row.parent == key]"),
        ("pass", "key in dict.fromkeys(row.parent for row in rows)", "[row for row in rows if row.parent == key]"),
        ("found = await cursor.fetchall()", "key in keys", "{row['id'] for row in found if row['parent'] == key.id}"),
        ("kept = [row for row in rows if row.kept]", "key in keys", "[row for row in kept if row.parent == key.id]"),
        ("kept = sorted(rows)", "position, key in enumerate(keys)", "[row for row in kept if row.parent == key.id]"),
        ("chosen = keys", "key in chosen", "[row for row in rows if row.parent == key.id]"),
        ("pairs = list(zip(rows, rows))", "key in keys", "[row for row, _ in pairs if row.parent == key.id]"),
    ],
)
def test_warns_when_a_for_statement_filters_the_same_rows_for_every_group(setup: str, loop: str, own: str) -> None:
    source = _LOOP_GROUPING.format(setup=setup, loop=loop, own=own)
    [finding] = NoQuadraticLookupInLoop().check(Path("app/groups.py"), source)
    assert (finding.line, finding.col, finding.severity, finding.fixes) == (6, 15, Severity.WARNING, ())
    assert "is scanned for every group" in finding.message


_LOOP_GROUPING_NEAR_MISSES = {
    "index": ("index = {}", "key in keys", "index.get(key.id, [])"),
    "enum": ("pass", "key in Status", "[row for row in rows if row.status == key]"),
    "enum-copy": ("pass", "key in list(Status)", "[row for row in rows if row.status == key]"),
    "literal": ("pass", "key in ('a', 'b')", "[row for row in rows if row.parent == key]"),
    "constant": ("names = ('a', 'b')", "key in names", "[row for row in rows if row.parent == key]"),
    "circular-names": (
        "first = sorted(last); last = sorted(first)",
        "key in first",
        "[row for row in rows if row.parent == key]",
    ),
    "enum-comprehension": (
        "from app.kinds import Status",
        "key in [kind for kind in Status]",
        "[row for row in rows if row.status == key]",
    ),
    "built-constant": (
        "names: frozenset[str] = frozenset({'a', 'b'})",
        "key in names",
        "[row for row in rows if row.parent == key]",
    ),
    "fixed-rows": (
        "few = [Row(number) for number in range(3)]",
        "key in keys",
        "[row for row in few if row.parent == key.id]",
    ),
    "alias-changed": ("live = rows", "key in keys", "[row for row in rows if row.parent == key.id]; live.append(key)"),
    "typed-constant": (
        "names: tuple[str, ...] = ('a', 'b')",
        "key in names",
        "[row for row in rows if row.parent == key]",
    ),
    "second-condition": ("pass", "key in keys", "[row for row in rows if row.parent == key.id and row.kept]"),
    "range": ("pass", "key in keys", "[row for row in rows if row.at >= key.start]"),
    "fixed-key": ("pass", "key in keys", "[row for row in rows if row.parent == named]"),
    "own-rows": ("pass", "key in keys", "[row for row in key.rows if row.parent == key.id]"),
    "one-pass-rows": ("found = iter(rows)", "key in keys", "[row for row in found if row.parent == key.id]"),
    "unknown-rows": ("found = await fetch()", "key in keys", "[row for row in found if row.parent == key.id]"),
    "first-match": ("pass", "key in keys", "next(row for row in rows if row.parent == key.id)"),
    "rows-changed": ("pass", "key in keys", "[row for row in rows if row.parent == key.id]; rows.append(key)"),
    "key-changed": ("pass", "key in keys", "[row for row in rows if row.parent == key.id]; own[0].parent = None"),
    "item-key-changed": (
        "pass",
        "key in keys",
        "[row for row in rows if row['parent'] == key.id]; own[0]['parent'] = None",
    ),
    "rebound-group": ("pass", "key in keys", "[row for row in rows if row.parent == key]; key = own"),
}


def test_skips_for_statements_where_one_index_would_not_help(subtests: pytest.Subtests) -> None:
    for name, (setup, loop, own) in _LOOP_GROUPING_NEAR_MISSES.items():
        with subtests.test(name):
            source = _LOOP_GROUPING.format(setup=setup, loop=loop, own=own)
            assert NoQuadraticLookupInLoop().check(Path("app/groups.py"), source) == []


@pytest.mark.parametrize(
    "ending",
    [
        "return own",
        "if own:\n            return own\n        else:\n            return None",
        "with lock:\n            return own",
        "try:\n            return own\n        finally:\n            close()",
    ],
)
def test_skips_a_for_statement_that_leaves_after_its_first_group(ending: str) -> None:
    source = f"""\
def build(rows: list[Row], keys: list[Parent]):
    for key in keys:
        own = [row for row in rows if row.parent == key.id]
        {ending}
"""
    assert NoQuadraticLookupInLoop().check(Path("app/groups.py"), source) == []


def test_a_long_chain_of_copies_is_not_followed_to_its_end() -> None:
    links = "\n    ".join(f"a{number} = list(a{number - 1})" for number in range(1, 600))
    source = f"""\
def build(rows: list[Row], a0: list[Parent]):
    {links}
    for key in a599:
        own = [row for row in rows if row.parent == key.id]
        deliver(own)
"""
    assert NoQuadraticLookupInLoop().check(Path("app/groups.py"), source) == []


def test_next_consumes_one_result_but_can_repeat_the_filter_and_run_in_an_outer_loop() -> None:
    source = """\
def scan(rows: list[str], keys, groups):
    lookup = rows.copy()
    first = next((key in lookup for key in keys), False)
    match = next((key for key in keys if key in lookup), None)
    flags = [next((key in lookup for key in group), False) for group in groups]
    return first, match, flags
"""
    findings = NoQuadraticLookupInLoop().check(Path("app/scan.py"), source)
    assert sorted(finding.line for finding in findings) == [4, 5]


def test_a_shadowed_next_can_consume_the_whole_generator() -> None:
    source = """\
def scan(rows: list[str], keys, next):
    lookup = rows[:]
    return next(key in lookup for key in keys)
"""
    [finding] = NoQuadraticLookupInLoop().check(Path("app/scan.py"), source)
    assert finding.severity is Severity.ERROR


@pytest.mark.parametrize(
    "setup",
    ["queue = rows[:2]", "queue = rows.copy(2)", "rows = factory()\n    queue = rows.copy()"],
)
def test_a_bounded_or_unknown_copy_is_not_a_proven_list(setup: str) -> None:
    source = f"def scan(rows: list[str]):\n    {setup}\n    while queue:\n        use(queue.pop(0))\n"
    assert NoQuadraticLookupInLoop().check(Path("app/scan.py"), source) == []


_PATH = Path("app/drain.py")
_RULES = (NoQuadraticLookupInLoop.id,)
_DRAIN = """\
def send(rows):
    queue = list(rows)
    while queue:
        row = queue.pop(0)
        deliver(row)
"""


def test_safe_fix_preserves_order_and_releases_items_as_it_goes() -> None:
    fixed = fix_source(_PATH, _DRAIN, rule_ids=_RULES)
    assert fixed == (
        "def send(rows):\n    queue = list(rows)\n    queue.reverse()\n"
        "    while queue:\n        row = queue.pop()\n        deliver(row)\n"
    )
    assert fix_source(_PATH, fixed, rule_ids=_RULES) == fixed
    assert NoQuadraticLookupInLoop().check(_PATH, fixed) == []


def test_no_fix_when_the_mangled_name_can_observe_the_queue() -> None:
    source = """\
class Sender:
    def send(self, rows):
        __queue = list(rows)
        while __queue:
            row = __queue.pop(0)
            self.deliver(row, _Sender__queue)
"""
    [finding] = NoQuadraticLookupInLoop().check(_PATH, source)
    assert not finding.fixes


def test_a_mapping_pattern_can_replace_a_list_parameter_with_a_dict() -> None:
    source = """\
def select(rows: list[str], data, keys):
    match data:
        case {**rows}:
            lookup = rows.copy()
            return [key for key in keys if key in lookup]
"""
    assert NoQuadraticLookupInLoop().check(_PATH, source) == []


@pytest.mark.parametrize("target", ["rows", "lookup"])
def test_a_nested_function_can_replace_a_list_with_a_dict(target: str) -> None:
    source = f"""\
def select(rows: list[str], keys):
    lookup = rows.copy()
    def replace():
        nonlocal {target}
        {target} = {{}}
    replace()
    after = rows.copy()
    return [key for key in keys if key in {"after" if target == "rows" else "lookup"}]
"""
    assert NoQuadraticLookupInLoop().check(_PATH, source) == []


@pytest.mark.parametrize(
    ("definition", "expected"),
    [
        ("def helper(cache=(rows := {})): pass", 0),
        ("def helper(): return (rows := {})", 1),
    ],
)
def test_only_a_binding_in_the_enclosing_function_replaces_the_list(definition: str, expected: int) -> None:
    source = f"""\
def select(rows: list[str], keys):
    {definition}
    lookup = rows.copy()
    return [key for key in keys if key in lookup]
"""
    assert len(NoQuadraticLookupInLoop().check(_PATH, source)) == expected


def test_a_nonlocal_in_a_helper_can_refer_to_an_intermediate_scope() -> None:
    source = """\
def select(rows, keys):
    lookup = list(rows)
    def helper():
        lookup = {}
        def reset():
            nonlocal lookup
            lookup = {}
        return reset
    return [key for key in keys if key in lookup]
"""
    [finding] = NoQuadraticLookupInLoop().check(_PATH, source)
    assert finding.severity is Severity.ERROR


def test_a_nonlocal_cannot_replace_a_small_module_constant() -> None:
    source = """\
keys = (1, 2)

def outer():
    keys = {}
    def reset():
        nonlocal keys
        keys = {}
    return reset

def select(rows):
    lookup = list(rows)
    return [key for key in keys if key in lookup]
"""
    assert NoQuadraticLookupInLoop().check(_PATH, source) == []


def test_a_mangled_name_can_replace_a_parameter_or_its_copy() -> None:
    source = """\
class Reader:
    def select(self, __rows: list[str], items: list[str], keys):
        _Reader__rows = {}
        lookup = __rows.copy()
        __other = items[:]
        _Reader__other = {}
        return [key for key in keys if key in lookup and key in __other]
"""
    assert NoQuadraticLookupInLoop().check(_PATH, source) == []


def test_a_class_can_shadow_the_annotated_argument() -> None:
    source = """\
def select(rows: list[str], keys):
    class rows:
        copy = dict
    lookup = rows.copy()
    return [key for key in keys if key in lookup]
"""
    assert NoQuadraticLookupInLoop().check(_PATH, source) == []


_OTHER_DRAINS = {
    "partial": _DRAIN.replace("deliver(row)", "if row.done:\n            break"),
    "generator": _DRAIN.replace("deliver(row)", "yield row"),
    "grows": _DRAIN.replace("deliver(row)", "queue.append(row)"),
    "passes-list": _DRAIN.replace("deliver(row)", "deliver(row, queue)"),
    "reads-locals": _DRAIN.replace("deliver(row)", "deliver(row, locals())"),
    "closure": _DRAIN.replace("deliver(row)", "deliver(lambda: queue)"),
    "alias": _DRAIN.replace("while queue:", "saved = queue\n    while queue:"),
    "parameter": _DRAIN.replace("list(rows)", "rows"),
    "comment": _DRAIN.replace("pop(0)", "pop(0)  # keep this"),
    "extra-condition": _DRAIN.replace("while queue:", "while queue and ready():"),
    "global": _DRAIN.replace("    queue =", "    global queue\n    queue ="),
    "returned": _DRAIN + "    return queue\n",
}


def test_no_fix_if_the_queue_escapes_changes_or_has_comments(subtests: pytest.Subtests) -> None:
    for name, source in _OTHER_DRAINS.items():
        with subtests.test(name):
            assert fix_source(_PATH, source, rule_ids=_RULES) == source


_REBUILT_SET_OP_CASES = {
    "subset-comprehension": (
        "def f(items, names):\n    return all(item.tags <= set(names) for item in items)\n",
        2,
        "set(names)",
    ),
    "difference-comprehension": (
        "def f(items, names):\n    return [item for item in items if set(names) - item.tags]\n",
        2,
        "set(names)",
    ),
    "frozenset-union": (
        "def f(items, names):\n    for item in items:\n        use(frozenset(names) | item.tags)\n",
        3,
        "frozenset(names)",
    ),
    "set-method": (
        "def f(items, names):\n    for item in items:\n        use(set(names).issubset(item.tags))\n",
        3,
        "set(names)",
    ),
    "while-without-in-token": (
        "def f(queue, rows):\n    seen = {}\n    while queue:\n        seen[queue.pop()] = 1\n        if set(seen) == set(rows):\n            break\n",
        5,
        "set(rows)",
    ),
    "local-list-comprehension": (
        "def f(tools, skills):\n    names = [s.name for s in skills]\n    return any(not tool.skills <= set(names) for tool in tools)\n",
        3,
        "set(names)",
    ),
    "dict-views-read-safely": (
        "def f(items, mapping):\n    seen = {}\n    for item in items:\n        missing = {k: v for k, v in mapping.items() if k not in seen}\n        seen.update(missing)\n        if set(seen) == set(mapping):\n            break\n",
        6,
        "set(mapping)",
    ),
    "next-filter": (
        "def f(items, names):\n    return next((item for item in items if item.tags <= set(names)), None)\n",
        2,
        "set(names)",
    ),
    "truth-test-and-set-op": (
        "def f(items, names):\n    for item in items:\n        if names and set(names) <= item.tags:\n            use(item)\n",
        3,
        "set(names)",
    ),
    "continue-after-set-op-before-break": (
        "def f(items, names):\n    for item in items:\n        if set(names) <= item.tags:\n            use(item)\n            continue\n        break\n",
        3,
        "set(names)",
    ),
}

_SAFE_SET_OP_CASES = {
    "mutated-copy": "def f(items, names):\n    for item in items:\n        rem = set(names)\n        rem.discard(item)\n",
    "collected-copy": "def f(items, names):\n    return [set(names) for _ in items]\n",
    "unconditional-exit-branch": "def f(items, names):\n    for item in items:\n        if item.ready:\n            if set(item.tags) == set(names):\n                return item\n            break\n",
    "continue-before-break-runs-once": "def f(items, names):\n    for item in items:\n        if item.skip:\n            continue\n        if set(names) <= item.tags:\n            use(item)\n        break\n",
    "assert-failure-message": "def f(items, names):\n    for item in items:\n        assert item.ok, f'missing {set(names) - item.tags}'\n",
    "try-else-exits-once": "def f(items, names):\n    for item in items:\n        try:\n            val = parse(item)\n        except ValueError:\n            continue\n        else:\n            if val.tags <= set(names):\n                use(val)\n            break\n",
    "inside-return": "def f(items, names):\n    for item in items:\n        if item.ready:\n            return set(names) - item.tags\n",
    "next-elt-runs-once": "def f(items, names):\n    return next((set(names) - item.tags for item in items if item.ready), None)\n",
    "small-literal-loop": "def f(names):\n    return [tag for tag in ('a', 'b') if {tag} <= set(names)]\n",
    "small-outer-generator-filter": "def f(items, names):\n    return [y for x in ('a', 'b') if {x} <= set(names) for y in items]\n",
    "small-module-constant": "NAMES = ('a', 'b')\ndef f(items):\n    return [item for item in items if item.tags <= set(NAMES)]\n",
    "iterator-parameter": "from collections.abc import Iterator\ndef f(items, names: Iterator[str]):\n    return [item for item in items if item.tags <= set(names)]\n",
    "optional-iterator-parameter": "from collections.abc import Iterator\ndef f(items, names: Iterator[str] | None):\n    for item in items:\n        if names and item.tags <= set(names):\n            use(item)\n",
    "directly-aliased": "def f(items, names):\n    alias = names\n    for item in items:\n        alias.append(item.name)\n        use(item.tags <= set(names))\n",
    "pre-loop-boolop-alias": "def f(items, names, fallback):\n    target = names or fallback\n    for item in items:\n        target.append(item.name)\n        use(item.tags <= set(names))\n",
    "nested-helper-mutates": "def f(items, names):\n    def record(value):\n        names.append(value)\n    for item in items:\n        record(item.name)\n        use(item.tags <= set(names))\n",
    "boolop-alias-escape": "def f(items, names, fallback):\n    for item in items:\n        target = names or fallback\n        target.append(item.name)\n        use(item.tags <= set(names))\n",
    "passed-to-call-in-loop": "def f(items, names):\n    for item in items:\n        mutate(names)\n        use(item.tags <= set(names))\n",
    "rebound-in-loop": "def f(items, names):\n    for item in items:\n        names = load(item)\n        use(item.tags <= set(names))\n",
    "shadowed-builtin": "def f(items, names):\n    set = make\n    return [item for item in items if item.tags <= set(names)]\n",
    "outside-loop": "def f(items, names):\n    return set(names) <= items\n",
}


def test_warns_when_set_is_rebuilt_for_read_only_set_operation_in_loop(subtests: pytest.Subtests) -> None:
    for name, (source, line, container) in _REBUILT_SET_OP_CASES.items():
        with subtests.test(name):
            [finding] = NoQuadraticLookupInLoop().check(_PATH, source)
            assert (finding.line, finding.code, finding.severity, finding.fixes) == (
                line,
                "SARJ657",
                Severity.WARNING,
                (),
            )
            assert (
                finding.message == f"`{container}` is rebuilt on every iteration; build the set once before the loop."
            )


def test_ignores_safe_or_non_repeating_set_builds_in_loop(subtests: pytest.Subtests) -> None:
    for name, source in _SAFE_SET_OP_CASES.items():
        with subtests.test(name):
            assert NoQuadraticLookupInLoop().check(_PATH, source) == []


def test_rebuilt_membership_does_not_emit_duplicate_set_op_warning() -> None:
    source = "def f(items, names):\n    return [item for item in items if item in set(names)]\n"
    [finding] = NoQuadraticLookupInLoop().check(_PATH, source)
    assert finding.severity is Severity.ERROR


_SEQ_PARAM_CASES = {
    "sequence-str-comprehension": (
        (
            "from collections.abc import Sequence\n"
            "def f(items: Sequence[str], names: Sequence[str]):\n"
            "    return [item for item in items if item in names]\n"
        ),
        3,
        "names",
    ),
    "list-str-not-in": (
        "def f(items: list[str], hidden: list[str]):\n    return [item for item in items if item not in hidden]\n",
        2,
        "hidden",
    ),
    "variadic-tuple-path": (
        (
            "from pathlib import Path\n"
            "def f(roots: tuple[Path, ...]):\n"
            "    return [path for root in roots for path in sorted(root.iterdir()) if path not in roots]\n"
        ),
        3,
        "roots",
    ),
    "optional-sequence-bitor": (
        (
            "from collections.abc import Sequence\n"
            "def f(items, categories: Sequence[str] | None):\n"
            "    return [item for item in items if not categories or item.category in categories]\n"
        ),
        3,
        "categories",
    ),
    "optional-sequence-typing": (
        (
            "from typing import Optional, Sequence\n"
            "def f(items, categories: Optional[Sequence[str]]):\n"
            "    return [item for item in items if categories is not None and item in categories]\n"
        ),
        3,
        "categories",
    ),
    "annotated-sequence": (
        (
            "from collections.abc import Sequence\n"
            "from typing import Annotated\n"
            "def f(items, names: Annotated[Sequence[str], 'meta']):\n"
            "    return [item for item in items if item in names]\n"
        ),
        4,
        "names",
    ),
    "mutable-sequence-int": (
        (
            "from collections.abc import MutableSequence\n"
            "def f(lines, expected: MutableSequence[int]):\n"
            "    return [int(line) for line in lines if int(line) in expected]\n"
        ),
        3,
        "expected",
    ),
    "decimal-union-element": (
        (
            "from collections.abc import Sequence\n"
            "from decimal import Decimal\n"
            "def f(days, numbers: Sequence[Decimal | int]):\n"
            "    return any(Decimal(day) in numbers for day in days)\n"
        ),
        4,
        "numbers",
    ),
    "tuple-of-scalars-element": (
        (
            "from collections.abc import Sequence\n"
            "def f(items, pairs: Sequence[tuple[str, int]]):\n"
            "    return [item for item in items if item in pairs]\n"
        ),
        3,
        "pairs",
    ),
    "same-module-newtype": (
        (
            "from collections.abc import Sequence\n"
            "from typing import NewType\n"
            "UserId = NewType('UserId', str)\n"
            "def f(users, ids: Sequence[UserId]):\n"
            "    return [user for user in users if user.id in ids]\n"
        ),
        5,
        "ids",
    ),
    "same-module-type-alias": (
        (
            "from collections.abc import Sequence\n"
            "type Key = str\n"
            "def f(items, keys: Sequence[Key]):\n"
            "    return [item for item in items if item in keys]\n"
        ),
        4,
        "keys",
    ),
    "lower-bound-len-guard-still-unbounded": (
        (
            "from collections.abc import Sequence\n"
            "def f(items, names: Sequence[str]):\n"
            "    if len(names) < 2:\n"
            "        return []\n"
            "    return [item for item in items if item in names]\n"
        ),
        5,
        "names",
    ),
    "if-test-with-raise-runs-every-iteration": (
        (
            "def f(items, owned: tuple[str, ...]):\n"
            "    for item in items:\n"
            "        if item not in owned:\n"
            "            raise ValueError(item)\n"
        ),
        3,
        "owned",
    ),
    "immutable-tuple-unpacked-in-recursive-call": (
        (
            "from collections.abc import Sequence\n"
            "def walk(parents: Sequence[str], seen: tuple[str, ...] = ()):\n"
            "    for name in parents:\n"
            "        if name in seen:\n"
            "            raise ValueError(name)\n"
            "        walk(children_of(name), (*seen, name))\n"
        ),
        4,
        "seen",
    ),
    "outer-for-iter-reads-param-once": (
        (
            "from collections.abc import Sequence\n"
            "def diff(before: Sequence[str], after: Sequence[str]):\n"
            "    out = []\n"
            "    for start, stop in spans(before, after):\n"
            "        out.extend(line for line in before[start:stop] if line not in after)\n"
            "    return out\n"
        ),
        5,
        "after",
    ),
    "break-in-small-inner-loop-keeps-outer-loop": (
        (
            "from collections.abc import Sequence\n"
            "def f(groups: Sequence[object], names: Sequence[str]):\n"
            "    for group in groups:\n"
            "        for tag in ('a', 'b'):\n"
            "            if group.ok:\n"
            "                if tag in names:\n"
            "                    use(tag)\n"
            "                break\n"
        ),
        6,
        "names",
    ),
    "grown-local-list-not-treated-as-small": (
        (
            "from collections.abc import Sequence\n"
            "def f(items: Sequence[str], names: Sequence[str]):\n"
            "    candidates: list[str] = []\n"
            "    for item in items:\n"
            "        candidates.append(item)\n"
            "    return [c for c in candidates if c in names]\n"
        ),
        6,
        "names",
    ),
    "shadowed-limit-param-not-module-constant": (
        (
            "from collections.abc import Sequence\n"
            "_LIMIT = 4\n"
            "def f(items, names: Sequence[str], _LIMIT: int):\n"
            "    if len(names) <= _LIMIT:\n"
            "        return [item for item in items if item in names]\n"
        ),
        5,
        "names",
    ),
    "try-with-except-handler-can-continue-loop": (
        (
            "from collections.abc import Sequence\n"
            "def f(items: Sequence[str], names: Sequence[str]):\n"
            "    found = []\n"
            "    for item in items:\n"
            "        try:\n"
            "            if item in names:\n"
            "                found.append(item)\n"
            "            might_fail(item)\n"
            "            return found\n"
            "        except ValueError:\n"
            "            pass\n"
            "    return found\n"
        ),
        6,
        "names",
    ),
}

_SAFE_SEQ_PARAM_CASES = {
    "untyped-param": "def f(items, names):\n    return [item for item in items if item in names]\n",
    "bare-list-param": "def f(items, names: list):\n    return [item for item in items if item in names]\n",
    "custom-class-element": (
        "from collections.abc import Sequence\n"
        "class Language:\n    pass\n"
        "def f(items, languages: Sequence[Language]):\n"
        "    return [item for item in items if item.language in languages]\n"
    ),
    "bool-element": (
        "from collections.abc import Sequence\n"
        "def f(items, flags: Sequence[bool]):\n"
        "    return [item for item in items if item in flags]\n"
    ),
    "literal-element": (
        "from collections.abc import Sequence\n"
        "from typing import Literal\n"
        "def f(items, modes: Sequence[Literal['a', 'b']]):\n"
        "    return [item for item in items if item in modes]\n"
    ),
    "fixed-length-tuple": (
        "def f(items, pair: tuple[str, str]):\n    return [item for item in items if item in pair]\n"
    ),
    "union-with-set": (
        "from collections.abc import Sequence\n"
        "def f(items, allowed: Sequence[str] | set[str]):\n"
        "    return [item for item in items if item in allowed]\n"
    ),
    "collection-param": (
        "from collections.abc import Collection\n"
        "def f(items, allowed: Collection[str]):\n"
        "    return [item for item in items if item in allowed]\n"
    ),
    "mutated-list-append": (
        "from pathlib import Path\n"
        "def f(candidates, roots: list[Path]):\n"
        "    for candidate in candidates:\n"
        "        if candidate not in roots:\n"
        "            roots.append(candidate)\n"
    ),
    "mutated-in-outer-loop": (
        "def f(groups, roots: list[str]):\n"
        "    for group in groups:\n"
        "        for item in group:\n"
        "            if item in roots:\n"
        "                use(item)\n"
        "        roots.append(group[0])\n"
    ),
    "passed-to-call-in-loop-mutable": (
        "def f(items, names: list[str]):\n    for item in items:\n        mutate(names)\n        use(item in names)\n"
    ),
    "directly-aliased-mutable": (
        "def f(items, names: list[str]):\n"
        "    alias = names\n"
        "    for item in items:\n"
        "        alias.append(item)\n"
        "        use(item in names)\n"
    ),
    "captured-by-nested-function-mutable": (
        "def f(items, names: list[str]):\n"
        "    def add(value):\n"
        "        names.append(value)\n"
        "    for item in items:\n"
        "        add(item)\n"
        "        use(item in names)\n"
    ),
    "rebound-parameter": (
        "from collections.abc import Sequence\n"
        "def f(items, names: Sequence[str]):\n"
        "    names = set(names)\n"
        "    return [item for item in items if item in names]\n"
    ),
    "early-exit-len-neq-small-const": (
        "_PAIR = 2\n"
        "def f(items, names: tuple[str, ...]):\n"
        "    if len(names) != _PAIR:\n"
        "        return []\n"
        "    return [item for item in items if item in names]\n"
    ),
    "early-exit-len-gt-8": (
        "from collections.abc import Sequence\n"
        "def f(items, names: Sequence[str]):\n"
        "    if len(names) > 8:\n"
        "        raise ValueError\n"
        "    return [item for item in items if item in names]\n"
    ),
    "enclosing-if-len-lte-4": (
        "from collections.abc import Sequence\n"
        "def f(items, names: Sequence[str]):\n"
        "    if len(names) <= 4:\n"
        "        return [item for item in items if item in names]\n"
        "    return []\n"
    ),
    "small-literal-loop": (
        "from collections.abc import Sequence\n"
        "def f(names: Sequence[str]):\n"
        "    return [tag for tag in ('a', 'b') if tag in names]\n"
    ),
    "small-local-tuple-loop": (
        "from collections.abc import Sequence\n"
        "def f(names: Sequence[str]):\n"
        "    wanted = ('a', 'b')\n"
        "    return [tag for tag in wanted if tag in names]\n"
    ),
    "unconditional-exit-branch": (
        "from collections.abc import Sequence\n"
        "def f(items, names: Sequence[str]):\n"
        "    for item in items:\n"
        "        if item.ready:\n"
        "            if item.name in names:\n"
        "                return True\n"
        "            break\n"
    ),
    "assert-failure-message": (
        "from collections.abc import Sequence\n"
        "def f(items, names: Sequence[str]):\n"
        "    for item in items:\n"
        "        assert item.ok, f'{item.name in names}'\n"
    ),
    "next-elt-runs-once": (
        "from collections.abc import Sequence\n"
        "def f(items, names: Sequence[str]):\n"
        "    return next((item.name in names for item in items if item.ready), False)\n"
    ),
    "outside-loop": (
        "from collections.abc import Sequence\ndef f(item: str, names: Sequence[str]):\n    return item in names\n"
    ),
    "cyclic-type-alias": (
        "from collections.abc import Sequence\n"
        "type A = B\n"
        "type B = A\n"
        "def f(items, names: Sequence[A]):\n"
        "    return [item for item in items if item in names]\n"
    ),
    "shadowed-sequence-type": (
        "class Sequence:\n    pass\n"
        "def f(items, names: Sequence[str]):\n"
        "    return [item for item in items if item in names]\n"
    ),
    "pep695-typevar-shadows-module-alias": (
        "from collections.abc import Sequence\n"
        "type T = str\n"
        "def f[T](items: Sequence[T], xs: Sequence[T]):\n"
        "    return [item for item in items if item in xs]\n"
    ),
    "class-scoped-type-shadows-module-newtype": (
        "from collections.abc import Sequence\n"
        "from typing import NewType\n"
        "Id = NewType('Id', str)\n"
        "class Wrapper:\n"
        "    class Id:\n"
        "        __hash__ = None\n"
        "    def check(self, items, ids: Sequence[Id]):\n"
        "        return [item for item in items if item in ids]\n"
    ),
    "conditional-module-redefinition-of-alias": (
        "from collections.abc import Sequence\n"
        "type Key = str\n"
        "if True:\n"
        "    class Key:\n"
        "        __hash__ = None\n"
        "def f(items, keys: Sequence[Key]):\n"
        "    return [item for item in items if item in keys]\n"
    ),
    "bound-method-alias-mutates-list": (
        "def f(items: list[str], names: list[str]):\n"
        "    add = names.append\n"
        "    for item in items:\n"
        "        if item not in names:\n"
        "            add(item)\n"
    ),
    "tuple-unpack-alias-mutates-list": (
        "def f(items: list[str], names: list[str]):\n"
        "    alias, _ = names, None\n"
        "    for item in items:\n"
        "        if item not in names:\n"
        "            alias.append(item)\n"
    ),
    "container-escape-before-loop": (
        "def f(items: list[str], names: list[str]):\n"
        "    box = [names]\n"
        "    for item in items:\n"
        "        box[0].append(item)\n"
        "        if item in names:\n"
        "            use(item)\n"
    ),
    "nested-generator-in-for-iter-mutates": (
        "def f(items: list[str], names: list[str]):\n"
        "    out = []\n"
        "    for _, item in enumerate(names.append(x) or x for x in items):\n"
        "        if item in names:\n"
        "            out.append(item)\n"
        "    return out\n"
    ),
    "if-elif-early-exit-len-guard": (
        "from collections.abc import Sequence\n"
        "def f(items: Sequence[str], names: Sequence[str]):\n"
        "    if len(names) > 4:\n"
        "        return []\n"
        "    elif not names:\n"
        "        return []\n"
        "    return [item for item in items if item in names]\n"
    ),
    "with-block-early-exit-len-guard": (
        "from collections.abc import Sequence\n"
        "def f(items: Sequence[str], names: Sequence[str]):\n"
        "    with ctx():\n"
        "        if len(names) > 4:\n"
        "            return []\n"
        "        return [item for item in items if item in names]\n"
    ),
    "assert-small-len-guard": (
        "from collections.abc import Sequence\n"
        "def f(items: Sequence[str], names: Sequence[str]):\n"
        "    assert len(names) <= 4\n"
        "    return [item for item in items if item in names]\n"
    ),
    "nested-if-else-both-return": (
        "from collections.abc import Sequence\n"
        "def f(items: Sequence[str], names: Sequence[str]):\n"
        "    for item in items:\n"
        "        if item.ready:\n"
        "            if item.name in names:\n"
        "                return 1\n"
        "            else:\n"
        "                return 0\n"
        "    return -1\n"
    ),
}


def test_sequence_param_dag_type_aliases_stay_linear() -> None:
    lines = ["from collections.abc import Sequence", "type T0 = str"]
    lines.extend(f"type T{i} = tuple[T{i - 1}, T{i - 1}]" for i in range(1, 25))
    lines.append("def f(items, xs: Sequence[T24]):\n    return [item for item in items if item in xs]\n")
    [finding] = NoQuadraticLookupInLoop().check(_PATH, "\n".join(lines))
    assert finding.severity is Severity.WARNING


@pytest.mark.skipif(sys.version_info < (3, 15), reason="Dictionary-unpacking comprehensions require Python 3.15")
def test_dict_unpacking_comprehension_handles_none_value() -> None:
    source = "def merge(items, allowed: list[str]):\n    return {**item for item in items if item['id'] in allowed}\n"
    [finding] = NoQuadraticLookupInLoop().check(_PATH, source)
    assert (finding.line, finding.code, finding.severity) == (2, "SARJ657", Severity.WARNING)


def test_warns_on_membership_in_sequence_parameter_in_loop(subtests: pytest.Subtests) -> None:
    for name, (source, line, param) in _SEQ_PARAM_CASES.items():
        with subtests.test(name):
            [finding] = NoQuadraticLookupInLoop().check(_PATH, source)
            assert (finding.line, finding.code, finding.severity, finding.fixes) == (
                line,
                "SARJ657",
                Severity.WARNING,
                (),
            )
            assert (
                finding.message == f"`in` scans the sequence parameter `{param}` on every iteration; "
                "build a set (or frozenset) once before the loop."
            )


def test_ignores_safe_or_unproven_sequence_parameter_membership(subtests: pytest.Subtests) -> None:
    for name, source in _SAFE_SEQ_PARAM_CASES.items():
        with subtests.test(name):
            assert NoQuadraticLookupInLoop().check(_PATH, source) == []
