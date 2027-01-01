from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.rule_base import DefaultLevel
from sarj_iac_lint.rules.require_scheduler_retry_count import RequireSchedulerRetryCount


_RULE = RequireSchedulerRetryCount()
_PATH = Path("main.tf")
_JSON = Path("main.tf.json")
_JOB = 'resource "google_cloud_scheduler_job" "report"'
_JSON_JOB = '{"resource":{"google_cloud_scheduler_job":{"report":{"schedule":"0 9 * * *"}}}}'
_JSON_DYNAMIC = '{"retry_config":[{"for_each":[1],"content":{"retry_count":1}}]}'


def _job(retry: str = "", ignore: str = "") -> str:
    lifecycle = f"  lifecycle {{ ignore_changes = {ignore} }}\n" if ignore else ""
    return f'{_JOB} {{\n  schedule = "0 9 * * *"\n  http_target {{ uri = var.uri }}\n  {retry}\n{lifecycle}}}\n'


def test_documented_examples() -> None:
    verify_native_rule(RequireSchedulerRetryCount, analyze)


def test_warns_once_for_an_undeclared_retry_policy(subtests: pytest.Subtests) -> None:
    for path, source in [
        (_PATH, _job()),
        (_PATH, _job("# retry_config { retry_count = 3 }")),
        (_PATH, _job("retry_config {}")),
        (_PATH, _job("retry_config { retry_count = null }")),
        (_PATH, _job('retry_config { min_backoff_duration = "30s" }')),
        (_PATH, _job(ignore="[schedule, retry_config[0].max_doublings]")),
        (_JSON, _JSON_JOB),
        (_JSON, _JSON_JOB.replace('"schedule"', '"retry_config":[{"max_doublings":2}],"schedule"')),
    ]:
        with subtests.test(path=path, source=source):
            findings = _RULE.check(path, source)
            assert [(d.line, d.code, d.severity) for d in findings] == [(1, "SARJ297", DefaultLevel.WARNING)]
            assert "google_cloud_scheduler_job.report" in findings[0].message
            assert "retry_count" in findings[0].message


def test_accepts_declared_or_delegated_policy(subtests: pytest.Subtests) -> None:
    for path, source in [
        (_PATH, _job("retry_config { retry_count = 0 }")),
        (_PATH, _job("retry_config { retry_count = var.retries }")),
        (_PATH, _job('retry_config { max_retry_duration = "300s" }')),
        (_PATH, _job(ignore="all")),
        (_PATH, _job(ignore="[retry_config]")),
        (_PATH, _job(ignore="[retry_config[0].retry_count]")),
        (_PATH, _job(ignore="[retry_config[0].max_retry_duration]")),
        (_JSON, _JSON_JOB.replace('"schedule"', '"retry_config":{"retry_count":0},"schedule"')),
        (_JSON, _JSON_JOB.replace('"schedule"', '"lifecycle":{"ignore_changes":["retry_config"]},"schedule"')),
    ]:
        with subtests.test(path=path, source=source):
            assert _RULE.check(path, source) == []


def test_skips_unproven_omissions(subtests: pytest.Subtests) -> None:
    for path, source in [
        (_PATH, _job().replace("resource", "data")),
        (_PATH, _job().replace("google_cloud_scheduler_job", "google_cloud_tasks_queue")),
        (_PATH, _job('dynamic "retry_config" {\n    for_each = var.retry\n    content { retry_count = 3 }\n  }')),
        (_JSON, _JSON_JOB.replace('"schedule"', f'"dynamic":{_JSON_DYNAMIC},"schedule"')),
        (_JSON, _JSON_JOB.replace('"schedule"', f'"dynamic":[{_JSON_DYNAMIC}],"schedule"')),
        (_PATH, _job()[:-2]),
        (_JSON, _JSON_JOB[:-1]),
        (Path("override.tf"), _job()),
        (Path("example.txt"), _job()),
    ]:
        with subtests.test(path=path, source=source):
            assert _RULE.check(path, source) == []


def test_skips_module_with_sibling_override(tmp_path: Path) -> None:
    main = tmp_path / "main.tf"
    main.write_text(_job())
    (tmp_path / "site_override.tf").write_text(_job("retry_config { retry_count = 1 }"))
    assert analyze([_RULE.id], [main]) == []


def test_suppression_is_scoped_to_one_job(tmp_path: Path) -> None:
    main = tmp_path / "main.tf"
    first = _job().replace(_JOB + " {", _JOB + " { # sarj-noqa: SARJ297 -- Reviewed single attempt")
    main.write_text(first + _job().replace("report", "second"))
    assert [item.line for item in analyze([_RULE.id], [main])] == [first.count("\n") + 1]
