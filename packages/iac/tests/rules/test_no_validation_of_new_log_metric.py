from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_iac_lint.__main__ import analyze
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


def test_documented_examples() -> None:
    verify_native_rule(NoValidationOfNewLogMetric, analyze)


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
