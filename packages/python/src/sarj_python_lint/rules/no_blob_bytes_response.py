from __future__ import annotations

import ast
from pathlib import PurePosixPath
import re
from typing import TYPE_CHECKING, Final, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleFile,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._api_contract import call_argument, route_functions


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


_RESPONSE_SOURCES: Final = frozenset({"fastapi", "fastapi.responses", "starlette.responses"})
_BYTE_RESPONSES: Final = frozenset({"Response", "StreamingResponse"})
_MEDIA_TYPE_POSITION: Final = 4
_BLOB_WORDS: Final = frozenset(
    {"audio", "image", "images", "video", "videos", "pdf", "blob", "blobs", "binary", "attachment", "recording"}
)
_TEXT_WORDS: Final = frozenset(
    {"json", "text", "csv", "html", "xml", "yaml", "url", "urls", "id", "ids", "name", "names", "path", "paths", "meta"}
)
_READ_METHODS: Final = frozenset({"read", "getvalue", "getbuffer", "tobytes"})
_WORD_BOUNDARY: Final = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_TEXT_TYPES: Final = frozenset(
    {
        "application/json",
        "application/jsonl",
        "application/json-seq",
        "application/x-ndjson",
        "application/x-jsonlines",
        "application/xml",
        "application/javascript",
        "application/yaml",
        "application/x-yaml",
        "application/sdp",
        "application/openmetrics-text",
        "application/x-www-form-urlencoded",
    }
)
_TEXT_SUFFIXES: Final = ("+json", "+xml", "+yaml")
_STATIC_NAMES: Final = frozenset({"index.html", "robots.txt"})
_MESSAGE = (
    "This route sends file or blob bytes through the API process. Return a short-lived signed storage URL (or a "
    "redirect to one) so the client downloads straight from object storage."
)
_BAD = (
    "from fastapi import APIRouter, Response\n"
    "router = APIRouter()\n"
    "@router.get('/documents/{document_id}/content')\n"
    "async def content(document_id: str) -> Response:\n"
    "    return Response(content=b'', media_type='application/pdf')\n"
)
_GOOD = (
    "from fastapi import APIRouter\n"
    "router = APIRouter()\n"
    "@router.get('/documents/{document_id}/download-url')\n"
    "async def download_url(document_id: str) -> SignedUrl: ...\n"
)


@final
class NoBlobBytesResponse(Rule):
    id = "no-blob-bytes-response"
    code = "SARJ694"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Routes do not return blob bytes through `Response`, `StreamingResponse` or `FileResponse`.",
        rationale=(
            "Serving file bytes from a route holds a worker, its memory and the request timeout for the whole "
            "transfer, and the bytes cross the API process and the edge twice. Object storage serves downloads "
            "directly under a signed URL the server controls."
        ),
        remediation=(
            "Return a short-lived signed URL for a server-chosen object, or redirect to it, and let the client "
            "download from object storage. Keep a reasoned suppression for a small generated payload that has no "
            "stored object."
        ),
        category=RuleCategory.PERFORMANCE,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Reports `FileResponse`, and `Response` or `StreamingResponse` with a literal `media_type` that is "
                "not text-like (for example application/pdf, application/octet-stream, image, audio or video "
                "types), when it is created inside a function that FastAPI registers as a route. Text-like types are "
                "`text/*`, JSON, JSON Lines, JSON Seq, NDJSON, XML, YAML, CSV, SDP, OpenMetrics, form-urlencoded, "
                "event-stream and `+json`, `+xml` or `+yaml` suffixes. A `FileResponse` for a literal static path "
                "(a favicon, `index.html`, `robots.txt` or a path through a `static` directory) is not reported."
            ),
            (
                "A media type held in a variable is reported only when the content argument's own terminal name "
                "(a variable, attribute, call or `.read()` receiver) has a word that is audio, image, video, pdf, "
                "blob, binary, attachment or recording, and no text-like word such as json, text, csv or url. "
                "Words are split on underscores and camel case, so `image_urls` and `json_bytes` are not reported. "
                "Responses with no media type are not reported. Upload parameters are covered by `server-proxied-file-upload`."
            ),
            "Tests and generated files are excluded.",
        ),
        examples=(
            RuleExample(
                example_id="route-returns-bytes",
                title="A route returns a PDF through the API",
                outcome=ExampleOutcome.MATCH,
                files=(ExampleFile.python("app/documents.py", _BAD),),
                focus_path=PurePosixPath("app/documents.py"),
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="route-returns-signed-url",
                title="A route returns a signed download URL",
                outcome=ExampleOutcome.NO_MATCH,
                files=(ExampleFile.python("app/documents.py", _GOOD),),
                focus_path=PurePosixPath("app/documents.py"),
                expected_count=0,
                public=True,
            ),
        ),
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        return [
            Diagnostic(context.path, node.lineno, node.col_offset + 1, self.code, _MESSAGE, severity=Severity.WARNING)
            for function, _routes in route_functions(context)
            for node in ast.walk(function)
            if isinstance(node, ast.Call)
            and _is_blob_response(node, context)
            and not context.suppressions.is_suppressed(node.lineno, self.code)
        ]


def _is_blob_response(call: ast.Call, context: PythonFileContext) -> bool:
    symbol = context.imports.resolved_symbol(call.func, sources=_RESPONSE_SOURCES)
    if symbol == "FileResponse":
        path = call_argument(call, 0, "path")
        return path is None or not _is_static_path(path)
    if symbol not in _BYTE_RESPONSES:
        return False
    media_type = next((keyword.value for keyword in call.keywords if keyword.arg == "media_type"), None)
    if media_type is None and len(call.args) >= _MEDIA_TYPE_POSITION:
        media_type = call.args[_MEDIA_TYPE_POSITION - 1]
    if isinstance(media_type, ast.Constant) and isinstance(media_type.value, str):
        return not _is_text_type(media_type.value)
    if media_type is None:
        return False
    content = call_argument(call, 0, "content")
    return content is not None and _names_blob(_terminal_name(content))


def _is_text_type(media_type: str) -> bool:
    value = media_type.split(";", maxsplit=1)[0].strip().lower()
    return value.startswith("text/") or value in _TEXT_TYPES or value.endswith(_TEXT_SUFFIXES)


def _is_static_path(path: ast.expr) -> bool:
    for node in ast.walk(path):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            parts = node.value.lower().replace("\\", "/").split("/")
            if "static" in parts or parts[-1] in _STATIC_NAMES or parts[-1].startswith("favicon"):
                return True
    return False


def _terminal_name(node: ast.expr) -> str | None:
    match node:
        case ast.Await(value=inner):
            return _terminal_name(inner)
        case ast.Name(id=name):
            return name
        case ast.Attribute(attr=name):
            return name
        case ast.Call(func=ast.Attribute(value=receiver, attr=method)) if method in _READ_METHODS:
            return _terminal_name(receiver)
        case ast.Call(func=func):
            return _terminal_name(func)
        case _:
            return None


def _names_blob(name: str | None) -> bool:
    if name is None:
        return False
    words = set(_WORD_BOUNDARY.sub("_", name).lower().split("_"))
    return not words.isdisjoint(_BLOB_WORDS) and words.isdisjoint(_TEXT_WORDS)
