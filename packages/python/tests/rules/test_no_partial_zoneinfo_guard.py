from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import AutofixPolicy, Diagnostic, Severity
from sarj_python_lint.rules import DEFAULT_REGISTRY
from sarj_python_lint.rules.no_partial_zoneinfo_guard import NoPartialZoneinfoGuard


_RULE = "no-partial-zoneinfo-guard"
_IMPORTS = "import zoneinfo\nfrom zoneinfo import ZoneInfo, ZoneInfoNotFoundError\n\n\n"


def _findings(tmp_path: Path, source: str) -> list[Diagnostic]:
    path = tmp_path / "case.py"
    path.write_text(_IMPORTS + source, encoding="utf-8")
    return analyze([_RULE], [path])


def test_documented_examples() -> None:
    verify_native_rule(NoPartialZoneinfoGuard, analyze)


def test_warning_without_autofix_is_enabled_by_default() -> None:
    rule = DEFAULT_REGISTRY[_RULE]
    assert rule is NoPartialZoneinfoGuard
    assert rule.documentation is not None
    assert rule.documentation.default_level is Severity.WARNING
    assert rule.documentation.autofix is AutofixPolicy.NONE


def test_reports_an_evaluation_that_misses_os_error(tmp_path: Path) -> None:
    source = (
        "def evaluate(timezone: str) -> str:\n"
        "    try:\n"
        "        ZoneInfo(timezone)\n"
        "    except ZoneInfoNotFoundError, ValueError:\n"
        "        return 'indeterminate'\n"
        "    return 'ok'\n"
    )
    [finding] = _findings(tmp_path, source)
    assert finding.line == 7
    assert "`OSError`" in finding.message
    assert "`ValueError`" not in finding.message


def test_reports_a_fallback_that_misses_malformed_and_long_names(tmp_path: Path) -> None:
    source = (
        "def resolve(name: str) -> ZoneInfo:\n"
        "    try:\n"
        "        return ZoneInfo(name)\n"
        "    except ZoneInfoNotFoundError:\n"
        "        return ZoneInfo('UTC')\n"
    )
    [finding] = _findings(tmp_path, source)
    assert finding.line == 7
    assert "`ValueError` and `OSError`" in finding.message


def test_reports_a_model_validator_through_the_module_attribute(tmp_path: Path) -> None:
    source = (
        "class Notice:\n"
        "    timezone: str\n"
        "    def validate_window(self) -> None:\n"
        "        try:\n"
        "            zoneinfo.ZoneInfo(self.timezone)\n"
        "        except (\n"
        "            zoneinfo.ZoneInfoNotFoundError,\n"
        "            ValueError,\n"
        "        ):\n"
        "            raise ValueError('Invalid notice timezone') from None\n"
    )
    assert [finding.line for finding in _findings(tmp_path, source)] == [9]


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            "def resolve(name: str) -> ZoneInfo:\n"
            "    try:\n"
            "        return ZoneInfo(name)\n"
            "    except Exception:\n"
            "        return ZoneInfo('UTC')\n",
            id="broad-handler",
        ),
        pytest.param(
            "def validate(value: str) -> str:\n"
            "    try:\n"
            "        zoneinfo.ZoneInfo(value)\n"
            "    except zoneinfo.ZoneInfoNotFoundError, OSError:\n"
            "        raise ValueError(value) from None\n"
            "    return value\n",
            id="raising-handler-lets-value-error-propagate",
        ),
        pytest.param(
            "def utc() -> ZoneInfo:\n"
            "    try:\n"
            "        return ZoneInfo('UTC')\n"
            "    except ZoneInfoNotFoundError:\n"
            "        raise RuntimeError('tzdata missing') from None\n",
            id="literal-zone",
        ),
        pytest.param(
            "def resolve(name: str) -> ZoneInfo | None:\n"
            "    try:\n"
            "        return ZoneInfo(name)\n"
            "    except ValueError:\n"
            "        return None\n",
            id="no-zone-lookup-handler",
        ),
        pytest.param(
            "def resolve(name: str) -> ZoneInfo:\n"
            "    try:\n"
            "        return ZoneInfo(name)\n"
            "    except ZoneInfoNotFoundError:\n"
            "        return ZoneInfo('UTC')\n"
            "    except ValueError, OSError:\n"
            "        return ZoneInfo('UTC')\n",
            id="split-handlers",
        ),
    ],
)
def test_silent_on_complete_or_unrelated_guards(tmp_path: Path, source: str) -> None:
    assert _findings(tmp_path, source) == []


@pytest.mark.parametrize(
    ("imports", "constructor", "handler"),
    [
        ("", "ZoneInfo", "ZoneInfoNotFoundError"),
        ("import zoneinfo as zi\n", "zi.ZoneInfo", "zi.ZoneInfoNotFoundError"),
    ],
)
def test_reports_keyword_lookup(tmp_path: Path, imports: str, constructor: str, handler: str) -> None:
    source = (
        f"{imports}"
        "def resolve(name: str) -> ZoneInfo:\n"
        "    try:\n"
        f"        return {constructor}(key=name)\n"
        f"    except {handler}:\n"
        "        return ZoneInfo('UTC')\n"
    )
    [finding] = _findings(tmp_path, source)
    assert (finding.line, finding.col, finding.code, finding.severity) == (
        7 + imports.count("\n"),
        16,
        "SARJ745",
        Severity.WARNING,
    )
    assert f"`{constructor}(key=name)` can also raise `ValueError` and `OSError`" in finding.message


@pytest.mark.parametrize(
    ("expression", "handler"),
    [
        ("ZoneInfo(key=name)", "ZoneInfoNotFoundError, ValueError, OSError"),
        ("ZoneInfo(key='UTC')", "ZoneInfoNotFoundError"),
        ("ZoneInfo(key=name)  # sarj-noqa: SARJ745 -- deliberate", "ZoneInfoNotFoundError"),
        ("ZoneInfo(name=name)", "ZoneInfoNotFoundError"),
        ("ZoneInfo(**mapping)", "ZoneInfoNotFoundError"),
        ("other.ZoneInfo(key=name)", "ZoneInfoNotFoundError"),
    ],
)
def test_silent_on_keyword_near_misses(tmp_path: Path, expression: str, handler: str) -> None:
    source = (
        "import other\n"
        "def resolve(name: str) -> ZoneInfo:\n"
        "    try:\n"
        f"        return {expression}\n"
        f"    except {handler}:\n"
        "        return ZoneInfo('UTC')\n"
    )
    assert _findings(tmp_path, source) == []


@pytest.mark.parametrize(
    ("expression", "columns"),
    [
        ("lambda: ZoneInfo(name)", []),
        ("lambda zone=ZoneInfo(name): zone", [28]),
        ("(lambda: ZoneInfo(name))()", [25]),
    ],
)
def test_lambda_lookup_in_try(tmp_path: Path, expression: str, columns: list[int]) -> None:
    source = (
        "def resolve(name: str):\n"
        "    try:\n"
        f"        return {expression}\n"
        "    except ZoneInfoNotFoundError:\n"
        "        return ZoneInfo('UTC')\n"
    )
    assert [(finding.line, finding.col) for finding in _findings(tmp_path, source)] == [
        (7, column) for column in columns
    ]
