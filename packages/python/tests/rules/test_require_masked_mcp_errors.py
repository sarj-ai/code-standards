from pathlib import Path

import pytest

from sarj_python_lint.__main__ import analyze


_RULE = "require-masked-mcp-errors"
_TOOL = "@mcp.tool\ndef orders():\n    return load()\n\n\n"


def _server(options: str = "", *, body: str = _TOOL, serve: str = "app = mcp.http_app()") -> str:
    return f'from fastmcp import FastMCP\n\n\nmcp = FastMCP("Orders"{options})\n\n\n{body}{serve}\n'


_REPORTED = {
    "decorated-tool": _server(),
    "configured-tool": _server(body='@mcp.tool(name="orders")\ndef orders():\n    return load()\n\n\n'),
    "resource": _server(body='@mcp.resource("orders://all")\ndef orders():\n    return load()\n\n\n'),
    "registered-tool": _server(body="mcp.tool(load)\n"),
    "added-tool": _server(body="mcp.add_tool(load)\n"),
    "run-http": _server(serve='mcp.run(transport="http", port=8000)'),
    "run-http-positional": _server(serve='mcp.run("streamable-http")'),
    "run-in-main": _server(serve='def main():\n    mcp.run(transport="sse")'),
    "module-import": _server()
    .replace("from fastmcp import FastMCP", "import fastmcp")
    .replace("= Fast", "= fastmcp.Fast"),
    "renamed-import": _server()
    .replace("import FastMCP", "import FastMCP as Server")
    .replace("= FastMCP(", "= Server("),
    "from-fastapi": _server(body="").replace('FastMCP("Orders")', "FastMCP.from_fastapi(app=api)"),
    "from-fastapi-unnamed": "from fastmcp import FastMCP\n\napp = FastMCP.from_fastapi(api).http_app()\n",
}
_SILENT = {
    "masked": _server(", mask_error_details=True"),
    "configured-mask": _server(", mask_error_details=settings.mask"),
    "unpacked-options": _server(", **options"),
    "stdio": _server(serve="mcp.run()"),
    "explicit-stdio": _server(serve='mcp.run(transport="stdio")'),
    "chosen-transport": _server(serve="mcp.run(transport=transport)"),
    "not-served-here": _server(serve=""),
    "provider-only": _server(", providers=[provider]", body=""),
    "masked-from-fastapi": _server(body="").replace(
        'FastMCP("Orders")', "FastMCP.from_fastapi(api, mask_error_details=True)"
    ),
    "from-openapi": _server(body="").replace('FastMCP("Orders")', "FastMCP.from_openapi(spec, client=client)"),
    "global-setting": "import fastmcp\n\nfastmcp.settings.mask_error_details = True\n" + _server(),
    "official-sdk": _server().replace("from fastmcp", "from mcp.server.fastmcp"),
    "other-object": _server(", providers=[provider]", body="@registry.tool\ndef orders():\n    return load()\n\n\n"),
}


@pytest.mark.parametrize("source", _REPORTED.values(), ids=_REPORTED.keys())
def test_reports_http_servers_that_send_exception_text(tmp_path: Path, source: str) -> None:
    path = tmp_path / "server.py"
    path.write_text(source, encoding="utf-8")
    assert len(analyze([_RULE], [path])) == 1


@pytest.mark.parametrize("source", _SILENT.values(), ids=_SILENT.keys())
def test_accepts_masked_local_and_unproven_servers(tmp_path: Path, source: str) -> None:
    path = tmp_path / "server.py"
    path.write_text(source, encoding="utf-8")
    assert analyze([_RULE], [path]) == []
