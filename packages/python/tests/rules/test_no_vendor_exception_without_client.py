from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import AutofixPolicy, Severity
from sarj_python_lint.rules import DEFAULT_REGISTRY
from sarj_python_lint.rules.no_vendor_exception_without_client import NoVendorExceptionWithoutClient


if TYPE_CHECKING:
    from sarj_python_lint.rule_base import Diagnostic


def _check(source: str, path: str = "app/service.py") -> list[Diagnostic]:
    return NoVendorExceptionWithoutClient().check(Path(path), source)


def test_documented_examples() -> None:
    verify_native_rule(NoVendorExceptionWithoutClient, analyze)


def test_warning_without_autofix_is_enabled_by_default() -> None:
    rule = DEFAULT_REGISTRY["no-vendor-exception-without-client"]
    assert rule is NoVendorExceptionWithoutClient
    assert rule.documentation is not None
    assert rule.documentation.default_level is Severity.WARNING
    assert rule.documentation.autofix is AutofixPolicy.NONE


@pytest.mark.parametrize(
    ("source", "expected_source"),
    [
        ("from google.api_core.exceptions import NotFound\n", "google.api_core.exceptions"),
        ("from google.auth.exceptions import GoogleAuthError\n", "google.auth.exceptions"),
        ("from google.genai import errors as genai_errors\n", "google.genai.errors"),
        ("from google.genai.errors import APIError\n", "google.genai.errors"),
        ("from botocore.exceptions import ClientError\n", "botocore.exceptions"),
        ("from slack_sdk.errors import SlackApiError\n", "slack_sdk.errors"),
        ("from stripe.error import StripeError\n", "stripe.error"),
        ("from twilio.base.exceptions import TwilioRestException\n", "twilio.base.exceptions"),
        ("from resend.exceptions import ResendError\n", "resend.exceptions"),
        ("from openai import APIError, RateLimitError\n", "openai"),
        ("from openai import APIError\nimport openai_audio_synthesizer\n", "openai"),
    ],
    ids=[
        "google-api-core",
        "google-auth",
        "google-genai-module",
        "google-genai-from",
        "botocore",
        "slack-sdk",
        "stripe",
        "twilio",
        "resend",
        "openai-errors-only",
        "openai-errors-with-unrelated-prefix-module",
    ],
)
def test_reports_vendor_exception_import_without_client(source: str, expected_source: str) -> None:
    [finding] = _check(source)
    assert (finding.line, finding.code, finding.severity) == (1, "SARJ757", Severity.WARNING)
    assert expected_source in finding.message


@pytest.mark.parametrize(
    "source",
    [
        "from google.api_core.exceptions import NotFound\nfrom google.cloud import storage\n",
        "from google.auth.exceptions import GoogleAuthError\nfrom google.oauth2 import id_token\n",
        "from google.genai import errors, types\n",
        "from google.genai import errors\nimport google.genai as genai\n",
        "from botocore.exceptions import ClientError\nimport boto3\n",
        "from slack_sdk.errors import SlackApiError\nfrom slack_sdk.web.async_client import AsyncWebClient\n",
        "from openai import APIError, AsyncOpenAI\n",
        (
            "from fastapi import FastAPI, Request\n"
            "from google.auth.exceptions import GoogleAuthError\n"
            "def install(app: FastAPI) -> None:\n"
            "    @app.exception_handler(GoogleAuthError)\n"
            "    def handle(_request: Request, _exc: GoogleAuthError) -> None:\n"
            "        return None\n"
        ),
        (
            "from fastapi import FastAPI\n"
            "from google.auth.exceptions import GoogleAuthError\n"
            "def install(app: FastAPI, handler) -> None:\n"
            "    app.add_exception_handler(GoogleAuthError, handler)\n"
        ),
        "from google.auth.exceptions import GoogleAuthError\nfrom google import auth\n",
        "from botocore.exceptions import ClientError\nfrom botocore import session\n",
        (
            "from fastapi import FastAPI, Request\n"
            "from google.genai import errors as genai_errors\n"
            "def install(app: FastAPI) -> None:\n"
            "    @app.exception_handler(genai_errors.APIError)\n"
            "    def handle(_request: Request, _exc: genai_errors.APIError) -> None:\n"
            "        return None\n"
        ),
        (
            "from fastapi import FastAPI\n"
            "from google.auth.exceptions import GoogleAuthError\n"
            "def install(app: FastAPI, handler) -> None:\n"
            "    app.add_exception_handler(exc_class_or_status_code=GoogleAuthError, handler=handler)\n"
        ),
    ],
    ids=[
        "gcs-adapter",
        "google-oauth2-adapter",
        "genai-adapter-types",
        "genai-adapter-module",
        "boto3-adapter",
        "slack-adapter",
        "openai-adapter",
        "decorator-exception-handler",
        "add-exception-handler",
        "from-google-import-auth",
        "from-botocore-import-session",
        "attribute-exception-handler",
        "keyword-exception-handler",
    ],
)
def test_allows_adapters_and_top_level_exception_handlers(source: str) -> None:
    assert _check(source) == []


def test_skips_test_files() -> None:
    source = "from google.api_core.exceptions import NotFound\n"
    assert _check(source, path="app/tests/test_service.py") == []
    assert _check(source, path="app/tests/fakes/store.py") == []


def test_genai_errors_import_does_not_suppress_google_api_core_exceptions() -> None:
    source = "from google.api_core.exceptions import NotFound\nfrom google.genai import errors as genai_errors\n"
    findings = _check(source)
    assert [f.line for f in findings] == [1, 2]
