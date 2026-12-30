from pathlib import Path

import pytest

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.autofix import fix_source
from sarj_python_lint.rule_base import AutofixPolicy, Severity
from sarj_python_lint.rules import DEFAULT_REGISTRY
from sarj_python_lint.rules.prefer_zoneinfo_type import PreferZoneinfoType


_RULE = "prefer-zoneinfo-type"
_IMPORTS = "from zoneinfo import ZoneInfo, ZoneInfoNotFoundError\n\n\n"


def _lines(tmp_path: Path, source: str) -> list[int]:
    path = tmp_path / "case.py"
    path.write_text(_IMPORTS + source, encoding="utf-8")
    return [finding.line - 3 for finding in analyze([_RULE], [path])]


def test_error_with_safe_autofix_is_enabled_by_default() -> None:
    rule = DEFAULT_REGISTRY[_RULE]
    assert rule is PreferZoneinfoType
    assert rule.documentation is not None
    assert rule.documentation.default_level is Severity.ERROR
    assert rule.documentation.autofix is AutofixPolicy.SAFE


def test_reports_model_validator_checking_a_self_field(tmp_path: Path) -> None:
    source = (
        "class Announcement:\n"
        "    timezone: str\n"
        "    def validate_window(self) -> None:\n"
        "        try:\n"
        "            ZoneInfo(self.timezone)\n"
        "        except ZoneInfoNotFoundError, ValueError:\n"
        "            raise ValueError('Invalid announcement timezone') from None\n"
    )
    assert _lines(tmp_path, source) == [5]


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            "def evaluate(timezone: str) -> str:\n"
            "    try:\n"
            "        ZoneInfo(timezone)\n"
            "    except ZoneInfoNotFoundError:\n"
            "        return 'indeterminate'\n"
            "    return 'ok'\n",
            id="handler-returns-an-outcome",
        ),
        pytest.param(
            "def check(row: dict[str, str]) -> None:\n"
            "    name = row['zone']\n"
            "    try:\n"
            "        ZoneInfo(name)\n"
            "    except ZoneInfoNotFoundError:\n"
            "        raise ValueError(name) from None\n",
            id="local-value-not-an-input",
        ),
        pytest.param(
            "def check(value: str) -> None:\n"
            "    try:\n"
            "        ZoneInfo(value)\n"
            "    except KeyError:\n"
            "        raise ValueError(value) from None\n",
            id="handler-does-not-name-the-zone-error",
        ),
    ],
)
def test_skips_conversions_outcomes_and_unproven_inputs(tmp_path: Path, source: str) -> None:
    assert _lines(tmp_path, source) == []


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        pytest.param(
            "def validate_tz(v: str) -> str:\n"
            "    try:\n"
            "        _ = ZoneInfo(v)\n"
            "    except ZoneInfoNotFoundError:\n"
            "        raise ValueError('bad tz') from None\n"
            "    return v\n",
            [3],
            id="underscore-discarded-zoneinfo",
        ),
        pytest.param(
            "def validate_tz(v: str) -> str:\n"
            "    try:\n"
            "        _validated_zone = ZoneInfo(v)\n"
            "    except ZoneInfoNotFoundError:\n"
            "        raise ValueError('bad tz') from None\n"
            "    return v\n",
            [3],
            id="local-never-read",
        ),
        pytest.param(
            "def validate_tz(v: str) -> str:\n"
            "    try:\n"
            "        zone: ZoneInfo = ZoneInfo(v)\n"
            "    except ZoneInfoNotFoundError:\n"
            "        raise ValueError('bad tz') from None\n"
            "    return v\n",
            [3],
            id="annotated-local-never-read",
        ),
        pytest.param(
            "def parse_tz(v: str) -> ZoneInfo:\n"
            "    try:\n"
            "        zone = ZoneInfo(v)\n"
            "    except ZoneInfoNotFoundError:\n"
            "        raise ValueError('bad tz') from None\n"
            "    return zone\n",
            [],
            id="local-read-after-the-try",
        ),
        pytest.param(
            "def parse_tz(v: str) -> ZoneInfo:\n"
            "    try:\n"
            "        _ = ZoneInfo(v)\n"
            "    except ZoneInfoNotFoundError:\n"
            "        raise ValueError('bad tz') from None\n"
            "    return _\n",
            [],
            id="underscore-is-read",
        ),
        pytest.param(
            "def load_tz(v: str) -> None:\n"
            "    global zone\n"
            "    try:\n"
            "        zone = ZoneInfo(v)\n"
            "    except ZoneInfoNotFoundError:\n"
            "        raise ValueError('bad tz') from None\n",
            [],
            id="global-is-kept",
        ),
        pytest.param(
            "def validate_tz(v: str) -> str:\n"
            "    try:\n"
            "        ZoneInfo(key=v)\n"
            "    except ZoneInfoNotFoundError:\n"
            "        raise ValueError('bad tz') from None\n"
            "    return v\n",
            [3],
            id="keyword-key-zoneinfo",
        ),
        pytest.param(
            "def validate_tz(v: str) -> str:\n"
            "    try:\n"
            "        ZoneInfo(v.strip())\n"
            "        return v\n"
            "    except ZoneInfoNotFoundError:\n"
            "        raise ValueError('bad tz') from None\n",
            [3],
            id="stripped-value-with-return-inside-try",
        ),
        pytest.param(
            "def parse_tz(v: str) -> ZoneInfo:\n"
            "    try:\n"
            "        return ZoneInfo(v)\n"
            "    except ZoneInfoNotFoundError:\n"
            "        raise ValueError('bad tz') from None\n",
            [],
            id="returning-zoneinfo-is-allowed",
        ),
    ],
)
def test_discarded_and_kept_zone_variants(tmp_path: Path, source: str, expected: list[int]) -> None:
    assert _lines(tmp_path, source) == expected


def test_removes_only_the_repeated_lookup(tmp_path: Path) -> None:
    path = tmp_path / "zones.py"
    lookup = "        ZoneInfo(key=name)\n"
    source = (
        "def parse(name: str) -> ZoneInfo:\n"
        "    try:\n"
        f"{lookup}"
        "        return ZoneInfo(key=name)\n"
        "    except ZoneInfoNotFoundError:\n"
        "        raise ValueError(name) from None\n"
    )
    assert _lines(tmp_path, source) == [3]
    fixed = fix_source(path, _IMPORTS + source, rule_ids=[_RULE])
    assert fixed == _IMPORTS + source.replace(lookup, "")
    assert fix_source(path, fixed, rule_ids=[_RULE]) == fixed


@pytest.mark.parametrize(
    ("check", "result"),
    [
        pytest.param("ZoneInfo(name)  # keep this comment", "ZoneInfo(name)", id="comment"),
        pytest.param("ZoneInfo(name)", "ZoneInfo('UTC')", id="different-key"),
        pytest.param("ZoneInfo(name.strip())", "ZoneInfo(name.strip())", id="repeated-method"),
        pytest.param("ZoneInfo(name)", "name", id="string-contract"),
    ],
)
def test_leaves_other_lookups_intact(tmp_path: Path, check: str, result: str) -> None:
    source = _IMPORTS + (
        "def convert(name: str) -> str | ZoneInfo:\n"
        "    try:\n"
        f"        {check}\n"
        f"        return {result}\n"
        "    except ZoneInfoNotFoundError:\n"
        "        raise ValueError(name) from None\n"
    )
    assert fix_source(tmp_path / "zones.py", source, rule_ids=[_RULE]) == source
