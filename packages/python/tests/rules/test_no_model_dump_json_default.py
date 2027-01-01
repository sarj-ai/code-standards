from datetime import UTC, datetime
from decimal import Decimal
from http import HTTPMethod, HTTPStatus
import json
from typing import TYPE_CHECKING
from uuid import UUID

from pydantic import BaseModel
import pytest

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


@pytest.mark.parametrize(
    ("imports", "expression", "columns"),
    [
        pytest.param("from json import dumps", "dumps(order.model_dump(exclude_none=True), indent=2)", [7], id="dumps"),
        pytest.param("import json", "json.dumps(obj=order.model_dump(mode='python'))", [16], id="explicit-python-mode"),
        pytest.param("import json", "json.dump([o.model_dump() for o in orders], stream)", [12], id="comprehension"),
        pytest.param("import json", "json.dumps({**a.model_dump(), 'b': b.model_dump()})", [15, 36], id="mapping"),
        pytest.param("import json", "json.dumps(a.model_dump() | extra)", [12], id="union"),
        pytest.param("import json", "json.dumps(a.model_dump() if a else None)", [12], id="conditional"),
        pytest.param(
            "from fastapi.responses import JSONResponse", "JSONResponse(order.model_dump())", [14], id="fastapi"
        ),
        pytest.param(
            "from starlette.responses import JSONResponse as Reply",
            "Reply(status_code=400, content=order.model_dump())",
            [32],
            id="starlette",
        ),
        pytest.param("import httpx", "client.post('/orders', json=order.model_dump())", [29], id="client"),
        pytest.param("", "self._send('POST', json=order.model_dump())", [25], id="client-wrapper"),
    ],
)
def test_warns_when_an_encoder_gets_a_python_mode_dump(
    tmp_path: Path, imports: str, expression: str, columns: list[int]
) -> None:
    findings = _findings(tmp_path, f"{imports}\n{expression}\n")
    assert [(finding.line, finding.col, finding.severity) for finding in findings] == [
        (2, column, Severity.WARNING) for column in columns
    ]


@pytest.mark.parametrize(
    "source",
    [
        pytest.param("import json\njson.dumps(order.model_dump(mode='json'))\n", id="json-mode"),
        pytest.param("import json\njson.dumps(order.model_dump(mode=mode))\n", id="computed-mode"),
        pytest.param("import json\njson.dumps(order.model_dump(**options))\n", id="unpacked-dump-options"),
        pytest.param("import json\njson.dumps(order.model_dump(), default=str)\n", id="own-default"),
        pytest.param("import json\njson.dumps(order.model_dump(), cls=Encoder)\n", id="own-encoder"),
        pytest.param("import json\njson.dumps(order.model_dump(), **options)\n", id="unpacked-encoder-options"),
        pytest.param("import json\njson.dumps(canonical(order.model_dump()))\n", id="converted-first"),
        pytest.param("import json\njson.dumps({'n': len(order.model_dump())})\n", id="only-measured"),
        pytest.param("import json\njson.dumps(order.model_dump(exclude_none=True))\n", id="model-dump-json-fits"),
        pytest.param("import json\njson.dumps(obj=order.model_dump())\n", id="model-dump-json-fits-keyword"),
        pytest.param("import orjson\norjson.dumps(order.model_dump())\n", id="orjson"),
        pytest.param(
            "from app.responses import JSONResponse\nJSONResponse(order.model_dump())\n", id="other-response-class"
        ),
        pytest.param("client.post('/orders', data=order.model_dump())\n", id="form-body"),
        pytest.param("Event(json=order.model_dump())\nmodels.Event(json=order.model_dump())\n", id="constructor"),
        pytest.param("import json\njson.dumps(order.model_dump())  # sarj-noqa: SARJ762 -- plain\n", id="suppressed"),
    ],
)
def test_skips_values_the_encoder_can_take(tmp_path: Path, source: str) -> None:
    assert _findings(tmp_path, source) == []


class _Payload(BaseModel):
    value: object


def test_json_mode_keeps_the_output_the_encoder_already_wrote(subtests: pytest.Subtests) -> None:
    for value in ("text", 1.5, None, [1, {"a": (True, 2)}], {1: "a"}, HTTPMethod.GET, HTTPStatus.OK):
        with subtests.test(value=value):
            payload = _Payload(value=value)
            python_mode = payload.model_dump()
            assert json.dumps(payload.model_dump(mode="json"), indent=1) == json.dumps(python_mode, indent=1)


def test_python_mode_fails_where_json_mode_works(subtests: pytest.Subtests) -> None:
    for value, text in (
        (datetime(2027, 1, 1, tzinfo=UTC), "2027-01-01T00:00:00Z"),
        (UUID(int=1), "00000000-0000-0000-0000-000000000001"),
        (Decimal("1.10"), "1.10"),
    ):
        with subtests.test(value=value):
            payload = _Payload(value=value)
            python_mode = payload.model_dump()
            with pytest.raises(TypeError, match="not JSON serializable"):
                json.dumps(python_mode, indent=1)
            assert payload.model_dump(mode="json") == {"value": text}
