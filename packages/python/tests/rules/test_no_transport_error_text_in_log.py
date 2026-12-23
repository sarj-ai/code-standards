from pathlib import Path

import pytest
from sarj_rule_contracts import EvaluationCase, ExpectedOutcome, Language
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_transport_error_text_in_log import NoTransportErrorTextInLog


_HEAD = """\
import logging

import httpx

logger = logging.getLogger(__name__)


async def push(client: httpx.AsyncClient, payload: dict[str, str]) -> None:
    try:
        response = await client.post("https://api.example.test/contacts", json=payload)
        response.raise_for_status()
"""
_CASE_PATH = Path("sync/contacts.py")
_DIRECT_LOGS = frozenset(
    {
        "log-str",
        "log-f-string",
        "log-bare-name",
        "log-keyword-repr",
        "tuple-member",
        "imported-name",
        "unrelated-suppression",
        "urllib3-handler",
        "httpcore-handler",
        "too-many-redirects",
    }
)


def _case(
    handler: str, name: str, expected: ExpectedOutcome = ExpectedOutcome.NO_MATCH, *, head: str = _HEAD
) -> EvaluationCase:
    return EvaluationCase(name, Language.PYTHON, head + handler, expected)


CASES = (
    _case(
        "    except httpx.HTTPError as exc:\n        logger.warning('failed: %s', str(exc))\n",
        "log-str",
        ExpectedOutcome.MATCH,
    ),
    _case(
        "    except httpx.HTTPError as exc:\n        logger.warning(f'failed: {exc}')\n",
        "log-f-string",
        ExpectedOutcome.MATCH,
    ),
    _case(
        "    except httpx.HTTPError as exc:\n        logger.warning('failed: %s', exc)\n",
        "log-bare-name",
        ExpectedOutcome.MATCH,
    ),
    _case(
        "    except httpx.HTTPError as exc:\n        logger.warning('failed', error=repr(exc))\n",
        "log-keyword-repr",
        ExpectedOutcome.MATCH,
    ),
    _case(
        "    except httpx.HTTPError as exc:\n        logger.bind(error=str(exc)).warning('failed')\n",
        "bound-keyword",
        ExpectedOutcome.MATCH,
    ),
    _case(
        "    except httpx.HTTPError as exc:\n        message = f'failed: {exc}'\n        raise RuntimeError(message) from exc\n",
        "alias-into-raise",
        ExpectedOutcome.MATCH,
    ),
    _case(
        "    except httpx.HTTPError as exc:\n        raise RuntimeError(str(exc)) from exc\n",
        "raise-str",
        ExpectedOutcome.MATCH,
    ),
    _case(
        "    except httpx.HTTPStatusError as exc:\n        logger.warning('failed: %s', exc.response.text)\n",
        "exception-response-text",
        ExpectedOutcome.MATCH,
    ),
    _case(
        "    except (ValueError, httpx.TimeoutException) as exc:\n        logger.warning('failed: %s', exc)\n",
        "tuple-member",
        ExpectedOutcome.MATCH,
    ),
    _case(
        "    except httpx.HTTPError as exc:\n        logger.warning('failed: %s', exc)\n".replace(
            "httpx.HTTPError", "HTTPError"
        ),
        "imported-name",
        ExpectedOutcome.MATCH,
        head=_HEAD.replace("import httpx\n", "import httpx\nfrom httpx import HTTPError\n"),
    ),
    _case(
        "    except httpx.HTTPError as exc:\n        logger.warning('failed: %s', response.text)\n",
        "response-text-in-handler",
        ExpectedOutcome.MATCH,
    ),
    _case(
        "    except httpx.HTTPError as exc:\n        logger.warning('failed: %s', type(exc).__name__)\n",
        "exception-type-only",
    ),
    _case(
        "    except httpx.HTTPStatusError as exc:\n        logger.warning('failed', status=exc.response.status_code)\n",
        "status-code-only",
    ),
    _case("    except httpx.HTTPError as exc:\n        logger.warning('failed', exc_info=exc)\n", "traceback-keyword"),
    _case(
        "    except httpx.HTTPError as exc:\n        raise RuntimeError('failed') from exc\n", "chained-fixed-message"
    ),
    _case("    except ValueError as exc:\n        logger.warning('failed: %s', exc)\n", "unrelated-exception"),
    _case("    except Exception as exc:\n        logger.warning('failed: %s', exc)\n", "broad-exception"),
    _case(
        "    except httpx.HTTPError as exc:\n        def later() -> str:\n            return str(exc)\n        logger.warning('failed')\n",
        "nested-function",
    ),
    _case(
        "    except httpx.HTTPError as exc:\n        logger.warning('failed: %s', exc)  # sarj-noqa: SARJ660 -- test double\n",
        "exact-suppression",
    ),
    _case(
        "    except httpx.HTTPError as exc:\n        logger.warning('failed: %s', exc)  # sarj-noqa: SARJ574 -- other\n",
        "unrelated-suppression",
        ExpectedOutcome.MATCH,
    ),
    _case(
        "    except httpx.HTTPError as exc:\n        message: str = f'failed: {exc}'\n        raise RuntimeError(message) from exc\n",
        "annotated-alias",
        ExpectedOutcome.MATCH,
    ),
    _case(
        "    except httpx.HTTPError as exc:\n        if (message := str(exc)):\n            logger.warning(message)\n",
        "walrus-alias",
        ExpectedOutcome.MATCH,
    ),
    _case(
        "    except httpx.HTTPError as exc:\n        errors = [str(exc)]\n        logger.warning('failed %s', errors)\n",
        "list-literal-alias",
        ExpectedOutcome.MATCH,
    ),
    _case(
        "    except httpx.HTTPError as exc:\n        failures = []\n        failures.append(str(exc))\n        logger.warning('failed %s', failures)\n",
        "append-container-not-followed",
    ),
    _case(
        "    except httpx.HTTPError as exc:\n        logger.warning('failed: %s', {'error': exc}['error'])\n",
        "dict-literal-subscript",
        ExpectedOutcome.MATCH,
    ),
    _case(
        "    except httpx.HTTPError as exc:\n        logger.warning('failed: %s', str(exc)[:200])\n",
        "slice-of-str",
        ExpectedOutcome.MATCH,
    ),
    _case(
        "    except httpx.HTTPError as exc:\n        logger.warning('failed: %s', exc.response.text[:200])\n",
        "slice-of-response-text",
        ExpectedOutcome.MATCH,
    ),
    _case(
        "    except httpx.HTTPError as exc:\n        logger.warning('failed: %s', exc.request.url)\n",
        "request-url",
        ExpectedOutcome.MATCH,
    ),
    _case(
        "    except httpx.HTTPError as exc:\n        logger.warning('failed: %s', exc.args[0])\n",
        "exception-args",
        ExpectedOutcome.MATCH,
    ),
    _case(
        "    except httpx.HTTPError as exc:\n        logger.warning('failed: %s', exc.response.json())\n",
        "response-json",
        ExpectedOutcome.MATCH,
    ),
    _case(
        "    except httpx.HTTPError as exc:\n        logger.warning('failed: %s', str(exc) if exc else '')\n",
        "conditional-expression",
        ExpectedOutcome.MATCH,
    ),
    _case(
        "    except httpx.HTTPError as exc:\n        logger.warning('failed: %s', (message := str(exc)))\n",
        "inline-walrus",
        ExpectedOutcome.MATCH,
    ),
    _case(
        "    except aiohttp.ClientError as exc:\n        logger.warning('failed: %s', exc.message)\n",
        "aiohttp-message",
        ExpectedOutcome.MATCH,
        head=_HEAD.replace("import httpx\n", "import httpx\nimport aiohttp\n"),
    ),
    _case(
        "    except httpx.HTTPError:\n        async with session.get('https://api.example.test/x') as resp:\n            body = await resp.text()\n        logger.warning('body %s', body)\n",
        "aiohttp-body-call",
        ExpectedOutcome.MATCH,
    ),
    _case(
        "    except urllib3.exceptions.HTTPError as exc:\n        logger.warning('failed: %s', exc)\n",
        "urllib3-handler",
        ExpectedOutcome.MATCH,
        head=_HEAD.replace("import httpx\n", "import httpx\nimport urllib3\n"),
    ),
    _case(
        "    except httpcore.ConnectError as exc:\n        logger.warning('failed: %s', exc)\n",
        "httpcore-handler",
        ExpectedOutcome.MATCH,
        head=_HEAD.replace("import httpx\n", "import httpx\nimport httpcore\n"),
    ),
    _case(
        "    except httpx.HTTPError as exc:\n        logger.warning('failed: {}'.format(exc))\n",
        "format-method",
        ExpectedOutcome.MATCH,
    ),
    _case(
        "    except httpx.HTTPError as exc:\n        logger.warning('failed: %s' % exc)\n",
        "percent-format",
        ExpectedOutcome.MATCH,
    ),
    _case(
        "    except* httpx.HTTPError as exc:\n        logger.warning('failed: %s', exc)\n",
        "except-star",
        ExpectedOutcome.MATCH,
    ),
    _case(
        "    except httpx.TooManyRedirects as exc:\n        logger.warning('failed: %s', exc)\n",
        "too-many-redirects",
        ExpectedOutcome.MATCH,
    ),
    _case(
        "    except httpx.HTTPError as exc:\n        reply: httpx.Response = await client.get('https://api.example.test/x')\n        logger.warning('body %s', reply.text)\n",
        "annotated-response",
        ExpectedOutcome.MATCH,
    ),
    _case(
        "    except httpx.HTTPError as exc:\n        if (reply := await client.get('https://api.example.test/x')):\n            logger.warning('body %s', reply.content)\n",
        "walrus-response",
        ExpectedOutcome.MATCH,
    ),
    _case(
        "    except httpx.HTTPError:\n        async with httpx.AsyncClient() as c:\n            reply = await c.get(build())\n        logger.warning('body %s', reply.text)\n",
        "client-from-context-manager",
        ExpectedOutcome.MATCH,
    ),
    _case(
        "    except httpx.HTTPError as exc:\n        message = str(exc)\n        message = 'fixed'\n        logger.warning(message)\n",
        "taint-cleared-by-constant",
    ),
    _case(
        "    except httpx.HTTPError as exc:\n        try:\n            parse()\n        except ValueError as exc:\n            logger.warning('bad: %s', exc)\n",
        "nested-handler-rebinds-name",
    ),
    _case(
        "    except httpx.HTTPError:\n        message = db_session.get(Message, 1)\n        logger.warning('x %s', message.content)\n",
        "db-session-get",
    ),
    _case(
        "    except httpx.HTTPError:\n        cached = redis_client.get('key')\n        logger.warning('x %s', cached.text)\n",
        "redis-client-get",
    ),
    _case(
        "    except httpx.HTTPError:\n        logger.warning('x %s', llm_client.send(prompt).text)\n",
        "llm-client-send",
    ),
    EvaluationCase(
        "no-http-library",
        Language.PYTHON,
        "import logging\nlogger = logging.getLogger('x')\n\ndef f(e):\n    try:\n        pass\n    except OSError as exc:\n        logger.warning('x %s', exc)\n",
    ),
    EvaluationCase(
        "generated",
        Language.PYTHON,
        "# @generated\n" + _HEAD + "    except httpx.HTTPError as exc:\n        logger.warning('x %s', exc)\n",
    ),
    EvaluationCase("malformed", Language.PYTHON, _HEAD.replace("async def push(", "async def push:(")),
)


@pytest.mark.parametrize("case", CASES, ids=tuple(case.case_id for case in CASES))
def test_labeled_cases(case: EvaluationCase) -> None:
    findings = NoTransportErrorTextInLog().check(_CASE_PATH, case.source)
    assert len(findings) == (1 if case.expected is ExpectedOutcome.MATCH else 0)
    expected_severity = Severity.ERROR if case.case_id in _DIRECT_LOGS else Severity.WARNING
    assert all(finding.severity is expected_severity and not finding.fixes for finding in findings)


@pytest.mark.parametrize(
    ("handler", "expected_severity"),
    [
        pytest.param(
            "    except (ValueError, httpx.HTTPError) as exc:\n        logger.warning('failed', error=str(exc))\n",
            Severity.ERROR,
            id="mixed-handler",
        ),
        pytest.param(
            "    except (ValueError, httpx.HTTPError) as exc:\n"
            "        if isinstance(exc, ValueError):\n"
            "            logger.warning('failed', error=str(exc))\n",
            Severity.WARNING,
            id="narrowed-local-error",
        ),
        pytest.param(
            "    except httpx.HTTPError as exc:\n        exc = ValueError('fixed')\n"
            "        logger.warning('failed', error=str(exc))\n",
            Severity.WARNING,
            id="rebound-error",
        ),
        pytest.param(
            "    except httpx.HTTPError as exc:\n        str = sanitize\n        logger.warning('failed', error=str(exc))\n",
            Severity.WARNING,
            id="shadowed-builtin",
        ),
        pytest.param(
            "    except httpx.HTTPError as exc:\n        repr = sanitize\n        logger.warning(f'failed: {repr(exc)}')\n",
            Severity.WARNING,
            id="shadowed-repr",
        ),
        pytest.param(
            "    except httpx.HTTPError as exc:\n        logger.warning(f'failed: {str(exc)}')\n",
            Severity.ERROR,
            id="f-string-of-str",
        ),
        pytest.param(
            "    except* httpx.HTTPError as exc:\n        logger.warning('failed', error=str(exc))\n",
            Severity.WARNING,
            id="exception-group",
        ),
    ],
)
def test_direct_exception_coercion_severity(handler: str, expected_severity: Severity) -> None:
    [finding] = NoTransportErrorTextInLog().check(_CASE_PATH, _HEAD + handler)
    assert finding.severity is expected_severity


_RESPONSE_BODY = """\
import logging

import requests

logger = logging.getLogger(__name__)


def lookup(session: requests.Session, number: str) -> None:
    reply = session.get("https://api.example.test/lookup", params={"number": number})
    if reply.status_code >= 400:
        logger.error("lookup failed: %s", reply.text)
"""


def test_response_body_of_local_http_call() -> None:
    [finding] = NoTransportErrorTextInLog().check(_CASE_PATH, _RESPONSE_BODY)
    assert (
        finding.line == _RESPONSE_BODY.splitlines().index('        logger.error("lookup failed: %s", reply.text)') + 1
    )


_CLASS_CLIENT = """\
import httpx


class Client:
    def __init__(self, base_url: str) -> None:
        self._client: httpx.AsyncClient | None = None

    async def open(self) -> None:
        self._client = httpx.AsyncClient()

    async def request(self, method: str, path: str) -> None:
        response = await self._client.request(method, path)
        raise RuntimeError(response.text[:200])
"""


@pytest.mark.parametrize(
    ("old", "new", "expected"),
    [
        pytest.param("", "", 1, id="annotated-optional"),
        pytest.param("self._client: httpx.AsyncClient | None = None", "self._client = None", 1, id="created-later"),
        pytest.param(
            "class Client:\n", "class Client:\n    _client: httpx.AsyncClient\n\n", 1, id="class-body-annotation"
        ),
        pytest.param("self._client = httpx.AsyncClient()", "self._client = connect()", 1, id="annotation-decides"),
        pytest.param("response.text[:200]", "str(response.status_code)", 0, id="status-only"),
        pytest.param("self._client.request", "self._parser.request", 0, id="other-attribute"),
    ],
)
def test_response_body_from_client_held_by_class(old: str, new: str, expected: int) -> None:
    findings = NoTransportErrorTextInLog().check(_CASE_PATH, _CLASS_CLIENT.replace(old, new) if old else _CLASS_CLIENT)
    assert [finding.severity for finding in findings] == [Severity.WARNING] * expected


@pytest.mark.parametrize(
    "assignment",
    [
        "self._client = connect()",
        "self._client = self._other = connect()",
        "self._client, self._other = connect(), 1",
        "self._client = httpx.AsyncClient",
        "self._client = base_url or httpx.AsyncClient()",
        "with connect() as self._client:\n            pass",
    ],
)
def test_attribute_that_can_hold_another_object_is_ignored(assignment: str) -> None:
    source = _CLASS_CLIENT.replace("self._client: httpx.AsyncClient | None = None", assignment)
    assert NoTransportErrorTextInLog().check(_CASE_PATH, source) == []


@pytest.mark.parametrize("annotation", ["httpx.AsyncClient", "httpx.AsyncClient | None"])
def test_response_body_from_injected_client(annotation: str) -> None:
    source = _CLASS_CLIENT.replace("base_url: str", f"client: {annotation}").replace(
        "self._client: httpx.AsyncClient | None = None", "self._client = client or httpx.AsyncClient()"
    )
    assert len(NoTransportErrorTextInLog().check(_CASE_PATH, source)) == 1
    source = source.replace("client or httpx.AsyncClient()", "client")
    assert len(NoTransportErrorTextInLog().check(_CASE_PATH, source)) == 1
    source = source.replace("self._client = client\n", "client = wrap(client)\n        self._client = client\n")
    assert NoTransportErrorTextInLog().check(_CASE_PATH, source) == []


def test_body_of_unrelated_object_is_ignored() -> None:
    source = _RESPONSE_BODY.replace("session.get(", "parser.parse(")
    assert NoTransportErrorTextInLog().check(_CASE_PATH, source) == []


def test_each_sink_is_reported_once() -> None:
    source = (
        _HEAD + "    except httpx.HTTPError as exc:\n        logger.warning('failed: %s', str(exc), response.text)\n"
    )
    [finding] = NoTransportErrorTextInLog().check(_CASE_PATH, source)
    assert finding.severity is Severity.ERROR


def test_advisory_log_call_inside_raise_keeps_log_message() -> None:
    source = _HEAD + "    except httpx.HTTPError as exc:\n        raise logger.error('failed: %s', exc)\n"
    [finding] = NoTransportErrorTextInLog().check(_CASE_PATH, source)
    assert finding.severity is Severity.WARNING
    assert finding.message.startswith("This log call")


@pytest.mark.parametrize("path", [Path("sync/test_contacts.py"), Path("sync/conftest.py")])
def test_test_sources_are_excluded(path: Path) -> None:
    source = _HEAD + "    except httpx.HTTPError as exc:\n        logger.warning('failed: %s', exc)\n"
    assert NoTransportErrorTextInLog().check(path, source) == []


def test_documented_examples() -> None:
    verify_native_rule(NoTransportErrorTextInLog, analyze)
