from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.rule_base import DefaultLevel
from sarj_iac_lint.rules.no_literal_identity_in_allowlist import NoLiteralIdentityInAllowlist


def _lines(source: str, path: str = "main.tf") -> list[int]:
    return [finding.line for finding in NoLiteralIdentityInAllowlist().check(Path(path), source)]


def test_documented_examples() -> None:
    verify_native_rule(NoLiteralIdentityInAllowlist, analyze)


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            'module "m" {\n  allowed_emails = ["a@${var.project}.iam.gserviceaccount.com"]\n}\n', id="module-argument"
        ),
        pytest.param(
            'resource "x" "y" {\n  allowed_emails = "a@${local.project}.iam.gserviceaccount.com"\n}\n',
            id="resource-attribute",
        ),
        pytest.param(
            'variable "allowed_callers" {\n  default = ["a@${var.project}.iam.gserviceaccount.com"]\n}\n',
            id="variable-default",
        ),
        pytest.param(
            'locals {\n  config = {\n    callerAllowedEmails = "${local.a};b@${var.p}.iam.gserviceaccount.com"\n'
            "    other = 1\n  }\n}\n",
            id="object-key",
        ),
        pytest.param('module "m" {\n  oidc_audience = "https://svc-abc.a.run.app"\n}\n', id="literal-audience"),
    ],
)
def test_reports_literals(source: str) -> None:
    assert len(_lines(source)) == 1


@pytest.mark.parametrize(
    "source",
    [
        pytest.param('module "m" {\n  allowed_emails = [google_service_account.a.email]\n}\n', id="email-reference"),
        pytest.param('module "m" {\n  oidc_audience = google_cloud_run_v2_service.a.uri\n}\n', id="uri-reference"),
        pytest.param('module "m" {\n  oidc_audience = "https://${var.domain}"\n}\n', id="interpolated-audience"),
        pytest.param(
            'resource "google_project_iam_member" "x" {\n  member = "serviceAccount:a@p.iam.gserviceaccount.com"\n}\n',
            id="iam-member-is-not-an-allowlist",
        ),
        pytest.param('module "m" {\n  allowed_origins = ["https://app.example.com"]\n}\n', id="origin-is-not-audience"),
        pytest.param(
            'module "m" {\n  allowed_emails = ["logpush@vendor-project.iam.gserviceaccount.com"]\n}\n',
            id="fully-literal-external-account",
        ),
        pytest.param('module "m" {\n  audience = ["api://AzureADTokenExchange"]\n}\n', id="non-http-audience"),
        pytest.param('variable "region" {\n  default = "a@p.iam.gserviceaccount.com"\n}\n', id="unrelated-variable"),
        pytest.param(
            "locals {\n  config = {\n    allowedEmails = [google_service_account.a.email]\n"
            '    other = "a@p.iam.gserviceaccount.com"\n  }\n}\n',
            id="literal-outside-allowlist-key",
        ),
        pytest.param(
            'locals {\n  allowed = [for e in var.emails : e if endswith(e, "@${var.p}.iam.gserviceaccount.com")]\n}\n',
            id="project-suffix-names-no-account",
        ),
        pytest.param('locals {\n  allowed = "a@%%s.iam.gserviceaccount.com"\n}\n', id="escaped-format-verb"),
        pytest.param('locals {\n  allowed = "a@$${p}.iam.gserviceaccount.com"\n}\n', id="escaped-interpolation"),
        pytest.param(
            'module "m" {\n  allowed_emails = [for grant in google_project_iam_member.caller : '
            'trimprefix(grant.member, "serviceAccount:")]\n}\n',
            id="derived-from-iam-binding",
        ),
    ],
)
def test_accepts_references_and_other_names(source: str) -> None:
    assert _lines(source) == []


def test_ignores_non_terraform_and_invalid_sources() -> None:
    assert _lines('module "m" {\n  allowed = "a@p.iam.gserviceaccount.com"\n}\n', "main.tfvars") == []
    assert _lines('module "m" {\n  allowed = ["a@p.iam.gserviceaccount.com"') == []


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            'module "m" {\n  for_each = var.x\n  allowed_emails = ["a@${var.p}.iam.gserviceaccount.com"]\n}\n',
            id="for-each-module",
        ),
        pytest.param(
            'locals {\n  allowed = join(",", ["a@${var.p}.iam.gserviceaccount.com", google_service_account.x.email])\n}\n',
            id="inside-join",
        ),
        pytest.param(
            'variable "allowed_audience" {\n  type    = string\n  default = "https://svc.example.run.app"\n}\n',
            id="variable-default-audience",
        ),
        pytest.param(
            'locals {\n  allowed = format("a@%s.iam.gserviceaccount.com", var.p)\n}\n',
            id="format-template",
        ),
        pytest.param(
            'locals {\n  allowed = format("%[1]s@%[2]s.iam.gserviceaccount.com", "a", var.p)\n}\n',
            id="indexed-format-template",
        ),
        pytest.param(
            'locals {\n  allowed = ["a@${var.projects["dev"]}.iam.gserviceaccount.com"]\n}\n',
            id="quoted-index-in-interpolation",
        ),
        pytest.param(
            'locals {\n  allowed = ["${each.key}@${ var.p }.iam.gserviceaccount.com"]\n}\n',
            id="spaced-interpolation",
        ),
        pytest.param(
            'locals {\n  allowed = ["a@${merge(var.a, {})[var.k]}.iam.gserviceaccount.com"]\n}\n',
            id="braces-in-interpolation",
        ),
        pytest.param(
            'locals {\n  allowed = [for n in var.n : join("", [n, "@${var.p}.iam.gserviceaccount.com"])]\n}\n',
            id="joined-suffix",
        ),
        pytest.param(
            'locals {\n  url            = "https://api.example.com/docs"\n'
            '  token_audience = "https://api.example.com"\n}\n',
            id="unrelated-local-url",
        ),
        pytest.param(
            'variable "audience" {\n  description = "https://api.example.com"\n  default     = "https://api.example.com"\n}\n',
            id="variable-description",
        ),
        pytest.param(
            'resource "x" "y" {\n  a {\n    url = "https://api.example.com/docs"\n  }\n'
            '  b {\n    audience = "https://api.example.com"\n  }\n}\n',
            id="sibling-block-url",
        ),
        pytest.param(
            'resource "x" "y" {\n  link     = "https://api.example.com/docs"\n'
            '  audience = "https://api.example.com"\n}\n',
            id="non-endpoint-attribute",
        ),
    ],
)
def test_reports_tricky_forms(source: str) -> None:
    assert len(_lines(source)) == 1


def test_severity_is_error() -> None:
    source = 'locals {\n  allowed = ["a@${var.p}.iam.gserviceaccount.com"]\n}\n'
    findings = NoLiteralIdentityInAllowlist().check(Path("main.tf"), source)
    assert [finding.severity for finding in findings] == [DefaultLevel.ERROR]


def test_accepts_workload_identity_provider_audiences() -> None:
    source = (
        'resource "google_iam_workload_identity_pool_provider" "gh" {\n  oidc {\n'
        '    allowed_audiences = ["https://github.com/example-org"]\n  }\n}\n'
    )
    assert _lines(source) == []


def test_accepts_service_own_custom_audiences() -> None:
    source = 'resource "google_cloud_run_v2_service" "api" {\n  custom_audiences = ["https://api.example.com"]\n}\n'
    assert _lines(source) == []


def test_still_reports_audience_on_other_resources() -> None:
    source = 'resource "x" "y" {\n  token_audience = "https://api.example.com"\n}\n'
    assert _lines(source) == [2]


def test_reports_object_key_written_with_colon() -> None:
    source = (
        'module "m" {\n  settings = {\n    "allowed_emails": ["a@${var.project}.iam.gserviceaccount.com"]\n  }\n}\n'
    )
    assert _lines(source) == [2]


def _push_subscription(endpoint: str, audience: str) -> str:
    return (
        f'resource "google_pubsub_subscription" "x" {{\n  push_config {{\n    push_endpoint = "{endpoint}"\n'
        f'    oidc_token {{\n      audience = "{audience}"\n    }}\n  }}\n}}\n'
    )


@pytest.mark.parametrize(
    ("endpoint", "audience", "expected"),
    [
        pytest.param("https://hooks.example.com/push", "https://hooks.example.com/push", [], id="same-endpoint"),
        pytest.param("https://hooks.example.com/push", "https://hooks.example.com", [], id="endpoint-origin"),
        pytest.param("https://hooks.example.com", "https://hooks.example.com/", [], id="trailing-slash"),
        pytest.param("https://hooks.example.com?tenant=a", "https://hooks.example.com", [], id="endpoint-query"),
        pytest.param("https://svc.a.run.app?x=1", "https://svc.a.run.app?x=1", [5], id="generated-url-query"),
        pytest.param("https://hooks.example.com/push", "https://hooks.example", [5], id="partial-host"),
        pytest.param("https://hooks.example.com/push", "https://api.example.com", [5], id="other-service"),
        pytest.param("https://svc-abc.a.run.app/push", "https://svc-abc.a.run.app", [5], id="generated-url"),
    ],
)
def test_audience_naming_a_literal_endpoint_in_the_same_block(
    endpoint: str, audience: str, expected: list[int]
) -> None:
    assert _lines(_push_subscription(endpoint, audience)) == expected
