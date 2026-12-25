from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.rules.require_uptime_check_create_first import RequireUptimeCheckCreateFirst
from sarj_iac_lint.terraform import TerraformSession


_FIRST = "  lifecycle {\n    create_before_destroy = true\n  }\n"
_LOOP = "  for_each = var.hosts\n"
_CHECK_ID = "google_monitoring_uptime_check_config.api.uptime_check_id"


def _resource(kind: str, body: str) -> str:
    return f'resource "{kind}" "api" {{\n{body}}}\n'


def _check(body: str = "") -> str:
    return _resource("google_monitoring_uptime_check_config", body)


def _alert(value: str, body: str = "") -> str:
    condition = f'  conditions {{\n    condition_threshold {{\n      filter = "id = \\"${{{value}}}\\""\n    }}\n  }}\n'
    return _resource("google_monitoring_alert_policy", body + condition)


def _messages(source: str) -> list[str]:
    return [diagnostic.message for diagnostic in RequireUptimeCheckCreateFirst().check(Path("main.tf"), source)]


def test_documented_examples() -> None:
    verify_native_rule(RequireUptimeCheckCreateFirst, analyze)


def test_reports_a_check_that_is_deleted_before_its_alert_lets_go(subtests: pytest.Subtests) -> None:
    for source in [
        _check() + _alert(_CHECK_ID),
        _check("  count = 1\n") + _alert(_CHECK_ID.replace(".uptime", "[0].uptime")),
        _check(_LOOP) + _alert(_CHECK_ID.replace(".uptime", "[each.key].uptime"), _LOOP),
        _check(_LOOP) + _alert(_CHECK_ID.replace(".uptime", '[local.keys["a"]].uptime')),
        _check(_FIRST.replace("true", "false")) + _alert(_CHECK_ID),
        _check("  lifecycle {\n    ignore_changes = [period]\n  }\n") + _alert(_CHECK_ID),
        _check(_LOOP) + _alert('join(",", values(google_monitoring_uptime_check_config.api)[*].uptime_check_id)'),
        _check(_LOOP)
        + "locals {\n  ids = [for check in google_monitoring_uptime_check_config.api : check.uptime_check_id]\n}\n"
        + _alert("local.ids[0]"),
        _check() + f"locals {{\n  a = local.b\n  b = {_CHECK_ID}\n}}\n" + _alert("local.a"),
    ]:
        with subtests.test(source=source):
            messages = _messages(source)
            assert len(messages) == 1
            assert "while google_monitoring_alert_policy.api reads it" in messages[0]


def test_accepts_checks_that_google_can_delete(subtests: pytest.Subtests) -> None:
    for source in [
        _check(_FIRST) + _alert(_CHECK_ID),
        _check(),
        _check() + _alert("google_monitoring_uptime_check_config.api_v2.uptime_check_id"),
        _check() + _alert("data.google_monitoring_uptime_check_config.api.uptime_check_id"),
        _check() + _alert(_CHECK_ID, "  count = 0\n"),
        _check() + _alert(_CHECK_ID, _FIRST),
        _check(_FIRST.replace("true", '"true"')) + _alert(_CHECK_ID),
        _check(_LOOP) + _alert('google_monitoring_uptime_check_config.api["a"].display_name}${var.service.name'),
        _check() + _alert("google_monitoring_uptime_check_config.api.display_name"),
        _check() + _alert('google_monitoring_uptime_check_config.api.monitored_resource[0].labels["host"]'),
        _check() + _alert("var.id", "  depends_on = [google_monitoring_uptime_check_config.api]\n"),
        _check() + _alert("var.id", f'  documentation {{\n    content = "Check ${{{_CHECK_ID}}}"\n  }}\n'),
        _check() + _resource("google_monitoring_dashboard", f"  dashboard_json = {_CHECK_ID}\n"),
        _check() + "locals {\n  a = local.b\n  b = local.a\n}\n" + _alert("local.a"),
        "resource {}\n" + 'resource "google_monitoring_uptime_check_config" {}\n',
    ]:
        with subtests.test(source=source):
            assert _messages(source) == []


def test_reads_the_other_files_of_the_module(tmp_path: Path) -> None:
    uptime = tmp_path / "uptime.tf"
    uptime.write_text(_check())
    (tmp_path / "alerts.tf").write_text(_alert(_CHECK_ID))
    assert [diagnostic.code for diagnostic in analyze([RequireUptimeCheckCreateFirst.id], [uptime])] == ["SARJ277"]


def test_skips_a_module_with_an_override_file() -> None:
    main, override = Path("main.tf"), Path("main_override.tf")
    source = _check() + _alert(_CHECK_ID)
    session = TerraformSession({main: source, override: _check(_FIRST)})
    assert RequireUptimeCheckCreateFirst(session=session).check(main, source) == []
