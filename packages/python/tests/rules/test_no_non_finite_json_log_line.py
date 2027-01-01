from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_non_finite_json_log_line import NoNonFiniteJsonLogLine


_LOGURU = """\
import json
import sys
from typing import TYPE_CHECKING

from loguru import logger

if TYPE_CHECKING:
    from loguru import Message

"""
_STDLIB = """\
import json
import logging
import sys

"""


def _count(source: str, path: str = "app/logs.py") -> int:
    return len(NoNonFiniteJsonLogLine().check(Path(path), source))


def _sink(body: str, setup: str = "") -> str:
    lines = "".join(f"    {line}\n" for line in body.splitlines())
    return f"{_LOGURU}{setup}\ndef sink(message: Message) -> None:\n{lines}"


def _formatter(body: str, setup: str = "", parameter: str = "record: logging.LogRecord") -> str:
    lines = "".join(f"        {line}\n" for line in body.splitlines())
    return f"{_STDLIB}{setup}\nclass Lines(logging.Formatter):\n    def format(self, {parameter}) -> str:\n{lines}"


def test_documented_examples() -> None:
    verify_native_rule(NoNonFiniteJsonLogLine, analyze)


def test_reports_a_warning_at_the_call() -> None:
    [found] = NoNonFiniteJsonLogLine().check(
        Path("app/logs.py"), _formatter("return json.dumps(vars(record), default=str)")
    )

    assert (found.line, found.col, found.code, found.severity) == (8, 16, "SARJ868", Severity.WARNING)


def _helper(
    body: str = "sys.stdout.write(json.dumps(entry, default=str))", call: str = "write_line(vars(record))"
) -> str:
    return (
        f"{_STDLIB}\ndef write_line(entry: dict[str, object]) -> None:\n    {body}\n\n\n"
        f"class Lines(logging.Handler):\n    def emit(self, record: logging.LogRecord) -> None:\n        {call}\n"
    )


_METHOD_HELPER = """\
import json
import logging


class Lines(logging.Handler):
    def emit(self, record: logging.LogRecord) -> None:
        self._write(vars(record))

    def _write(self, entry: dict[str, object]) -> None:
        line = json.dumps(entry, default=str)
        print(line, flush=True)
"""

_ENCODER = "class Encoder(json.JSONEncoder):\n    def default(self, o: object) -> str:\n        return str(o)\n\n"


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(_sink("sys.stdout.write(json.dumps(message.record['extra'], default=str))"), id="loguru-default"),
        pytest.param(
            _sink("payload = json.loads(message)\nsys.stdout.write(json.dumps(payload))"), id="loguru-open-payload"
        ),
        pytest.param(
            _sink("def encoded() -> str:\n    return json.dumps(fields(message), default=str)\nsend(encoded())"),
            id="nested-function",
        ),
        pytest.param(
            _sink("send(json.dumps(fields(message), default=str))").replace(": Message", ': "Message"'),
            id="quoted-annotation",
        ),
        pytest.param(_sink("send(json.dumps(fields(message), default=str, allow_nan=True))"), id="explicitly-allowed"),
        pytest.param(_formatter("return json.dumps(vars(record), cls=json.JSONEncoder)"), id="stdlib-encoder"),
        pytest.param(_formatter("return json.dumps(vars(record), cls=Encoder)", _ENCODER), id="local-encoder"),
        pytest.param(_formatter("json.dump(vars(record), sys.stdout, default=str)\nreturn ''"), id="dump"),
        pytest.param(
            _sink("send(ENCODER.encode(fields(message)))", "ENCODER = json.JSONEncoder(default=str)\n"),
            id="module-encoder",
        ),
        pytest.param(_helper(), id="helper-writes"),
        pytest.param(_helper("json.dump(entry, sys.stdout, default=str)"), id="helper-dumps"),
        pytest.param(_METHOD_HELPER, id="method-helper"),
        pytest.param(
            _sink(
                "write_line(dict(message['extra']))",
                "def write_line(entry: dict[str, object]) -> None:\n    print(json.dumps(entry, default=str))\n\n",
            ).replace("Message", "Record"),
            id="loguru-record-helper",
        ),
    ],
)
def test_reports_open_ended_log_lines(source: str) -> None:
    assert _count(source) == 1


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(_sink("send(json.dumps(fields(message), default=str, allow_nan=False))"), id="strict"),
        pytest.param(_sink("send(json.dumps(fields(message), default=str, **options))"), id="unpacked-options"),
        pytest.param(
            _sink(
                "fields = json.loads(json.dumps(message.record['extra'], default=str), parse_constant=str)\n"
                "send(json.dumps(fields, allow_nan=False))"
            ),
            id="read-back",
        ),
        pytest.param(_sink('send(json.dumps({"text": str(message)}))'), id="loguru-known-fields"),
        pytest.param(
            _sink('payload = {"text": str(message)}\nsend(json.dumps(payload))'), id="loguru-known-local-fields"
        ),
        pytest.param(
            _formatter('payload: dict[str, str] = {"message": record.getMessage()}\nreturn json.dumps(payload)'),
            id="stdlib-text-fields",
        ),
        pytest.param(
            _formatter(
                "return json.dumps(vars(record), cls=Encoder)",
                _ENCODER.replace("default(self, o: object)", "encode(self, o: object)"),
            ),
            id="encoder-owns-numbers",
        ),
        pytest.param(
            _formatter("return json.dumps(vars(record), cls=Encoder)", "from app.encoding import Encoder\n"),
            id="imported-encoder",
        ),
        pytest.param(
            _formatter("return json.dumps(vars(record), default=str)", parameter="record: dict[str, object]"),
            id="not-a-log-record",
        ),
        pytest.param(
            "import json\n\n\nclass Message: ...\n\n\ndef send(message: Message) -> str:\n"
            "    return json.dumps(vars(message), default=str)\n",
            id="own-message-class",
        ),
        pytest.param(f"{_STDLIB}ENCODER = json.JSONEncoder(default=str)\n", id="encoder-without-sink"),
        pytest.param(
            _sink(
                "send(ENCODER.encode(fields(message)))", "ENCODER = json.JSONEncoder(default=str, allow_nan=False)\n"
            ),
            id="strict-module-encoder",
        ),
        pytest.param(
            _formatter("return json.dumps(vars(record), default=str)").replace("import json", "import orjson as json"),
            id="other-json-library",
        ),
        pytest.param(
            _sink("return json.dumps(message['extra'], default=str)").replace("Message", "Record"),
            id="loguru-console-format",
        ),
        pytest.param(_helper("return json.dumps(entry, default=str)"), id="helper-encodes-one-field"),
        pytest.param(_helper("sys.stdout.write(json.dumps(entry))"), id="helper-with-closed-values"),
        pytest.param(_helper("sys.stdout.write(json.dumps(entry, default=str, allow_nan=False))"), id="strict-helper"),
        pytest.param(_helper(call="self.acquire()"), id="helper-not-called-by-the-sink"),
        pytest.param(
            _helper(call="write_line = self.release\n        write_line(vars(record))"), id="another-local-function"
        ),
        pytest.param(_helper(call="self.write_line(vars(record))"), id="method-with-the-same-name"),
        pytest.param(
            _formatter("return json.dumps(vars(record), default=str)  # sarj-noqa: SARJ868 -- read by people only"),
            id="suppressed",
        ),
    ],
)
def test_accepts_strict_or_closed_lines(source: str) -> None:
    assert _count(source) == 0


def test_skips_tests() -> None:
    assert _count(_formatter("return json.dumps(vars(record), default=str)"), "tests/test_logs.py") == 0
