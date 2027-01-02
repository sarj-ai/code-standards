import json
from pathlib import Path
from typing import Annotated

from pydantic import StringConstraints, create_model
from pydantic.json_schema import models_json_schema
import pytest
from sarj_rule_contracts.examples import verify_examples

from sarj_standards.libs.linting import textlint
from sarj_standards.libs.linting.text_rules.openapi_private_schema_name import OpenapiPrivateSchemaName
from sarj_standards.libs.repository.rule_examples import selected
from sarj_standards.libs.rules import RuleSelector


_PATH = Path("openapi.json")

type _Reason = Annotated[str, StringConstraints(min_length=1)]


@pytest.fixture
def rule() -> OpenapiPrivateSchemaName:
    return OpenapiPrivateSchemaName()


def _document(*schemas: str) -> str:
    components = {"schemas": {schema: {"type": "string"} for schema in schemas}}
    return json.dumps({"openapi": "3.1.0", "components": components}, indent=2)


def test_documented_examples() -> None:
    selected_rule = selected(RuleSelector.parse("text:openapi-private-schema-name"))
    verify_examples(selected_rule.spec.examples, selected_rule.analyze, expected_code=selected_rule.spec.code)


def test_reads_names_that_pydantic_generates(rule: OpenapiPrivateSchemaName) -> None:
    refund = create_model("_Refund", reason=(_Reason, ...))
    request = create_model("RefundRequest", refund=(refund, ...))
    _, schema = models_json_schema([(request, "validation")], ref_template="#/components/schemas/{model}")

    findings = rule.check(_PATH, json.dumps({"openapi": "3.1.0", "components": {"schemas": schema["$defs"]}}))

    assert sorted(finding.message.split("`")[1] for finding in findings) == ["_Reason", "_Refund"]


def test_reports_input_and_output_once_at_the_first_schema(rule: OpenapiPrivateSchemaName) -> None:
    source = _document("Order", "_Refund-Input", "_Refund-Output", "__Hold")

    findings = rule.check(_PATH, source)

    lines = source.splitlines()
    assert [lines[finding.line - 1].split('"')[1] for finding in findings] == ["_Refund-Input", "__Hold"]
    assert "Rename the class or `type` alias to `Refund`" in findings[0].message


def test_reports_a_generic_class_once_under_its_own_name(rule: OpenapiPrivateSchemaName) -> None:
    [finding] = rule.check(_PATH, _document("_Page_Refund_", "_Page_int_", "_Page__Hold_"))

    assert "`_Page`. Rename the class or `type` alias to `Page`" in finding.message


@pytest.mark.parametrize("taken", ["Verdict", "Verdict-Input", "Verdict-Output"])
def test_asks_for_another_name_when_the_public_one_is_taken(taken: str, rule: OpenapiPrivateSchemaName) -> None:
    [finding] = rule.check(_PATH, _document(taken, "_Verdict"))

    assert "`Verdict` is already another schema" in finding.message


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(_document("Refund", "Refund-Input", "Refund_"), id="public-names"),
        pytest.param(_document("Page__Refund_", "shop__orders___Status"), id="private-part-in-longer-name"),
        pytest.param(_document("_shared__a__Status", "_shared__b__Status"), id="private-package-in-module-path"),
        pytest.param(_document("_", "_1"), id="no-name-after-underscore"),
        pytest.param(
            '{"openapi": "3.1.0", "components": {"schemas": {"Refund": {"properties": {"_id": {}}}}}}', id="property"
        ),
        pytest.param('{"openapi": "3.1.0", "components": {"parameters": {"_Page": {}}}}', id="other-component"),
        pytest.param('{"swagger": "2.0", "components": {"schemas": {"_Refund": {}}}}', id="swagger-2"),
        pytest.param('["_Refund"]', id="not-an-object"),
        pytest.param('{"openapi": "3.1.0", "_Refund"', id="invalid-json"),
    ],
)
def test_accepts_other_names_and_documents(source: str, rule: OpenapiPrivateSchemaName) -> None:
    assert rule.check(_PATH, source) == []


def test_reads_only_openapi_json_files(tmp_path: Path) -> None:
    paths = [tmp_path / "dashboard.openapi.json", tmp_path / "schema.json"]
    for path in paths:
        path.write_text(_document("_Refund"), encoding="utf-8")

    findings = textlint.check_paths([str(path) for path in paths], root=tmp_path)

    assert [(finding.path.name, finding.code) for finding in findings] == [("dashboard.openapi.json", "SARJ360")]
