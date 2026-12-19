from pathlib import Path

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
