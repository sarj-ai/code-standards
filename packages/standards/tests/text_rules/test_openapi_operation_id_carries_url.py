import json
from pathlib import Path
from typing import NamedTuple

import pytest
from sarj_rule_contracts.examples import verify_examples

from sarj_standards.libs.linting.text_rules.openapi_operation_id_carries_url import OpenapiOperationIdCarriesUrl
from sarj_standards.libs.repository.rule_examples import selected
from sarj_standards.libs.rules import RuleSelector


_PATH = Path("openapi.json")


@pytest.fixture
def rule() -> OpenapiOperationIdCarriesUrl:
    return OpenapiOperationIdCarriesUrl()


class _Operation(NamedTuple):
    method: str
    url: str
    operation_id: str | None


def _document(*operations: _Operation) -> str:
    paths: dict[str, dict[str, dict[str, str]]] = {}
    for method, url, operation_id in operations:
        operation = {"summary": "Read"} if operation_id is None else {"operationId": operation_id}
        paths.setdefault(url, {})[method] = operation
    return json.dumps({"openapi": "3.1.0", "paths": paths}, indent=2)


def test_documented_examples() -> None:
    selected_rule = selected(RuleSelector.parse("text:openapi-operation-id-carries-url"))
    verify_examples(selected_rule.spec.examples, selected_rule.analyze, expected_code=selected_rule.spec.code)


@pytest.mark.parametrize(
    ("method", "url", "operation_id"),
    [
        pytest.param("get", "/", "root__get", id="root"),
        pytest.param("post", "/v1/orders", "create_order_v1_orders_post", id="plain-path"),
        pytest.param("delete", "/orders/{order_id}/", "drop_orders__order_id___delete", id="parameter-and-final-slash"),
        pytest.param("get", "/speech-api/run.json", "run_speech_api_run_json_get", id="punctuation"),
    ],
)
def test_reports_the_default_operation_id(
    method: str, url: str, operation_id: str, rule: OpenapiOperationIdCarriesUrl
) -> None:
    source = _document(
        _Operation("get", "/health", "health_health_get"),
        _Operation("get", "/ready", "ready"),
        _Operation(method, url, operation_id),
    )

    [finding] = rule.check(_PATH, source)

    assert "health_health_get" in source.splitlines()[finding.line - 1]


def test_reports_a_file_once(rule: OpenapiOperationIdCarriesUrl) -> None:
    source = _document(
        _Operation("get", "/orders", "list_orders_orders_get"),
        _Operation("post", "/orders", "create_order_orders_post"),
    )

    assert len(rule.check(_PATH, source)) == 1


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(_document(_Operation("get", "/orders/{order_id}", "getOrder")), id="camel-case"),
        pytest.param(_document(_Operation("get", "/v1/orders", "list_orders_get")), id="part-of-the-path"),
        pytest.param(_document(_Operation("post", "/orders", "list_orders_get")), id="another-method"),
        pytest.param(_document(_Operation("get", "/orders", "_orders_get")), id="no-handler-name"),
        pytest.param(
            _document(_Operation("get", "/status", "check_status_get"), _Operation("get", "/orders", "list_orders")),
            id="few-handwritten",
        ),
        pytest.param(_document(_Operation("get", "/orders", None)), id="no-operation-id"),
        pytest.param(
            '{"openapi": "3.1.0", "paths": {"/a": {"parameters": [{"name": "operationId"}]}}}', id="parameters"
        ),
        pytest.param('{"swagger": "2.0", "paths": {"/a": {"get": {"operationId": "x_a_get"}}}}', id="swagger-2"),
        pytest.param('{"openapi": "3.1.0", "paths": {"/a": {"get": {"operationId": "x_a_get"}}}', id="invalid-json"),
    ],
)
def test_accepts_other_operation_ids(source: str, rule: OpenapiOperationIdCarriesUrl) -> None:
    assert rule.check(_PATH, source) == []


def test_reads_past_a_path_extension(rule: OpenapiOperationIdCarriesUrl) -> None:
    source = '{"openapi": "3.1.0", "paths": {"x-note": "a", "/a": {"get": {"operationId": "x_a_get"}}}}'

    assert len(rule.check(_PATH, source)) == 1


def test_ignores_other_json_files(rule: OpenapiOperationIdCarriesUrl) -> None:
    assert rule.check(Path("schema.json"), _document(_Operation("get", "/orders", "list_orders_orders_get"))) == []
