from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import AutofixPolicy, Severity
from sarj_python_lint.rules import DEFAULT_REGISTRY
from sarj_python_lint.rules.no_quadratic_lookup_in_loop import NoQuadraticLookupInLoop


if TYPE_CHECKING:
    from sarj_python_lint.rule_base import Diagnostic


def _check(body: str, path: str = "app/lookups.py") -> list[Diagnostic]:
    indented = "".join(f"    {line}\n" for line in body.splitlines())
    return NoQuadraticLookupInLoop().check(Path(path), f"def scan(rows, items, more):\n{indented}")


def test_documented_examples() -> None:
    verify_native_rule(NoQuadraticLookupInLoop, analyze)


def test_warning_without_autofix_is_enabled_by_default() -> None:
    rule = DEFAULT_REGISTRY["no-quadratic-lookup-in-loop"]
    assert rule is NoQuadraticLookupInLoop
    assert rule.documentation is not None
    assert rule.documentation.default_level is Severity.ERROR
    assert rule.documentation.autofix is AutofixPolicy.NONE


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
        "def keep(items: list[str], allowed: list[str]):\n    return [item for item in items if item in allowed]\n",
        "def drain(queue: list[str]):\n    queue = deque(queue)\n    while queue:\n        queue.pop(0)\n",
        "def drain(rows):\n    queue = list(rows)\n    while queue:\n        del queue[-1]\n",
    ],
    ids=[
        "membership-on-list-param-stays-out-of-scope",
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
