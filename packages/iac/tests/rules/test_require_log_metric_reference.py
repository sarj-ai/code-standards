from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.rules.require_log_metric_reference import RequireLogMetricReference
from sarj_iac_lint.terraform import TerraformSession


_COUNT = "  count = var.on ? 1 : 0\n"
_DISTRIBUTION = '  metric_descriptor {\n    metric_kind = "DELTA"\n    value_type = "DISTRIBUTION"\n  }\n'


def _metric(label: str, name: str, *, extra: str = "") -> str:
    return (
        f'resource "google_logging_metric" "{label}" {{\n{extra}  name   = {name}\n  filter = "severity>=ERROR"\n}}\n'
    )


def _alert(query: str, *, extra: str = "") -> str:
    return (
        f'resource "google_monitoring_alert_policy" "alert" {{\n{extra}  conditions {{\n'
        f"    condition_prometheus_query_language {{\n      query = {query}\n    }}\n  }}\n}}\n"
    )


def _written(name: str) -> str:
    return f'"sum(sum_over_time({{\\"logging.googleapis.com/user/{name}\\"}}[10m])) > 0"'


def _messages(source: str, *, session: TerraformSession | None = None) -> list[str]:
    rule = RequireLogMetricReference() if session is None else RequireLogMetricReference(session=session)
    return [diagnostic.message for diagnostic in rule.check(Path("main.tf"), source)]


def test_documented_examples() -> None:
    verify_native_rule(RequireLogMetricReference, analyze)


def test_reports_a_metric_name_that_the_module_declares(subtests: pytest.Subtests) -> None:
    errors = _metric("errors", '"app/errors"')
    for source, reference in [
        (errors + _alert(_written("app/errors")), "${google_logging_metric.errors.name}"),
        (
            errors + _alert('<<-EOT\n        sum({"logging.googleapis.com/user/app/errors", a="b"}) > 0\n      EOT'),
            "${google_logging_metric.errors.name}",
        ),
        (errors + f"locals {{\n  query = {_written('app/errors')}\n}}\n", "${google_logging_metric.errors.name}"),
        (
            _metric("slow", '"slow_${var.environment}"', extra=_DISTRIBUTION)
            + _alert(_written("slow_${var.environment}_bucket")),
            "${google_logging_metric.slow.name}_bucket",
        ),
        (
            _metric("errors", '"errors"', extra=_COUNT) + _alert(_written("errors"), extra=_COUNT),
            "${google_logging_metric.errors[0].name}",
        ),
    ]:
        with subtests.test(source=source):
            messages = _messages(source)
            assert len(messages) == 1
            assert f"use {reference} and" in messages[0]


def test_reports_one_finding_per_attribute_and_metric() -> None:
    query = '"{\\"logging.googleapis.com/user/a\\"} / {\\"logging.googleapis.com/user/a\\"} > {\\"logging.googleapis.com/user/b\\"}"'
    assert len(_messages(_metric("a", '"a"') + _metric("b", '"b"') + _alert(query))) == 2


def test_accepts_names_it_cannot_tie_to_one_metric(subtests: pytest.Subtests) -> None:
    errors = _metric("errors", '"errors"')
    for source in [
        errors + _alert(_written("${google_logging_metric.errors.name}")),
        errors + _alert(_written("errors_total")),
        errors + _alert(_written("other/errors")),
        errors + _alert(_written("errors${var.suffix}")),
        errors + _alert(_written("errors_count")),
        errors + _alert(_written("errors%2Fslow")),
        errors + _alert(_written("errors$${x}")),
        _metric("job", '"job"', extra=_DISTRIBUTION)
        + _metric("job_count", '"job_count"', extra="  for_each = var.regions\n")
        + _alert(_written("job_count")),
        _metric("errors", '"errors"', extra="  description = local.query\n")
        + f"locals {{\n  query = {_written('errors')}\n}}\n",
        _metric("errors", '"errors"', extra="  depends_on = [google_monitoring_alert_policy.alert]\n")
        + _alert(_written("errors")),
        errors + "resource {}\n" + 'resource "google_monitoring_dashboard" {}\n',
        errors + _alert('"{\\"custom.googleapis.com/errors\\"} > 0"'),
        errors + f'output "errors" {{\n  value = {_written("errors")}\n}}\n',
        _alert(_written("errors")),
        errors + _metric("copy", '"errors"') + _alert(_written("errors")),
        _metric("errors", "var.name") + _alert(_written("errors")),
        _metric("errors", '"errors"', extra="  for_each = var.regions\n") + _alert(_written("errors")),
        _metric("errors", '"errors-${each.key}"') + _alert(_written("errors-${each.key}")),
        _metric("errors", '"errors"', extra=_COUNT) + _alert(_written("errors")),
        _metric("errors", '"errors"', extra=_COUNT)
        + f"locals {{\n  count = var.on ? 1 : 0\n  query = {_written('errors')}\n}}\n",
    ]:
        with subtests.test(source=source):
            assert _messages(source) == []


def test_reads_the_whole_module_directory() -> None:
    alert, metric = _alert(_written("errors")), _metric("errors", '"errors"')
    beside = TerraformSession({Path("main.tf"): alert, Path("metrics.tf"): metric})
    elsewhere = TerraformSession({Path("main.tf"): alert, Path("other/metrics.tf"): metric})
    overridden = TerraformSession({Path("main.tf"): alert, Path("metrics.tf"): metric, Path("override.tf"): metric})

    assert len(_messages(alert, session=beside)) == 1
    assert _messages(alert, session=elsewhere) == []
    assert _messages(alert, session=overridden) == []
