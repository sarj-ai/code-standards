from pathlib import Path

from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rules.no_naive_cursor_datetime import NoNaiveCursorDatetime


def test_documented_examples() -> None:
    verify_native_rule(NoNaiveCursorDatetime, analyze)


def test_matches_exact_str_annotations_and_nested_cursor_class_helpers(tmp_path: Path) -> None:
    source = (
        "from datetime import datetime\n"
        "from typing import Annotated, Optional\n"
        "class Stream:\n"
        "    pass\n"
        "def parse_non_str_param(cursor: Stream) -> datetime:\n"
        "    return datetime.fromisoformat('2026-01-01T00:00:00')\n"
        "def parse_optional_str_param(cursor: Optional[Annotated[str, 'meta']]) -> datetime:\n"
        "    return datetime.fromisoformat(cursor or '')\n"
        "class PageCursor:\n"
        "    def decode(self, raw: str) -> datetime:\n"
        "        def inner() -> datetime:\n"
        "            return datetime.fromisoformat(raw)\n"
        "        return inner()\n"
    )
    path = tmp_path / "pagination.py"
    path.write_text(source, encoding="utf-8")
    findings = analyze([NoNaiveCursorDatetime.id], [path])
    assert [(f.line, f.code) for f in findings] == [(8, "SARJ704"), (12, "SARJ704")]


def test_nested_helper_offset_read_does_not_mask_enclosing_cursor_decoder(tmp_path: Path) -> None:
    source = (
        "from datetime import UTC, datetime\n"
        "def decode_cursor(raw: str) -> datetime:\n"
        "    def format_other(dt: datetime) -> str:\n"
        "        return dt.astimezone(UTC).isoformat()\n"
        "    return datetime.fromisoformat(raw)\n"
    )
    path = tmp_path / "pagination.py"
    path.write_text(source, encoding="utf-8")
    findings = analyze([NoNaiveCursorDatetime.id], [path])
    assert [(f.line, f.code) for f in findings] == [(5, "SARJ704")]
