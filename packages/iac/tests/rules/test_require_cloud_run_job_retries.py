from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.rule_base import DefaultLevel
from sarj_iac_lint.rules.require_cloud_run_job_retries import RequireCloudRunJobRetries


_RULE = RequireCloudRunJobRetries()
_PATH = Path("main.tf")
_JSON = Path("main.tf.json")
_JOB = 'resource "google_cloud_run_v2_job" "batch"'
_JSON_JOB = '{"resource":{"google_cloud_run_v2_job":{"batch":{"template":[{"template":[{"containers":[{"image":"example"}]}]}]}}}}'


def _job(setting: str = "", ignore: str = "") -> str:
    lifecycle = f"  lifecycle {{ ignore_changes = {ignore} }}\n" if ignore else ""
    return (
        f"{_JOB} {{\n"
        "  template {\n"
        "    template {\n"
        f"      {setting}\n"
        "      containers { image = var.image }\n"
        "    }\n"
        "  }\n"
        f"{lifecycle}"
        "}\n"
    )


def test_documented_examples() -> None:
    verify_native_rule(RequireCloudRunJobRetries, analyze)


def test_warns_once_for_an_implicit_task_policy(subtests: pytest.Subtests) -> None:
    for path, source in [
        (_PATH, _job("max_retries = (null)")),
        (_PATH, _job("# max_retries = 0")),
        (_PATH, _job(ignore="[client, template[0].template[0].containers[0].image]")),
        (_JSON, _JSON_JOB),
        (_JSON, _JSON_JOB.replace('"containers"', '"max_retries":null,"containers"')),
    ]:
        with subtests.test(path=path, source=source):
            findings = _RULE.check(path, source)
            assert [(d.line, d.code, d.severity) for d in findings] == [(1, "SARJ292", DefaultLevel.WARNING)]
            assert "google_cloud_run_v2_job.batch" in findings[0].message
            assert "max_retries" in findings[0].message


def test_accepts_explicit_or_delegated_policy(subtests: pytest.Subtests) -> None:
    for path, source in [
        (_PATH, _job("max_retries = 0")),
        (_PATH, _job("max_retries = var.retries")),
        (_PATH, _job(ignore="all")),
        (_PATH, _job(ignore="[template]")),
        (_PATH, _job(ignore="[template[0].template[0]]")),
        (_PATH, _job(ignore="[template[0].template[0].max_retries]")),
        (_JSON, _JSON_JOB.replace('"containers"', '"max_retries":0,"containers"')),
        (_JSON, _JSON_JOB.replace('"batch":{', '"batch":{"lifecycle":{"ignore_changes":["template[0]"]},')),
    ]:
        with subtests.test(path=path, source=source):
            assert _RULE.check(path, source) == []


def test_skips_unproven_omissions(subtests: pytest.Subtests) -> None:
    for path, source in [
        (_PATH, _job().replace("resource", "data")),
        (_PATH, _job().replace("google_cloud_run_v2_job", "other")),
        (
            _PATH,
            f'{_JOB} {{\n  template {{\n    dynamic "template" {{\n      for_each = var.tasks\n      content {{}}\n    }}\n  }}\n}}',
        ),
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
    (tmp_path / "site_override.tf").write_text(_job("max_retries = 1"))
    assert analyze([_RULE.id], [main]) == []


def test_suppression_is_scoped_to_one_job(tmp_path: Path) -> None:
    main = tmp_path / "main.tf"
    first = _job().replace(_JOB + " {", _JOB + " { # sarj-noqa: SARJ292 -- Reviewed provider default")
    main.write_text(first + _job().replace("batch", "second"))
    assert [item.line for item in analyze([_RULE.id], [main])] == [first.count("\n") + 1]
