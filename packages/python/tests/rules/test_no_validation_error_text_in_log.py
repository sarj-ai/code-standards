from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_validation_error_text_in_log import NoValidationErrorTextInLog


if TYPE_CHECKING:
    from sarj_python_lint.rule_base import DiagnosticSeverity


_PATH = Path("app/handlers.py")
_IMPORTS = "import logging\nfrom pydantic import BaseModel, ValidationError\nlogger = logging.getLogger(__name__)\n"
_LOGURU_IMPORTS = "from loguru import logger\nfrom pydantic import ValidationError\n"


def _handler(body: str, *, attempt: str = "Event.model_validate(payload)", caught: str = "ValidationError") -> str:
    return f"def parse(payload):\n    try:\n        {attempt}\n    except {caught} as exc:\n{body}"


@pytest.mark.parametrize(
    ("source", "lines"),
    [
        pytest.param(_handler("        logger.warning('bad: %s', exc)\n"), [8], id="bare-argument"),
        pytest.param(_handler("        logger.warning('bad', error=str(exc))\n"), [8], id="str-keyword"),
        pytest.param(_handler("        logger.error(f'bad: {exc!r}')\n"), [8], id="f-string"),
        pytest.param(_handler("        logger.info('bad: {}'.format(repr(exc)))\n"), [8], id="format-repr"),
        pytest.param(_handler("        logger.info('bad: %s' % exc)\n"), [8], id="percent"),
        pytest.param(_handler("        logger.exception('bad', errors=exc.errors())\n"), [8], id="errors-with-input"),
        pytest.param(
            _handler(
                "        log.warning('bad', errors=exc.errors(include_url=False))\n",
                attempt="parse_record(payload)",
            ),
            [8],
            id="delegated-validation-with-input",
        ),
        pytest.param(
            _handler("        log.warning('bad', errors=exc.errors())\n", attempt="parse_record(payload)")
            + "    except ValueError as exc:\n        log.warning(str(exc))\n",
            [8],
            id="delegated-validation-with-sibling-handler-reusing-name",
        ),
        pytest.param(_handler("        logger.warning('bad', extra={'error': str(exc)})\n"), [8], id="extra-mapping"),
        pytest.param(
            _handler("        logger.warning('bad', errors=exc.errors(include_input=False))\n"),
            [8],
            id="errors-without-input-keeps-messages-and-context",
        ),
        pytest.param(
            _handler(
                "        details = exc.errors(include_input=False, include_context=False)\n        logger.warning(details)\n"
            ),
            [9],
            id="errors-alias-without-input-or-context",
        ),
        pytest.param(
            "class Event(BaseModel, hide_input_in_errors=True):\n    email: str\n"
            + _handler("        logger.warning('bad', errors=exc.errors())\n"),
            [10],
            id="hidden-input-still-in-errors-list",
        ),
        pytest.param(
            _handler("        message = f'bad: {exc}'\n        logger.warning(message)\n"), [9], id="local-alias"
        ),
        pytest.param(
            _handler("        logger.warning('bad', error=str(exc))\n", caught="(ValueError, ValidationError)"),
            [8],
            id="tuple-handler",
        ),
        pytest.param(
            _handler("        logger.warning('bad', error=str(exc))\n", attempt="Settings()"),
            [8],
            id="class-construction",
        ),
        pytest.param(
            _handler("        logger.warning('bad', key=key, error=str(exc))\n", attempt="Draft(key=key, text=text)"),
            [8],
            id="constructor-field-is-not-the-whole-input",
        ),
        pytest.param(_handler("        logger.warning('bad', errors=exc.json())\n"), [8], id="json"),
        pytest.param(_handler("        logger.warning('bad: %s', str(exc)[:200])\n"), [8], id="truncated-text"),
        pytest.param(_handler("        logger.warning('bad', error=exc.errors()[0])\n"), [8], id="one-error"),
        pytest.param(
            _handler("        logger.warning('bad', values=[error['input'] for error in exc.errors()])\n"),
            [8],
            id="selected-input",
        ),
        pytest.param(
            _handler("        logger.warning('; '.join(str(error) for error in exc.errors()))\n"),
            [8],
            id="joined-errors",
        ),
        pytest.param(
            _handler("        for error in exc.errors():\n            logger.warning('bad', error=error)\n"),
            [9],
            id="logged-in-a-loop",
        ),
        pytest.param(
            _handler("        logger.bind(error=str(exc)).bind(source='queue').warning('bad')\n"),
            [8],
            id="bound-field",
        ),
        pytest.param(
            _handler(
                "        logger.warning('bad', error=str(exc))\n",
                attempt="parse(payload)",
                caught="(ValidationError, TypeError)",
            ),
            [8],
            id="delegated-validation-text",
        ),
        pytest.param(
            _handler("        logger.warning('bad', error=repr(exc))\n", attempt="self._parse(payload)"),
            [8],
            id="method-delegated-validation-text",
        ),
        pytest.param(
            "import pydantic\nfrom loguru import logger\n"
            "def parse(adapter, raw):\n    try:\n        adapter.validate_json(raw)\n"
            "    except pydantic.ValidationError as exc:\n        logger.warning('bad', error=str(exc))\n",
            [10],
            id="module-attribute-and-loguru",
        ),
    ],
)
def test_logged_validation_errors(source: str, lines: list[int]) -> None:
    diagnostics = NoValidationErrorTextInLog().check(_PATH, _IMPORTS + source)

    assert [issue.line for issue in diagnostics] == lines
    assert all(issue.severity is Severity.WARNING and not issue.fixes for issue in diagnostics)


def test_structured_loguru_validation_severity(subtests: pytest.Subtests) -> None:
    for case, source, severity in [
        (
            "unredacted-text",
            _handler("        logger.warning('bad', error=str(exc))\n", attempt="Settings()"),
            Severity.ERROR,
        ),
        (
            "value-error-text",
            _handler("        logger.warning('bad', error=str(exc))\n", caught="ValueError"),
            Severity.WARNING,
        ),
        ("unredacted-error-list", _handler("        logger.exception('bad', errors=exc.errors())\n"), Severity.ERROR),
        (
            "explicit-input",
            _handler("        logger.warning('bad', errors=exc.errors(include_input=True, include_url=False))\n"),
            Severity.ERROR,
        ),
        (
            "input-omitted",
            _handler("        logger.warning('bad', errors=exc.errors(include_input=False, include_context=False))\n"),
            Severity.WARNING,
        ),
        (
            "unknown-input-option",
            _handler("        logger.warning('bad', errors=exc.errors(include_input=verbose))\n"),
            Severity.WARNING,
        ),
        (
            "mixed-exception-types",
            _handler("        logger.warning('bad', error=str(exc))\n", caught="(ValidationError, ValueError)"),
            Severity.WARNING,
        ),
        (
            "exception-group",
            _handler("        logger.warning('bad', error=str(exc))\n").replace("except ", "except* "),
            Severity.WARNING,
        ),
        (
            "rebound-exception",
            _handler("        exc = 'redacted'\n        logger.warning('bad', error=str(exc))\n"),
            Severity.WARNING,
        ),
        (
            "shadowed-loguru",
            _handler("        logger.warning('bad', error=str(exc))\n").replace(
                "parse(payload)", "parse(payload, logger)"
            ),
            Severity.WARNING,
        ),
        ("unrecognized-loguru-method", _handler("        logger.warn('bad', error=str(exc))\n"), Severity.WARNING),
    ]:
        with subtests.test(case):
            [diagnostic] = NoValidationErrorTextInLog().check(_PATH, _LOGURU_IMPORTS + source)

            assert diagnostic.severity is severity
            assert diagnostic.fixes == ()


def test_near_misses(subtests: pytest.Subtests) -> None:
    for case, source in [
        (
            "selected-fields",
            _IMPORTS
            + _handler(
                "        logger.warning('bad', fields=[(error['loc'], error['type']) for error in exc.errors()])\n"
            ),
        ),
        (
            "projected-metadata",
            _IMPORTS
            + _handler(
                "        logger.warning('bad', count=exc.error_count(), kind=type(exc).__name__)\n"
                "        logger.warning('bad', fields=[error['loc'] for error in exc.errors()])\n"
            ),
        ),
        (
            "selected-fields-bound-joined-indexed-and-looped",
            _IMPORTS
            + _handler(
                "        logger.bind(fields=[error['loc'] for error in exc.errors()]).warning('bad')\n"
                "        logger.warning('bad: %s', ', '.join(error['type'] for error in exc.errors()))\n"
                "        logger.warning('bad', kind=exc.errors()[0]['type'])\n"
                "        for error in exc.errors():\n            logger.warning('bad', loc=error['loc'])\n"
            ),
        ),
        (
            "builtin-call-does-not-validate",
            _IMPORTS + _handler("        logger.warning('bad', error=str(exc))\n", attempt="data = open(payload)"),
        ),
        (
            "delegated-validation-with-hidden-input",
            _IMPORTS
            + "# hide_input_in_errors=True\n"
            + _handler("        logger.warning('bad', error=str(exc))\n", attempt="parse(payload)"),
        ),
        (
            "traceback-only",
            _IMPORTS + _handler("        logger.exception('bad')\n        logger.warning('bad', exc_info=exc)\n"),
        ),
        (
            "input-logged-deliberately",
            _IMPORTS + _handler("        logger.warning('bad', payload=payload, error=str(exc))\n"),
        ),
        (
            "no-visible-validation",
            _IMPORTS + _handler("        logger.warning('bad', error=str(exc))\n", attempt="json.loads(payload)"),
        ),
        (
            "delegated-validation-without-input",
            _IMPORTS
            + _handler(
                "        logger.warning('bad', errors=exc.errors(include_input=False, include_context=False))\n",
                attempt="parse_record(payload)",
            ),
        ),
        (
            "delegated-validation-rebound-exception",
            _IMPORTS
            + _handler(
                "        exc = Redacted()\n        logger.warning('bad', errors=exc.errors())\n",
                attempt="parse_record(payload)",
            ),
        ),
        ("other-exception", _IMPORTS + _handler("        logger.warning('bad', error=str(exc))\n", caught="KeyError")),
        (
            "unrelated-validation-error",
            "import logging\nfrom app.errors import ValidationError\nlogger = logging.getLogger(__name__)\n"
            + _handler("        logger.warning('bad', error=str(exc))\n"),
        ),
        (
            "non-log-sinks",
            _IMPORTS
            + _handler("        raise ValueError(f'bad: {exc}') from exc\n        print(exc)\n        report(exc)\n"),
        ),
        (
            "hidden-input-text",
            _IMPORTS
            + "class Event(BaseModel, hide_input_in_errors=True):\n    email: str\n"
            + _handler("        logger.warning('bad', error=str(exc))\n"),
        ),
        (
            "hidden-input-count-and-text",
            _IMPORTS
            + "class Event(BaseModel, hide_input_in_errors=True):\n    email: str\n"
            + _handler("        logger.warning('bad', count=exc.error_count(), error=f'{exc}')\n"),
        ),
        (
            "suppressed",
            _IMPORTS
            + _handler(
                f"        logger.warning('bad', error=str(exc))  # sarj-noqa: {NoValidationErrorTextInLog.code} -- public\n"
            ),
        ),
    ]:
        with subtests.test(case):
            assert not NoValidationErrorTextInLog().check(_PATH, source)


def _unbound(body: str, *, caught: str = "ValidationError", attempt: str = "Event.model_validate(payload)") -> str:
    return f"def parse(payload):\n    try:\n        {attempt}\n    except {caught}:\n{body}"


@pytest.mark.parametrize(
    ("source", "lines"),
    [
        pytest.param(_LOGURU_IMPORTS + _unbound("        logger.exception('bad')\n"), [7], id="unbound-handler"),
        pytest.param(
            _LOGURU_IMPORTS
            + _handler("        logger.exception('bad', count=exc.error_count())\n        return None\n"),
            [7],
            id="bound-handler-with-projected-metadata",
        ),
        pytest.param(
            "from loguru import logger as log\nfrom pydantic import ValidationError\n"
            + _unbound("        log.exception('bad')\n"),
            [7],
            id="aliased-logger",
        ),
        pytest.param(
            "import loguru\nimport pydantic\n"
            + _unbound("        loguru.logger.exception('bad')\n", caught="pydantic.ValidationError"),
            [7],
            id="module-attributes",
        ),
        pytest.param(
            _LOGURU_IMPORTS
            + _unbound(
                "        try:\n            cleanup()\n        except OSError:\n            pass\n"
                "        logger.exception('bad')\n"
            ),
            [11],
            id="after-nested-handler",
        ),
        pytest.param(
            _LOGURU_IMPORTS + _unbound("        logger.exception('bad')\n", attempt="handle(payload)"),
            [7],
            id="delegated-validation",
        ),
        pytest.param(
            _LOGURU_IMPORTS + _handler("        logger.exception('bad')\n        raise\n", attempt="yield"),
            [7],
            id="context-manager",
        ),
        pytest.param(
            _LOGURU_IMPORTS + _handler("        logger.exception('bad', error=str(exc))\n", attempt="yield"),
            [7],
            id="context-manager-text-reported-once",
        ),
        pytest.param(
            _LOGURU_IMPORTS + _handler("        logger.exception('bad', errors=exc.errors())\n"),
            [7],
            id="explicit-rendering-reported-once",
        ),
    ],
)
def test_traceback_attachments(source: str, lines: list[int]) -> None:
    diagnostics = NoValidationErrorTextInLog().check(_PATH, source)

    assert [diagnostic.line for diagnostic in diagnostics] == lines


def test_traceback_attachment_warns() -> None:
    [diagnostic] = NoValidationErrorTextInLog().check(
        _PATH, _LOGURU_IMPORTS + _unbound("        logger.exception('bad')\n")
    )

    assert diagnostic.severity is Severity.WARNING
    assert "traceback" in diagnostic.message
    assert diagnostic.fixes == ()


@pytest.mark.parametrize(
    ("model", "caught", "severity"),
    [
        pytest.param("class Event(BaseModel):\n    id: int\n", "ValidationError", Severity.ERROR, id="local-model"),
        pytest.param("class Event(BaseModel):\n    id: int\n", "ValueError", Severity.WARNING, id="value-error"),
        pytest.param("from app.models import Event\n", "ValidationError", Severity.WARNING, id="imported-model"),
        pytest.param("class Event(Base):\n    id: int\n", "ValidationError", Severity.WARNING, id="unknown-base"),
        pytest.param(
            "from app.models import CONFIG\nclass Event(BaseModel):\n    model_config = CONFIG\n    id: int\n",
            "ValidationError",
            Severity.WARNING,
            id="shared-config",
        ),
        pytest.param(
            "from app.models import make_config\nclass Event(BaseModel):\n    model_config = make_config()\n    id: int\n",
            "ValidationError",
            Severity.WARNING,
            id="built-config",
        ),
        pytest.param(
            "from app.models import Shared\nclass Event(BaseModel):\n    class Config(Shared):\n        pass\n",
            "ValidationError",
            Severity.WARNING,
            id="legacy-config",
        ),
    ],
)
def test_traceback_severity(model: str, caught: str, severity: DiagnosticSeverity) -> None:
    source = "from loguru import logger\nfrom pydantic import BaseModel, ValidationError\n" + model
    [diagnostic] = NoValidationErrorTextInLog().check(
        _PATH, source + _unbound("        logger.exception('bad')\n", caught=caught)
    )

    assert diagnostic.severity is severity


def test_traceback_near_misses(subtests: pytest.Subtests) -> None:
    for case, source in [
        (
            "hidden-input",
            _LOGURU_IMPORTS + "# hide_input_in_errors=True\n" + _unbound("        logger.exception('bad')\n"),
        ),
        (
            "nested-handler",
            _LOGURU_IMPORTS
            + _unbound(
                "        try:\n            cleanup()\n        except OSError:\n            logger.exception('bad')\n"
            ),
        ),
        (
            "deferred-scopes",
            _LOGURU_IMPORTS
            + _unbound(
                "        def later():\n            logger.exception('bad')\n"
                "        report = lambda: logger.exception('bad')\n"
                "        pending = (logger.exception(item) for item in ('bad',))\n"
            ),
        ),
        (
            "mixed-catch",
            _LOGURU_IMPORTS + _unbound("        logger.exception('bad')\n", caught="(ValidationError, ValueError)"),
        ),
        (
            "exception-group",
            _LOGURU_IMPORTS + _unbound("        logger.exception('bad')\n").replace("except", "except*"),
        ),
        (
            "shadowed-logger",
            _LOGURU_IMPORTS
            + _unbound("        logger.exception('bad')\n").replace("parse(payload)", "parse(payload, logger)"),
        ),
        (
            "no-visible-validation",
            _LOGURU_IMPORTS + _unbound("        logger.exception('bad')\n", attempt="client.send(payload)"),
        ),
        ("input-logged-deliberately", _LOGURU_IMPORTS + _unbound("        logger.exception('bad', payload=payload)\n")),
        ("other-exception", _LOGURU_IMPORTS + _unbound("        logger.exception('bad')\n", caught="KeyError")),
        (
            "value-error-without-model-validation",
            _LOGURU_IMPORTS
            + _unbound("        logger.exception('bad')\n", caught="ValueError", attempt="Event(payload)"),
        ),
        (
            "value-error-after-validation-handler",
            _LOGURU_IMPORTS
            + _unbound("        return None\n    except ValueError:\n        logger.exception('bad')\n"),
        ),
        (
            "no-traceback",
            _LOGURU_IMPORTS + _unbound("        logger.warning('bad')\n        logger.log('ERROR', 'bad')\n"),
        ),
        (
            "suppressed",
            _LOGURU_IMPORTS
            + _unbound(f"        logger.exception('bad')  # sarj-noqa: {NoValidationErrorTextInLog.code} -- vetted\n"),
        ),
    ]:
        with subtests.test(case):
            assert not NoValidationErrorTextInLog().check(_PATH, source)


def test_nested_try_owns_its_model_validation() -> None:
    source = _LOGURU_IMPORTS + _unbound(
        "        logger.exception('bad')\n",
        caught="ValueError",
        attempt="try:\n            Event.model_validate(payload)\n        except ValidationError:\n            pass",
    )

    assert not NoValidationErrorTextInLog().check(_PATH, source)


@pytest.mark.parametrize(("path", "prefix"), [("tests/test_handlers.py", ""), ("app/handlers.py", "# @generated\n")])
def test_file_exclusions(path: str, prefix: str) -> None:
    source = prefix + _IMPORTS + _handler("        logger.warning('bad', error=str(exc))\n")
    assert not NoValidationErrorTextInLog().check(Path(path), source)


def test_documented_examples() -> None:
    verify_native_rule(NoValidationErrorTextInLog, analyze)
