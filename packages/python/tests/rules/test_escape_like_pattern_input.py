from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Diagnostic, Severity
from sarj_python_lint.rules.escape_like_pattern_input import EscapeLikePatternInput


def _check(body: str, path: str = "app/store.py") -> list[Diagnostic]:
    source = f'def search(args, term: str, params: list[str]) -> None:\n    sql = "name ILIKE %s"\n    {body}\n'
    return EscapeLikePatternInput().check(Path(path), source)


def test_documented_examples() -> None:
    verify_native_rule(EscapeLikePatternInput, analyze)


@pytest.mark.parametrize(
    "pattern",
    ['f"%{term}%"', 'f"{args.name}%"', 'f"%{args.filters[0]}"'],
    ids=["both-sides", "prefix", "suffix-subscript"],
)
def test_reports_parameter_wrapped_in_wildcards(pattern: str) -> None:
    findings = _check(f"params.append({pattern})")
    assert [(item.line, item.severity) for item in findings] == [(3, Severity.ERROR)]


def test_reports_wildcards_spelled_as_escape_sequences() -> None:
    source = r"""def search(term):
    sql = "name ILIKE :term"
    return f"\x25{term}\045"
"""
    findings = EscapeLikePatternInput().check(Path("app/store.py"), source)
    assert [(item.line, item.severity) for item in findings] == [(3, Severity.ERROR)]


@pytest.mark.parametrize(
    "body",
    [
        'params.append(f"%{escape_like(term)}%")',
        'term = escape_like(term)\n    params.append(f"%{term}%")',
        'params.append(f"%{term!r}%")',
        'params.append(f"{term:.1f}%")',
        'params.append(f"%{term} {args.name}%")',
        'params.append(f"%{local}%")',
    ],
    ids=["escape-call", "rebound-parameter", "conversion", "format-spec", "two-values", "not-a-parameter"],
)
def test_ignores_escaped_or_non_input_values(body: str) -> None:
    assert _check(body) == []


def test_requires_a_like_query_in_the_function_and_production_code() -> None:
    no_like = 'def rate(term: str) -> str:\n    return f"{term}%"\n'
    assert EscapeLikePatternInput().check(Path("app/report.py"), no_like) == []
    assert _check('params.append(f"%{term}%")', path="tests/test_store.py") == []
