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
from sarj_python_lint.rules._api_contract import route_functions


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


_RESPONSE_SOURCES: Final = frozenset({"fastapi", "fastapi.responses", "starlette.responses"})
_BYTE_RESPONSES: Final = frozenset({"Response", "StreamingResponse"})
_MEDIA_TYPE_POSITION: Final = 4
_BLOB_NAME: Final = re.compile(r"audio|image|video|pdf|blob|binary|bytes|attachment|recording", re.IGNORECASE)
_TEXT_TYPES: Final = frozenset(
    {"application/json", "application/x-ndjson", "application/xml", "application/javascript"}
)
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
                "not text, JSON, NDJSON or XML (for example application/pdf, application/octet-stream, image, audio "
                "or video types), when it is created inside a function that FastAPI registers as a route."
            ),
            (
                "A media type held in a variable is reported only when the content expression names audio, image, "
                "video, pdf, blob, binary, bytes, attachment or recording. Responses with no media type are not "
                "reported. Upload parameters are covered by `server-proxied-file-upload`."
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
        return True
    if symbol not in _BYTE_RESPONSES:
        return False
    media_type = next((keyword.value for keyword in call.keywords if keyword.arg == "media_type"), None)
    if media_type is None and len(call.args) >= _MEDIA_TYPE_POSITION:
        media_type = call.args[_MEDIA_TYPE_POSITION - 1]
    if isinstance(media_type, ast.Constant) and isinstance(media_type.value, str):
        value = media_type.value.split(";", maxsplit=1)[0].strip().lower()
        return not (value.startswith("text/") or value in _TEXT_TYPES or value.endswith(("+json", "+xml")))
    if media_type is None:
        return False
    content = next((keyword.value for keyword in call.keywords if keyword.arg == "content"), None)
    content = content if content is not None else (call.args[0] if call.args else None)
    return content is not None and _BLOB_NAME.search(ast.unparse(content)) is not None
