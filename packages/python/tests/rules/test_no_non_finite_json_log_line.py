from pathlib import Path
from typing import TYPE_CHECKING

from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_non_finite_json_log_line import NoNonFiniteJsonLogLine


if TYPE_CHECKING:
    import pytest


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

_REPORTED_CASES: dict[str, str] = {
    "loguru-default": _sink("sys.stdout.write(json.dumps(message.record['extra'], default=str))"),
    "loguru-open-payload": _sink("payload = json.loads(message)\nsys.stdout.write(json.dumps(payload))"),
    "nested-function": _sink(
        "def encoded() -> str:\n    return json.dumps(fields(message), default=str)\nsend(encoded())"
    ),
    "quoted-annotation": _sink("send(json.dumps(fields(message), default=str))").replace(": Message", ': "Message"'),
    "explicitly-allowed": _sink("send(json.dumps(fields(message), default=str, allow_nan=True))"),
    "stdlib-encoder": _formatter("return json.dumps(vars(record), cls=json.JSONEncoder)"),
    "local-encoder": _formatter("return json.dumps(vars(record), cls=Encoder)", _ENCODER),
    "dump": _formatter("json.dump(vars(record), sys.stdout, default=str)\nreturn ''"),
    "module-encoder": _sink("send(ENCODER.encode(fields(message)))", "ENCODER = json.JSONEncoder(default=str)\n"),
    "helper-writes": _helper(),
    "helper-dumps": _helper("json.dump(entry, sys.stdout, default=str)"),
    "method-helper": _METHOD_HELPER,
    "loguru-record-helper": _sink(
        "write_line(dict(message['extra']))",
        "def write_line(entry: dict[str, object]) -> None:\n    print(json.dumps(entry, default=str))\n\n",
    ).replace("Message", "Record"),
    "direct-writer-mapping-float-payload": """\
from collections.abc import Mapping
import json
import sys


def emit_json_log(event: str, payload: Mapping[str, str | int | float | bool], *, severity: str = "INFO") -> None:
    line = json.dumps({**payload, "severity": severity, "event": event})
    sys.stdout.write(f"{line}\\n")
""",
    "direct-writer-kwargs-type-alias": """\
import json
import sys

type LogValue = str | int | float | bool | None


def log(message: str, *, severity: str = "INFO", **fields: LogValue) -> None:
    line = json.dumps({"severity": severity, "message": message, **fields})
    sys.stdout.write(f"{line}\\n")
""",
    "direct-writer-recursive-alias": """\
from collections.abc import Mapping, Sequence
import json
import sys

type LogValue = str | int | float | Sequence[LogValue] | Mapping[str, LogValue] | None


def log(message: str, **fields: LogValue) -> None:
    print(json.dumps({"severity": "INFO", "message": message, **fields}))
""",
    "direct-writer-unannotated-sink-local-dict": """\
import json
import sys


def sink(message) -> None:
    record = message.record
    payload = {"severity": record["level"].name, "message": record["message"], **record["extra"]}
    print(json.dumps(payload, ensure_ascii=False, default=str), file=sys.stdout)
""",
    "direct-writer-conditional-update": """\
from collections.abc import Mapping
import json
import sys


def log(message: str, extra: Mapping[str, float] | None = None) -> None:
    entry: dict[str, object] = {"severity": "INFO", "message": message}
    if extra:
        entry.update(extra)
    sys.stdout.write(json.dumps(entry) + "\\n")
""",
    "direct-writer-bitor-augassign-dump": """\
import json
import sys


def log(message: str, **fields: object) -> None:
    entry: dict[str, object] = {"severity": "INFO", "message": message}
    entry |= fields
    json.dump(entry, sys.stdout)
""",
    "direct-writer-bitor-merge": """\
import json
import sys


def log(message: str, **fields: float) -> None:
    sys.stdout.write(json.dumps({"severity": "INFO", "message": message} | fields) + "\\n")
""",
    "direct-writer-same-file-helper": """\
import json
import sys


def _write(stream, entry: dict[str, object]) -> None:
    stream.write(json.dumps(entry) + "\\n")


def log(message: str, **fields: float) -> None:
    payload = {"severity": "INFO", "message": message, **fields}
    _write(sys.stdout, payload)
""",
    "formatter-open-envelope-without-default": _formatter(
        "return json.dumps({'severity': record.levelname, 'message': record.getMessage(), **vars(record)})"
    ),
    "open-envelope-annotated-with-unknown-alias": """\
import json
import sys
from app.types import JsonObject


def log(message: str, **fields: float) -> None:
    entry: JsonObject = {"severity": "INFO", "message": message, **fields}
    sys.stdout.write(json.dumps(entry) + "\\n")
""",
    "safe-parameter-reassigned-to-open-mapping": """\
from collections.abc import Mapping
import json
import sys


def log(message: str, extra: Mapping[str, str], **fields: float) -> None:
    extra = {**extra, **fields}
    sys.stdout.write(json.dumps({"severity": "INFO", "message": message, **extra}) + "\\n")
""",
    "update-adds-secondary-envelope-key-and-open-fields": """\
import json
import sys


def log(message: str, **fields: float) -> None:
    entry: dict[str, object] = {"severity": "INFO"}
    entry.update({"message": message, **fields})
    sys.stdout.write(json.dumps(entry) + "\\n")
""",
    "module-helper-with-cls-first-param": """\
import json
import sys


def _write(cls: str, entry: dict[str, object]) -> None:
    sys.stdout.write(cls + json.dumps(entry) + "\\n")


def log(message: str, **fields: float) -> None:
    _write("log:", {"severity": "INFO", "message": message, **fields})
""",
    "type-checking-open-mapping-alias": """\
import json
import sys
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping
    type LogPayload = Mapping[str, float]


def log(event: str, payload: "LogPayload") -> None:
    sys.stdout.write(json.dumps({**payload, "severity": "INFO", "event": event}) + "\\n")
""",
    "open-partial-envelope-completed-by-update": """\
import json
import sys


def log(message: str, **fields: float) -> None:
    entry: dict[str, object] = {"severity": "INFO", **fields}
    entry.update({"message": message})
    sys.stdout.write(json.dumps(entry) + "\\n")
""",
    "loguru-serialize-stdout": """\
import sys
from loguru import logger


def configure(level: str = "INFO") -> None:
    logger.add(sys.stdout, level=level, colorize=False, serialize=True, diagnose=False)
""",
    "loguru-serialize-stderr-import-module": """\
import sys
import loguru


def configure() -> None:
    loguru.logger.add(sys.stderr, serialize=True)
""",
    "loguru-serialize-path-literal": """\
from loguru import logger


def configure() -> None:
    logger.add("/var/log/app.jsonl", serialize=True)
""",
    "loguru-serialize-pathlib": """\
from pathlib import Path
from loguru import logger


def configure(base: Path) -> None:
    logger.add(base / "events.jsonl", serialize=True)
""",
    "loguru-serialize-stream-var": """\
import sys
from loguru import logger


def configure() -> None:
    stream = sys.stdout
    logger.add(stream, serialize=True)
""",
    "loguru-serialize-annotated-stream-param": """\
from typing import TextIO
from loguru import logger


def configure(stream: TextIO) -> None:
    logger.add(stream, serialize=True)
""",
    "loguru-serialize-stdout-write": """\
from sys import stdout
from loguru import logger


def configure() -> None:
    logger.add(stdout.write, serialize=True)
""",
    "loguru-serialize-open-context-manager": """\
from loguru import logger


def configure() -> None:
    with open("app.jsonl", "a") as fh:
        logger.add(fh, serialize=True)
""",
    "loguru-serialize-logging-handler": """\
import logging
from loguru import logger


def configure() -> None:
    logger.add(logging.StreamHandler(), serialize=True)
""",
    "loguru-serialize-configure-handlers": """\
import sys
from loguru import logger


def configure() -> None:
    logger.configure(handlers=[{"sink": sys.stdout, "serialize": True}])
""",
    "loguru-serialize-conditional-stream": """\
import sys
from loguru import logger


def configure(to_stderr: bool) -> None:
    logger.add(sys.stderr if to_stderr else sys.stdout, serialize=True)
""",
    "loguru-serialize-keyword-sink": """\
import sys
from loguru import logger


def configure() -> None:
    logger.add(sink=sys.stdout, serialize=True)
""",
    "loguru-serialize-print": """\
from loguru import logger


def configure() -> None:
    logger.add(print, serialize=True)
""",
    "loguru-serialize-aliased-logger-and-bind": """\
import sys
from loguru import logger as log


def configure() -> None:
    log.bind(service="api").add(sys.stdout, serialize=True)
""",
    "loguru-serialize-pathlike-annotation": """\
import os
from loguru import logger


def configure(path: os.PathLike[str]) -> None:
    logger.add(path, serialize=True)
""",
    "loguru-serialize-configure-var-and-dict-call": """\
import sys
from loguru import logger

HANDLERS = [dict(sink=sys.stdout, serialize=True)]


def configure() -> None:
    logger.configure(handlers=HANDLERS)
""",
    "loguru-serialize-from-logging-handlers": """\
from logging import handlers
from loguru import logger


def configure() -> None:
    logger.add(handlers.RotatingFileHandler("app.jsonl"), serialize=True)
""",
    "loguru-serialize-path-cwd-and-reversed-div": """\
from pathlib import Path
from loguru import logger


def configure() -> None:
    logger.add(Path.cwd().parent / "app.jsonl", serialize=True)
""",
    "loguru-serialize-path-as-posix": """\
from pathlib import Path
from loguru import logger


def configure(base: Path) -> None:
    logger.add(base.as_posix(), serialize=True)
""",
    "loguru-serialize-type-checking-textio": """\
from typing import TYPE_CHECKING
from loguru import logger

if TYPE_CHECKING:
    from typing import TextIO


def configure(stream: "TextIO") -> None:
    logger.add(stream, serialize=True)
""",
    "loguru-serialize-type-checking-path": """\
from __future__ import annotations

from typing import TYPE_CHECKING
from loguru import logger

if TYPE_CHECKING:
    from pathlib import Path


def configure(log_path: Path | None) -> None:
    logger.add(log_path, serialize=True)
""",
}

_ACCEPTED_CASES: dict[str, str] = {
    "strict": _sink("send(json.dumps(fields(message), default=str, allow_nan=False))"),
    "unpacked-options": _sink("send(json.dumps(fields(message), default=str, **options))"),
    "read-back": _sink(
        "fields = json.loads(json.dumps(message.record['extra'], default=str), parse_constant=str)\n"
        "send(json.dumps(fields, allow_nan=False))"
    ),
    "loguru-known-fields": _sink('send(json.dumps({"text": str(message)}))'),
    "loguru-known-local-fields": _sink('payload = {"text": str(message)}\nsend(json.dumps(payload))'),
    "stdlib-text-fields": _formatter(
        'payload: dict[str, str] = {"message": record.getMessage()}\nreturn json.dumps(payload)'
    ),
    "encoder-owns-numbers": _formatter(
        "return json.dumps(vars(record), cls=Encoder)",
        _ENCODER.replace("default(self, o: object)", "encode(self, o: object)"),
    ),
    "imported-encoder": _formatter(
        "return json.dumps(vars(record), cls=Encoder)", "from app.encoding import Encoder\n"
    ),
    "not-a-log-record": _formatter(
        "return json.dumps(vars(record), default=str)", parameter="record: dict[str, object]"
    ),
    "own-message-class": """\
import json


class Message: ...


def send(message: Message) -> str:
    return json.dumps(vars(message), default=str)
""",
    "encoder-without-sink": f"{_STDLIB}ENCODER = json.JSONEncoder(default=str)\n",
    "strict-module-encoder": _sink(
        "send(ENCODER.encode(fields(message)))", "ENCODER = json.JSONEncoder(default=str, allow_nan=False)\n"
    ),
    "other-json-library": _formatter("return json.dumps(vars(record), default=str)").replace(
        "import json", "import orjson as json"
    ),
    "loguru-console-format": _sink("return json.dumps(message['extra'], default=str)").replace("Message", "Record"),
    "helper-encodes-one-field": _helper("return json.dumps(entry, default=str)"),
    "helper-with-closed-values": _helper("sys.stdout.write(json.dumps(entry))"),
    "strict-helper": _helper("sys.stdout.write(json.dumps(entry, default=str, allow_nan=False))"),
    "helper-not-called-by-the-sink": _helper(call="self.acquire()"),
    "another-local-function": _helper(call="write_line = self.release\n        write_line(vars(record))"),
    "method-with-the-same-name": _helper(call="self.write_line(vars(record))"),
    "suppressed": _formatter(
        "return json.dumps(vars(record), default=str)  # sarj-noqa: SARJ868 -- read by people only"
    ),
    "direct-writer-closed-typeddict": """\
import json
import sys
from typing import TypedDict


class RefusalRecord(TypedDict):
    reason: str
    count: int


def write_refusal(record: RefusalRecord) -> None:
    sys.stderr.write(json.dumps({"severity": "INFO", "message": "Keys refused", **record}) + "\\n")
""",
    "direct-writer-fixed-dict-literal": """\
import json
import sys


def record_refusal(reason: str, status: int) -> None:
    record = {"severity": "WARNING", "message": "Refused", "reason": reason, "status": status}
    print(json.dumps(record), file=sys.stderr)
""",
    "direct-writer-non-float-mapping": """\
from collections.abc import Mapping
import json
import sys


def emit_json_log(event: str, payload: Mapping[str, str | int | bool | None]) -> None:
    sys.stdout.write(json.dumps({**payload, "severity": "INFO", "event": event}) + "\\n")
""",
    "direct-writer-non-float-kwargs": """\
from collections.abc import Sequence
import json
import sys

type TextValue = str | int | bool | Sequence[TextValue] | None


def log(message: str, **fields: TextValue) -> None:
    sys.stdout.write(json.dumps({"severity": "INFO", "message": message, **fields}) + "\\n")
""",
    "direct-writer-string-only-helper-unpack": """\
import json
import sys


def _error_fields(err: Exception) -> dict[str, str]:
    return {"error_type": type(err).__name__}


def log_error(message: str, err: Exception) -> None:
    sys.stderr.write(json.dumps({"severity": "ERROR", "message": message, **_error_fields(err)}) + "\\n")
""",
    "closed-local-envelope-fallback": """\
import json
import logging
import sys


class JsonHandler(logging.Handler):
    def emit(self, record: logging.LogRecord) -> None:
        envelope: dict[str, object] = {"time": "2026-01-01", "severity": record.levelname}
        sys.stdout.write(json.dumps({**envelope, "message": "fallback"}) + "\\n")
""",
    "non-envelope-severity-only": """\
import json
import sys


def write_metric(severity: str, **metrics: float) -> None:
    sys.stdout.write(json.dumps({"severity": severity, **metrics}) + "\\n")
""",
    "pure-builder-without-stream-write": """\
import json


def build_entry(message: str, **fields: float) -> str:
    return json.dumps({"severity": "INFO", "message": message, **fields})
""",
    "reassigned-to-closed-dict": """\
import json
import sys


def log(message: str, **fields: float) -> None:
    entry = {"severity": "INFO", "message": message, **fields}
    entry = {"severity": "INFO", "message": "reset"}
    sys.stdout.write(json.dumps(entry) + "\\n")
""",
    "same-file-helper-closed-envelope": """\
import json
import sys


def _write(entry: dict[str, object]) -> None:
    sys.stdout.write(json.dumps(entry) + "\\n")


def log(message: str) -> None:
    _write({"severity": "INFO", "message": message})
""",
    "direct-writer-strict": """\
import json
import sys


def log(message: str, **fields: float) -> None:
    sys.stdout.write(json.dumps({"severity": "INFO", "message": message, **fields}, allow_nan=False) + "\\n")
""",
    "direct-writer-custom-encoder": (
        f"{_STDLIB}{_ENCODER.replace('default(self, o: object)', 'encode(self, o: object)')}"
        "def log(message: str, **fields: float) -> None:\n"
        "    sys.stdout.write(json.dumps({'severity': 'INFO', 'message': message, **fields}, cls=Encoder) + '\\n')\n"
    ),
    "closed-local-envelope-inside-try": """\
import json
import logging
import sys


class JsonHandler(logging.Handler):
    def emit(self, record: logging.LogRecord) -> None:
        try:
            envelope: dict[str, object] = {"time": "2026-01-01", "severity": record.levelname}
            sys.stdout.write(json.dumps({**envelope, "message": "fallback"}) + "\\n")
        except Exception:
            self.handleError(record)
""",
    "try-except-fallback-reusing-entry-var": """\
from collections.abc import Mapping
import json
import sys


def emit_json_log(event: str, payload: Mapping[str, float]) -> None:
    try:
        entry = {**payload, "severity": "INFO", "event": event}
        line = json.dumps(entry, allow_nan=False)
    except ValueError:
        entry = {"severity": "ERROR", "event": event, "message": "serialization failed"}
        line = json.dumps(entry)
    sys.stdout.write(line + "\\n")
""",
    "safe-helper-assigned-to-local": """\
import json
import sys


def _error_fields(err: Exception) -> dict[str, str]:
    return {"error_type": type(err).__name__}


def log_error(message: str, err: Exception) -> None:
    fields = _error_fields(err)
    sys.stderr.write(json.dumps({"severity": "ERROR", "message": message, **fields}) + "\\n")
""",
    "safe-method-return-unpacked": """\
import json
import sys


class Logger:
    def _error_fields(self, err: Exception) -> dict[str, str]:
        return {"error_type": type(err).__name__}

    def log_error(self, message: str, err: Exception) -> None:
        sys.stderr.write(json.dumps({"severity": "ERROR", "message": message, **self._error_fields(err)}) + "\\n")
""",
    "annotated-non-float-local-from-call": """\
import json
import sys


def log_error(message: str, err: Exception) -> None:
    fields: dict[str, str] = get_fields(err)
    sys.stderr.write(json.dumps({"severity": "ERROR", "message": message, **fields}) + "\\n")
""",
    "optional-non-float-mapping-or-empty": """\
from collections.abc import Mapping
import json
import sys


def emit_json_log(event: str, payload: Mapping[str, str] | None = None) -> None:
    sys.stdout.write(json.dumps({**(payload or {}), "severity": "INFO", "event": event}) + "\\n")
""",
    "optional-non-float-mapping-ifexp": """\
from collections.abc import Mapping
import json
import sys


def emit_json_log(event: str, payload: Mapping[str, str] | None = None) -> None:
    safe = payload if payload is not None else {}
    sys.stdout.write(json.dumps({**safe, "severity": "INFO", "event": event}) + "\\n")
""",
    "dictcomp-fstring-values-assigned-to-local": """\
import json
import sys


def log(message: str, raw: dict[str, object]) -> None:
    safe = {k: f"{v}" for k, v in raw.items()}
    sys.stdout.write(json.dumps({"severity": "INFO", "message": message, **safe}) + "\\n")
""",
    "dictcomp-fixed-pairs": """\
import json
import sys


def log(message: str, user: str | None, req: str | None) -> None:
    extra = {k: v for k, v in (("user", user), ("req", req)) if v is not None}
    sys.stdout.write(json.dumps({"severity": "INFO", "message": message, **extra}) + "\\n")
""",
    "type-checking-non-float-alias": """\
import json
import sys
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    type TextValue = str | int | None


def log(message: str, **fields: "TextValue") -> None:
    sys.stdout.write(json.dumps({"severity": "INFO", "message": message, **fields}) + "\\n")
""",
    "pep604-optional-non-float-local-from-call": """\
import json
import sys


def log_error(message: str, err: Exception) -> None:
    fields: dict[str, str] | None = get_fields(err)
    sys.stderr.write(json.dumps({"severity": "ERROR", "message": message, **(fields or {})}) + "\\n")
""",
    "loguru-serialize-custom-callable-sink": """\
import json
import sys
from typing import TYPE_CHECKING

from loguru import logger

if TYPE_CHECKING:
    from loguru import Message


def write_cloud_json(message: Message) -> None:
    payload = json.loads(message, parse_constant=str)
    sys.stderr.write(json.dumps(payload, allow_nan=False) + "\\n")


def configure() -> None:
    logger.add(write_cloud_json, serialize=True, diagnose=False)
""",
    "loguru-serialize-false": """\
import sys
from loguru import logger


def configure() -> None:
    logger.add(sys.stdout, serialize=False, diagnose=False)
""",
    "loguru-serialize-omitted": """\
import sys
from loguru import logger


def configure() -> None:
    logger.add(sys.stdout, diagnose=False)
""",
    "loguru-serialize-dynamic-bool": """\
import sys
from loguru import logger


def configure(write_json, *, json_mode: bool) -> None:
    sink = write_json if json_mode else sys.stdout
    logger.add(sink, serialize=json_mode)
""",
    "loguru-serialize-custom-writer-method": """\
from loguru import logger


class FiniteWriter:
    def write(self, message: str) -> None:
        pass


def configure() -> None:
    logger.add(FiniteWriter().write, serialize=True)
""",
    "loguru-serialize-union-with-callable": """\
from collections.abc import Callable
from typing import TextIO
from loguru import logger


def configure(sink: TextIO | Callable[[str], None]) -> None:
    logger.add(sink, serialize=True)
""",
    "loguru-serialize-unannotated-param": """\
from loguru import logger


def configure(sink) -> None:
    logger.add(sink, serialize=True)
""",
    "loguru-serialize-non-loguru-logger": """\
import sys


class CustomLogger:
    def add(self, sink, *, serialize: bool = False) -> None:
        pass


def configure() -> None:
    logger = CustomLogger()
    logger.add(sys.stdout, serialize=True)
""",
    "loguru-serialize-configure-callable-sink": """\
from loguru import logger


def write_finite(message: str) -> None:
    pass


def configure() -> None:
    logger.configure(handlers=[{"sink": write_finite, "serialize": True}])
""",
    "loguru-serialize-configure-unpacked-dict": """\
import sys
from loguru import logger


def configure(overrides: dict[str, object]) -> None:
    logger.configure(handlers=[{"sink": sys.stdout, "serialize": True, **overrides}])
""",
    "loguru-serialize-suppressed": """\
import sys
from loguru import logger


def configure() -> None:
    logger.add(sys.stdout, serialize=True)  # sarj-noqa: SARJ868 -- test fixture
""",
    "loguru-serialize-custom-handler-class": """\
from loguru import logger


class Handler:
    def __call__(self, message: str) -> None:
        pass


def configure(handler: Handler) -> None:
    logger.add(handler, serialize=True)
""",
    "loguru-serialize-qualified-custom-handler": """\
from myapp import sinks
from loguru import logger


def configure(sink: sinks.StreamHandler) -> None:
    logger.add(sink, serialize=True)
""",
    "loguru-serialize-shadowed-module-helper": """\
from collections.abc import Callable
from loguru import logger


def make_sink() -> str:
    return "/var/log/fallback.jsonl"


def configure(make_sink: Callable[[], Callable[[str], None]]) -> None:
    logger.add(make_sink(), serialize=True)
""",
    "loguru-serialize-local-import-shadows-handler": """\
from logging import StreamHandler
from loguru import logger


def configure() -> None:
    from myapp.sinks import StreamHandler

    logger.add(StreamHandler(), serialize=True)
""",
    "loguru-serialize-custom-context-manager": """\
from loguru import logger


def configure(open_sink) -> None:
    with open_sink() as sink:
        logger.add(sink, serialize=True)
""",
    "loguru-serialize-configure-call-suppressed": """\
import sys
from loguru import logger


def configure() -> None:
    logger.configure(  # sarj-noqa: SARJ868 -- suppressed on call
        handlers=[{"sink": sys.stdout, "serialize": True}]
    )
""",
}


def test_reports_open_ended_log_lines(subtests: pytest.Subtests) -> None:
    for case, source in _REPORTED_CASES.items():
        with subtests.test(case=case):
            assert _count(source) == 1


def test_accepts_strict_or_closed_lines(subtests: pytest.Subtests) -> None:
    for case, source in _ACCEPTED_CASES.items():
        with subtests.test(case=case):
            assert _count(source) == 0


def test_skips_tests() -> None:
    assert _count(_formatter("return json.dumps(vars(record), default=str)"), "tests/test_logs.py") == 0
