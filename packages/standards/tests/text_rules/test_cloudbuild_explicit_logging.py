from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_examples

from sarj_standards.libs.linting import textlint
from sarj_standards.libs.linting.text_rules.cloudbuild_explicit_logging import CloudBuildExplicitLogging
from sarj_standards.libs.repository.rule_examples import selected
from sarj_standards.libs.rules import RuleSelector


_CLOUDBUILD = Path("cloudbuild.yaml")
_NESTED = Path("cloudbuild/service/build.yaml")
_PINNED = "gcr.io/cloud-builders/docker@sha256:0000000000000000000000000000000000000000000000000000000000000000"
_STEPS = f"steps:\n  - name: {_PINNED}\n    args: [build, .]\n"


@pytest.fixture
def rule() -> CloudBuildExplicitLogging:
    return CloudBuildExplicitLogging()


def test_default_bucket_blocks_the_build_config(tmp_path: Path) -> None:
    path = tmp_path / _CLOUDBUILD
    path.write_text(_STEPS)
    findings = textlint.check_paths([str(path)], root=tmp_path)
    assert [finding.code for finding in findings] == ["SARJ337"]
    assert textlint.REGISTRY[CloudBuildExplicitLogging.id].blocking


def test_documented_examples() -> None:
    rule = selected(RuleSelector.parse("text:cloudbuild-explicit-logging"))
    verify_examples(rule.spec.examples, rule.analyze)


@pytest.mark.parametrize(
    ("path", "source", "line"),
    [
        pytest.param(_CLOUDBUILD, _STEPS, 1, id="missing-options-block"),
        pytest.param(
            _CLOUDBUILD,
            "x-defaults: &opts {logging: NONE}\n" + _STEPS + "options: {<<: *opts, logging: LEGACY}\n",
            5,
            id="explicit-logging-overrides-merged-logging",
        ),
        pytest.param(
            _NESTED,
            _STEPS + "options:\n  machineType: E2_HIGHCPU_8\n",
            5,
            id="options-without-logging-in-cloudbuild-dir",
        ),
        pytest.param(
            Path("deploy/app.cloudbuild.yml"),
            _STEPS + "options:\n  logging: LOGGING_UNSPECIFIED\n",
            5,
            id="logging-unspecified",
        ),
        pytest.param(
            _CLOUDBUILD,
            _STEPS + "options:\n  logging: LEGACY\n",
            5,
            id="legacy-without-bucket",
        ),
        pytest.param(
            _CLOUDBUILD,
            _STEPS + "options:\n  logging: LEGACY\n  defaultLogsBucketBehavior: LEGACY_BUCKET\n",
            5,
            id="legacy-with-legacy-bucket-behavior",
        ),
        pytest.param(
            _CLOUDBUILD,
            _STEPS + "options:\n  logging: GCS_ONLY\n",
            5,
            id="gcs-only-without-bucket",
        ),
        pytest.param(
            _CLOUDBUILD,
            _STEPS + "options:\n  logging:\n",
            5,
            id="null-logging-value",
        ),
        pytest.param(
            _CLOUDBUILD,
            _STEPS + 'logsBucket: "   "\noptions:\n  machineType: E2_HIGHCPU_8\n',
            6,
            id="whitespace-logs-bucket",
        ),
        pytest.param(
            Path("cloudbuild.json"),
            f'{{"steps": [{{"name": "{_PINNED}"}}]}}\n',
            1,
            id="json-config-missing-logging",
        ),
        pytest.param(
            _CLOUDBUILD,
            _STEPS + "options: null\n",
            4,
            id="null-options-block",
        ),
    ],
)
def test_reports_implicit_or_legacy_cloudbuild_logging(
    rule: CloudBuildExplicitLogging, path: Path, source: str, line: int
) -> None:
    assert [(finding.line, finding.code) for finding in rule.check(path, source)] == [(line, "SARJ337")]


@pytest.mark.parametrize(
    ("path", "source"),
    [
        pytest.param(
            _CLOUDBUILD,
            _STEPS + "options:\n  logging: CLOUD_LOGGING_ONLY\n",
            id="cloud-logging-only",
        ),
        pytest.param(
            _CLOUDBUILD,
            _STEPS + "options:\n  logging: STACKDRIVER_ONLY\n",
            id="deprecated-stackdriver-only",
        ),
        pytest.param(
            _CLOUDBUILD,
            _STEPS + "logsBucket: gs://my-logs\noptions:\n  logging: LOGGING_UNSPECIFIED\n",
            id="explicit-unspecified-even-with-bucket",
        ),
        pytest.param(
            _CLOUDBUILD,
            _STEPS + 'options:\n  logging: ""\n',
            id="empty-logging-value",
        ),
        pytest.param(
            _CLOUDBUILD,
            _STEPS + "options:\n  logging: 4\n",
            id="numeric-enum-logging-value",
        ),
        pytest.param(
            _CLOUDBUILD,
            _STEPS + "options:\n  logging: [CLOUD_LOGGING_ONLY]\n",
            id="non-scalar-logging-value",
        ),
        pytest.param(
            _CLOUDBUILD,
            _STEPS + "options:\n  logging: NONE\n",
            id="logging-none",
        ),
        pytest.param(
            _CLOUDBUILD,
            _STEPS + "logsBucket: gs://my-build-logs\n",
            id="explicit-logs-bucket-without-logging-key",
        ),
        pytest.param(
            _CLOUDBUILD,
            _STEPS + "logs_bucket: gs://${_LOGS_BUCKET}\n",
            id="snake-case-logs-bucket-with-substitution",
        ),
        pytest.param(
            _CLOUDBUILD,
            _STEPS + "options:\n  defaultLogsBucketBehavior: REGIONAL_USER_OWNED_BUCKET\n",
            id="regional-user-owned-bucket",
        ),
        pytest.param(
            _CLOUDBUILD,
            _STEPS + "options:\n  default_logs_bucket_behavior: REGIONAL_USER_OWNED_BUCKET\n",
            id="snake-case-regional-user-owned-bucket",
        ),
        pytest.param(
            _CLOUDBUILD,
            _STEPS + "logsBucket: gs://my-build-logs\noptions:\n  logging: GCS_ONLY\n",
            id="gcs-only-with-logs-bucket",
        ),
        pytest.param(
            _CLOUDBUILD,
            _STEPS + "options:\n  logging: GCS_ONLY\n  defaultLogsBucketBehavior: REGIONAL_USER_OWNED_BUCKET\n",
            id="gcs-only-with-regional-user-owned-bucket",
        ),
        pytest.param(
            _CLOUDBUILD,
            _STEPS + "logsBucket: gs://my-build-logs\noptions:\n  logging: LEGACY\n",
            id="legacy-with-explicit-logs-bucket",
        ),
        pytest.param(
            _CLOUDBUILD,
            "x-defaults: &opts\n  logging: CLOUD_LOGGING_ONLY\n" + _STEPS + "options:\n  <<: *opts\n",
            id="yaml-merge-supplies-logging",
        ),
        pytest.param(
            Path("cloudbuild.json"),
            f'{{"steps": [{{"name": "{_PINNED}"}}], "options": {{"logging": "CLOUD_LOGGING_ONLY"}}}}\n',
            id="json-config-with-cloud-logging-only",
        ),
        pytest.param(Path("cloudbuild.json"), _STEPS, id="yaml-disguised-as-json"),
        pytest.param(_CLOUDBUILD, "steps: &a [*a]\n", id="recursive-alias"),
        pytest.param(
            Path("build.yaml"),
            _STEPS,
            id="non-cloudbuild-path",
        ),
        pytest.param(
            Path("cloudbuild/notes.yaml"),
            "title: not a build\n",
            id="non-build-yaml-in-cloudbuild-dir",
        ),
        pytest.param(
            _CLOUDBUILD,
            "steps: [unclosed\n",
            id="malformed-yaml",
        ),
        pytest.param(
            _CLOUDBUILD,
            _STEPS + "options:\n  logging: CLOUD_LOGGING_ONLY\n  logging: LEGACY\n",
            id="duplicate-key-skipped-for-parser-check",
        ),
    ],
)
def test_accepts_explicit_logging_and_unrelated_files(rule: CloudBuildExplicitLogging, path: Path, source: str) -> None:
    assert rule.check(path, source) == []
