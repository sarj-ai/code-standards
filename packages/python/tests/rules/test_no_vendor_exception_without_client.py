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


def _assert_warning(finding: Diagnostic, source: str, *, line: int = 1, col: int = 1) -> None:
    assert (finding.line, finding.col, finding.code, finding.severity) == (line, col, "SARJ757", Severity.WARNING)
    assert f"`{source}`" in finding.message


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
        ("from google.api_core import exceptions\n", "google.api_core.exceptions"),
        ("from google.auth import exceptions\n", "google.auth.exceptions"),
        ("from botocore import exceptions\n", "botocore.exceptions"),
        (
            (
                "from slack_sdk import errors as vendor_errors\n"
                "def deliver(port):\n"
                "    try:\n"
                "        return port.send()\n"
                "    except vendor_errors.SlackApiError:\n"
                "        return None\n"
            ),
            "slack_sdk.errors",
        ),
        ("from stripe import error\n", "stripe.error"),
        ("from stripe import _error\n", "stripe._error"),
        ("from stripe import _error, error\n", "stripe._error"),
        ("from twilio.base import exceptions\n", "twilio.base.exceptions"),
        ("from resend import exceptions\n", "resend.exceptions"),
        ("from openai import _exceptions\n", "openai._exceptions"),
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
        "google-api-core-parent",
        "google-auth-parent",
        "botocore-parent",
        "slack-sdk-parent-alias",
        "stripe-public-parent",
        "stripe-private-parent",
        "stripe-two-exception-modules",
        "twilio-parent",
        "resend-parent",
        "openai-parent",
    ],
)
def test_reports_vendor_exception_import_without_client(source: str, expected_source: str) -> None:
    [finding] = _check(source)
    _assert_warning(finding, expected_source)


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
        "from google.api_core import exceptions\nfrom google.cloud import storage\n",
        "from google.auth import credentials, exceptions\n",
        "from botocore import exceptions, session\n",
        "from slack_sdk import WebClient, errors as vendor_errors\n",
        "from stripe import Charge, error\n",
        "from stripe import StripeClient, _error\n",
        "from twilio.base import exceptions\nfrom twilio.rest import Client\n",
        "from resend import exceptions\nimport resend\n",
        "from openai import AsyncOpenAI, _exceptions\n",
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
        "google-api-core-parent-adapter",
        "google-auth-parent-adapter",
        "botocore-parent-adapter",
        "slack-parent-adapter",
        "stripe-public-parent-adapter",
        "stripe-private-parent-adapter",
        "twilio-parent-adapter",
        "resend-parent-adapter",
        "openai-parent-adapter",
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


def test_exception_only_parent_import_does_not_count_as_client() -> None:
    source = "from slack_sdk import errors\nfrom slack_sdk.errors import SlackApiError\n"
    parent, direct = _check(source)
    _assert_warning(parent, "slack_sdk.errors")
    _assert_warning(direct, "slack_sdk.errors", line=2)


def test_openai_parent_import_checks_both_exception_bindings() -> None:
    source = (
        "from openai import _exceptions as errors, APIError as PublicAPIError\n"
        "from fastapi import FastAPI\n"
        "def install(app: FastAPI, handler) -> None:\n"
        "    app.add_exception_handler(errors.OpenAIError, handler)\n"
        "    app.add_exception_handler(PublicAPIError, handler)\n"
    )
    assert _check(source) == []

    [finding] = _check(source + "def is_api_error(error):\n    return isinstance(error, PublicAPIError)\n")
    _assert_warning(finding, "openai._exceptions")


def test_reports_exception_import_in_deeply_nested_elif_blocks() -> None:
    elif_count = 1_200
    source = (
        "condition = False\nif condition:\n    pass\n"
        + "elif condition:\n    pass\n" * elif_count
        + "else:\n    from slack_sdk.errors import SlackApiError\n"
    )
    [finding] = _check(source)
    _assert_warning(finding, "slack_sdk.errors", line=2 * elif_count + 5, col=5)


def test_skips_test_files() -> None:
    source = "from google.api_core.exceptions import NotFound\n"
    assert _check(source, path="app/tests/test_service.py") == []
    assert _check(source, path="app/tests/fakes/store.py") == []


def test_genai_errors_import_does_not_suppress_google_api_core_exceptions() -> None:
    source = "from google.api_core.exceptions import NotFound\nfrom google.genai import errors as genai_errors\n"
    findings = _check(source)
    assert [f.line for f in findings] == [1, 2]
