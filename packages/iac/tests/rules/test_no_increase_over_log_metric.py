from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.rules.no_increase_over_log_metric import NoIncreaseOverLogMetric


def _policy(query: str) -> str:
    return (
        'resource "google_monitoring_alert_policy" "a" {\n  conditions {\n'
        f"    condition_prometheus_query_language {{\n      query = {query}\n    }}\n  }}\n}}\n"
    )


def _lines(source: str, path: str = "main.tf") -> list[int]:
    return [finding.line for finding in NoIncreaseOverLogMetric().check(Path(path), source)]


def test_documented_examples() -> None:
    verify_native_rule(NoIncreaseOverLogMetric, analyze)


def test_reports_interpolated_metric_name() -> None:
    query = '"sum(increase({\\"logging.googleapis.com/user/${google_logging_metric.m.name}\\"}[5m])) > 0"'
    assert _lines(_policy(query)) == [4]


def test_reports_one_finding_per_query_in_a_heredoc() -> None:
    query = (
        '<<-EOT\n        sum(increase({"logging.googleapis.com/user/a"}[5m]))\n'
        '        / sum(increase({"logging.googleapis.com/user/b"}[5m]))\n      EOT'
    )
    assert _lines(_policy(query)) == [4]


def test_reports_metric_reached_through_a_local() -> None:
    source = 'locals {\n  selector = "{\\"logging.googleapis.com/user/calls\\"}"\n}\n' + _policy(
        '"sum(increase(${local.selector}[30m])) < 1"'
    )
    assert _lines(source) == [7]


@pytest.mark.parametrize(
    "query",
    [
        pytest.param('"sum(sum_over_time({\\"logging.googleapis.com/user/m\\"}[5m])) > 0"', id="sum-over-time"),
        pytest.param('"sum(increase(livekit_calls_total{job=\\"agent\\"}[10m])) > 0"', id="native-counter"),
        pytest.param(
            '"sum(increase(calls_total[5m])) and sum(sum_over_time({\\"logging.googleapis.com/user/m\\"}[5m]))"',
            id="user-metric-outside-increase",
        ),
        pytest.param('"sum(increase(${local.unknown}[5m]))"', id="unresolved-local"),
    ],
)
def test_accepts_other_queries(query: str) -> None:
    assert _lines(_policy(query)) == []


def test_ignores_other_resources_and_files() -> None:
    other = 'resource "other_thing" "a" {\n  query = "increase({\\"logging.googleapis.com/user/m\\"}[5m])"\n}\n'
    assert _lines(other) == []
    assert _lines(_policy('"increase({\\"logging.googleapis.com/user/m\\"}[5m])"'), "main.tfvars") == []
    assert _lines('resource "google_monitoring_alert_policy" "a" {\n  query = "increase(') == []


def test_ignores_monitoring_query_language_and_reports_for_each_policies() -> None:
    mql = (
        'resource "google_monitoring_alert_policy" "a" {\n  conditions {\n    condition_monitoring_query_language {\n'
        '      query = "fetch x | increase(logging.googleapis.com/user/m)"\n    }\n  }\n}\n'
    )
    assert _lines(mql) == []
    each = _policy('"sum(increase({\\"logging.googleapis.com/user/${each.key}\\"}[5m]))"').replace(
        '"a" {\n', '"a" {\n  for_each = var.names\n'
    )
    assert _lines(each) == [5]


def test_nested_parentheses_and_spacing() -> None:
    assert _lines(_policy('"sum(increase (rate({\\"logging.googleapis.com/user/m\\"}[1m])[5m:]))"')) == [4]


def _alert(query: str, wrapper: str = "condition_prometheus_query_language") -> str:
    return (
        'resource "google_monitoring_alert_policy" "errors" {\n  conditions {\n'
        f"    {wrapper} {{\n      query = {query}\n    }}\n  }}\n}}\n"
    )


def test_reports_promql_spelling_of_log_metric() -> None:
    assert _lines(_alert('"increase(logging_googleapis_com:user_errs[5m]) > 0"')) == [4]


def test_reports_dynamic_condition_block() -> None:
    source = (
        'resource "google_monitoring_alert_policy" "errors" {\n  conditions {\n'
        '    dynamic "condition_prometheus_query_language" {\n      for_each = var.queries\n      content {\n'
        '        query = "increase(logging_googleapis_com:user_errs[5m]) > 0"\n      }\n    }\n  }\n}\n'
    )
    assert _lines(source) == [6]


def test_accepts_promql_spelling_without_increase() -> None:
    assert _lines(_alert('"sum_over_time(logging_googleapis_com:user_errs[5m]) > 0"')) == []
