import json
from pathlib import Path

from pydantic import BaseModel, NonNegativeInt
from pydantic.json_schema import models_json_schema
import pytest
from sarj_rule_contracts.examples import verify_examples

from sarj_standards.libs.linting import textlint
from sarj_standards.libs.linting.text_rules.openapi_generic_schema_name import OpenapiGenericSchemaName
from sarj_standards.libs.repository.rule_examples import selected
from sarj_standards.libs.rules import RuleSelector


_PATH = Path("openapi.json")


class Order(BaseModel):
    total: NonNegativeInt


class Page[ItemT](BaseModel):
    items: tuple[ItemT, ...]


type OrderPage = Page[Order]


class Shop(BaseModel):
    orders: OrderPage


@pytest.fixture
def rule() -> OpenapiGenericSchemaName:
    return OpenapiGenericSchemaName()


def _document(*schemas: str) -> str:
    components = {"schemas": {schema: {"type": "string"} for schema in schemas}}
    return json.dumps({"openapi": "3.1.0", "components": components}, indent=2)


def _published(*models: type[BaseModel]) -> str:
    _, schema = models_json_schema(
        [(model, "validation") for model in models], ref_template="#/components/schemas/{model}"
    )
    return json.dumps({"openapi": "3.1.0", "components": {"schemas": schema["$defs"]}})


def test_documented_examples() -> None:
    selected_rule = selected(RuleSelector.parse("text:openapi-generic-schema-name"))
    verify_examples(selected_rule.spec.examples, selected_rule.analyze, expected_code=selected_rule.spec.code)


def test_reads_names_that_pydantic_generates(rule: OpenapiGenericSchemaName) -> None:
    [finding] = rule.check(_PATH, _published(Page[Order], Page[int | float]))

    assert "`Page_Order_` is built from the brackets of a generic type" in finding.message


def test_accepts_the_names_that_its_advice_produces(rule: OpenapiGenericSchemaName) -> None:
    source = _published(Shop)

    assert '"OrderPage"' in source
    assert rule.check(_PATH, source) == []


def test_reports_each_generic_class_once_at_its_first_variant(rule: OpenapiGenericSchemaName) -> None:
    source = _document("Order", "Page_Order_-Input", "Page_Order_-Output", "Page_Refund_", "_Result_Union_int__float__")

    findings = rule.check(_PATH, source)

    lines = source.splitlines()
    assert [lines[finding.line - 1].split('"')[1] for finding in findings] == [
        "Page_Order_-Input",
        "_Result_Union_int__float__",
    ]


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(_document("Order", "Order_", "Order__", "Order-Input", "_Order", "Order_V2"), id="other-names"),
        pytest.param(_document("shop__orders__Page_Order_"), id="module-path"),
        pytest.param(_document("Body_upload_file", "Body_import_"), id="form-body"),
        pytest.param(
            '{"openapi": "3.1.0", "components": {"schemas": {"Order": {"properties": {"Page_Order_": {}}}}}}',
            id="property",
        ),
        pytest.param('{"openapi": "3.1.0", "components": {"parameters": {"Page_Order_": {}}}}', id="other-component"),
        pytest.param('{"swagger": "2.0", "components": {"schemas": {"Page_Order_": {}}}}', id="swagger-2"),
        pytest.param('["Page_Order_"]', id="not-an-object"),
        pytest.param('{"openapi": "3.1.0", "Page_Order_"', id="invalid-json"),
    ],
)
def test_accepts_other_names_and_documents(source: str, rule: OpenapiGenericSchemaName) -> None:
    assert rule.check(_PATH, source) == []


def test_reads_only_openapi_json_files(tmp_path: Path) -> None:
    paths = [tmp_path / "dashboard.openapi.json", tmp_path / "schema.json"]
    for path in paths:
        path.write_text(_document("Page_Order_"), encoding="utf-8")

    findings = textlint.check_paths([str(path) for path in paths], root=tmp_path)

    assert [(finding.path.name, finding.code) for finding in findings] == [("dashboard.openapi.json", "SARJ368")]
