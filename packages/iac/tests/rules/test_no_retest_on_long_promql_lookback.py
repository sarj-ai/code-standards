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
