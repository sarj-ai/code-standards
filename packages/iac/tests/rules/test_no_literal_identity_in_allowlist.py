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


def test_reports_literals(subtests: pytest.Subtests) -> None:
    for case, source in [
        ("module-argument", 'module "m" {\n  allowed_emails = ["a@${var.project}.iam.gserviceaccount.com"]\n}\n'),
        (
            "resource-attribute",
            'resource "x" "y" {\n  allowed_emails = "a@${local.project}.iam.gserviceaccount.com"\n}\n',
        ),
        (
            "variable-default",
            'variable "allowed_callers" {\n  default = ["a@${var.project}.iam.gserviceaccount.com"]\n}\n',
        ),
        (
            "object-key",
            (
                'locals {\n  config = {\n    callerAllowedEmails = "${local.a};b@${var.p}.iam.gserviceaccount.com"\n'
                "    other = 1\n  }\n}\n"
            ),
        ),
        ("literal-audience", 'module "m" {\n  oidc_audience = "https://svc-abc.a.run.app"\n}\n'),
    ]:
        with subtests.test(case):
            assert len(_lines(source)) == 1


def test_accepts_references_and_other_names(subtests: pytest.Subtests) -> None:
    for case, source in [
        ("email-reference", 'module "m" {\n  allowed_emails = [google_service_account.a.email]\n}\n'),
        ("uri-reference", 'module "m" {\n  oidc_audience = google_cloud_run_v2_service.a.uri\n}\n'),
        ("interpolated-audience", 'module "m" {\n  oidc_audience = "https://${var.domain}"\n}\n'),
        (
            "iam-member-is-not-an-allowlist",
            'resource "google_project_iam_member" "x" {\n  member = "serviceAccount:a@p.iam.gserviceaccount.com"\n}\n',
        ),
        ("origin-is-not-audience", 'module "m" {\n  allowed_origins = ["https://app.example.com"]\n}\n'),
        (
            "fully-literal-external-account",
            'module "m" {\n  allowed_emails = ["logpush@vendor-project.iam.gserviceaccount.com"]\n}\n',
        ),
        ("non-http-audience", 'module "m" {\n  audience = ["api://AzureADTokenExchange"]\n}\n'),
        ("unrelated-variable", 'variable "region" {\n  default = "a@p.iam.gserviceaccount.com"\n}\n'),
        (
            "literal-outside-allowlist-key",
            (
                "locals {\n  config = {\n    allowedEmails = [google_service_account.a.email]\n"
                '    other = "a@p.iam.gserviceaccount.com"\n  }\n}\n'
            ),
        ),
        (
            "project-suffix-names-no-account",
            'locals {\n  allowed = [for e in var.emails : e if endswith(e, "@${var.p}.iam.gserviceaccount.com")]\n}\n',
        ),
        ("escaped-format-verb", 'locals {\n  allowed = "a@%%s.iam.gserviceaccount.com"\n}\n'),
        ("escaped-interpolation", 'locals {\n  allowed = "a@$${p}.iam.gserviceaccount.com"\n}\n'),
        (
            "derived-from-iam-binding",
            (
                'module "m" {\n  allowed_emails = [for grant in google_project_iam_member.caller : '
                'trimprefix(grant.member, "serviceAccount:")]\n}\n'
            ),
        ),
    ]:
        with subtests.test(case):
            assert _lines(source) == []


def test_ignores_non_terraform_and_invalid_sources() -> None:
    assert _lines('module "m" {\n  allowed = "a@p.iam.gserviceaccount.com"\n}\n', "main.tfvars") == []
    assert _lines('module "m" {\n  allowed = ["a@p.iam.gserviceaccount.com"') == []


def test_reports_tricky_forms(subtests: pytest.Subtests) -> None:
    for case, source in [
        (
            "for-each-module",
            'module "m" {\n  for_each = var.x\n  allowed_emails = ["a@${var.p}.iam.gserviceaccount.com"]\n}\n',
        ),
        (
            "inside-join",
            'locals {\n  allowed = join(",", ["a@${var.p}.iam.gserviceaccount.com", google_service_account.x.email])\n}\n',
        ),
        (
            "variable-default-audience",
            'variable "allowed_audience" {\n  type    = string\n  default = "https://svc.example.run.app"\n}\n',
        ),
        ("format-template", 'locals {\n  allowed = format("a@%s.iam.gserviceaccount.com", var.p)\n}\n'),
        (
            "indexed-format-template",
            'locals {\n  allowed = format("%[1]s@%[2]s.iam.gserviceaccount.com", "a", var.p)\n}\n',
        ),
        (
            "quoted-index-in-interpolation",
            'locals {\n  allowed = ["a@${var.projects["dev"]}.iam.gserviceaccount.com"]\n}\n',
        ),
        ("spaced-interpolation", 'locals {\n  allowed = ["${each.key}@${ var.p }.iam.gserviceaccount.com"]\n}\n'),
        (
            "braces-in-interpolation",
            'locals {\n  allowed = ["a@${merge(var.a, {})[var.k]}.iam.gserviceaccount.com"]\n}\n',
        ),
        (
            "joined-suffix",
            'locals {\n  allowed = [for n in var.n : join("", [n, "@${var.p}.iam.gserviceaccount.com"])]\n}\n',
        ),
        (
            "unrelated-local-url",
            (
                'locals {\n  url            = "https://api.example.com/docs"\n'
                '  token_audience = "https://api.example.com"\n}\n'
            ),
        ),
        (
            "variable-description",
            'variable "audience" {\n  description = "https://api.example.com"\n  default     = "https://api.example.com"\n}\n',
        ),
        (
            "sibling-block-url",
            (
                'resource "x" "y" {\n  a {\n    url = "https://api.example.com/docs"\n  }\n'
                '  b {\n    audience = "https://api.example.com"\n  }\n}\n'
            ),
        ),
        (
            "non-endpoint-attribute",
            (
                'resource "x" "y" {\n  link     = "https://api.example.com/docs"\n'
                '  audience = "https://api.example.com"\n}\n'
            ),
        ),
    ]:
        with subtests.test(case):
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


@pytest.mark.parametrize(
    ("audience", "expected"),
    [
        ("https://oauth2.googleapis.com/token", []),
        ("https://www.googleapis.com/oauth2/v4/token", []),
        ("https://pubsub.googleapis.com/google.pubsub.v1.Subscriber", []),
        ("https://storage.googleapis.com", []),
        ("https://iam.googleapis.com/projects/1/locations/global/workloadIdentityPools/ci/providers/github", [2]),
        ("https://iam.googleapis.com/locations/global/workforcePools/corp/providers/okta", [2]),
        ("https://run.googleapis.com/apis/serving.knative.dev/v1/namespaces/acme/services/api", [2]),
        ("https://iam.googleapis.com/v1/projects/1/serviceAccounts/a", [2]),
        ("https://oauth2.googleapis.com.example.com/token", [2]),
        ("https://notgoogleapis.com/token", [2]),
        ("https://example.com/googleapis.com/", [2]),
        ("http://oauth2.googleapis.com/token", [2]),
    ],
)
def test_accepts_only_a_google_api_as_a_fixed_audience(audience: str, expected: list[int]) -> None:
    assert _lines(f'resource "x" "y" {{\n  audience = "{audience}"\n}}\n') == expected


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
