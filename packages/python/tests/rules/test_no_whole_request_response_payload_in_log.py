from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_whole_request_response_payload_in_log import NoWholeRequestResponsePayloadInLog


if TYPE_CHECKING:
    from sarj_python_lint.rule_base import Diagnostic, RuleExample


def _check(source: str) -> list[Diagnostic]:
    return NoWholeRequestResponsePayloadInLog().check(Path("service.py"), source)


_PUBLIC_EXAMPLES = NoWholeRequestResponsePayloadInLog.public_examples()


@pytest.mark.parametrize("example", tuple(_PUBLIC_EXAMPLES.values()), ids=tuple(_PUBLIC_EXAMPLES))
def test_public_documentation_examples_are_executable(example: RuleExample) -> None:
    assert (
        len(NoWholeRequestResponsePayloadInLog().check(Path(example.focus_path), example.focus_source))
        == example.expected_count
    )


@pytest.mark.parametrize(
    "source",
    [
        "logger.info('order', response_payload=payload)",
        "logger.info('request', request_body=data)",
        "logger.info('order', response_payload=response_payload.model_dump())",
        "logger.info('order', response_body=response.json())",
        "logger.info('order', response_body=exc.response.json())",
        "logger.info('order', response_body=await request.json())",
        "logger.info('order', response_body=response.content)",
        "logger.info(f'Request failed: {request_json}')",
        "logger.info(f'Response failed: {response_body}')",
        "logger.info('Response failed: %s' % response_body)",
        "logger.info('Response failed: {}'.format(response_body))",
        "logger.info('Response failed: ' + response_body)",
        "logger.info('order', extra={'response_body': body})",
        "logger.info('order', truncated_response_payload=truncated_response_payload)",
        "logger.info('order', not_sanitized_response_body=body)",
        "logger.info(response_body)",
        "logger.info('order', response_body=sorted(response_body.values()))",
        "logger.info('order', response_body=list(response_body))",
        "logger.info(request.model_dump_json())",
        "logger.info('order', response=response.model_dump_json(mode='json'))",
    ],
)
def test_reports_whole_request_response_payloads(source: str) -> None:
    [diagnostic] = _check(source)
    assert diagnostic.code == "SARJ436"
    assert diagnostic.severity is Severity.ERROR


@pytest.mark.parametrize(
    "source",
    [
        "logger.info(f'Input file: {input_json}')",
        "logger.info('health', response=response)",
        "logger.info('health', response=truncated_response)",
        "logger.info('health', payload_summary=summarize(payload))",
        "logger.info('health', response_body=sanitize(response))",
        "logger.info('health', response_body=response.model_dump(exclude={'token'}))",
        "logger.info('health', response_body=response.model_dump_json(include={'id'}))",
        "logger.info('health', request_id=request.id)",
        "logger.info('health', response_status=response.status_code)",
        "logger.info('health', success=response_json.get('success'))",
        "logger.info('health', request_id=request.payload['id'])",
        "logger.info('health', response_status=response.json()['status_code'])",
        "logger.info('health', count=response_body['count'])",
        "logger.info('module', json)",
        "logger.info('email', body=email.body)",
        "logger.info(f'Document: {document.body}')",
        "logger.info('event', payload=event.payload)",
        "logger.info('schema', schema_json=schema_json)",
        "logger.info('config', config_json=config_json)",
        "logger.info('refused', body=response.text[:LIMIT])",
        "logger.info('done', raw_response=response.text[:2000] + '...')",
        "body = response.text[1:500]\nlogger.info('refused', content=body)",
        "logger.info('done', response_body_keys=list(response_body.keys()))",
        "logger.info('done', response_body=response_body.keys())",
    ],
)
def test_allows_non_payload_objects_and_derived_metadata(source: str) -> None:
    assert _check(source) == []


def test_non_logger_receiver_and_malformed_source_are_ignored() -> None:
    assert _check("client.info('order', payload=payload)") == []
    assert _check("logger.info(") == []


def test_nested_logging_call_keeps_local_alias_analysis() -> None:
    source = (
        "def handle():\n"
        "    body = response.text\n"
        "    client.info('metadata', response_status=response.status_code)\n"
        "    send(logger.error('provider failed', response_body=body))\n"
    )

    assert [(finding.line, finding.code) for finding in _check(source)] == [(2, "SARJ436")]


def test_secret_named_payload_is_owned_by_secret_rule() -> None:
    assert _check("logger.info(f'{secret_response_body}')") == []


@pytest.mark.parametrize(
    "selection", ["[:]", "[-500:]", "[::2]", "[key]", "['details']", "['password']", "['not_sanitized']"]
)
def test_unproven_or_whole_payload_selections_still_require_review(selection: str) -> None:
    [finding] = _check(f"logger.info(request.payload{selection})")
    assert finding.severity is Severity.ERROR


@pytest.mark.parametrize(
    "source",
    [
        "body = response.text\nlogger.error('provider failed', content=body)",
        "body = response.json()\nalias = body\nlogger.error('provider failed', alias)",
        "fields = {'response_body': response.text}\nlogger.error('provider failed', extra=fields)",
        "fields = {'request_body': request.body}\nlogger.error('provider failed', **fields)",
        "event = {'response_body': response.text}\nlogger.error(event)",
    ],
    ids=["keyword-alias", "alias-chain", "extra-map", "expanded-map", "whole-event-map"],
)
def test_reports_stable_local_payload_aliases(source: str) -> None:
    [diagnostic] = _check(source)
    assert diagnostic.code == "SARJ436"
    assert diagnostic.severity is Severity.ERROR


@pytest.mark.parametrize(
    "source",
    [
        "body = response.text\nbody = 'safe'\nlogger.info('provider', content=body)",
        "fields = {'response_body': response.text}\nfields.clear()\nlogger.info('provider', extra=fields)",
        "fields = {'response_body': response.text}\nfields['response_body'] = 'safe'\nlogger.info('provider', **fields)",
        "if enabled:\n    body = response.text\nlogger.info('provider', content=body)",
        "body = response.text\nif enabled:\n    logger.info('provider', content=body)",
        "body = sanitize(response.text)\nlogger.info('provider', content=body)",
        "logger.info('provider', extra=dynamic_fields)",
        "fields = {'secret_response_body': secret}\nlogger.info(fields)",
    ],
    ids=[
        "rebound",
        "method-mutation",
        "item-mutation",
        "conditional-definition",
        "nested-consumer",
        "sanitized-alias",
        "dynamic-map",
        "secret-precedence",
    ],
)
def test_alias_analysis_abstains_when_provenance_is_not_stable(source: str) -> None:
    assert _check(source) == []


def test_reports_one_diagnostic_when_a_payload_alias_is_repeated_in_one_sink() -> None:
    diagnostics = _check(
        "body = response.text\nlogger.error('provider failed', response_body=body, extra={'body': body})"
    )
    assert len(diagnostics) == 1


@pytest.mark.parametrize(
    "source",
    [
        "def handle():\n    body = response.text\n    logger.info(body)\n",
        "if ready:\n    pass\nelse:\n    body = response.text\n    logger.info(body)\n",
        "try:\n    receive()\nexcept ProviderError:\n    body = response.text\n    logger.info(body)\n",
        "try:\n    receive()\nfinally:\n    body = response.text\n    logger.info(body)\n",
        "for item in items:\n    pass\nelse:\n    body = response.text\n    logger.info(body)\n",
        "class Event:\n    body = response.text\n    logger.info(body)\n",
        "match status:\n    case 500:\n        body = response.text\n        logger.info(body)\n",
        "body = response.text\ndef handle(value=logger.info(body)):\n    pass\n",
    ],
    ids=["function", "else", "except", "finally", "loop-else", "class", "match", "default-value"],
)
def test_stable_payload_aliases_are_resolved_in_each_statement_suite(source: str) -> None:
    [diagnostic] = _check(source)
    assert diagnostic.code == "SARJ436"


def test_logging_calls_in_distinct_suites_keep_their_own_aliases() -> None:
    diagnostics = _check(
        "def handle():\n"
        "    first = response.text\n"
        "    logger.info(first)\n"
        "    if ready:\n"
        "        second = request.body\n"
        "        logger.info(second)\n"
    )

    assert [(finding.line, finding.code) for finding in diagnostics] == [(2, "SARJ436"), (5, "SARJ436")]


def _route(
    parameter: str, body: str, *, imports: str = "from fastapi import APIRouter, Body, Depends, Path, Query\n"
) -> str:
    return (
        "from typing import Annotated\n"
        f"{imports}"
        "router = APIRouter()\n"
        "@router.post('/calls')\n"
        f"async def create_call({parameter}):\n"
        f"    {body}\n"
    )


_BODY = "call_input: Annotated[CallInput, Body()]"


@pytest.mark.parametrize(
    ("parameter", "body"),
    [
        (_BODY, "logger.info(call_input)"),
        (_BODY, "logger.info(call_input.model_dump_json())"),
        (_BODY, "logger.info('call', call=call_input.model_dump(mode='json'))"),
        (_BODY, "logger.info(f'call {call_input}')"),
        (_BODY, "logger.info('call {}'.format(call_input))"),
        (_BODY, "logger.info('call', extra={'call': call_input})"),
        (_BODY, "payload = call_input\n    logger.info('call', payload=payload)"),
        ("call_input: CallInput = Body()", "logger.info(call_input.model_dump_json())"),
        ("call_input: Annotated[CallInput, Body(embed=True)]", "logger.info(call_input.dict())"),
    ],
    ids=["bare", "dump-json", "dump-keyword", "f-string", "format", "extra-map", "alias", "default-marker", "embed"],
)
def test_reports_whole_route_body_parameters(parameter: str, body: str) -> None:
    [diagnostic] = _check(_route(parameter, body))
    assert (diagnostic.line, diagnostic.code) == (6, "SARJ436")


def test_body_parameter_with_payload_name_reports_once() -> None:
    source = _route("request_body: Annotated[CallInput, Body()]", "logger.info(request_body.model_dump_json())")
    assert len(_check(source)) == 1


@pytest.mark.parametrize(
    "source",
    [
        _route(_BODY, "logger.info('call', scenario_id=call_input.scenario.id)"),
        _route(_BODY, "logger.info('call', language=call_input.language)"),
        _route(_BODY, "logger.info('call', metadata_count=len(call_input.metadata))"),
        _route(_BODY, "logger.info(call_input.model_dump_json(include={'id'}))"),
        _route(_BODY, "logger.info(call_input.model_dump(exclude={'metadata'}))"),
        _route(_BODY, "if redact:\n        call_input = summarize(call_input)\n    logger.info(call_input)"),
        _route("call_input: CallInput", "logger.info(call_input.model_dump_json())"),
        _route("call_id: Annotated[str, Path()]", "logger.info(call_id)"),
        _route("call_input: Annotated[str, Query()]", "logger.info(call_input)"),
        _route("call_input: Annotated[CallInput, Depends(load)]", "logger.info(call_input)"),
        _route(_BODY, "logger.info(call_input)", imports="from fastapi import APIRouter\nBody = object\n"),
        (
            "from typing import Annotated\nfrom fastapi import Body\n@traced\n"
            "def create_call(call_input: Annotated[CallInput, Body()]):\n    logger.info(call_input)\n"
        ),
        _route(_BODY, "def nested(call_input):\n        logger.info(call_input)"),
    ],
    ids=[
        "scalar-attribute",
        "enum-attribute",
        "count",
        "include",
        "exclude",
        "rebound",
        "inferred-body-boundary",
        "path",
        "query",
        "dependency",
        "local-body",
        "non-route",
        "nested-shadow",
    ],
)
def test_allows_route_body_metadata_and_non_body_parameters(source: str) -> None:
    assert _check(source) == []
