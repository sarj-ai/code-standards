from pathlib import Path

import pytest

from sarj_iac_lint.autofix import fix_source
from sarj_iac_lint.rules.no_validation_of_new_log_metric import NoValidationOfNewLogMetric


_METRIC = "${google_logging_metric.errors.name}"
_QUERY = f'"sum(sum_over_time({{\\"logging.googleapis.com/user/{_METRIC}\\"}}[5m])) > 3"'
_ALERT = "google_monitoring_alert_policy"
_OTHER_READER_OF_THE_METRIC = '\noutput "metric" {\n  value = google_logging_metric.errors.name\n}\n'


def _source(query: str = _QUERY, rest: str = "", *, kind: str = _ALERT, opening: str = "", locals_: str = "") -> str:
    return (
        f'{locals_}resource "{kind}" "errors" {{\n  conditions {{\n'
        f"    {opening or 'condition_prometheus_query_language {'}\n"
        f'      query    = {query}\n      duration = "300s"\n{rest}    }}\n  }}\n}}\n'
    )


def _count(source: str, path: str = "main.tf") -> int:
    return len(NoValidationOfNewLogMetric().check(Path(path), source))


def _fix(source: str) -> str:
    return fix_source(Path("main.tf"), source, rule_ids=[NoValidationOfNewLogMetric.id])


def test_reports_a_condition_that_still_validates_its_metric(subtests: pytest.Subtests) -> None:
    for name, source in {
        "not set": _source(),
        "literal false": _source(rest="      disable_metric_validation = false\n"),
        "null": _source(rest="      disable_metric_validation = null\n"),
        "commented out": _source(rest="      # disable_metric_validation = true\n"),
        "looped metric": _source(_QUERY.replace("errors.name", "errors[each.key].name")),
        "PromQL spelling": _source(f'"increase(logging_googleapis_com:user_{_METRIC}[5m]) > 3"'),
        "heredoc": _source(f'<<-EOT\n        sum({{"logging.googleapis.com/user/{_METRIC}"}})\n      EOT'),
        "local in the same file": _source('"${local.rate} > 3"', locals_=f"locals {{\n  rate = {_QUERY}\n}}\n\n"),
        "query is a local": _source("local.query", locals_=f"locals {{\n  query = {_QUERY}\n}}\n\n"),
        "key of a local map": _source(
            '"${local.queries[each.key]} > 3"',
            locals_=f"locals {{\n  rate    = {_QUERY}\n  queries = {{ all = local.rate }}\n}}\n\n",
        ),
    }.items():
        with subtests.test(name=name):
            assert _count(source) == 1


def test_leaves_other_conditions_alone(subtests: pytest.Subtests) -> None:
    for name, source in {
        "set": _source(rest="      disable_metric_validation = true\n"),
        "decided by an input": _source(rest="      disable_metric_validation = var.new_environment\n"),
        "metric of the provider": _source('"sum(run_googleapis_com:request_count) > 3"'),
        "metric named as text": _source('"sum({\\"logging.googleapis.com/user/errors\\"}) > 3"'),
        "output with a similar name": _source('"sum({\\"${module.google_logging_metric.name}\\"}) > 3"'),
        "threshold condition": _source(opening="condition_threshold {"),
        "locals without a log metric": _source(
            "local.query", locals_='locals {\n  query = "${local.other} > 3"\n  other = local.query\n}\n\n'
        ),
        "other resource": _source(kind="example_alert_policy"),
    }.items():
        with subtests.test(name=name):
            assert _count(f"{source}{_OTHER_READER_OF_THE_METRIC}") == 0


def test_reads_dynamic_blocks() -> None:
    source = (
        f'resource "{_ALERT}" "errors" {{\n  dynamic "conditions" {{\n    for_each = var.limits\n    content {{\n'
        '      dynamic "condition_prometheus_query_language" {\n        for_each = [1]\n        content {\n'
        f"          query = {_QUERY}\n        }}\n      }}\n    }}\n  }}\n}}\n"
    )

    assert _count(source) == 1
    assert _fix(source) == source.replace(
        f"          query = {_QUERY}\n",
        f"          query = {_QUERY}\n          disable_metric_validation = true\n",
    )


def test_ignores_other_files_and_broken_source() -> None:
    assert _count(_source(), "main.tf.json") == 0
    assert _count(f"{_source()}}}") == 0


def test_fix_adds_the_line_or_replaces_the_literal(subtests: pytest.Subtests) -> None:
    fixed = _source(rest="      disable_metric_validation = true\n")
    for name, source, expected in [
        ("added", _source(), fixed),
        ("replaced", _source(rest="      disable_metric_validation = false\n"), fixed),
        ("Windows line ends", _source().replace("\n", "\r\n"), fixed.replace("\n", "\r\n")),
        ("already set", fixed, fixed),
    ]:
        with subtests.test(name=name):
            assert _fix(source) == expected
            assert _fix(expected) == expected


def test_fix_keeps_a_block_whose_closing_line_holds_more() -> None:
    source = _source().replace("    }\n  }\n}\n", "    } }\n}\n")

    assert _count(source) == 1
    assert _fix(source) == source


def test_fix_keeps_a_literal_with_a_comment() -> None:
    source = _source(rest="      disable_metric_validation = false # Catches renamed metrics\n")

    assert _count(source) == 1
    assert _fix(source) == source


def _loop(policies: str, *, flag: str = "false") -> str:
    return _source(
        "each.value.expression",
        rest=f"      disable_metric_validation = {flag}\n",
        locals_=f"locals {{\n  errors = {_QUERY}\n  policies = {policies}\n}}\n",
    ).replace("  conditions {", "  for_each = local.policies\n  conditions {")


def test_reports_a_log_query_in_a_loop_without_changing_other_alerts(subtests: pytest.Subtests) -> None:
    policies = '{ latency = { expression = "up" }, failures = { expression = local.errors } }'
    for collection in (policies, f"merge(var.defaults, {policies})"):
        with subtests.test(collection=collection):
            source = _loop(collection)
            assert _count(source) == 1
            assert _fix(source) == source
            assert _count(_loop(collection, flag="each.value.validate_later")) == 0


def test_ignores_unrelated_or_overridden_loop_values(subtests: pytest.Subtests) -> None:
    for name, collection in {
        "other field": '{ failures = { title = local.errors, expression = "up" } }',
        "overridden": 'merge({ a = { expression = local.errors } }, { a = { expression = "up" } })',
        "unknown override": "merge({ a = { expression = local.errors } }, var.overrides)",
        "indexed override": 'merge({ a = { expression = local.errors } }, { for app in var.apps : "app_${app}" => { a = { expression = "up" } } }["app_main"])',
        "module output": "{ a = { expression = module.alerts[0].google_logging_metric.name } }",
        "other local": "{ a = { expression = local.errors-total } }",
        "literal text": '{ a = { expression = "local.errors" } }',
        "other source": "var.policies",
    }.items():
        with subtests.test(name=name):
            assert _count(_loop(collection)) == 0


def test_a_computed_key_can_only_hide_entries_with_its_prefix() -> None:
    generated = '{ for app in var.apps : "app_${app}" => { expression = "up" } }'
    collection = f"merge({{ failures = {{ expression = local.errors }} }}, {generated})"
    assert _count(_loop(collection)) == 1
    assert _count(_loop(collection.replace("failures =", "app_failures ="))) == 0


def test_does_not_confuse_a_dynamic_iterator_with_the_resource_loop() -> None:
    source = _loop("{ failed = { expression = local.errors } }")
    dynamic = source.replace(
        "  conditions {", '  dynamic "conditions" {\n    iterator = each\n    for_each = var.other\n    content {'
    )
    assert _count(f"{dynamic}}}\n") == 0
