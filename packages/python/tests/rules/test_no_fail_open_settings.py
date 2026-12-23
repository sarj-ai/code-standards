from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_fail_open_settings import NoFailOpenSettings


def test_documented_examples() -> None:
    verify_native_rule(NoFailOpenSettings, analyze)


def test_emits_error_severity(tmp_path: Path) -> None:
    target = tmp_path / "settings.py"
    target.write_text(
        "from pydantic import Field, ValidationError\n"
        "from pydantic_settings import BaseSettings\n\n"
        "class Settings(BaseSettings):\n"
        "    secret: str = Field(alias='SECRET')\n"
        "    allowed_origins: list[str] = ['*']\n\n"
        "def load() -> Settings | None:\n"
        "    try:\n"
        "        return Settings()\n"
        "    except ValidationError:\n"
        "        return None\n",
        encoding="utf-8",
    )
    findings = analyze([NoFailOpenSettings.id], [target])
    assert len(findings) == 2
    assert all(finding.severity is Severity.ERROR for finding in findings)


_LOAD = (
    "from pydantic import Field, ValidationError\n"
    "from pydantic_settings import BaseSettings\n\n"
    "class Settings(BaseSettings):\n"
    "    secret: str = Field(alias='SECRET')\n\n"
)


@pytest.mark.parametrize(
    ("handlers", "expected"),
    [
        ("except ValueError:\n    settings = None\n", 1),
        ("except (OSError, Exception):\n    settings = None\n", 1),
        ("except BaseException:\n    settings = None\n", 1),
        ("except:\n    settings = None\n", 1),
        ("except ValidationError:\n    settings: Settings | None = None\n", 1),
        ("except OSError:\n    settings = None\n", 0),
        ("except Exception:\n    raise SystemExit(1)\n", 0),
        ("except Exception:\n    settings = None\n    raise\n", 0),
        ("except ValidationError:\n    raise\nexcept Exception:\n    settings = None\n", 0),
        ("except OSError:\n    raise\nexcept Exception:\n    settings = None\n", 1),
    ],
)
def test_first_handler_that_catches_a_validation_error_decides(tmp_path: Path, handlers: str, expected: int) -> None:
    target = tmp_path / "settings.py"
    target.write_text(f"{_LOAD}try:\n    settings = Settings()\n{handlers}", encoding="utf-8")
    assert len(analyze([NoFailOpenSettings.id], [target])) == expected


def test_shadowed_builtin_exception_does_not_catch_a_validation_error(tmp_path: Path) -> None:
    target = tmp_path / "settings.py"
    target.write_text(
        f"from app.errors import ValueError\n{_LOAD}"
        "try:\n    settings = Settings()\nexcept ValueError:\n    settings = None\n",
        encoding="utf-8",
    )
    assert analyze([NoFailOpenSettings.id], [target]) == []


@pytest.mark.parametrize(
    ("constant", "default", "expected"),
    [
        ("ORIGINS = ['*']", "ORIGINS", 1),
        ("ORIGINS: list[str] = ['*']", "Field(default=ORIGINS)", 1),
        ("ORIGINS = ('*',)", "Field(default_factory=lambda: ORIGINS)", 1),
        ("ORIGINS = ['https://app.example']", "ORIGINS", 0),
        ("ORIGINS = []", "ORIGINS", 0),
    ],
)
def test_wildcard_default_is_followed_through_a_module_constant(
    tmp_path: Path, constant: str, default: str, expected: int
) -> None:
    target = tmp_path / "settings.py"
    target.write_text(
        "from pydantic import Field\nfrom pydantic_settings import BaseSettings\n\n"
        f"{constant}\n\nclass Settings(BaseSettings):\n    allowed_origins: list[str] = {default}\n",
        encoding="utf-8",
    )
    assert len(analyze([NoFailOpenSettings.id], [target])) == expected
