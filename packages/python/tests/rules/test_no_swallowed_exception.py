from typing import TYPE_CHECKING

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_swallowed_exception import NoSwallowedException


if TYPE_CHECKING:
    from pathlib import Path

    from sarj_python_lint.rule_base import Diagnostic


_HEADER = "import logging\n\nimport httpx\nfrom loguru import logger as loguru_logger\n\nlogger = logging.getLogger(__name__)\n\n"
_CLEANUP = (
    _HEADER
    + "def delete(path: str) -> None:\n"
    + "    try:\n"
    + "        remove(path)\n"
    + "    except (httpx.HTTPError, OSError) as error:\n"
    + "        logger.debug('cleanup unavailable', extra={'error_type': type(error).__name__})\n"
)
_STRUCTLOG_CLEANUP = _CLEANUP.replace("import logging", "import structlog").replace(
    "logging.getLogger(__name__)", "structlog.get_logger()"
)


def _findings(tmp_path: Path, source: str, name: str = "cleanup.py") -> list[Diagnostic]:
    path = tmp_path / "app" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source)
    return analyze(["no-swallowed-exception"], [path])


def test_documented_examples() -> None:
    verify_native_rule(NoSwallowedException, analyze)


@pytest.mark.parametrize(
    "source",
    [
        _CLEANUP,
        _CLEANUP.replace("logger.debug", "loguru_logger.debug"),
        _CLEANUP.replace("logger.debug", "loguru_logger.bind(path=path).trace"),
        _CLEANUP.replace("logger.debug", "logging.debug"),
        _CLEANUP.replace("logger.debug", "self._log.debug").replace("def delete(path", "def delete(self, path"),
        _CLEANUP.replace("logger.debug", "logging.getLogger(__name__).debug"),
        _CLEANUP + "        return\n",
        _CLEANUP + "        return None\n",
        _CLEANUP + "        pass\n",
        _CLEANUP.replace("(httpx.HTTPError, OSError)", "OSError"),
        _CLEANUP.replace("(httpx.HTTPError, OSError)", "httpx.HTTPError"),
        _CLEANUP.replace(
            "def delete(path: str) -> None:\n", "def delete(paths: list[str]) -> None:\n    for path in paths:\n"
        )
        .replace("\n    try:", "\n        try:")
        .replace("\n        remove(path)", "\n            remove(path)")
        .replace("\n    except", "\n        except")
        .replace("\n        logger.debug", "\n            logger.debug")
        + "            continue\n",
        _CLEANUP.replace("def delete", "async def delete").replace("remove(path)", "await remove(path)"),
        _CLEANUP.replace("    try:", "    try:  # noqa: SARJ999 unrelated"),
    ],
    ids=[
        "stdlib-logger",
        "loguru",
        "loguru-bound-trace",
        "logging-module",
        "instance-logger",
        "logger-factory",
        "bare-return",
        "return-none",
        "pass",
        "builtin-type",
        "imported-attribute",
        "loop-continue",
        "async",
        "unrelated-comment",
    ],
)
def test_debug_only_handlers_warn(tmp_path: Path, source: str) -> None:
    assert [(finding.code, finding.severity) for finding in _findings(tmp_path, source)] == [
        ("SARJ597", Severity.ERROR)
    ]


@pytest.mark.parametrize(
    "source",
    [
        _CLEANUP.replace("logger.debug", "logger.warning"),
        _CLEANUP.replace("logger.debug", "logger.info"),
        _CLEANUP.replace("logger.debug", "logger.exception"),
        _CLEANUP.replace("})\n", "}, exc_info=True)\n"),
        _CLEANUP.replace("})\n", "}, exc_info=error)\n"),
        _CLEANUP.replace("logger.debug", "loguru_logger.opt(exception=error).debug"),
        _CLEANUP.replace("logger.debug", "loguru_logger.opt(exception=error).bind(exception=False).debug"),
        _CLEANUP.replace("logger.debug", "loguru_logger.opt(exception=False).opt(exception=error).debug"),
        _CLEANUP.replace("logger.debug", "loguru_logger.opt(**options).debug"),
        _STRUCTLOG_CLEANUP.replace("logger.debug", "logger.bind(exc_info=error).debug"),
        _STRUCTLOG_CLEANUP.replace("logger.debug", "logger.bind(**fields).debug"),
        _STRUCTLOG_CLEANUP.replace("logger.debug", "logger.bind(exc_info=False).bind(exc_info=error).debug"),
        _CLEANUP.replace("})\n", "}, **fields)\n"),
        _CLEANUP + "        raise\n",
        _CLEANUP + "        raise CleanupError(path) from error\n",
        _CLEANUP + "        return False\n",
        _CLEANUP.replace("-> None", "-> bool | None") + "        return None\n",
        _CLEANUP.replace(" -> None", "") + "        return\n",
        _CLEANUP + "        failures.append(error)\n",
        _CLEANUP + "        metrics.increment('cleanup_failed')\n",
        _CLEANUP.replace("        logger.debug", "        if retriable(error):\n            logger.debug").replace(
            "})\n", "})\n        raise\n"
        ),
        _CLEANUP.replace("logger.debug(", "audit.debug("),
        _CLEANUP.replace(
            "        logger.debug('cleanup unavailable', extra={'error_type': type(error).__name__})\n",
            "        pass\n",
        ),
        _CLEANUP.replace("(httpx.HTTPError, OSError) as error", "Exception as error"),
        _CLEANUP.replace("(httpx.HTTPError, OSError) as error", "(OSError, Exception) as error"),
        _CLEANUP.replace("(httpx.HTTPError, OSError) as error", "BaseException as error"),
        _CLEANUP.replace(" as error:", ":").replace("(httpx.HTTPError, OSError)", "").replace("except :", "except:"),
        _CLEANUP.replace("(httpx.HTTPError, OSError)", "ImportError"),
        _CLEANUP.replace("(httpx.HTTPError, OSError)", "(OSError, KeyError)"),
        _CLEANUP.replace("(httpx.HTTPError, OSError)", "FileNotFoundError"),
        _CLEANUP.replace("(httpx.HTTPError, OSError)", "asyncio.CancelledError").replace(
            "import logging\n", "import asyncio\nimport logging\n"
        ),
        _CLEANUP.replace("(httpx.HTTPError, OSError)", "_GoneError").replace(
            "def delete", "class _GoneError(Exception):\n    pass\n\n\ndef delete"
        ),
        _CLEANUP.replace("(httpx.HTTPError, OSError)", "CLEANUP_ERRORS").replace(
            "def delete", "CLEANUP_ERRORS = (OSError,)\n\n\ndef delete"
        ),
        _CLEANUP.replace("(httpx.HTTPError, OSError)", "Unknown"),
        _CLEANUP.replace("(httpx.HTTPError, OSError)", "errors[0]"),
        _CLEANUP.replace(" as error:", " as error:  # sarj-noqa: SARJ597 -- teardown has no reader"),
        "from unknown import *\n" + _CLEANUP,
        _CLEANUP.replace("logger = ", "OSError = KeyError\nlogger = ").replace("httpx.HTTPError, ", ""),
    ],
    ids=[
        "warning",
        "info",
        "exception",
        "exc-info-true",
        "exc-info-object",
        "loguru-opt-exception",
        "loguru-bound-with-traceback",
        "last-loguru-opt-enables-traceback",
        "loguru-dynamic-options",
        "structlog-bound-traceback",
        "structlog-unpacked-binding",
        "structlog-last-binding-enables-traceback",
        "splatted-fields",
        "reraise",
        "translated",
        "observable-false",
        "optional-return",
        "unannotated-return",
        "collected",
        "metric",
        "compound",
        "non-logger-receiver",
        "pass-only",
        "broad-exception",
        "broad-in-tuple",
        "base-exception",
        "bare",
        "import-probe",
        "expected-lookup",
        "file-not-found",
        "cancelled",
        "module-local-class",
        "tuple-alias",
        "unresolved-name",
        "dynamic-expression",
        "suppressed",
        "wildcard-import",
        "shadowed-builtin",
    ],
)
def test_visible_or_deliberate_handlers_pass(tmp_path: Path, source: str) -> None:
    assert _findings(tmp_path, source) == []


@pytest.mark.parametrize(
    "source",
    [
        _CLEANUP.replace("})\n", "}, exc_info=False)\n"),
        _CLEANUP.replace("})\n", "}, exc_info=None)\n"),
        _CLEANUP.replace("})\n", "}, exc_info=0)\n"),
        _CLEANUP.replace("})\n", "}, exc_info=())\n"),
        _CLEANUP.replace("logger.debug", "loguru_logger.opt(exception=False).trace"),
        _CLEANUP.replace("logger.debug", "loguru_logger.opt(exception=None).debug"),
        _CLEANUP.replace("logger.debug", "loguru_logger.bind(exception=error).debug"),
        _CLEANUP.replace("logger.debug", "loguru_logger.opt(exception=error).opt(exception=False).debug"),
        _CLEANUP.replace("logger.debug", "loguru_logger.debug").replace("})\n", "}, exc_info=True)\n"),
        _STRUCTLOG_CLEANUP.replace("logger.debug", "logger.bind(exc_info=error).bind(exc_info=False).debug"),
        _STRUCTLOG_CLEANUP.replace("logger.debug", "logger.bind(exc_info=error).debug").replace(
            "})\n", "}, exc_info=False)\n"
        ),
    ],
    ids=[
        "exc-info-false",
        "exc-info-none",
        "exc-info-zero",
        "exc-info-empty-tuple",
        "loguru-opt-false",
        "loguru-opt-none",
        "loguru-bound-exception-field",
        "last-loguru-opt-clears-traceback",
        "loguru-log-call-exception-field",
        "structlog-last-binding-clears-traceback",
        "structlog-log-call-clears-traceback",
    ],
)
def test_disabled_exception_logging_is_still_hidden(tmp_path: Path, source: str) -> None:
    assert [finding.code for finding in _findings(tmp_path, source)] == ["SARJ597"]


@pytest.mark.parametrize("name", ["test_cleanup.py", "conftest.py"])
def test_tests_are_excluded(tmp_path: Path, name: str) -> None:
    assert _findings(tmp_path, _CLEANUP, name) == []


def test_generated_sources_abstain(tmp_path: Path) -> None:
    assert _findings(tmp_path, "# Code generated by tool. DO NOT EDIT.\n" + _CLEANUP) == []


_TRY = "            response = await client.delete(call_id)\n            response.raise_for_status()\n"
_HANDLER = "        except httpx.HTTPError:\n            continue\n"
_DROPPED = (
    "import asyncio\n\nimport httpx\n\n\n"
    "async def cancel(client: httpx.AsyncClient, call_ids: list[str]) -> None:\n"
    "    for call_id in call_ids:\n"
    "        try:\n" + _TRY + _HANDLER
)
_CONSTANT = _DROPPED.replace("except httpx.HTTPError", "except _UPSTREAM").replace(
    "async def", "_UPSTREAM = (httpx.HTTPError, httpx.InvalidURL)\n\n\nasync def"
)


@pytest.mark.parametrize(
    "source",
    [
        _DROPPED,
        _DROPPED.replace("for call_id in", "async for call_id in").replace("continue\n", "pass\n"),
        _DROPPED.replace("httpx.HTTPError:", "(httpx.HTTPStatusError, httpx.TransportError) as error:"),
        _CONSTANT,
        _DROPPED.replace("httpx.HTTPError", "httpx.TimeoutException"),
        _DROPPED.replace("import httpx\n", "import httpx\nimport smtplib\n").replace(
            "httpx.HTTPError", "smtplib.SMTPException"
        ),
        _DROPPED.replace("import httpx\n", "import httpx\nfrom redis.exceptions import RedisError\n").replace(
            "except httpx.HTTPError", "except RedisError"
        ),
        _DROPPED + "\n\ndef other(response: str) -> str:\n    return response\n",
    ],
    ids=[
        "for-continue",
        "async-for-pass",
        "tuple",
        "tuple-constant",
        "client-timeout",
        "smtp",
        "from-import",
        "name-read-in-another-function",
    ],
)
def test_dropped_loop_items_warn(tmp_path: Path, source: str) -> None:
    findings = _findings(tmp_path, source)

    assert [(finding.code, finding.severity) for finding in findings] == [("SARJ597", Severity.WARNING)]
    assert "for one item" in findings[0].message


@pytest.mark.parametrize(
    "source",
    [
        _DROPPED + "        done.add(call_id)\n",
        _DROPPED.replace("    for call_id in call_ids:\n", "    while call_ids:\n"),
        _DROPPED + "        else:\n            done.add(call_id)\n",
        _DROPPED + "    else:\n        return\n",
        _DROPPED + "        finally:\n            done.add(call_id)\n",
        _DROPPED + "        except ValueError:\n            raise\n",
        _DROPPED.replace("            continue\n", "            await asyncio.sleep(1)\n"),
        _DROPPED.replace("            continue\n", "            return\n"),
        _DROPPED.replace("            continue\n", "            logger.warning('cancel failed')\n"),
        _DROPPED.replace("            continue\n", "            raise\n"),
        _DROPPED.replace("        try:\n", "        with contextlib.suppress(httpx.HTTPError):\n").replace(
            _HANDLER, ""
        ),
        _DROPPED.replace(_TRY, _TRY + "            continue\n"),
        _DROPPED.replace(_TRY, _TRY + "            yield call_id\n"),
        _DROPPED.replace(_TRY, _TRY + "            return\n"),
        _DROPPED.replace(_TRY, _TRY + "            break\n"),
        _DROPPED.replace(_TRY, _TRY + "            seen[call_id] = True\n"),
        _DROPPED.replace(_TRY, _TRY + "            self.done = True\n"),
        _DROPPED.replace(_TRY, _TRY + "            close(call_id)\n"),
        _DROPPED.replace(_TRY, _TRY + "            await client.aclose()\n"),
        _DROPPED + "    print(response)\n",
        _DROPPED.replace(_TRY, "            done.append(await client.delete(call_id))\n"),
        _DROPPED.replace("    for call_id", "    global response\n    for call_id"),
        _DROPPED.replace("client.delete", "client.get"),
        _DROPPED.replace("httpx.HTTPError", "()"),
        _DROPPED.replace("except httpx.HTTPError", "except _UPSTREAM").replace(
            "async def", "_UPSTREAM = ()\n\n\nasync def"
        ),
        _CONSTANT + "\n\ndef rebind() -> None:\n    _UPSTREAM = (OSError,)\n",
        _CONSTANT.replace("httpx.InvalidURL", "OSError"),
        _DROPPED.replace("import httpx\n", "import httpx\nfrom vendor import HTTPError\n").replace(
            "except httpx.HTTPError", "except HTTPError"
        ),
        _DROPPED.replace("except httpx.HTTPError", "except (httpx.HTTPError, _Gone)").replace(
            "async def", "class _Gone(Exception):\n    pass\n\n\nasync def"
        ),
        _DROPPED.replace("import httpx\n", "import httpx\nfrom vendor import VendorError\n").replace(
            "except httpx.HTTPError", "except (httpx.HTTPError, VendorError)"
        ),
        _DROPPED.replace("httpx.HTTPError", "TimeoutError"),
        _DROPPED.replace("httpx.HTTPError", "(httpx.HTTPError, TimeoutError)"),
        _DROPPED.replace("httpx.HTTPError", "(httpx.HTTPError, OSError)"),
        _DROPPED.replace("httpx.HTTPError", "(httpx.HTTPError, KeyError)"),
        _DROPPED.replace("except httpx.HTTPError:", "except httpx.HTTPError:  # sarj-noqa: SARJ597 -- best effort"),
    ],
    ids=[
        "statement-after-try",
        "while-loop",
        "try-else",
        "loop-else",
        "finally",
        "two-handlers",
        "handler-sleeps",
        "handler-bare-return",
        "handler-logs",
        "handler-reraises",
        "suppress",
        "continue-in-body",
        "yield-in-body",
        "return-in-body",
        "break-in-body",
        "item-assignment",
        "attribute-assignment",
        "bare-name-cleanup-call",
        "cleanup-method",
        "name-read-after-loop",
        "nested-call-argument",
        "global-assignment",
        "read-only-call",
        "empty-tuple",
        "empty-tuple-constant",
        "tuple-constant-rebound-locally",
        "tuple-constant-with-os-error",
        "unlisted-package-http-error",
        "local-class-in-tuple",
        "unlisted-class-in-tuple",
        "builtin-timeout",
        "builtin-timeout-in-tuple",
        "os-error-in-tuple",
        "lookup-in-tuple",
        "suppressed",
    ],
)
def test_dropped_loop_item_near_misses_pass(tmp_path: Path, source: str) -> None:
    assert _findings(tmp_path, source) == []
