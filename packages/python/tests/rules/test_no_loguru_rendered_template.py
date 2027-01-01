from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_loguru_rendered_template import NoLoguruRenderedTemplate


_HEADER = "from loguru import logger\n\n\n"


def _count(source: str, path: str = "app/service.py") -> int:
    return len(NoLoguruRenderedTemplate().check(Path(path), source))


def _in_function(body: str, parameters: str = "value, error: ValueError, **extra") -> str:
    lines = "".join(f"    {line}\n" for line in body.splitlines())
    return f"{_HEADER}def run({parameters}):\n{lines}"


def test_documented_examples() -> None:
    verify_native_rule(NoLoguruRenderedTemplate, analyze)


def test_reports_a_warning_at_the_call() -> None:
    [found] = NoLoguruRenderedTemplate().check(
        Path("app/service.py"), _in_function('logger.info(f"got {value}", job=1)')
    )

    assert (found.line, found.col, found.code, found.severity) == (5, 5, "SARJ858", Severity.WARNING)


@pytest.mark.parametrize(
    "body",
    [
        pytest.param('logger.info(f"got {value}", job=1)', id="f-string"),
        pytest.param('logger.info(f"got {value!r}", job=1)', id="conversion"),
        pytest.param('logger.info(f"got {value:>10}", job=1)', id="text-format-spec"),
        pytest.param('logger.info(f"got {value.path}", job=1)', id="attribute"),
        pytest.param('logger.info(f"got {value.json()}", job=1)', id="method-result"),
        pytest.param('logger.info("got " + value, job=1)', id="concatenation"),
        pytest.param('logger.info("got %s" % value, job=1)', id="percent"),
        pytest.param('logger.info("got %s %d" % (value, 2), job=1)', id="percent-tuple"),
        pytest.param('logger.info("got {}".format(value), job=1)', id="format"),
        pytest.param('logger.info(", ".join(value), job=1)', id="join"),
        pytest.param("logger.info(repr(value), job=1)", id="repr"),
        pytest.param("logger.warning(str(error), job=1)", id="error-parameter"),
        pytest.param("logger.warning(str(error), **error.metadata)", id="unpacked-fields"),
        pytest.param(
            "try:\n    value()\nexcept OSError as failure:\n    logger.error(str(failure), job=1)", id="caught-error"
        ),
        pytest.param('logger.info(f"got {value}" if value else "empty", job=1)', id="conditional"),
        pytest.param('line = f"got {value}"\nlogger.info(line, job=1)', id="local-message"),
        pytest.param('text = value.read()\nlogger.info(f"got {text}", job=1)', id="local-value"),
        pytest.param('for i, item in enumerate(value):\n    logger.info(f"got {item}", index=i)', id="enumerate-item"),
        pytest.param('logger.info(f"got {value} {{}}", 2)', id="own-placeholder"),
        pytest.param('logger.log("INFO", f"got {value}", job=1)', id="named-level"),
        pytest.param('logger.opt(exception=error).error(f"got {value}", job=1)', id="opt"),
        pytest.param('logger.bind(a=1).patch(value).info(f"got {value}", job=1)', id="bind-and-patch"),
        pytest.param('log = logger.bind(a=1)\nlog.info(f"got {value}", job=1)', id="kept-logger"),
        pytest.param('logger.info(f"got {value.path}", **extra)', id="forwarded-fields-without-template"),
    ],
)
def test_reports_rendered_text_with_other_arguments(body: str) -> None:
    assert _count(_in_function(body)) == 1


@pytest.mark.parametrize(
    "body",
    [
        pytest.param('logger.info("got {}", value, job=1)', id="fixed-message"),
        pytest.param('logger.info(f"got {value}")', id="no-other-argument"),
        pytest.param('logger.bind(job=1).info(f"got {value}")', id="bound-fields"),
        pytest.param("logger.info(value, job=1)", id="message-parameter"),
        pytest.param("logger.info(value.template, *value.args)", id="template-attribute"),
        pytest.param("logger.info(str(value), job=1)", id="text-of-unknown-type"),
        pytest.param('logger.info(f"took {value:.1f} ms", job=1)', id="number-format-spec"),
        pytest.param('logger.info("took %d ms" % value, job=1)', id="number-conversion"),
        pytest.param('logger.info(f"got {len(value)}", job=1)', id="length"),
        pytest.param('logger.info(f"got {2}", job=1)', id="literal-value"),
        pytest.param('size = len(value)\nlogger.info(f"got {size}", job=1)', id="local-number"),
        pytest.param('for i, item in enumerate(value):\n    logger.info(f"got {i}", item=item)', id="enumerate-index"),
        pytest.param(
            'for i, item in enumerate(value):\n    logger.info(f"got {i}", item=item)\n'
            'for i, item in enumerate(extra):\n    logger.info(f"got {i}", item=item)',
            id="two-enumerate-indexes",
        ),
        pytest.param('for i in range(3):\n    logger.info(f"got {i}", job=1)', id="range-index"),
        pytest.param('logger.info("first" if value else "second", job=1)', id="literal-branches"),
        pytest.param('logger.info("first " + "second", job=1)', id="literal-concatenation"),
        pytest.param(
            'safe = value.replace("{", "{{").replace("}", "}}")\nlogger.info(f"got {safe}", job=1)', id="doubled-braces"
        ),
        pytest.param('logger.info(f"[app] {value}", **extra)', id="forwarded-template"),
        pytest.param('logger.info("[app] " + value, **extra)', id="forwarded-concatenated-template"),
        pytest.param('logger.info("[app] " + value, 3)', id="positional-template"),
        pytest.param('line = "a"\nline = f"got {value}"\nlogger.info(line, job=1)', id="message-assigned-twice"),
        pytest.param('logger.add(f"{value}.log", level="INFO")', id="sink"),
        pytest.param('logger.info(f"got {value}", job=1)  # sarj-noqa: SARJ858 -- digits only', id="suppressed"),
    ],
)
def test_accepts_messages_that_loguru_formats_once_or_cannot_break(body: str) -> None:
    assert _count(_in_function(body)) == 0


@pytest.mark.parametrize(
    ("source", "path"),
    [
        pytest.param(_in_function('logger.info(f"{count}", job=1)', "count: int"), "app/service.py", id="int"),
        pytest.param(
            "from typing import Literal\n" + _in_function('logger.info(f"{kind}", job=1)', 'kind: Literal["a", "b"]'),
            "app/service.py",
            id="literal",
        ),
        pytest.param(
            '_TAG = "[app]"\n' + _in_function('logger.info(f"{_TAG} done", job=1)'), "app/service.py", id="constant"
        ),
        pytest.param(
            f'{_HEADER}class A:\n    TAG = "a"\n\n    def run(self):\n        logger.info(f"{{self.TAG}} x", job=1)\n',
            "app/service.py",
            id="class-constant",
        ),
        pytest.param(
            'import logging\n\nlogger = logging.getLogger()\n\n\ndef run(x):\n    logger.info(f"{x}", extra={})\n',
            "app/service.py",
            id="standard-logging",
        ),
        pytest.param(
            '# loguru\ndef run(logger, x):\n    logger.info(f"{x}", job=1)\n', "app/service.py", id="logger-parameter"
        ),
        pytest.param(_in_function('logger.info(f"got {value}", job=1)'), "tests/test_service.py", id="test-file"),
    ],
)
def test_accepts_safe_values_and_other_loggers(source: str, path: str) -> None:
    assert _count(source, path) == 0


@pytest.mark.parametrize(
    ("header", "name"),
    [
        ("from loguru import logger as events", "events"),
        ("import loguru", "loguru.logger"),
        ("from loguru import logger\n\nlog = logger.bind(app=1)", "log"),
    ],
)
def test_follows_import_aliases_and_kept_loggers(header: str, name: str) -> None:
    assert _count(f'{header}\n\n\ndef run(x):\n    {name}.info(f"{{x}}", job=1)\n') == 1
