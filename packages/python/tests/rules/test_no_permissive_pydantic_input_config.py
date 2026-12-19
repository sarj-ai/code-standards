from pathlib import Path

from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_permissive_pydantic_input_config import NoPermissivePydanticInputConfig


def test_documented_examples() -> None:
    verify_native_rule(NoPermissivePydanticInputConfig, analyze)


def test_reports_error_severity() -> None:
    source = (
        "from pydantic import BaseModel, ConfigDict\n"
        "class Settings(BaseModel):\n"
        "    model_config = ConfigDict(use_enum_values=True)\n"
    )
    findings = NoPermissivePydanticInputConfig().check(Path("app/settings.py"), source)
    assert len(findings) == 1
    assert findings[0].code == "SARJ708"
    assert findings[0].severity is Severity.ERROR
