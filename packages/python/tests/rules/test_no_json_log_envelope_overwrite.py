from pathlib import Path
from typing import TYPE_CHECKING

from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_json_log_envelope_overwrite import NoJsonLogEnvelopeOverwrite


if TYPE_CHECKING:
    import pytest


_RULE = NoJsonLogEnvelopeOverwrite()
_APP = Path("app/logs.py")


def _check(source: str, path: Path = _APP):
    return _RULE.check(path, source)


_LOGURU_UPDATE = """\
import json
import sys
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from loguru import Message


def write_json(message: Message) -> None:
    record = message.record
    entry: dict[str, object] = {
        "time": record["time"].isoformat(),
        "severity": record["level"].name,
        "message": record["message"],
    }
    entry.update(record["extra"])
    sys.stdout.write(json.dumps(entry, default=str, allow_nan=False) + "\\n")
"""

_LOGURU_OR_ASSIGN = _LOGURU_UPDATE.replace('entry.update(record["extra"])', 'entry |= record["extra"]')

_LOGURU_DICT_MERGE = _LOGURU_UPDATE.replace('entry.update(record["extra"])', 'entry = {**entry, **record["extra"]}')

_LOGURU_UPDATE_KWARGS = _LOGURU_UPDATE.replace('entry.update(record["extra"])', 'entry.update(**record["extra"])')

_MAPPING_UNPACK = """\
from collections.abc import Mapping
import json
import sys


def emit_json_log(event: str, payload: Mapping[str, object], *, severity: str = "INFO") -> None:
    line = json.dumps({"severity": severity, "event": event, **payload}, allow_nan=False)
    sys.stdout.write(line + "\\n")
"""

_OPTIONAL_DICT_UNPACK = """\
import json
import sys
from typing import Optional


def emit_json_log(event: str, payload: Optional[dict[str, object]], *, severity: str = "INFO") -> None:
    if payload is None:
        return
    line = json.dumps({"severity": severity, "event": event, **payload}, allow_nan=False)
    sys.stdout.write(line + "\\n")
"""

_KWARGS_MISSING_ENVELOPE_PARAM = """\
import json
import sys


def log_event(message: str, **fields: object) -> None:
    line = json.dumps({"severity": "INFO", "message": message, **fields}, allow_nan=False)
    sys.stdout.write(line + "\\n")
"""

_POSONLY_KWARGS = """\
import json
import sys


def log_event(message: str, /, *, severity: str = "INFO", **fields: object) -> None:
    line = json.dumps({"severity": severity, "message": message, **fields}, allow_nan=False)
    sys.stdout.write(line + "\\n")
"""

_UNANNOTATED_LOGURU_SINK = """\
import json
import sys


def sink(message) -> None:
    record = message.record
    payload = {
        "severity": record["level"].name,
        "logger": record["name"],
        "message": record["message"],
        **record["extra"],
    }
    print(json.dumps(payload, default=str, allow_nan=False), file=sys.stdout)
"""

_HELPER_CALLER = """\
import json
import sys
from collections.abc import Mapping


def _write_line(payload: dict[str, object]) -> None:
    sys.stdout.write(json.dumps(payload, allow_nan=False) + "\\n")


def log_event(message: str, extra: Mapping[str, object]) -> None:
    _write_line({"severity": "INFO", "message": message, **extra})
"""

_NESTED_SINK = """\
import json
import sys
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from loguru import Message


def configure_logging() -> None:
    def write_json(message: Message) -> None:
        record = message.record
        entry = {"severity": record["level"].name, "message": record["message"]}
        entry.update(record["extra"])
        sys.stdout.write(json.dumps(entry, allow_nan=False) + "\\n")
"""

_TRANSFORMED_KEY_FILTER = _LOGURU_UPDATE.replace(
    'entry.update(record["extra"])',
    'entry.update({k.lower(): v for k, v in record["extra"].items() if k not in entry})',
)

_VALUE_FILTER = _LOGURU_UPDATE.replace(
    'entry.update(record["extra"])',
    'entry.update({k: v for k, v in record["extra"].items() if v not in entry})',
)

_REBOUND_FILTERED_LOCAL = _LOGURU_UPDATE.replace(
    'entry.update(record["extra"])',
    'safe = {k: v for k, v in record["extra"].items() if k not in entry}\n'
    '    safe = record["extra"]\n'
    "    entry.update(safe)",
)

_QUOTED_DOTTED_ANNOTATION = """\
import json
import logging


def format_record(record: "logging.LogRecord", extra: dict[str, object]) -> dict[str, object]:
    entry = {"severity": record.levelname, "message": record.getMessage()}
    entry.update(extra)
    return entry
"""


def test_reports_warning_at_update_call() -> None:
    [found] = _check(_LOGURU_UPDATE)
    assert (found.line, found.col, found.code, found.severity) == (16, 5, "SARJ887", Severity.WARNING)


def test_reports_envelope_overwrites(subtests: pytest.Subtests) -> None:
    cases = (
        ("loguru-update", _LOGURU_UPDATE),
        ("loguru-or-assign", _LOGURU_OR_ASSIGN),
        ("loguru-dict-merge", _LOGURU_DICT_MERGE),
        ("loguru-update-kwargs", _LOGURU_UPDATE_KWARGS),
        ("mapping-unpack-after-envelope", _MAPPING_UNPACK),
        ("optional-dict-unpack", _OPTIONAL_DICT_UNPACK),
        ("kwargs-can-overwrite-severity", _KWARGS_MISSING_ENVELOPE_PARAM),
        ("posonly-param-reachable-in-kwargs", _POSONLY_KWARGS),
        ("unannotated-loguru-sink", _UNANNOTATED_LOGURU_SINK),
        ("calls-same-file-json-helper", _HELPER_CALLER),
        ("nested-sink-reported-once", _NESTED_SINK),
        ("transformed-key-bypasses-filter", _TRANSFORMED_KEY_FILTER),
        ("value-filter-does-not-guard-key", _VALUE_FILTER),
        ("rebound-filtered-local", _REBOUND_FILTERED_LOCAL),
        ("quoted-dotted-logrecord-annotation", _QUOTED_DOTTED_ANNOTATION),
    )
    for case_id, source in cases:
        with subtests.test(case=case_id):
            assert len(_check(source)) == 1


def test_accepts_protected_or_unrelated_code(subtests: pytest.Subtests) -> None:
    cases = (
        (
            "filtered-update",
            _LOGURU_UPDATE.replace(
                'entry.update(record["extra"])',
                'entry.update({k: v for k, v in record["extra"].items() if k not in entry})',
            ),
        ),
        (
            "and-combined-filter",
            _LOGURU_UPDATE.replace(
                'entry.update(record["extra"])',
                'entry.update({k: v for k, v in record["extra"].items() if k not in entry and v is not None})',
            ),
        ),
        (
            "multi-clause-local-filter",
            _LOGURU_UPDATE.replace(
                'entry.update(record["extra"])',
                'safe = {k: v for k, v in record["extra"].items() if k not in ("secret",) if k not in entry}\n'
                "    entry.update(safe)",
            ),
        ),
        (
            "filtered-dict-unpack",
            _LOGURU_UPDATE.replace(
                'entry.update(record["extra"])',
                'entry = {**entry, **{k: v for k, v in record["extra"].items() if k not in entry}}',
            ),
        ),
        (
            "disjoint-envelope-unpack",
            """\
import json
import sys


def write_line(severity: str, message: str, now: str) -> None:
    base = {"severity": severity, "message": message}
    entry = {"time": now, **base}
    sys.stdout.write(json.dumps(entry, allow_nan=False) + "\\n")
""",
        ),
        (
            "rebound-non-envelope-var",
            _LOGURU_UPDATE.replace(
                'entry.update(record["extra"])',
                'entry = {}\n    entry.update(record["extra"])',
            ),
        ),
        (
            "unpack-before-envelope",
            _MAPPING_UNPACK.replace(
                '{"severity": severity, "event": event, **payload}',
                '{**payload, "severity": severity, "event": event}',
            ),
        ),
        (
            "kwargs-cannot-collide-with-named-params",
            """\
import json
import sys


def log(message: str, *, severity: str = "INFO", **fields: object) -> None:
    line = json.dumps({"severity": severity, "message": message, **fields}, allow_nan=False)
    sys.stdout.write(line + "\\n")
""",
        ),
        (
            "closed-typed-dict-parameter",
            """\
import json
import sys
from typing import TypedDict


class AuthRefusalRecord(TypedDict):
    event_type: str
    reason: str


def write_refusal(record: AuthRefusalRecord) -> None:
    sys.stderr.write(json.dumps({"severity": "INFO", "message": "Keys refused", **record}) + "\\n")
""",
        ),
        (
            "constant-non-envelope-id-comprehension",
            """\
import json
import sys
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from loguru import Record

_SAFE_IDS = ("call_id", "org_id")


def write_fallback(record: Record, ids: dict[str, object]) -> None:
    entry = {
        "severity": record["level"].name,
        "message": "Log record could not be written",
        **{name: ids[name] for name in _SAFE_IDS if name in ids},
    }
    sys.stdout.write(json.dumps(entry, allow_nan=False) + "\\n")
""",
        ),
        (
            "fixed-literal-pair-generator",
            """\
import json
import logging


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, str] = {"severity": record.levelname, "message": record.getMessage()}
        payload.update(
            (key, value)
            for key, value in (("trace_id", "abc"), ("request_id", "def"))
            if value is not None
        )
        return json.dumps(payload, allow_nan=False)
""",
        ),
        (
            "non-logging-domain-dict",
            """\
import json


def build_alert_payload(severity: str, message: str, extra: dict[str, object]) -> dict[str, object]:
    return {"severity": severity, "message": message, **extra}
""",
        ),
        (
            "suppressed",
            _LOGURU_UPDATE.replace(
                'entry.update(record["extra"])',
                'entry.update(record["extra"])  # sarj-noqa: SARJ887 -- intentional override',
            ),
        ),
    )
    for case_id, source in cases:
        with subtests.test(case=case_id):
            assert _check(source) == []


def test_skips_test_files() -> None:
    assert _check(_LOGURU_UPDATE, path=Path("tests/test_logs.py")) == []
