from typing import TYPE_CHECKING

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import AutofixPolicy, Diagnostic, Severity
from sarj_python_lint.rules import DEFAULT_REGISTRY
from sarj_python_lint.rules.no_model_dump_json_default import NoModelDumpJsonDefault


if TYPE_CHECKING:
    from pathlib import Path


_RULE = "no-model-dump-json-default"


def _findings(tmp_path: Path, source: str) -> list[Diagnostic]:
    path = tmp_path / "case.py"
    path.write_text(source, encoding="utf-8")
    return analyze([_RULE], [path])


def test_documented_examples() -> None:
    verify_native_rule(NoModelDumpJsonDefault, analyze)


def test_error_without_autofix_is_enabled_by_default() -> None:
    rule = DEFAULT_REGISTRY[_RULE]
    assert rule is NoModelDumpJsonDefault
    assert rule.documentation is not None
    assert rule.documentation.default_level is Severity.ERROR
    assert rule.documentation.autofix is AutofixPolicy.NONE


def test_reports_json_dump_with_a_model_class_encoder(tmp_path: Path) -> None:
    source = (
        "import json as encoding\n"
        "from app.models import Order\n"
        "def write(value: object, stream) -> None:\n"
        "    encoding.dump(value, stream, default=Order.model_dump)\n"
    )
    [finding] = _findings(tmp_path, source)
    assert (finding.line, finding.col, finding.severity) == (4, 42, Severity.WARNING)


def test_imported_pydantic_class_is_an_error(tmp_path: Path) -> None:
    source = (
        "from json import dumps as encode\n"
        "from pydantic import BaseModel as Model\n"
        "def write(value: object) -> str:\n"
        "    return encode(value, default=Model.model_dump)\n"
    )
    [finding] = _findings(tmp_path, source)
    assert (finding.line, finding.col, finding.severity) == (4, 34, Severity.ERROR)


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            "import json\nimport pydantic\njson.dumps(obj={'ok': [1, None]}, default=pydantic.BaseModel.model_dump)\n",
            id="json-literal",
        ),
        pytest.param(
            "import json\nfrom pydantic import BaseModel\n"
            "def write(value: object) -> str:\n"
            "    from app.models import BaseModel\n"
            "    return json.dumps(value, default=BaseModel.model_dump)\n",
            id="shadowed-import",
        ),
        pytest.param(
            "import json\njson.dumps(value, default=lambda model: model.model_dump())\n",
            id="lambda",
        ),
    ],
)
def test_keeps_advisory_diagnostics(tmp_path: Path, source: str) -> None:
    [finding] = _findings(tmp_path, source)
    assert finding.severity is Severity.WARNING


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
    assert _findings(tmp_path, source) == []
