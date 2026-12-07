from pathlib import Path

import pytest
from sarj_rule_contracts import EvaluationCase, ExpectedOutcome, Language
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_credential_delete_on_any_error_status import NoCredentialDeleteOnAnyErrorStatus


_HEAD = """\
import http
from http import HTTPStatus

import httpx
import requests


async def refresh(client: httpx.AsyncClient, store, connection_id: str) -> None:
    response = await client.post("https://auth.example.test/token")
"""
_CASE_PATH = Path("auth/refresh.py")


def _case(body: str, name: str, expected: ExpectedOutcome = ExpectedOutcome.NO_MATCH) -> EvaluationCase:
    return EvaluationCase(name, Language.PYTHON, _HEAD + body, expected)


CASES = (
    _case(
        "    if response.is_error:\n        await store.delete_credential(connection_id)\n",
        "is-error",
        ExpectedOutcome.MATCH,
    ),
    _case(
        "    if response.status_code >= 400:\n        await store.revoke_token(connection_id)\n",
        "status-at-least-400",
        ExpectedOutcome.MATCH,
    ),
    _case(
        "    if response.status_code > 399:\n        await store.remove_oauth_grant(connection_id)\n",
        "status-above-399",
        ExpectedOutcome.MATCH,
    ),
    _case(
        "    if not response.is_success:\n        await store.credentials.delete(connection_id)\n",
        "receiver-names-credential",
        ExpectedOutcome.MATCH,
    ),
    _case(
        "    try:\n        response.raise_for_status()\n    except httpx.HTTPStatusError:\n        await store.delete_credential(connection_id)\n",
        "status-error-handler",
        ExpectedOutcome.MATCH,
    ),
    _case(
        "    if response.is_error:\n        if response.status_code == 400:\n            await store.delete_credential(connection_id)\n",
        "tests-400",
    ),
    _case(
        "    if response.is_error:\n        if response.json().get('error') == 'invalid_grant':\n            await store.delete_credential(connection_id)\n",
        "tests-invalid-grant",
    ),
    _case(
        "    if response.is_error and response.status_code == 400:\n        await store.delete_credential(connection_id)\n",
        "test-mentions-400",
    ),
    _case(
        "    if response.status_code == 400:\n        await store.delete_credential(connection_id)\n", "equality-test"
    ),
    _case(
        "    if response.status_code >= 500:\n        await store.delete_credential(connection_id)\n",
        "server-error-threshold",
        ExpectedOutcome.MATCH,
    ),
    _case(
        "    if response.is_error:\n        await store.mark_credential_stale(connection_id)\n", "non-destructive-call"
    ),
    _case("    if response.is_error:\n        await store.delete_row(connection_id)\n", "non-credential-delete"),
    _case(
        "    if response.is_error:\n        async def later() -> None:\n            await store.delete_credential(connection_id)\n",
        "nested-function",
    ),
    _case(
        "    if response.is_error:\n        await store.delete_credential(connection_id)  # sarj-noqa: SARJ661 -- revoked upstream\n",
        "exact-suppression",
    ),
    _case(
        "    if response.is_error:\n        await store.delete_credential(connection_id)  # sarj-noqa: SARJ574 -- other\n",
        "unrelated-suppression",
        ExpectedOutcome.MATCH,
    ),
    _case(
        "    if not response.ok:\n        await store.delete_credential(connection_id)\n",
        "not-ok",
        ExpectedOutcome.MATCH,
    ),
    _case(
        "    if response.status_code == 200:\n        return\n    elif response.is_error:\n        await store.delete_credential(connection_id)\n",
        "elif-branch",
        ExpectedOutcome.MATCH,
    ),
    _case(
        "    if (reply := response).is_error:\n        await store.delete_credential(connection_id)\n",
        "walrus-subject",
        ExpectedOutcome.MATCH,
    ),
    _case(
        "    try:\n        response.raise_for_status()\n    except httpx.HTTPStatusError as exc:\n        if exc.response.status_code == 400:\n            await store.delete_credential(connection_id)\n",
        "handler-tests-400",
    ),
    _case(
        "    if response.is_error:\n        creds.append(connection_id)\n        await store.delete_credential(connection_id)\n",
        "container-and-delete",
        ExpectedOutcome.MATCH,
    ),
    _case(
        "    if response.status_code != 400:\n        await store.delete_credential(connection_id)\n",
        "not-equal-400-inverts",
        ExpectedOutcome.MATCH,
    ),
    _case(
        "    if response.status_code == 400:\n        return\n    else:\n        await store.delete_credential(connection_id)\n",
        "else-of-equal-400",
        ExpectedOutcome.MATCH,
    ),
    _case(
        "    if response.is_error:\n        if response.status_code != 400:\n            return\n        await store.delete_credential(connection_id)\n",
        "equal-400-in-error-else-guard",
    ),
    _case(
        "    if response.is_error:\n        print(response.text[:400])\n        await store.delete_credential(connection_id)\n",
        "400-only-in-slice",
        ExpectedOutcome.MATCH,
    ),
    _case(
        "    if response.status_code != 200:\n        await store.delete_credential(connection_id)\n",
        "not-equal-200",
        ExpectedOutcome.MATCH,
    ),
    _case(
        "    if response.is_error and connection_id:\n        await store.delete_credential(connection_id)\n",
        "and-combination",
        ExpectedOutcome.MATCH,
    ),
    _case(
        "    if response.is_error or response.status_code >= 500:\n        await store.delete_credential(connection_id)\n",
        "or-all-errors",
        ExpectedOutcome.MATCH,
    ),
    _case(
        "    if response.is_success:\n        return\n    else:\n        await store.delete_credential(connection_id)\n",
        "else-of-success",
        ExpectedOutcome.MATCH,
    ),
    _case(
        "    if response.status_code == 200:\n        pass\n    else:\n        await store.delete_credential(connection_id)\n",
        "else-of-ok-equality",
        ExpectedOutcome.MATCH,
    ),
    _case(
        "    if response.is_success:\n        return\n    await store.delete_credential(connection_id)\n",
        "early-return",
        ExpectedOutcome.MATCH,
    ),
    _case(
        "    if 400 <= response.status_code:\n        await store.delete_credential(connection_id)\n",
        "reversed-compare",
        ExpectedOutcome.MATCH,
    ),
    _case(
        "    if response.status_code in (429, 503):\n        await store.delete_credential(connection_id)\n",
        "rate-limit-in",
        ExpectedOutcome.MATCH,
    ),
    _case(
        "    if response.status_code >= http.HTTPStatus.BAD_REQUEST:\n        await store.delete_credential(connection_id)\n",
        "statuserror-attribute",
        ExpectedOutcome.MATCH,
    ),
    _case(
        "    if response.is_error:\n        if response.status_code == 401:\n            await store.delete_credential(connection_id)\n",
        "401-permanent",
    ),
    _case(
        "    if response.is_error:\n        if response.status_code in (401, 403):\n            await store.delete_credential(connection_id)\n",
        "403-in-tuple-permanent",
    ),
    _case(
        "    if response.is_error:\n        if response.status_code == HTTPStatus.UNAUTHORIZED:\n            await store.delete_credential(connection_id)\n",
        "httpstatus-unauthorized",
    ),
    _case(
        "    if response.is_error:\n        if 'invalid_grant' in response.text:\n            await store.delete_credential(connection_id)\n",
        "invalid-grant-in-text",
    ),
    _case(
        "    if response.is_error:\n        if response.status_code != 400:\n            return\n        else:\n            await store.delete_credential(connection_id)\n",
        "else-of-not-equal-400",
    ),
    _case(
        "    if response.is_error:\n        self._token_cache.invalidate()\n",
        "cache-invalidate",
    ),
    _case(
        "    if response.is_error:\n        cancellation_token.remove_callback(connection_id)\n",
        "cancellation-token-callback",
    ),
    _case(
        "    if response.is_error:\n        await oauth_client.delete(url)\n",
        "oauth-client-delete",
    ),
    _case(
        "    try:\n        response.raise_for_status()\n    except requests.RequestException:\n        await store.delete_credential(connection_id)\n",
        "requests-exception",
        ExpectedOutcome.MATCH,
    ),
    _case(
        "    try:\n        response.raise_for_status()\n    except* httpx.HTTPStatusError:\n        await store.delete_credential(connection_id)\n",
        "except-star",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "generated",
        Language.PYTHON,
        "# @generated\n" + _HEAD + "    if response.is_error:\n        await store.delete_credential(connection_id)\n",
    ),
    EvaluationCase("malformed", Language.PYTHON, _HEAD.replace("async def refresh(", "async def refresh:(")),
)


@pytest.mark.parametrize("case", CASES, ids=tuple(case.case_id for case in CASES))
def test_labeled_cases(case: EvaluationCase) -> None:
    findings = NoCredentialDeleteOnAnyErrorStatus().check(_CASE_PATH, case.source)
    assert len(findings) == (1 if case.expected is ExpectedOutcome.MATCH else 0)
    assert all(finding.severity is Severity.WARNING and not finding.fixes for finding in findings)


@pytest.mark.parametrize("path", [Path("auth/test_refresh.py"), Path("auth/conftest.py")])
def test_test_sources_are_excluded(path: Path) -> None:
    source = _HEAD + "    if response.is_error:\n        await store.delete_credential(connection_id)\n"
    assert NoCredentialDeleteOnAnyErrorStatus().check(path, source) == []


def test_documented_examples() -> None:
    verify_native_rule(NoCredentialDeleteOnAnyErrorStatus, analyze)
