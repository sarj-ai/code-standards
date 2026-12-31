import itertools
from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.autofix import fix_source
from sarj_iac_lint.rule_base import AutofixPolicy
from sarj_iac_lint.rules.no_cloud_armor_capture_group import NoCloudArmorCaptureGroup


_RULE = NoCloudArmorCaptureGroup.id


def _policy(expression: str, kind: str = "google_compute_security_policy") -> str:
    return (
        f'resource "{kind}" "edge" {{\n'
        "  rule {\n"
        "    match {\n"
        "      expr {\n"
        f"        expression = {expression}\n"
        "      }\n"
        "    }\n"
        "  }\n"
        "}\n"
    )


def _lines(source: str, path: Path = Path("main.tf")) -> list[int]:
    return [finding.line for finding in NoCloudArmorCaptureGroup().check(path, source)]


def test_documented_examples() -> None:
    verify_native_rule(NoCloudArmorCaptureGroup, analyze)
    assert NoCloudArmorCaptureGroup.documentation is not None
    assert NoCloudArmorCaptureGroup.documentation.autofix is AutofixPolicy.SAFE


def test_reports_capturing_group(subtests: pytest.Subtests) -> None:
    for case, expression in [
        ("capture", "\"request.path.matches('^/api/public/(traces|observations)')\""),
        ("named", "\"request.path.matches('^/(?P<name>a|b)')\""),
        ("double-quoted", '"has(request.headers[\'x\']) && request.path.matches(\\"/(a|b)\\")"'),
        ("interpolated", "\"request.path.matches('^/${var.prefix}/(a|b)')\""),
        ("heredoc", "<<-EOT\n          request.path.matches('/(a|b)')\n        EOT"),
        ("escaped-interpolation", "\"request.path.matches('$${(a|b)}')\""),
        ("escaped-directive", "\"request.path.matches('%%{(a|b)}')\""),
        ("escaped-beside-interpolation", "\"request.path.matches('$${(a|b)}/${var.prefix}')\""),
        ("escaped-in-heredoc", "<<-EOT\n          request.path.matches('$${(a|b)}')\n        EOT"),
        ("literal-between-directives", "\"request.path.matches('%{if var.api}(a|b)%{endif}')\""),
        ("literal-group-around-call", '"request.path.matches(\'(${join("|", var.paths)})\')"'),
        ("quote-inside-interpolation", '"request.path.matches(\'^/${replace(var.prefix, "\'", "")}/(a|b)\')"'),
        ("whole-call-inside-interpolation", '"${var.api ? "request.path.matches(\'/(a|b)\')" : "true"}"'),
    ]:
        with subtests.test(case):
            assert _lines(_policy(expression)) == [5]


def test_accepts_non_capturing_patterns(subtests: pytest.Subtests) -> None:
    for case, expression in [
        ("non-capturing", "\"request.path.matches('.*\\\\\\\\.(?:php|asp)$')\""),
        ("class", "\"request.path.matches('^/[(]x[)]')\""),
        ("escaped", "\"request.path.matches('^/\\\\\\\\(x\\\\\\\\)')\""),
        ("cel-parentheses", "\"(request.method == 'GET') && request.path.startsWith('/a')\""),
        ("interpolated-call", '"!request.path.matches(\'${join("|", local.paths)}\')"'),
        ("two-calls", '"request.path.matches(\'^/(?:${join("|", var.a)}|${lower(var.b)})$\')"'),
        ("directive-call", '"request.path.matches(\'%{if contains(var.paths, "/")}/%{endif}\')"'),
        ("heredoc-call", "<<-EOT\n          request.path.matches('${join(\"|\", local.paths)}')\n        EOT"),
    ]:
        with subtests.test(case):
            assert _lines(_policy(expression)) == []


def test_message_shows_the_interpolated_pattern_as_written() -> None:
    source = _policy("\"request.path.matches('^/${lower(var.a)}/(b|${var.c})')\"")

    [finding] = NoCloudArmorCaptureGroup().check(Path("main.tf"), source)

    assert "matches('^/${lower(var.a)}/(b|${var.c})')" in finding.message


def test_checks_rule_resources_and_ignores_other_resources() -> None:
    expression = "\"request.path.matches('/(a|b)')\""
    assert _lines(_policy(expression, "google_compute_security_policy_rule")) == [5]
    assert _lines(_policy(expression, "google_compute_region_security_policy")) == [5]
    assert _lines(_policy(expression, "google_compute_firewall_policy_rule")) == []


@pytest.mark.parametrize(
    ("expression", "expected"),
    [
        pytest.param(
            "\"request.path.matches('^/api/(traces|observations)/')\"",
            "\"request.path.matches('^/api/(?:traces|observations)/')\"",
            id="simple-capture",
        ),
        pytest.param(
            "\"request.path.matches('^/((a|b)|c)$')\"",
            "\"request.path.matches('^/(?:(?:a|b)|c)$')\"",
            id="nested-capture",
        ),
        pytest.param(
            "\"request.path.matches('^/(?P<name>a|b)')\"",
            "\"request.path.matches('^/(?:a|b)')\"",
            id="named-python-style",
        ),
        pytest.param(
            "\"request.path.matches('^/(?<name>a|b)')\"",
            "\"request.path.matches('^/(?:a|b)')\"",
            id="named-angle-style",
        ),
        pytest.param(
            '"has(request.headers[\'x\']) && request.path.matches(\\"/(a|b)\\")"',
            '"has(request.headers[\'x\']) && request.path.matches(\\"/(?:a|b)\\")"',
            id="double-quoted-cel",
        ),
        pytest.param(
            "\"request.path.matches('(?i)^/[(]x[)]/\\\\\\\\(y\\\\\\\\)/(?:ok)/[[:alpha:]]+/(a|b)/(?P<id>[0-9]+)$')\"",
            "\"request.path.matches('(?i)^/[(]x[)]/\\\\\\\\(y\\\\\\\\)/(?:ok)/[[:alpha:]]+/(?:a|b)/(?:[0-9]+)$')\"",
            id="mixed-groups-classes-and-escapes",
        ),
        pytest.param(
            "\"request.path.matches('/(a|b)') || request.path.matches('/(?P<x>c|d)')\"",
            "\"request.path.matches('/(?:a|b)') || request.path.matches('/(?:c|d)')\"",
            id="multiple-matches-in-one-expression",
        ),
        pytest.param(
            "<<-EOT\n          request.path.matches('/(a|b)') &&\n          request.path.matches('/(?<id>c|d)')\n        EOT",
            "<<-EOT\n          request.path.matches('/(?:a|b)') &&\n          request.path.matches('/(?:c|d)')\n        EOT",
            id="indented-heredoc-multiline",
        ),
        pytest.param(
            "<<EOT\nrequest.path.matches('/(a|b)')\nEOT",
            "<<EOT\nrequest.path.matches('/(?:a|b)')\nEOT",
            id="plain-heredoc",
        ),
        pytest.param(
            "\"request.path.matches('/(a|b)')\" # keep comment",
            "\"request.path.matches('/(?:a|b)')\" # keep comment",
            id="preserves-inline-comment",
        ),
    ],
)
def test_fix_rewrites_capturing_groups_safely(expression: str, expected: str) -> None:
    path = Path("main.tf")
    source = _policy(expression)
    assert _lines(source, path)

    fixed = fix_source(path, source, rule_ids=[_RULE])

    assert fixed == _policy(expected)
    assert _lines(fixed, path) == []
    assert fix_source(path, fixed, rule_ids=[_RULE]) == fixed


@pytest.mark.parametrize(
    "kind",
    [
        "google_compute_security_policy",
        "google_compute_security_policy_rule",
        "google_compute_region_security_policy",
        "google_compute_region_security_policy_rule",
    ],
)
def test_fix_supports_all_policy_resource_types(kind: str) -> None:
    path = Path("main.tf")
    source = _policy("\"request.path.matches('/(a|b)')\"", kind)
    fixed = fix_source(path, source, rule_ids=[_RULE])
    assert fixed == _policy("\"request.path.matches('/(?:a|b)')\"", kind)
    assert _lines(fixed, path) == []
    assert fix_source(path, fixed, rule_ids=[_RULE]) == fixed


def test_fix_handles_multiple_findings_mixed_with_suppressed_and_bailed_out() -> None:
    path = Path("main.tf")
    source = (
        'resource "google_compute_security_policy" "edge" {\n'
        "  rule {\n"
        "    match {\n"
        "      expr {\n"
        "        expression = \"request.path.matches('/(a|b)')\"\n"
        "      }\n"
        "    }\n"
        "  }\n"
        "  rule {\n"
        "    match {\n"
        "      expr {\n"
        "        expression = \"request.path.matches('/(c|d)')\" # sarj-noqa: SARJ238 -- reviewed\n"
        "      }\n"
        "    }\n"
        "  }\n"
        "  rule {\n"
        "    match {\n"
        "      expr {\n"
        "        expression = \"request.path.matches('/(e)\\\\\\\\1')\"\n"
        "      }\n"
        "    }\n"
        "  }\n"
        "  rule {\n"
        "    match {\n"
        "      expr {\n"
        "        expression = \"request.path.matches('/(?P<tag>f|g)')\"\n"
        "      }\n"
        "    }\n"
        "  }\n"
        "}\n"
    )
    expected = source.replace("'/(a|b)'", "'/(?:a|b)'").replace("'/(?P<tag>f|g)'", "'/(?:f|g)'")

    fixed = fix_source(path, source, rule_ids=[_RULE])

    assert fixed == expected
    assert _lines(fixed, path) == [12, 19]
    assert fix_source(path, fixed, rule_ids=[_RULE]) == fixed


@pytest.mark.parametrize(
    ("separator", "ending"),
    list(itertools.product(["\u2028", "\u2029", "\x85", "\f"], ["\n", "\r\n"])),
)
def test_fix_preserves_crlf_and_unicode_physical_line_separators(separator: str, ending: str) -> None:
    path = Path("main.tf")
    source = ending.join(
        (
            "locals {",
            "  banner = <<EOF",
            f"before{separator}after",
            "EOF",
            "}",
            'resource "google_compute_security_policy" "edge" {',
            "  rule {",
            "    match {",
            "      expr {",
            "        expression = <<-EOT",
            "          request.path.matches('/(a|b)')",
            "        EOT",
            "      }",
            "    }",
            "  }",
            "}",
            "",
        )
    )
    expected = source.replace("'/(a|b)'", "'/(?:a|b)'")

    fixed = fix_source(path, source, rule_ids=[_RULE])

    assert fixed == expected
    assert _lines(fixed, path) == []
    assert fix_source(path, fixed, rule_ids=[_RULE]) == fixed


def test_fix_bails_out_on_tf_json() -> None:
    path = Path("main.tf.json")
    source = (
        '{"resource":{"google_compute_security_policy":{"edge":{"rule":[{"match":{"expr":'
        '{"expression":"request.path.matches(\'/(a|b)\')"}}}]}}}}\n'
    )
    assert _lines(source, path) == [1]
    assert fix_source(path, source, rule_ids=[_RULE]) == source


@pytest.mark.parametrize(
    "expression",
    [
        pytest.param("\"request.path.matches('^/${var.prefix}/(a|b)')\"", id="hcl-interpolation"),
        pytest.param("\"request.path.matches('^/%{if var.flag}x%{endif}/(a|b)')\"", id="hcl-directive"),
        pytest.param(
            "<<-EOT\n          request.path.matches('^/${var.prefix}/(a|b)')\n        EOT", id="heredoc-interpolation"
        ),
        pytest.param(
            "<<-EOT\n          request.path.matches('^/%{if var.flag}x%{endif}/(a|b)')\n        EOT",
            id="heredoc-directive",
        ),
        pytest.param("format(\"request.path.matches('^/%s/(a|b)')\", var.prefix)", id="non-literal-call"),
        pytest.param("(\"request.path.matches('/(a|b)')\")", id="parenthesized-expression"),
        pytest.param("\"request.path.matches('/(a|b)\\\\\\\\1')\"", id="re2-numeric-backreference"),
        pytest.param("\"request.path.matches('/(a|b)\\\\1')\"", id="cel-numeric-escape"),
        pytest.param("\"request.path.matches('/(a|b')\"", id="unbalanced-open-paren"),
        pytest.param("\"request.path.matches('/(a|b))')\"", id="unbalanced-close-paren"),
        pytest.param("\"request.path.matches('/(a|b)[a-z')\"", id="unbalanced-open-bracket"),
        pytest.param("\"request.path.matches('/](a|b)')\"", id="unbalanced-close-bracket"),
        pytest.param("\"request.path.matches('/\\\\\\\\Q(a|b)\\\\\\\\E')\"", id="re2-literal-quote"),
        pytest.param("\"request.path.matches('/(?P<uncloseda|b)')\"", id="unclosed-named-group"),
        pytest.param("\"request.path.matches('/(?P<>a|b)')\"", id="empty-named-group"),
        pytest.param("\"request.path.matches('/(?<=pre)(a|b)')\"", id="lookbehind-group"),
        pytest.param("\"request.path.matches('/(?P<x>a)(?P=x)')\"", id="named-backreference"),
        pytest.param("\"request.path.matches('/\\u0028a|b)')\"", id="hcl-unicode-escape-short"),
        pytest.param("\"request.path.matches('/\\U00000028a|b)')\"", id="hcl-unicode-escape-long"),
        pytest.param("\"request.path.matches('/(a|b)\\\\u0028c)')\"", id="cel-unicode-escape"),
        pytest.param("\"request.path.matches('/\\\\(a|b\\\\)')\"", id="ambiguous-cel-backslash-paren"),
        pytest.param("\"request.headers['x'] == \\\".matches('/(a|b)')\\\"\"", id="matches-inside-cel-string"),
    ],
)
def test_fix_bails_out_on_unsafe_or_ambiguous_patterns(expression: str) -> None:
    path = Path("main.tf")
    source = _policy(expression)
    assert _lines(source, path) == [5]
    assert fix_source(path, source, rule_ids=[_RULE]) == source


def test_fix_respects_suppression_selection_and_clean_input() -> None:
    path = Path("main.tf")
    source = _policy("\"request.path.matches('/(a|b)')\"")
    suppressed = _policy("\"request.path.matches('/(a|b)')\" # sarj-noqa: SARJ238 -- intentional")
    clean = _policy("\"request.path.matches('/(?:a|b)')\"")

    assert fix_source(path, suppressed, rule_ids=[_RULE]) == suppressed
    assert fix_source(path, source, rule_ids=[]) == source
    assert fix_source(path, clean, rule_ids=[_RULE]) == clean
