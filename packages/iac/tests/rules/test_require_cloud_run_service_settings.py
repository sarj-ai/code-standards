from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.rules.require_cloud_run_service_settings import RequireCloudRunServiceSettings


_CONCURRENCY = "max_instance_request_concurrency"
_TEMPLATE = f'    {_CONCURRENCY} = 80\n    timeout = "300s"\n'
_LIMITS = "      resources {\n        limits = { cpu = 1 }\n      }\n"
_BILLED = "      resources {\n        cpu_idle = true\n      }\n"


def _service(template: str, container: str, rest: str = "", kind: str = "google_cloud_run_v2_service") -> str:
    return (
        f'resource "{kind}" "api" {{\n  template {{\n{template}    containers {{\n{container}    }}\n  }}\n{rest}}}\n'
    )


def _missing(source: str, path: str = "main.tf") -> list[str]:
    findings = RequireCloudRunServiceSettings().check(Path(path), source)
    return [finding.message.split(" does not state ")[1].split(";")[0] for finding in findings]


def _ignore(entries: str) -> str:
    return f"  lifecycle {{\n    ignore_changes = {entries}\n  }}\n"


def test_documented_examples() -> None:
    verify_native_rule(RequireCloudRunServiceSettings, analyze)


def test_reports_each_unstated_setting(subtests: pytest.Subtests) -> None:
    other_timeout = "      startup_probe {\n        timeout = 3\n      }\n"
    dynamic = '      dynamic "resources" {\n        content {\n          limits = {}\n        }\n      }\n'
    for case, template, container, missing in (
        ("all", "", _LIMITS, f"cpu_idle, {_CONCURRENCY}, timeout"),
        ("billing", _TEMPLATE, _LIMITS, "cpu_idle"),
        ("timeout", f"    {_CONCURRENCY} = 80\n", _BILLED, "timeout"),
        ("concurrency", '    timeout = "300s"\n', _BILLED, _CONCURRENCY),
        ("null", f'    {_CONCURRENCY} = null\n    timeout = "300s"\n', _BILLED, _CONCURRENCY),
        ("zero", f'    {_CONCURRENCY} = 0\n    timeout = "300s"\n', _BILLED, _CONCURRENCY),
        ("no resources", "", "", f"{_CONCURRENCY}, timeout"),
        ("timeout of a probe", "", other_timeout, f"{_CONCURRENCY}, timeout"),
        ("dynamic resources", _TEMPLATE, dynamic, "cpu_idle"),
    ):
        with subtests.test(case):
            assert _missing(_service(template, container)) == [missing]


def test_accepts_stated_and_ignored_settings(subtests: pytest.Subtests) -> None:
    dynamic = '      dynamic "resources" {\n        content {\n          cpu_idle = true\n        }\n      }\n'
    each = f"[template[0].containers, template[0].timeout, template[0].{_CONCURRENCY}]"
    for case, source in (
        ("stated", _service(_TEMPLATE, _BILLED)),
        ("expressions", _service(f"    {_CONCURRENCY} = var.concurrency\n    timeout = var.timeout\n", _BILLED)),
        ("no resources", _service(_TEMPLATE, "")),
        ("sidecar without it", _service(f"{_TEMPLATE}    containers {{\n{_BILLED}    }}\n", _LIMITS)),
        ("dynamic resources", _service(_TEMPLATE, dynamic)),
        ("everything ignored", _service("", _LIMITS, _ignore("all"))),
        ("template ignored", _service("", _LIMITS, _ignore("[template]"))),
        ("each ignored", _service("", _LIMITS, _ignore(each))),
        ("job", _service("", _LIMITS, kind="google_cloud_run_v2_job")),
        ("no template", 'resource "google_cloud_run_v2_service" "api" {\n  name = "api"\n}\n'),
        ("data source", 'data "google_cloud_run_v2_service" "api" {\n  name = "api"\n}\n'),
        ("broken file", 'resource "google_cloud_run_v2_service" "api" {\n  template {'),
    ):
        with subtests.test(case):
            assert _missing(source) == []


def test_ignoring_another_part_of_the_template_hides_nothing() -> None:
    source = _service(_TEMPLATE, _LIMITS, _ignore("[client, template[0].containers[0].image]"))
    assert _missing(source) == ["cpu_idle"]


def test_skips_overrides_and_other_files() -> None:
    source = _service("", _LIMITS)
    assert _missing(source, "main_override.tf") == []
    assert _missing(source, "main.tfvars") == []
