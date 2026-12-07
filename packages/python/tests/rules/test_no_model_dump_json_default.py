from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import AutofixPolicy, Severity
from sarj_python_lint.rules import DEFAULT_REGISTRY
from sarj_python_lint.rules.no_model_dump_json_default import NoModelDumpJsonDefault


_RULE = "no-model-dump-json-default"


def _lines(tmp_path: Path, source: str) -> list[int]:
    path = tmp_path / "case.py"
    path.write_text(source, encoding="utf-8")
    return [finding.line for finding in analyze([_RULE], [path])]


def test_documented_examples() -> None:
    verify_native_rule(NoModelDumpJsonDefault, analyze)


def test_warning_without_autofix_is_enabled_by_default() -> None:
    rule = DEFAULT_REGISTRY[_RULE]
    assert rule is NoModelDumpJsonDefault
    assert rule.documentation is not None
    assert rule.documentation.default_level is Severity.WARNING
    assert rule.documentation.autofix is AutofixPolicy.NONE


def test_reports_json_dump_with_a_model_class_encoder(tmp_path: Path) -> None:
    source = (
        "import json as encoding\n"
        "from app.models import Order\n"
        "def write(value: object, stream) -> None:\n"
        "    encoding.dump(value, stream, default=Order.model_dump)\n"
    )
    assert _lines(tmp_path, source) == [4]


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            "import orjson\nimport pydantic\norjson.dumps({}, default=pydantic.BaseModel.model_dump)\n",
            id="not-stdlib-json",
        ),
        pytest.param("import json\njson.dumps({}, default=Order.model_dump_json)\n", id="other-encoder"),
        pytest.param(
            "import json\njson.dumps({}, default=lambda model: other.model_dump())\n",
            id="lambda-dumps-another-object",
        ),
    ],
)
def test_skips_other_encoders(tmp_path: Path, source: str) -> None:
    assert _lines(tmp_path, source) == []
