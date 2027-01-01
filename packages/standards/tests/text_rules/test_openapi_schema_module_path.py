import json
from pathlib import Path

from pydantic import BaseModel, create_model
from pydantic.json_schema import models_json_schema
import pytest
from sarj_rule_contracts.examples import verify_examples

from sarj_standards.libs.linting import textlint
from sarj_standards.libs.linting.analysis import analyze
from sarj_standards.libs.linting.text_rules.openapi_schema_module_path import OpenapiSchemaModulePath
from sarj_standards.libs.repository.rule_examples import selected
from sarj_standards.libs.rules import RuleSelector


_PATH = Path("openapi.json")


@pytest.fixture
def rule() -> OpenapiSchemaModulePath:
    return OpenapiSchemaModulePath()


def _document(*schemas: str) -> str:
    components = {"schemas": {schema: {"type": "string"} for schema in schemas}}
    return json.dumps({"openapi": "3.1.0", "components": components}, indent=2)


def _generated(*models: type[BaseModel]) -> str:
    _, schema = models_json_schema(
        [(model, "validation") for model in models], ref_template="#/components/schemas/{model}"
    )
    return json.dumps({"openapi": "3.1.0", "components": {"schemas": schema["$defs"]}})


def test_documented_examples() -> None:
    selected_rule = selected(RuleSelector.parse("text:openapi-schema-module-path"))
    verify_examples(selected_rule.spec.examples, selected_rule.analyze, expected_code=selected_rule.spec.code)


def test_reads_names_that_pydantic_generates(rule: OpenapiSchemaModulePath) -> None:
    order = create_model("Status", __module__="shop.orders", paid=(bool, ...))
    refund = create_model("Status", __module__="shop.refunds._state", sent=(bool, ...))
    renamed = create_model("RefundStatus", __module__="shop.refunds._state", sent=(bool, ...))

    [finding] = rule.check(_PATH, _generated(order, refund))

    assert "`Status` in `shop.orders` and `shop.refunds._state`" in finding.message
    assert rule.check(_PATH, _generated(order, renamed)) == []


def test_reports_each_class_name_once_at_its_first_schema(rule: OpenapiSchemaModulePath) -> None:
    source = _document(
        "Order", "shop__a__Status", "shop__b__Status-Input", "shop__b__Status-Output", "shop__a__Kind", "shop__c__Kind"
    )

    findings = rule.check(_PATH, source)

    lines = source.splitlines()
    assert ["shop__a__Status" in lines[findings[0].line - 1], "shop__a__Kind" in lines[findings[1].line - 1]] == [
        True
    ] * 2
    assert len(findings) == 2


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(_document("Status-Input", "Status-Output"), id="input-and-output"),
        pytest.param(_document("shop__a__Status-Input", "shop__a__Status-Output"), id="one-module-input-and-output"),
        pytest.param(
            _document(
                "Body_update_profile_v1_profiles__profile_id__patch", "Body_update_order_v1_orders__order_id__patch"
            ),
            id="path-in-body-name",
        ),
        pytest.param(
            _document("Page_Order_", "Value_Literal__array___", "Value_Literal__number___"), id="generic-arguments"
        ),
        pytest.param(_document("shop__a__Status", "shop__b__Kind"), id="different-classes"),
        pytest.param(_document("shop__a__status", "shop__b__status"), id="functions"),
        pytest.param(
            json.dumps({"swagger": "2.0", "components": {"schemas": {"shop__a__Status": {}, "shop__b__Status": {}}}}),
            id="swagger-2",
        ),
        pytest.param('{"openapi": "3.1.0", "info": {"title": "a__b"}}', id="no-components"),
        pytest.param('["a__b"]', id="not-an-object"),
        pytest.param('{"openapi": "3.1.0", "a__b"', id="invalid-json"),
    ],
)
def test_accepts_other_names_and_documents(source: str, rule: OpenapiSchemaModulePath) -> None:
    assert rule.check(_PATH, source) == []


@pytest.mark.parametrize("filename", ["openapi.json", "dashboard.openapi.json", "openapi-internal.json"])
def test_reads_openapi_json_files(filename: str, tmp_path: Path) -> None:
    path = tmp_path / filename
    path.write_text(_document("shop__a__Status", "shop__b__Status"), encoding="utf-8")

    assert textlint.is_text_path(path)
    assert [finding.code for finding in textlint.check_paths([str(path)], root=tmp_path)] == ["SARJ350"]


def test_ignores_other_json_files(rule: OpenapiSchemaModulePath) -> None:
    path = Path("schema.json")

    assert not textlint.is_text_path(path)
    assert rule.check(path, _document("shop__a__Status", "shop__b__Status")) == []


def test_reads_private_class_names(rule: OpenapiSchemaModulePath) -> None:
    [finding] = rule.check(_PATH, _document("shop__orders___Status", "shop__refunds___Status"))

    assert "`_Status` in `shop.orders` and `shop.refunds`" in finding.message


def test_analysis_reads_a_document_over_the_source_size_limit(tmp_path: Path) -> None:
    path = tmp_path / "openapi.json"
    orders = (f"Order{number}" for number in range(50_000))
    path.write_text(_document(*orders, "shop__a__Status", "shop__b__Status"), encoding="utf-8")
    assert path.stat().st_size > 2 * 1024 * 1024

    [report] = [tool for tool in analyze([str(path)], root=tmp_path).tools if tool.name == "sarj-text-lint"]

    assert [diagnostic.rule_id for diagnostic in report.diagnostics] == ["openapi-schema-module-path"]


def test_text_rules_accept_a_repeated_key(tmp_path: Path) -> None:
    path = tmp_path / "openapi.json"
    path.write_text('{"openapi": "3.1.0", "openapi": "3.1.0"}', encoding="utf-8")

    assert textlint.check_paths([str(path)], root=tmp_path) == []
