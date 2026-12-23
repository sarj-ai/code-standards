from __future__ import annotations

import ast
from typing import TYPE_CHECKING, Final, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._api_contract import call_argument, route_functions
from sarj_python_lint.rules._ast_index import walk as walk_ast


if TYPE_CHECKING:
    from collections.abc import Collection, Iterator

    from sarj_python_lint._file_context import PythonFileContext


_RESPONSE_SOURCES: Final = frozenset({"fastapi", "fastapi.responses", "starlette.responses"})
_ANYIO_SOURCES: Final = frozenset({"anyio"})
_BYTE_RESPONSES: Final = frozenset({"Response", "StreamingResponse"})
_STORAGE_READS: Final = frozenset(
    {
        "download_as_bytes",
        "download_as_string",
        "download_as_text",
        "download_blob",
        "get_object",
        "read_bytes",
        "read_text",
    }
)
_STORAGE_FILLS: Final = frozenset({"download_fileobj", "download_to_file"})
_STATIC_NAMES: Final = frozenset({"index.html", "robots.txt"})
_MESSAGE = (
    "This route sends a stored file or object's bytes through the API process. Return a short-lived signed storage "
    "URL (or a redirect to one) so the client downloads straight from object storage."
)
_BAD = (
    "from fastapi import APIRouter, Response\n"
    "router = APIRouter()\n"
    "@router.get('/documents/{document_id}/content')\n"
    "async def content(document_id: str) -> Response:\n"
    "    data = bucket.blob(document_id).download_as_bytes()\n"
    "    return Response(content=data, media_type='application/pdf')\n"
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
        default_level=Severity.ERROR,
        summary="Routes do not return stored file or object bytes through `Response`, `StreamingResponse` or `FileResponse`.",
        rationale=(
            "Serving file bytes from a route holds a worker, its memory and the request timeout for the whole "
            "transfer, and the bytes cross the API process and the edge twice. Object storage serves downloads "
            "directly under a signed URL the server controls."
        ),
        remediation=(
            "Return a short-lived signed URL for a server-chosen object, or redirect to it, and let the client "
            "download from object storage."
        ),
        category=RuleCategory.PERFORMANCE,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Reports, inside a function that FastAPI registers as a route, a `FileResponse` whose path is not a "
                "literal static path (a favicon, `index.html`, `robots.txt` or a path through a `static` directory), "
                "and a `Response` or `StreamingResponse` whose content is read from storage in that function: a "
                "`download_as_bytes`, `download_as_string`, `download_as_text`, `download_blob`, `get_object`, "
                "`read_bytes` or `read_text` call, `.read()` on a handle from `open`, `io.open`, `aiofiles.open` or "
                "`anyio.open_file`, or a buffer filled by `download_fileobj` or `download_to_file`, directly or "
                "through a local name (including walrus bindings)."
            ),
            (
                "Bytes synthesized, converted or relayed from another service in the request are not reported, "
                "because no stored object exists to sign. Upload parameters are covered by "
                "`server-proxied-file-upload`."
            ),
            "Tests and generated files are excluded.",
        ),
        examples={
            "route-returns-stored-bytes": RuleExample(
                title="A route downloads a stored PDF and returns its bytes",
                outcome=ExampleOutcome.MATCH,
                files={"app/documents.py": _BAD},
                focus_path="app/documents.py",
                expected_count=1,
                public=True,
            ),
            "route-returns-signed-url": RuleExample(
                title="A route returns a signed download URL",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/documents.py": _GOOD},
                focus_path="app/documents.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        return [
            Diagnostic(context.path, node.lineno, node.col_offset + 1, self.code, _MESSAGE, severity=Severity.ERROR)
            for function, _routes in route_functions(context)
            for node in _blob_responses(function, context)
            if not context.suppressions.is_suppressed(node.lineno, self.code)
        ]


def _blob_responses(function: ast.AST, context: PythonFileContext) -> Iterator[ast.Call]:
    stored: set[str] = set()
    nodes = (node for node in walk_ast(function) if isinstance(node, (ast.stmt, ast.expr)))
    for node in sorted(nodes, key=lambda node: (node.lineno, node.col_offset)):
        if (name := _stored_binding(node, context, stored)) is not None:
            stored.add(name)
        elif isinstance(node, ast.Call) and _is_blob_response(node, context, stored):
            yield node


def _stored_binding(node: ast.AST, context: PythonFileContext, stored: Collection[str]) -> str | None:
    match node:
        case ast.With(items=items) | ast.AsyncWith(items=items):
            return next(
                (
                    item.optional_vars.id
                    for item in items
                    if isinstance(item.optional_vars, ast.Name) and _reads_storage(item.context_expr, context, stored)
                ),
                None,
            )
        case (
            ast.Assign(targets=[ast.Name(id=name)], value=source)
            | ast.AnnAssign(target=ast.Name(id=name), value=ast.expr() as source)
            | ast.NamedExpr(target=ast.Name(id=name), value=source)
        ) if _reads_storage(source, context, stored):
            return name
        case ast.Call(func=ast.Attribute(attr=method), args=[*_, ast.Name(id=name)]) if method in _STORAGE_FILLS:
            return name
        case _:
            return None


def _is_blob_response(call: ast.Call, context: PythonFileContext, stored: Collection[str]) -> bool:
    symbol = context.imports.resolved_symbol(call.func, sources=_RESPONSE_SOURCES)
    if symbol == "FileResponse":
        path = call_argument(call, 0, "path")
        return path is None or not _is_static_path(path)
    content = call_argument(call, 0, "content")
    return symbol in _BYTE_RESPONSES and content is not None and _reads_storage(content, context, stored)


def _reads_storage(node: ast.expr, context: PythonFileContext, stored: Collection[str]) -> bool:
    match node:
        case ast.Await(value=inner) | ast.Subscript(value=inner):
            return _reads_storage(inner, context, stored)
        case ast.Name(id=name):
            return name in stored
        case ast.Call(func=ast.Name(id="open") | ast.Attribute(attr="open", value=ast.Name(id="aiofiles" | "io"))):
            return not _is_static_path(node)
        case ast.Call(func=func) if context.imports.resolves(func, sources=_ANYIO_SOURCES, symbol="open_file"):
            return not _is_static_path(node)
        case ast.Call(func=ast.Attribute(attr=method)) if method in _STORAGE_READS:
            return not _is_static_path(node)
        case ast.Call(func=ast.Attribute(value=receiver)):
            return _reads_storage(receiver, context, stored)
        case _:
            return False


def _is_static_path(path: ast.expr) -> bool:
    for node in walk_ast(path):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            parts = node.value.lower().replace("\\", "/").split("/")
            if "static" in parts or parts[-1] in _STATIC_NAMES or parts[-1].startswith("favicon"):
                return True
    return False
