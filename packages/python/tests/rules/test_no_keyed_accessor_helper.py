from __future__ import annotations

from pathlib import Path
from textwrap import dedent
from typing import TYPE_CHECKING

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_keyed_accessor_helper import NoKeyedAccessorHelper


if TYPE_CHECKING:
    from sarj_python_lint.rule_base import Diagnostic


_ACCESSOR = """def value(record: dict[str, object], key: str) -> str:
    selected = record.get(key)
    if not isinstance(selected, str) or not selected:
        raise ValueError(f"Missing {key}")
    return selected
"""
_CALLER = """def load(record):
    return value(record, "host"), value(record, key="user")
"""


def _check(source: str) -> list[Diagnostic]:
    return NoKeyedAccessorHelper().check(Path("app/accessors.py"), dedent(source))


def test_documented_examples() -> None:
    verify_native_rule(NoKeyedAccessorHelper, analyze)


def test_reports_the_helper_once_and_names_the_fields() -> None:
    [finding] = _check(_ACCESSOR + "\n" + _CALLER)
    assert (finding.code, finding.line) == ("SARJ794", 1)
    assert finding.severity is Severity.ERROR
    assert "host: NonEmptyStr, user: NonEmptyStr" in finding.message


@pytest.mark.parametrize(
    "caller",
    [
        'def load(record): return value(record, "host"), value(record, "host")',
        'def load(record, key): return value(record, "host"), value(record, key)',
        'def load(record):\n    value = print\n    return value(record, "host"), value(record, "user")',
    ],
)
def test_requires_distinct_keys_at_calls_to_the_same_binding(caller: str) -> None:
    assert _check(_ACCESSOR + caller) == []


@pytest.mark.parametrize(
    "helper",
    [
        _ACCESSOR.replace("dict[str, object]", "dict[str, str]"),
        _ACCESSOR.replace("key: str", "key: int"),
        "def value(record: dict[str, object], key: str): return record.get(key)\n",
        _ACCESSOR.replace("key: str", "key: str, *args"),
        "@cached\n" + _ACCESSOR,
        _ACCESSOR.replace(" -> str:\n", " -> str:  # sarj-noqa: SARJ794 -- intentional plugin access\n"),
    ],
)
def test_abstains_without_a_fixed_record_policy(helper: str) -> None:
    assert _check(helper + _CALLER) == []


def test_subscript_and_membership_guard_carry_a_string_hint() -> None:
    source = """
        def value(record: dict[str, object], key: str) -> str:
            if key not in record:
                return ""
            item = record[key]
            if not isinstance(item, str):
                fail("Expected string")
            return item
    """
    [finding] = _check(dedent(source) + _CALLER)
    assert "host: StrictStr, user: StrictStr" in finding.message


def test_match_type_and_truth_guard_carry_a_nonempty_string_hint() -> None:
    source = """
        def value(record: dict[str, object], key: str) -> str:
            match record.get(key):
                case str(text) if text:
                    return text
                case _:
                    raise ValueError(f"Missing {key}")
    """
    [finding] = _check(dedent(source) + _CALLER)
    assert "host: NonEmptyStr, user: NonEmptyStr" in finding.message


def test_preserves_literal_default_in_the_hint() -> None:
    source = """
        def value(record: dict[str, object], key: str, *, default: str = "local") -> str:
            item = record.get(key, default)
            if not isinstance(item, str):
                raise ValueError(f"Expected text for {key}")
            return item

        def load(record):
            return value(record, "host"), value(record, key="user", default="seed")
    """
    [finding] = _check(source)
    assert "host: StrictStr = 'local', user: StrictStr = 'seed'" in finding.message


def test_call_uses_returned_typed_dict_name() -> None:
    source = """
        from typing import TypedDict

        class Connection(TypedDict):
            host: str
            user: str

        def load(record) -> Connection:
            return {"host": value(record, "host"), "user": value(record, "user")}
    """
    [finding] = _check(
        _ACCESSOR + dedent(source).replace("from typing import TypedDict", "\nfrom typing import TypedDict", 1)
    )
    assert "`Connection`" in finding.message


def test_uses_first_party_importers_but_reports_only_at_definition(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'example'\nversion = '0.1.0'\n")
    app = tmp_path / "app"
    app.mkdir()
    (app / "__init__.py").touch()
    helper = app / "accessor.py"
    helper.write_text(_ACCESSOR)
    caller = app / "consumer.py"
    caller.write_text('from .accessor import value as read\nfields = read(raw, "host"), read(raw, "user")\n')
    findings = analyze([NoKeyedAccessorHelper.id], [helper, caller], jobs=1)
    assert [(finding.path, finding.line, finding.code) for finding in findings] == [(helper, 1, "SARJ794")]


@pytest.mark.parametrize(
    ("path", "header", "advice"),
    [
        ("app/accessors.py", "#!/usr/bin/env python3\nimport json\n", "frozen dataclass"),
        ("scripts/ops.py", "from collections.abc import Mapping\n", "frozen dataclass"),
        ("scripts/ops.py", "from pydantic import BaseModel\n", "Pydantic model"),
        ("scripts/ops.py", "from app.config import Settings\n", "Pydantic model"),
        ("app/accessors.py", "import json\n", "Pydantic model"),
    ],
)
def test_suggests_a_frozen_dataclass_for_standard_library_scripts(path: str, header: str, advice: str) -> None:
    [finding] = NoKeyedAccessorHelper().check(Path(path), header + _ACCESSOR + "\n" + _CALLER)
    assert advice in finding.message
    hints = "host: str, user: str" if advice == "frozen dataclass" else "host: NonEmptyStr, user: NonEmptyStr"
    assert hints in finding.message
