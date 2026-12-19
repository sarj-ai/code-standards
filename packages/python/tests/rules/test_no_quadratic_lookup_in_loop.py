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
    assert rule.documentation.default_level is Severity.WARNING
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
    ],
)
def test_reports_linear_scans_repeated_by_a_loop(body: str, line: int) -> None:
    [finding] = _check(body)
    assert (finding.line, finding.code, finding.severity) == (line, "SARJ657", Severity.WARNING)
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
