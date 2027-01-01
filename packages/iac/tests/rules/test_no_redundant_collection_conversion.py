from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.autofix import fix_source
from sarj_iac_lint.rules.no_redundant_collection_conversion import NoRedundantCollectionConversion


_RULE = NoRedundantCollectionConversion.id


def _locals(expression: str) -> str:
    return f"locals {{\n  value = {expression}\n}}\n"


def _lines(source: str, path: Path = Path("main.tf")) -> list[int]:
    return [finding.line for finding in NoRedundantCollectionConversion().check(path, source)]


def _fixed(source: str) -> str:
    return fix_source(Path("main.tf"), source, rule_ids=[_RULE])


def test_documented_examples() -> None:
    verify_native_rule(NoRedundantCollectionConversion, analyze)


def test_removes_the_inner_conversion(subtests: pytest.Subtests) -> None:
    for before, after in [
        ("sort(tolist(var.a))", "sort(var.a)"),
        ("[for a in sort(tolist(var.a[each.key].b)) : a]", "[for a in sort(var.a[each.key].b) : a]"),
        ('setsubtract(var.a, toset(["b"]))', 'setsubtract(var.a, ["b"])'),
        ('setsubtract(toset([\n    "a",\n  ]), var.b)', 'setsubtract([\n    "a",\n  ], var.b)'),
        ("setintersection(toset(keys(var.a)), toset(keys(var.b)))", "setintersection(keys(var.a), keys(var.b))"),
        ("setunion(tolist(var.a), var.b, toset(var.c))", "setunion(var.a, var.b, var.c)"),
        ('join("é", sort(tolist (var.a)))', 'join("é", sort( var.a))'),
        ("toset(tolist(toset(var.a)))", "toset(var.a)"),
        ("toset(tolist(var.a[*].b))", "toset(var.a[*].b)"),
        ("sort(tolist(var.a ? var.b : var.c))", "sort(var.a ? var.b : var.c)"),
        ("sort(tolist( # kept\n    var.a\n  ))", "sort( # kept\n    var.a\n  )"),
    ]:
        with subtests.test(before):
            assert _fixed(_locals(before)) == _locals(after)


def test_keeps_conversions_that_matter(subtests: pytest.Subtests) -> None:
    for expression in [
        "sort(toset(var.a))",
        "tolist(toset(var.a))",
        "tolist(tolist(var.a))",
        "length(toset(var.a))",
        "toset(var.a)",
        "toset(distinct(var.a))",
        "toset(concat(tolist(var.a), var.b))",
        "sort(tolist(var.a)[0])",
        "sort(tolist([8080, true]))",
        'toset(tolist([[""], toset([])]))',
        "sort(concat(tolist(var.a), var.b))",
        "setunion(var.a ? toset(var.b) : var.c, var.d)",
        "var.a ? setsubtract(var.b, var.c) : toset(var.b)",
        "setunion([for a in var.a : toset(a)]...)",
        "setunion(tolist(var.a)...)",
        "setunion(tolist(var.a...), var.b)",
        "provider::acme::sort(tolist(var.a))",
        "{ sort = tolist(var.a) }",
        '"sort(tolist(var.a))"',
        "<<-EOT\n    sort(tolist(var.a))\n  EOT",
        "var.a # sort(tolist(var.a))",
    ]:
        with subtests.test(expression):
            assert _lines(_locals(expression)) == []
            assert _fixed(_locals(expression)) == _locals(expression)


def test_skips_guards_and_other_files() -> None:
    guard = (
        'variable "names" {\n'
        "  type = set(string)\n"
        "  validation {\n"
        "    condition     = length(setunion(toset(var.names), [])) > 0\n"
        '    error_message = "Name one."\n'
        "  }\n"
        "}\n"
    )
    assert _lines(guard) == []
    assert _lines(guard.replace("validation {", "unrelated {")) == [4]
    assert _lines(_locals("sort(tolist(var.a))"), Path("main.tfvars")) == []


def test_keeps_windows_line_endings() -> None:
    source = _locals("setunion(\n    toset(var.a),\n    var.b,\n  )").replace("\n", "\r\n")
    assert _fixed(source) == source.replace("toset(var.a)", "var.a")


def test_ignores_incomplete_source() -> None:
    assert _lines("locals {\n  value = sort(tolist(var.a\n}\n") == []


def test_fix_respects_suppression() -> None:
    source = "locals {\n  value = sort(tolist(var.a)) # sarj-noqa: SARJ296 -- Keep the explicit list.\n}\n"
    assert _fixed(source) == source
