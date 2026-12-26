from pathlib import Path

import pytest

from sarj_python_lint.autofix import fix_source_around


@pytest.mark.parametrize(
    ("source", "held", "expected"),
    [
        pytest.param(
            "first(1000000)\nsecond(2000000)\nthird(3000000)\n",
            {2},
            "first(1_000_000)\nsecond(2000000)\nthird(3_000_000)\n",
            id="only-the-held-line-stays",
        ),
        pytest.param(
            "call(\n    1000000,\n    2000000,\n)\n",
            {1, 2, 3, 4},
            "call(\n    1000000,\n    2000000,\n)\n",
            id="a-held-region-covers-its-lines",
        ),
    ],
)
def test_fix_source_leaves_held_lines_alone(source: str, held: set[int], expected: str) -> None:
    assert fix_source_around(Path("app.py"), source, rules=["numeric-literal-separators"], held=held) == expected


def test_fix_source_follows_held_lines_past_added_imports() -> None:
    source = (
        "import os\n\n\n"
        "def first(items: list[str]) -> str:\n    return items[0]\n\n\n"
        "def second(items: list[str]) -> str:\n    return items[0]\n"
    )
    rule = ["prefer-read-only-container-parameter"]

    fixed = fix_source_around(Path("app.py"), source, rules=rule, held={8})

    assert "from collections.abc import Sequence\n" in fixed
    assert "def first(items: Sequence[str]) -> str:" in fixed
    assert "def second(items: list[str]) -> str:" in fixed


def test_fix_source_adds_no_import_inside_a_held_region() -> None:
    source = '"""Rows."""\nimport os\n\n\ndef first(items: list[str]) -> str:\n    return items[0]\n'
    rules = ["prefer-read-only-container-parameter"]

    assert fix_source_around(Path("app.py"), source, rules=rules, held={1, 2}) == source
    assert "\nfrom collections.abc import Sequence\nimport os\n" in fix_source_around(
        Path("app.py"), source, rules=rules, held={2}
    )
