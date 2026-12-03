from __future__ import annotations

from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_blob_bytes_response import NoBlobBytesResponse


_PATH = Path("app/documents.py")
_HEADER = (
    "from fastapi import APIRouter, Response\n"
    "from fastapi.responses import FileResponse, StreamingResponse\n"
    "router = APIRouter()\n"
)


def _check(body: str, path: Path = _PATH, header: str = _HEADER) -> list[int]:
    return [issue.line for issue in NoBlobBytesResponse().check(path, header + body)]


@pytest.mark.parametrize(
    "expression",
    [
        pytest.param("Response(content=data, media_type='application/pdf')", id="pdf"),
        pytest.param("Response(data, media_type='application/octet-stream')", id="octet-stream"),
        pytest.param("Response(data, 200, None, 'image/png')", id="positional-media-type"),
        pytest.param("StreamingResponse(chunks(), media_type='audio/mpeg')", id="streaming-audio"),
        pytest.param("StreamingResponse(chunks(), media_type='video/mp4')", id="streaming-video"),
        pytest.param("StreamingResponse(chunks(), media_type='application/zip')", id="zip"),
        pytest.param("StreamingResponse(chunks(), media_type='Application/PDF; charset=x')", id="case-and-parameters"),
        pytest.param("FileResponse(path)", id="file-response"),
        pytest.param("FileResponse(path, media_type='text/plain')", id="file-response-text"),
    ],
)
def test_reports_blob_responses(expression: str) -> None:
    body = f"@router.get('/documents/{{id}}/content')\nasync def f(id: str):\n    data = b''\n    return {expression}\n"

    assert _check(body) == [7]


@pytest.mark.parametrize(
    "expression",
    [
        pytest.param("Response(content=result.audio, media_type=result.content_type)", id="audio-attribute"),
        pytest.param("Response(result.pdf_bytes, media_type=kind)", id="positional-bytes-name"),
        pytest.param("StreamingResponse(recording_chunks(), media_type=kind)", id="streaming-recording"),
    ],
)
def test_reports_blob_named_content_with_unknown_media_type(expression: str) -> None:
    assert _check(f"@router.get('/x')\nasync def f(result, kind):\n    return {expression}\n") == [6]


def test_reports_through_alias_and_decorator_free_nested_helper_in_route() -> None:
    header = "import fastapi.responses as r\nfrom fastapi import APIRouter\nrouter = APIRouter()\n"
    body = "@router.get('/x')\nasync def f():\n    return r.StreamingResponse(g(), media_type='audio/wav')\n"

    assert _check(body, header=header) == [6]


def test_reports_starlette_and_from_import_alias() -> None:
    header = "from starlette.responses import Response as R\nfrom fastapi import APIRouter\nrouter = APIRouter()\n"
    body = "@router.get('/x')\nasync def f():\n    return R(b'', media_type='application/pdf')\n"

    assert _check(body, header=header) == [6]


def test_reports_response_bound_to_a_name_before_return() -> None:
    body = "@router.get('/x')\nasync def f():\n    response = Response(b'', media_type='application/pdf')\n    return response\n"

    assert _check(body) == [6]


def test_diagnostic_metadata() -> None:
    diagnostics = NoBlobBytesResponse().check(
        _PATH, _HEADER + "@router.get('/x')\nasync def f():\n    return FileResponse(p)\n"
    )

    assert diagnostics[0].severity is Severity.WARNING
    assert not diagnostics[0].fixes


@pytest.mark.parametrize(
    "body",
    [
        pytest.param("return Response(content=x, media_type='application/json')", id="json"),
        pytest.param("return Response(content=x, media_type='application/problem+json')", id="plus-json"),
        pytest.param("return StreamingResponse(g(), media_type='text/event-stream')", id="event-stream"),
        pytest.param("return StreamingResponse(g(), media_type='application/x-ndjson')", id="ndjson"),
        pytest.param("return Response(content=x, media_type='text/csv')", id="text-csv"),
        pytest.param("return Response(content=x, media_type='application/xml')", id="xml"),
        pytest.param("return Response(content=x, media_type=kind)", id="variable-media-type"),
        pytest.param("return Response(content=metrics(), media_type=kind)", id="variable-media-type-text-content"),
        pytest.param("return Response(status_code=204)", id="no-content"),
        pytest.param("return StreamingResponse(g())", id="no-media-type"),
        pytest.param("return signed_url(x)", id="signed-url"),
        pytest.param(
            "return Response(b'', media_type='application/pdf')  # sarj-noqa: SARJ694 -- tiny", id="suppressed"
        ),
    ],
)
def test_near_misses(body: str) -> None:
    assert not _check(f"@router.get('/x')\nasync def f(x):\n    {body}\n")


def test_helper_outside_a_route_is_not_checked() -> None:
    assert not _check("def build(x):\n    return FileResponse(x)\n")


@pytest.mark.parametrize(("path", "prefix"), [("tests/test_documents.py", ""), ("app/documents.py", "# @generated\n")])
def test_file_exclusions(path: str, prefix: str) -> None:
    body = "@router.get('/x')\nasync def f(p):\n    return FileResponse(p)\n"

    assert not _check(body, Path(path), prefix + _HEADER)


@pytest.mark.parametrize(
    "expression",
    [
        pytest.param("StreamingResponse(stream_events(recording_id), media_type=kind)", id="argument-names-blob"),
        pytest.param("Response(content=json_bytes, media_type=kind)", id="json-bytes"),
        pytest.param("Response(content=dumps(image_urls), media_type=kind)", id="image-urls"),
        pytest.param("Response(content=subimages_count, media_type=kind)", id="substring-only"),
    ],
)
def test_blob_word_must_be_the_content_terminal_on_word_boundaries(expression: str) -> None:
    assert not _check(f"@router.get('/x')\nasync def f(x):\n    return {expression}\n")


@pytest.mark.parametrize(
    "expression",
    [
        pytest.param("Response(content=audio_bytes, media_type=kind)", id="snake"),
        pytest.param("Response(content=self.recordingData, media_type=kind)", id="camel-attribute"),
        pytest.param("Response(content=await image.read(), media_type=kind)", id="read-receiver"),
    ],
)
def test_blob_named_terminal_is_reported(expression: str) -> None:
    assert _check(f"@router.get('/x')\nasync def f(x):\n    return {expression}\n")


@pytest.mark.parametrize(
    "media_type",
    [
        "application/yaml",
        "application/x-yaml",
        "application/jsonl",
        "application/json-seq",
        "application/sdp",
        "application/openmetrics-text; version=1.0.0",
        "application/x-www-form-urlencoded",
        "text/csv",
        "text/event-stream",
        "application/vnd.api+json",
    ],
)
def test_text_like_media_types_are_accepted(media_type: str) -> None:
    assert not _check(f"@router.get('/x')\nasync def f(x):\n    return Response(x, media_type='{media_type}')\n")


@pytest.mark.parametrize(
    "path",
    ["'static/index.html'", "'/app/favicon.ico'", "Path(__file__).parent / 'static' / 'logo.png'", "'dist/index.html'"],
)
def test_file_response_for_literal_static_path_is_accepted(path: str) -> None:
    assert not _check(f"@router.get('/x')\nasync def f():\n    return FileResponse({path})\n")


def test_file_response_for_a_computed_path_is_reported() -> None:
    assert _check("@router.get('/x')\nasync def f(p):\n    return FileResponse(p)\n")


def test_documented_examples() -> None:
    verify_native_rule(NoBlobBytesResponse, analyze)
