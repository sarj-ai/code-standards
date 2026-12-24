from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.rules.no_retest_on_long_promql_lookback import NoRetestOnLongPromqlLookback


def _policy(query: str, settings: str, *, header: str = "") -> str:
    return (
        f'resource "google_monitoring_alert_policy" "a" {{\n{header}  conditions {{\n'
        f"    condition_prometheus_query_language {{\n      query = {query}\n{settings}    }}\n  }}\n}}\n"
    )


def _lines(source: str) -> list[int]:
    return [finding.line for finding in NoRetestOnLongPromqlLookback().check(Path("alerts.tf"), source)]


def test_documented_examples() -> None:
    verify_native_rule(NoRetestOnLongPromqlLookback, analyze)


def test_reports_lookback_taken_from_the_for_each_local() -> None:
    source = (
        'locals {\n  freshness = {\n    hourly = {\n      lookback = "3h"\n    }\n'
        '    retry = {\n      lookback = "28h"\n    }\n  }\n}\n'
    ) + _policy(
        '"absent_over_time({\\"logging.googleapis.com/user/canary\\"}[${each.value.lookback}]) == 1"',
        '      duration            = "7200s"\n      evaluation_interval = "300s"\n',
        header="  for_each = local.freshness\n",
    )
    assert _lines(source) == [14]


def test_reports_a_fast_evaluation_interval() -> None:
    source = _policy('"predict_linear(disk_used_ratio[7d], 14 * 86400) > 0.9"', '      evaluation_interval = "60s"\n')
    assert _lines(source) == [3]


@pytest.mark.parametrize(
    ("query", "settings"),
    [
        pytest.param(
            '"absent_over_time(osconfig_googleapis_com:patch_job_instance_state[8d])"',
            '      duration            = "0s"\n      evaluation_interval = "3600s"\n',
            id="zero-duration",
        ),
        pytest.param('"absent_over_time(up[24h])"', '      duration            = "21600s"\n', id="within-25-hours"),
        pytest.param(
            '"predict_linear(disk_used_ratio[7d], 1) > 0.9"',
            "      duration            = each.value.duration\n",
            id="unresolved-duration",
        ),
        pytest.param('"absent_over_time(up[${var.lookback}])"', '      duration = "600s"\n', id="unresolved-range"),
    ],
)
def test_accepts_conditions_cloud_monitoring_allows(query: str, settings: str) -> None:
    assert _lines(_policy(query, settings)) == []


def _alert_map(forecast: str, *, interval: str = '"60s"') -> str:
    return (
        'locals {\n  volume = "disk_utilization{pvc=\\"data\\"}"\n  disk_alerts = {\n'
        '    Floor = {\n      query    = "min_over_time(${local.volume}[1h]) > 0.75"\n      duration = "600s"\n    }\n'
        f"    Forecast = {{\n{forecast}    }}\n  }}\n}}\n"
    ) + _policy(
        "each.value.query",
        f"      duration            = each.value.duration\n      evaluation_interval = {interval}\n",
        header="  for_each = local.disk_alerts\n",
    )


_FORECAST = '      query    = "predict_linear(${local.volume}[7d], 14 * 86400) > 0.9"\n'


@pytest.mark.parametrize(
    ("forecast", "interval"),
    [
        pytest.param(f'{_FORECAST}      duration = "3600s"\n', '"60s"', id="retest-and-fast-interval"),
        pytest.param(f"{_FORECAST}      duration = null\n", '"60s"', id="fast-interval"),
        pytest.param(f'{_FORECAST}      duration = "1h"\n', '"300s"', id="retest"),
        pytest.param(
            f'      duration = "3600s"\n{_FORECAST}',
            'strcontains(each.value.query, "[7d]") ? "300s" : "60s"',
            id="unknown-interval-keeps-retest",
        ),
        pytest.param(
            '      query    = "predict_linear(${local.volume}[1w], 1) > 0.9"\n      duration = null\n',
            '"60s"',
            id="week-unit",
        ),
    ],
)
def test_reports_the_member_that_a_for_each_condition_reads(forecast: str, interval: str) -> None:
    source = _alert_map(forecast, interval=interval)
    assert _lines(source) == [source.count("\n", 0, source.index("condition_prometheus")) + 1]


@pytest.mark.parametrize(
    ("forecast", "interval"),
    [
        pytest.param(f"{_FORECAST}      duration = null\n", '"300s"', id="null-retest"),
        pytest.param(f'{_FORECAST}      duration = "0s"\n', '"600s"', id="zero-retest"),
        pytest.param(
            f"{_FORECAST}      duration = null\n",
            'strcontains(each.value.query, "[7d]") ? "300s" : "60s"',
            id="unknown-interval",
        ),
        pytest.param(
            '      query    = "predict_linear(${local.volume}[25h], 1) > 0.9"\n      duration = "3600s"\n',
            '"60s"',
            id="exactly-25-hours",
        ),
        pytest.param(
            '      query    = "max(${local.volume}) > 0.9"\n      note     = "[7d]"\n      duration = "3600s"\n',
            '"60s"',
            id="range-in-unrelated-field",
        ),
        pytest.param(f"{_FORECAST}      duration = var.retest\n", '"300s"', id="unresolved-retest"),
    ],
)
def test_accepts_for_each_members_cloud_monitoring_allows(forecast: str, interval: str) -> None:
    assert _lines(_alert_map(forecast, interval=interval)) == []


def test_does_not_bind_members_of_an_unresolved_collection() -> None:
    source = _alert_map(f'{_FORECAST}      duration = "3600s"\n').replace(
        "for_each = local.disk_alerts", "for_each = merge(local.disk_alerts, var.extra)"
    )
    assert _lines(source) == []


def _messages(source: str) -> list[str]:
    return [finding.message for finding in NoRetestOnLongPromqlLookback().check(Path("alerts.tf"), source)]


@pytest.mark.parametrize(
    ("lookback", "too_fast", "allowed"),
    [
        ("26h", 60, 300),
        ("191h", 240, 300),
        ("8d", 300, 3600),
        ("9d", 300, 3600),
        ("15d", 1800, 3600),
        ("16d", 3600, 7200),
        ("30d", 3600, 7200),
        ("90d", 7200, 21_600),
        ("1y", 21_600, 43_200),
        ("20h] offset [6h", 60, 300),
    ],
)
def test_each_lookback_has_its_own_minimum_interval(lookback: str, too_fast: int, allowed: int) -> None:
    query = f'"avg_over_time(up[{lookback}]) < 1"'.replace("offset [6h]", "offset 6h")
    assert _messages(_policy(query, f'      evaluation_interval = "{allowed}s"\n')) == []
    [message] = _messages(_policy(query, f'      evaluation_interval = "{too_fast}s"\n'))
    assert message.endswith(f"use {allowed}s or more")


_RETEST = '      duration = "3600s"\n'
_LONG_QUERY = 'locals {\n  long_query = "rate(up[7d]) > 0"\n}\n'


def test_reports_a_retest_window_on_a_long_lookback(subtests: pytest.Subtests) -> None:
    for case, query in [
        ("offset-without-range", '"up offset 26h == 0"'),
        ("heredoc", '<<-EOT\n        # seven days\n        rate(up{a="b"}[7d]) > 0\n      EOT'),
        ("conditional-query", 'var.long ? "rate(up[7d])" : "rate(up[1h])"'),
        ("unresolved-label", '"rate(up{a=\\"${join("|", var.names)}\\"}[7d]) > 0"'),
        ("hash-in-a-label", '"rate(up{a=\\"# b\\"}[7d]) > 0"'),
        ("hash-in-a-template", '"up{a=\\"${replace(var.x, "#", "")}\\"} > avg_over_time(up[7d])"'),
        ("offset-after-a-timestamp", '"rate(up[20h] @ end() offset 6h)"'),
        ("chained-conditional", 'var.a ? "up" : var.b ? "rate(up[7d])" : "up"'),
        ("query-in-a-local", "local.long_query"),
        ("nested-template", '"sum(${"rate(up[${"7d"}])"})"'),
    ]:
        with subtests.test(case):
            [message] = _messages(_LONG_QUERY + _policy(query, _RETEST))
            assert "non-zero duration" in message


def test_accepts_text_that_is_no_long_lookback(subtests: pytest.Subtests) -> None:
    for case, query in [
        ("double-quoted-label", '"up{a=\\"[7d]\\"} == 0"'),
        ("single-quoted-label", "\"up{a='offset 7d'} == 0\""),
        ("comment", "<<-EOT\n        # was rate(up[7d])\n        rate(up[1h]) > 0\n      EOT"),
        ("trailing-comment", '"rate(up[1h]) > 0 # was [7d]"'),
        ("range-in-a-test", 'strcontains(var.name, "[7d]") ? "rate(up[1h])" : "up"'),
        ("range-in-a-template", '"rate(up{a=\\"${lookup(var.m, "x", "offset 7d")}\\"}[1h])"'),
        ("quote-in-a-template", '"up{a=\'${replace(var.x, "\'", "")}\', b=\'offset 7d\'}"'),
        ("template-comment", '"up > ${ /* offset 7d */ var.x }"'),
        ("offset-within-25-hours", '"rate(up[12h] offset 13h)"'),
        ("offset-into-the-future", '"rate(up[26h] offset -2h)"'),
        ("label-named-offset", '"sum by (offset) (up) > 1"'),
    ]:
        with subtests.test(case):
            assert _messages(_policy(query, _RETEST)) == []


@pytest.mark.parametrize(
    "selector",
    [
        '{\\"logging.googleapis.com/user/canary\\", job=\\"a\\"}',
        '{__name__=\\"logging.googleapis.com/user/canary\\"}',
        "logging_googleapis_com:user_canary",
        'logging_googleapis_com:user_canary{job=\\"a\\"}',
        "logging_googleapis_com:user_${google_logging_metric.canary.name}",
    ],
)
def test_reports_a_log_metric_only_beyond_25_hours(selector: str) -> None:
    slow = '      evaluation_interval = "300s"\n'
    [message] = _messages(_policy(f'"absent_over_time({selector}[28h]) == 1"', slow))
    assert "log-based metric" in message
    assert _messages(_policy(f'"absent_over_time({selector}[25h]) == 1"', slow)) == []
    assert _messages(_policy(f'"count_over_time({selector}[1h]) > avg_over_time(up[7d])"', slow)) == []


def test_reads_a_metric_that_is_empty_while_a_switch_is_off() -> None:
    source = (
        'locals {\n  rows = var.enabled ? "logging_googleapis_com:user_${google_logging_metric.done[0].name}'
        '{job_name=${jsonencode(local.job)}}" : ""\n  window = "25h45m"\n}\n'
    ) + _policy('"sum(absent_over_time(${local.rows}[${local.window}]))"', '      evaluation_interval = "300s"\n')
    [message] = _messages(source)
    assert "log-based metric" in message


def test_reads_locals_inside_locals() -> None:
    source = (
        'locals {\n  days  = 7\n  range = "${local.days}d"\n  loop  = "${local.loop}"\n}\n'
        + _policy('"rate(up[${local.range}]) > 0"', _RETEST)
        + _policy('"rate(up[${local.loop}]) > 0"', _RETEST)
    )
    assert _lines(source) == [8]


@pytest.mark.parametrize(
    "selector",
    [
        '{__name__!=\\"logging.googleapis.com/user/canary\\", job=\\"a\\"}',
        'up{metric=\\"logging.googleapis.com/user/canary\\"}',
        "job:logging_googleapis_com:user_canary",
        "logging_googleapis_com:user_canary:rate5m",
    ],
)
def test_accepts_names_that_only_mention_a_log_metric(selector: str) -> None:
    query = f'"absent_over_time({selector}[7d]) == 1"'
    assert _messages(_policy(query, '      evaluation_interval = "300s"\n')) == []


def test_reads_past_a_member_query_built_from_a_heredoc() -> None:
    source = (
        "locals {\n  a = {\n    x = {\n      query = trimspace(<<-EOT\n        rate(up[7d])\n      EOT\n      )\n"
        '      duration = "60s"\n    }\n  }\n}\n'
    ) + _policy("each.value.query", "      duration = each.value.duration\n", header="  for_each = local.a\n")
    assert _messages(source) == []
