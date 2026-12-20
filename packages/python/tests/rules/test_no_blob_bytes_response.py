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
    "lines",
    [
        pytest.param(
            [
                "data = bucket.blob(key).download_as_bytes()",
                "return Response(content=data, media_type='application/pdf')",
            ],
            id="gcs-download",
        ),
        pytest.param(["data: bytes = await blob.download_as_text()", "return Response(data)"], id="annotated-await"),
        pytest.param(["return Response(Path(p).read_bytes(), media_type='image/png')"], id="read-bytes"),
        pytest.param(
            ["with open(p, 'rb') as f:", "    return Response(f.read(), media_type='application/zip')"], id="open-read"
        ),
        pytest.param(
            ["async with aiofiles.open(p, 'rb') as f:", "    return Response(await f.read())"], id="aiofiles-read"
        ),
        pytest.param(["return Response(open(p, 'rb').read(), media_type=kind)"], id="inline-open"),
        pytest.param(["return Response(container.download_blob(key).readall())"], id="azure-download"),
        pytest.param(
            ["obj = s3.get_object(Bucket=b, Key=key)", "return StreamingResponse(obj['Body'].iter_chunks())"],
            id="s3-get-object",
        ),
        pytest.param(
            ["buffer = io.BytesIO()", "s3.download_fileobj(b, key, buffer)", "return Response(buffer.getvalue())"],
            id="download-fileobj",
        ),
        pytest.param(["return FileResponse(path)"], id="file-response"),
        pytest.param(["return FileResponse(path, media_type='text/plain')"], id="file-response-text"),
        pytest.param(["return Response(Path(p).read_text(), media_type='text/plain')"], id="read-text"),
        pytest.param(
            [
                "if (data := bucket.blob(key).download_as_bytes()):",
                "    return Response(content=data, media_type='application/pdf')",
            ],
            id="walrus-download",
        ),
    ],
)
def test_reports_stored_bytes(lines: list[str]) -> None:
    body = "@router.get('/files/{key}')\nasync def f(key: str):\n" + "".join(f"    {line}\n" for line in lines)

    assert len(_check(body)) == 1


def test_reports_through_alias() -> None:
    header = "import fastapi.responses as r\nfrom fastapi import APIRouter\nrouter = APIRouter()\n"
    body = "@router.get('/x')\nasync def f(p):\n    return r.StreamingResponse(open(p, 'rb'), media_type='audio/wav')\n"

    assert _check(body, header=header) == [6]


def test_reports_starlette_and_from_import_alias() -> None:
    header = "from starlette.responses import Response as R\nfrom fastapi import APIRouter\nrouter = APIRouter()\n"
    body = "@router.get('/x')\nasync def f(p):\n    return R(Path(p).read_bytes(), media_type='application/pdf')\n"

    assert _check(body, header=header) == [6]


def test_reports_response_bound_to_a_name_before_return() -> None:
    body = (
        "@router.get('/x')\nasync def f(p):\n    response = Response(Path(p).read_bytes(), media_type='image/png')\n"
        "    return response\n"
    )

    assert _check(body) == [6]


def test_diagnostic_metadata() -> None:
    diagnostics = NoBlobBytesResponse().check(
        _PATH, _HEADER + "@router.get('/x')\nasync def f():\n    return FileResponse(p)\n"
    )

    assert diagnostics[0].severity is Severity.ERROR
    assert not diagnostics[0].fixes


@pytest.mark.parametrize(
    "body",
    [
        pytest.param("return Response(content=result.audio, media_type=result.content_type)", id="synthesized-audio"),
        pytest.param("return Response(content=synthesize(x), media_type='audio/wav')", id="synthesized-call"),
        pytest.param("return Response(content=resp.content, media_type='audio/wav')", id="relayed-response"),
        pytest.param("return Response(b'', media_type='application/pdf')", id="literal-bytes"),
        pytest.param("return StreamingResponse(chunks(), media_type='video/mp4')", id="generated-stream"),
        pytest.param("return Response(content=await image.read(), media_type=kind)", id="upload-read"),
        pytest.param("return Response(Path('static/logo.png').read_bytes(), media_type='image/png')", id="static"),
        pytest.param("data = x.download_as_bytes()\n    return Response(content=len(data))", id="derived-value"),
        pytest.param("return Response(status_code=204)", id="no-content"),
        pytest.param("return signed_url(x)", id="signed-url"),
        pytest.param("return Response(Path(x).read_bytes())  # sarj-noqa: SARJ694 -- tiny", id="suppressed"),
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
    "path",
    ["'static/index.html'", "'/app/favicon.ico'", "Path(__file__).parent / 'static' / 'logo.png'", "'dist/index.html'"],
)
def test_file_response_for_literal_static_path_is_accepted(path: str) -> None:
    assert not _check(f"@router.get('/x')\nasync def f():\n    return FileResponse({path})\n")


def test_file_response_for_a_computed_path_is_reported() -> None:
    assert _check("@router.get('/x')\nasync def f(p):\n    return FileResponse(p)\n")


def test_documented_examples() -> None:
    verify_native_rule(NoBlobBytesResponse, analyze)


def test_reports_anyio_open_file_read() -> None:
    header = "import anyio\nfrom fastapi import APIRouter, Response\nrouter = APIRouter()\n"
    body = "@router.get('/x')\nasync def f(p):\n    async with await anyio.open_file(p, 'rb') as handle:\n        return Response(await handle.read())\n"
    assert _check(body, header=header) == [7]
