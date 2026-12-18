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
