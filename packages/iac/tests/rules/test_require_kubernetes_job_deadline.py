from pathlib import Path

import pytest

from sarj_iac_lint.rule_base import DefaultLevel, Diagnostic
from sarj_iac_lint.rules.require_kubernetes_job_deadline import RequireKubernetesJobDeadline


_DEADLINE = "active_deadline_seconds = 300\n"


def _findings(source: str, path: str = "main.tf") -> list[Diagnostic]:
    return RequireKubernetesJobDeadline().check(Path(path), source)


def _job(spec: str, pod: str = "", kind: str = "kubernetes_job_v1") -> str:
    return f'resource "{kind}" "run" {{\n  spec {{\n{spec}template {{\nspec {{\n{pod}}}\n}}\n}}\n}}\n'


def _cron_job(outer: str, inner: str, kind: str = "kubernetes_cron_job_v1") -> str:
    return f'resource "{kind}" "run" {{\n  spec {{\n{outer}job_template {{\nspec {{\n{inner}}}\n}}\n}}\n}}\n'


def _manifest(body: str, extra: str = "") -> str:
    return f'resource "kubernetes_manifest" "run" {{\n  manifest = {{ apiVersion = "batch/v1", {body} }}\n}}\n{extra}'


@pytest.mark.parametrize(
    "source",
    [
        _job(""),
        _job("", kind="kubernetes_job"),
        _job("active_deadline_seconds = null\n"),
        _job(f"# {_DEADLINE}"),
        _job("", pod=_DEADLINE),
        _cron_job("starting_deadline_seconds = 300\n", ""),
        _cron_job("", "", kind="kubernetes_cron_job"),
    ],
    ids=["job", "unversioned-job", "null", "comment", "pod-deadline", "starting-deadline", "unversioned-cron-job"],
)
def test_reports_typed_job_without_deadline(source: str) -> None:
    (finding,) = _findings(source)
    assert finding.message.startswith(f"{source.split('"')[1]}.run has no deadline")
    assert (finding.line, finding.severity) == (1, DefaultLevel.ERROR)


@pytest.mark.parametrize(
    "source",
    [
        _manifest('kind = "Job", spec = { template = { spec = { activeDeadlineSeconds = 5 } } }'),
        _manifest('kind = "Job", spec = { activeDeadlineSeconds = null }'),
        _manifest(
            'kind = "CronJob", spec = { activeDeadlineSeconds = 5, jobTemplate = { spec = { backoffLimit = 1 } } }'
        ),
        _manifest('kind = "Job", spec = local.job', "locals {\n  job = { backoffLimit = 6 }\n}\n"),
        (
            'resource "kubernetes_manifest" "run" {\n  manifest = local.job\n}\n'
            'locals {\n  job = { apiVersion = "batch/v1", kind = "Job", spec = { backoffLimit = 6 } }\n}\n'
        ),
    ],
    ids=["pod-deadline", "null", "deadline-on-the-cron-job", "local-spec", "local-manifest"],
)
def test_reports_manifest_without_deadline(source: str) -> None:
    (finding,) = _findings(source)
    assert finding.severity is DefaultLevel.ERROR


@pytest.mark.parametrize(
    "source",
    [
        _job(_DEADLINE),
        _job("active_deadline_seconds = var.deadline\n"),
        _cron_job("", _DEADLINE),
        _job("", kind="kubernetes_deployment_v1"),
        _manifest('kind = "Deployment", spec = { replicas = 1 }'),
        _manifest('kind = "CronJob", spec = { jobTemplate = { spec = { activeDeadlineSeconds = 5 } } }'),
    ],
    ids=["job", "variable", "cron-job", "deployment", "deployment-manifest", "cron-job-manifest"],
)
def test_accepts_deadline_and_other_kinds(source: str) -> None:
    assert _findings(source) == []


@pytest.mark.parametrize(
    "source",
    [
        _manifest('kind = "Job", spec = merge(local.job, { activeDeadlineSeconds = 5 })'),
        _manifest('kind = "Job", spec = local.job'),
        'resource "kubernetes_manifest" "run" {\n  manifest = yamldecode(file("job.yaml"))\n}\n',
        _job("").removesuffix("}\n"),
        _manifest('kind = "Job"'),
        'resource "kubernetes_job_v1" "run" {\n}\n',
        'resource "kubernetes_cron_job_v1" "run" {\n  spec {\n  }\n}\n',
    ],
    ids=["merge", "other-file", "yamldecode", "unbalanced", "manifest-no-spec", "job-no-spec", "no-job-template"],
)
def test_accepts_what_it_cannot_read(source: str) -> None:
    assert _findings(source) == []


@pytest.mark.parametrize(
    "spec",
    [
        '{ "${var.key}" = 300 }',
        '{ "active${var.suffix}" = 300 }',
        "{ (var.key) = 300 }",
        '{ template = local.pod\n ("activeDeadlineSeconds") = 300 }',
        "{ template = local.pod\n (var.key) : 300 }",
        '{ "activeDeadlineSeconds" = 300 }',
    ],
    ids=["interpolation", "partial-interpolation", "expression", "multiline", "colon", "quoted-deadline"],
)
def test_accepts_possible_manifest_deadline(spec: str) -> None:
    assert _findings(_manifest(f'kind = "Job", spec = {spec}')) == []


@pytest.mark.parametrize(
    "spec",
    [
        '{ "backoffLimit" = 2, template = local.pod }',
        "{ template = { (var.key) = 300 } }",
        "{ template = var.use_default ? merge(local.pod, {}) : var.pod }",
    ],
    ids=["quoted-key", "nested-key", "conditional"],
)
def test_reports_known_manifest_omissions(spec: str) -> None:
    assert len(_findings(_manifest(f'kind = "Job", spec = {spec}'))) == 1


def test_accepts_job_kind_of_another_api_group() -> None:
    source = _manifest('kind = "Job", spec = { tasks = [] }')
    (finding,) = _findings(source)
    assert finding.severity is DefaultLevel.ERROR
    assert _findings(source.replace("batch/v1", "batch.volcano.sh/v1alpha1")) == []


def test_reads_terraform_resources_only() -> None:
    assert _findings(_job("").replace("resource", "data", 1)) == []
    assert _findings(_job(""), "main.tftpl") == []
