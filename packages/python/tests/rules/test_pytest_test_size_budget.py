from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rules.pytest_test_size_budget import PytestTestSizeBudget


def _check(source: str, path: str = "tests/test_case.py") -> list[tuple[int, str]]:
    return [
        (finding.line, finding.message.split(";")[0]) for finding in PytestTestSizeBudget().check(Path(path), source)
    ]


def test_documented_examples() -> None:
    verify_native_rule(PytestTestSizeBudget, analyze)


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("def test_x(flag):\n    if flag:\n        assert run()\n", (2, "`test_x` uses `if`")),
        ("def test_x():\n    for value in (1, 2):\n        assert run(value)\n", (2, "`test_x` uses `for`")),
        (
            "async def test_x(stream):\n    async for chunk in stream:\n        assert chunk\n",
            (2, "`test_x` uses `async for`"),
        ),
        ("def test_x():\n    while pending():\n        assert poll()\n", (2, "`test_x` uses `while`")),
        (
            "def test_x():\n    for value in (1, 2):\n        with pytest.raises(ValueError):\n            run(value)\n",
            (2, "`test_x` uses `for`"),
        ),
        (
            "def test_x(kind):\n    match kind:\n        case _:\n            assert run()\n",
            (2, "`test_x` uses `match`"),
        ),
        (
            "def test_x():\n    try:\n        run()\n    except ValueError:\n        pass\n",
            (2, "`test_x` uses `try/except`"),
        ),
        ("def test_x():\n    with lock():\n        if ready():\n            assert run()\n", (3, "`test_x` uses `if`")),
        (
            "class TestX:\n    def test_x(self, flag):\n        if flag:\n            assert run()\n",
            (3, "`test_x` uses `if`"),
        ),
    ],
)
def test_reports_the_first_branch_or_loop_once(source: str, expected: tuple[int, str]) -> None:
    assert _check(source) == [expected]


@pytest.mark.parametrize(
    "source",
    [
        "def test_x():\n    assert [value for value in run() if value]\n",
        "def test_x(flag):\n    assert run(1 if flag else 2)\n",
        "def test_x(store):\n    for index in range(3):\n        store.add(index)\n    assert len(store) == 3\n",
        "def test_x():\n    try:\n        assert run()\n    finally:\n        cleanup()\n",
        "def test_x():\n    def fake(value):\n        if value:\n            return 1\n        return 2\n    assert run(fake)\n",
        "def helper(flag):\n    if flag:\n        return run()\n",
        "class Helper:\n    def test_x(self, flag):\n        if flag:\n            assert run()\n",
    ],
)
def test_allows_straight_line_tests_and_non_test_code(source: str) -> None:
    assert _check(source) == []


def test_ignores_non_test_modules_and_conftest() -> None:
    source = "def test_x(flag):\n    if flag:\n        assert run()\n"
    assert _check(source, "src/case.py") == _check(source, "tests/conftest.py") == []


@pytest.mark.parametrize(("count", "expected"), [(15, []), (16, [(1, "`test_x` has 16 statements")])])
def test_statement_budget_excludes_the_docstring(count: int, expected: list[tuple[int, str]]) -> None:
    source = "def test_x():\n    '''Docstring.'''\n" + "    step()\n" * count
    assert _check(source) == expected


def test_counts_nested_statements_but_not_nested_function_bodies() -> None:
    nested = "    def fake():\n" + "        step()\n" * 20 + "    with lock():\n" + "        step()\n" * 14
    assert _check("def test_x():\n" + nested) == [(1, "`test_x` has 16 statements")]


@pytest.mark.parametrize(
    ("imports", "exception", "exit_statement"),
    [
        ("", "AssertionError", "return"),
        ("from builtins import AssertionError as BatchCheckFailed\n", "BatchCheckFailed", "return None"),
    ],
)
def test_describes_the_failed_assertion_instead_of_a_generic_branch(
    imports: str, exception: str, exit_statement: str
) -> None:
    source = (
        imports + "def test_batch():\n"
        "    settled = settled_calls()\n"
        "    try:\n"
        "        assert settled == 1\n"
        f"    except {exception}:\n"
        f"        {exit_statement}\n"
        "    assert no_calls_pending()\n"
    )

    assert _check(source) == [
        (
            3 + imports.count("\n"),
            (
                "`test_batch` can pass after its assertion fails. Let AssertionError propagate to pytest. "
                "Use pytest.raises around the operation only if raising is the intended outcome."
            ),
        )
    ]


@pytest.mark.parametrize(
    ("prefix", "prior_oracle", "body", "expected_line"),
    [
        ("", "", "        raise\n", 3),
        ("", "", "        assert settled_calls_from_store() == 1\n        return\n", 3),
        ("from service import BatchError as AssertionError\n", "", "        return\n", 4),
        ("", "    assert batch_started()\n", "        return\n", 4),
        ("import pytest\n@pytest.mark.xfail(strict=True)\n", "", "        return\n", 5),
    ],
    ids=["reraise", "fallback", "shadowed", "prior-assertion", "expected-failure"],
)
def test_preserves_the_generic_branch_warning_when_suppression_is_not_proven(
    prefix: str, prior_oracle: str, body: str, expected_line: int
) -> None:
    source = (
        prefix + "def test_batch():\n" + prior_oracle + "    settled = settled_calls()\n"
        "    try:\n"
        "        assert settled == 1\n"
        "    except AssertionError:\n" + body
    )

    assert _check(source) == [(expected_line, "`test_batch` uses `try/except`")]


@pytest.mark.parametrize(
    "source",
    [
        "import pytest\ndef test_batch():\n    with pytest.raises(AssertionError):\n        inspect_batch()\n",
        (
            "def helper():\n    try:\n        assert settled_calls() == 1\n    except AssertionError:\n        return\n"
            "def test_batch():\n    start_batch()\n"
        ),
        (
            "from contextlib import suppress\ndef test_batch():\n    with suppress(AssertionError):\n"
            "        assert settled_calls() == 1\n    assert settled_calls_from_store() == 1\n"
        ),
        (
            "from contextlib import suppress\ndef test_batch(suppress):\n    with suppress(AssertionError):\n"
            "        assert settled_calls() == 1\n"
        ),
    ],
    ids=["expected-exception", "helper-and-smoke", "separate-oracle", "shadowed-suppress"],
)
def test_allows_other_oracles_and_non_test_handlers(source: str) -> None:
    assert _check(source) == []
