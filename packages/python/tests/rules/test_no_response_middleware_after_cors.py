from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rules._project_index import ProjectIndexSet
from sarj_python_lint.rules.no_response_middleware_after_cors import NoResponseMiddlewareAfterCors


def _lines(source: str, path: str = "app/main.py") -> list[int]:
    return [finding.line for finding in NoResponseMiddlewareAfterCors().check(Path(path), source)]


def _write_project(root: Path, files: dict[str, str]) -> None:
    (root / "pyproject.toml").write_text('[project]\nname = "example"\nversion = "0.1.0"\n', encoding="utf-8")
    for rel, content in files.items():
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")


def test_documented_examples() -> None:
    verify_native_rule(NoResponseMiddlewareAfterCors, analyze)


_REJECTED = (
    (
        "http-decorator-after-cors",
        (
            "from fastapi import FastAPI, Request\n"
            "from fastapi.middleware.cors import CORSMiddleware\n"
            "from fastapi.responses import JSONResponse\n"
            "app = FastAPI()\n"
            "app.add_middleware(CORSMiddleware)\n"
            '@app.middleware("http")\n'
            "async def gate(request: Request, call_next):\n"
            '    if not request.headers.get("x-key"):\n'
            '        return JSONResponse(status_code=403, content={"detail": "Forbidden"})\n'
            "    return await call_next(request)\n"
        ),
        [6],
    ),
    (
        "conditional-cors-then-http-decorator",
        (
            "from fastapi import FastAPI, Request\n"
            "from starlette.middleware.cors import CORSMiddleware as Cors\n"
            "from starlette.responses import PlainTextResponse\n"
            "def create_app(enabled: bool) -> FastAPI:\n"
            "    app = FastAPI()\n"
            "    if enabled:\n"
            "        app.add_middleware(Cors)\n"
            '    @app.middleware("http")\n'
            "    async def availability(request: Request, call_next):\n"
            "        if not enabled:\n"
            '            return PlainTextResponse("draining", status_code=503)\n'
            "        return await call_next(request)\n"
            "    return app\n"
        ),
        [8],
    ),
    (
        "base-http-middleware-after-cors",
        (
            "from fastapi import FastAPI\n"
            "from fastapi.middleware.cors import CORSMiddleware\n"
            "from fastapi.responses import JSONResponse\n"
            "from starlette.middleware.base import BaseHTTPMiddleware\n"
            "class ApiKeyGate(BaseHTTPMiddleware):\n"
            "    async def dispatch(self, request, call_next):\n"
            '        if request.method == "OPTIONS":\n'
            "            return await call_next(request)\n"
            '        return JSONResponse(status_code=403, content={"detail": "Forbidden"})\n'
            "app = FastAPI()\n"
            "app.add_middleware(CORSMiddleware)\n"
            "app.add_middleware(ApiKeyGate)\n"
        ),
        [12],
    ),
    (
        "pure-asgi-response-call-after-cors",
        (
            "from fastapi import FastAPI\n"
            "from fastapi.middleware.cors import CORSMiddleware\n"
            "from fastapi.responses import JSONResponse\n"
            "class RateGate:\n"
            "    def __init__(self, app):\n"
            "        self._app = app\n"
            "    async def __call__(self, scope, receive, send):\n"
            '        if scope["type"] == "http":\n'
            "            response = JSONResponse(status_code=429, content={})\n"
            "            await response(scope, receive, send)\n"
            "            return\n"
            "        await self._app(scope, receive, send)\n"
            "app = FastAPI()\n"
            "app.add_middleware(CORSMiddleware)\n"
            "app.add_middleware(RateGate)\n"
        ),
        [15],
    ),
    (
        "pure-asgi-direct-start-send-after-cors",
        (
            "from fastapi import FastAPI\n"
            "from fastapi.middleware.cors import CORSMiddleware\n"
            "class RawGate:\n"
            "    def __init__(self, app):\n"
            "        self.app = app\n"
            "    async def __call__(self, scope, receive, send):\n"
            '        await send({"type": "http.response.start", "status": 403, "headers": []})\n'
            '        await send({"type": "http.response.body", "body": b""})\n'
            "app = FastAPI()\n"
            "app.add_middleware(CORSMiddleware)\n"
            "app.add_middleware(RawGate)\n"
        ),
        [11],
    ),
    (
        "builtin-trusted-host-after-cors",
        (
            "from fastapi import FastAPI\n"
            "from fastapi.middleware.cors import CORSMiddleware\n"
            "from starlette.middleware.trustedhost import TrustedHostMiddleware\n"
            "app = FastAPI()\n"
            "app.add_middleware(CORSMiddleware)\n"
            'app.add_middleware(TrustedHostMiddleware, allowed_hosts=["example.com"])\n'
        ),
        [6],
    ),
    (
        "declarative-middleware-list-gate-before-cors",
        (
            "from fastapi import FastAPI\n"
            "from fastapi.middleware.cors import CORSMiddleware\n"
            "from starlette.middleware import Middleware\n"
            "from starlette.middleware.trustedhost import TrustedHostMiddleware\n"
            "app = FastAPI(\n"
            "    middleware=[\n"
            '        Middleware(TrustedHostMiddleware, allowed_hosts=["example.com"]),\n'
            '        Middleware(CORSMiddleware, allow_origins=["https://app.example"]),\n'
            "    ]\n"
            ")\n"
        ),
        [7],
    ),
)


def test_reports_response_middleware_outside_cors(subtests: pytest.Subtests) -> None:
    for case_id, source, expected in _REJECTED:
        with subtests.test(case_id):
            assert _lines(source) == expected


_ACCEPTED = (
    (
        "gate-registered-before-cors",
        (
            "from fastapi import FastAPI\n"
            "from fastapi.middleware.cors import CORSMiddleware\n"
            "from fastapi.responses import JSONResponse\n"
            "from starlette.middleware.base import BaseHTTPMiddleware\n"
            "class ApiKeyGate(BaseHTTPMiddleware):\n"
            "    async def dispatch(self, request, call_next):\n"
            '        return JSONResponse(status_code=403, content={"detail": "Forbidden"})\n'
            "app = FastAPI()\n"
            "app.add_middleware(ApiKeyGate)\n"
            "app.add_middleware(CORSMiddleware)\n"
        ),
    ),
    (
        "pass-through-http-decorator-after-cors",
        (
            "from fastapi import FastAPI, Request\n"
            "from fastapi.middleware.cors import CORSMiddleware\n"
            "app = FastAPI()\n"
            "app.add_middleware(CORSMiddleware)\n"
            '@app.middleware("http")\n'
            "async def add_header(request: Request, call_next):\n"
            "    response = await call_next(request)\n"
            '    response.headers["X-Trace"] = "1"\n'
            "    return response\n"
        ),
    ),
    (
        "pass-through-pure-asgi-after-cors",
        (
            "from fastapi import FastAPI\n"
            "from fastapi.middleware.cors import CORSMiddleware\n"
            "class RequestLogMiddleware:\n"
            "    def __init__(self, app):\n"
            "        self._app = app\n"
            "    async def __call__(self, scope, receive, send):\n"
            "        async def wrapped(message):\n"
            "            await send(message)\n"
            "        await self._app(scope, receive, wrapped)\n"
            "app = FastAPI()\n"
            "app.add_middleware(CORSMiddleware)\n"
            "app.add_middleware(RequestLogMiddleware)\n"
        ),
    ),
    (
        "pass-through-pure-asgi-responder-wrapping-self-app",
        (
            "from fastapi import FastAPI\n"
            "from fastapi.middleware.cors import CORSMiddleware\n"
            "from fastapi.middleware.gzip import GZipMiddleware\n"
            "class CustomGzip(GZipMiddleware):\n"
            "    async def __call__(self, scope, receive, send):\n"
            '        if scope["type"] == "http":\n'
            "            await _Responder(self.app)(scope, receive, send)\n"
            "        else:\n"
            "            await super().__call__(scope, receive, send)\n"
            "app = FastAPI()\n"
            "app.add_middleware(CORSMiddleware)\n"
            "app.add_middleware(CustomGzip)\n"
        ),
    ),
    (
        "gzip-after-cors",
        (
            "from fastapi import FastAPI\n"
            "from fastapi.middleware.cors import CORSMiddleware\n"
            "from fastapi.middleware.gzip import GZipMiddleware\n"
            "app = FastAPI()\n"
            "app.add_middleware(CORSMiddleware)\n"
            "app.add_middleware(GZipMiddleware, minimum_size=1000)\n"
        ),
    ),
    (
        "mutually-exclusive-branches",
        (
            "from fastapi import FastAPI\n"
            "from fastapi.middleware.cors import CORSMiddleware\n"
            "from starlette.middleware.trustedhost import TrustedHostMiddleware\n"
            "app = FastAPI()\n"
            "if use_cors:\n"
            "    app.add_middleware(CORSMiddleware)\n"
            "else:\n"
            "    app.add_middleware(TrustedHostMiddleware)\n"
        ),
    ),
    (
        "reassigned-app-variable",
        (
            "from fastapi import FastAPI\n"
            "from fastapi.middleware.cors import CORSMiddleware\n"
            "from starlette.middleware.trustedhost import TrustedHostMiddleware\n"
            "app = FastAPI()\n"
            "app.add_middleware(CORSMiddleware)\n"
            "app = FastAPI()\n"
            "app.add_middleware(TrustedHostMiddleware)\n"
        ),
    ),
    (
        "declarative-middleware-cors-outermost",
        (
            "from fastapi import FastAPI\n"
            "from fastapi.middleware.cors import CORSMiddleware\n"
            "from starlette.middleware import Middleware\n"
            "from starlette.middleware.trustedhost import TrustedHostMiddleware\n"
            "app = FastAPI(\n"
            "    middleware=[\n"
            '        Middleware(CORSMiddleware, allow_origins=["https://app.example"]),\n'
            '        Middleware(TrustedHostMiddleware, allowed_hosts=["example.com"]),\n'
            "    ]\n"
            ")\n"
        ),
    ),
    (
        "unrelated-cors-class-name",
        (
            "from my_pkg import CORSMiddleware\n"
            "from starlette.middleware.trustedhost import TrustedHostMiddleware\n"
            "app.add_middleware(CORSMiddleware)\n"
            "app.add_middleware(TrustedHostMiddleware)\n"
        ),
    ),
)


def test_accepts_ordered_and_passthrough_middlewares(subtests: pytest.Subtests) -> None:
    for case_id, source in _ACCEPTED:
        with subtests.test(case_id):
            assert _lines(source) == []


def test_resolves_imported_middlewares_lazily(tmp_path: Path) -> None:
    _write_project(
        tmp_path,
        {
            "app/__init__.py": "",
            "app/gate.py": (
                "from fastapi.responses import JSONResponse\n"
                "from starlette.middleware.base import BaseHTTPMiddleware\n"
                "class ApiKeyGate(BaseHTTPMiddleware):\n"
                "    async def dispatch(self, request, call_next):\n"
                '        if not request.headers.get("x-api-key"):\n'
                '            return JSONResponse(status_code=403, content={"detail": "Forbidden"})\n'
                "        return await call_next(request)\n"
            ),
            "app/audit_base.py": (
                "class BaseAudit:\n"
                "    def __init__(self, app):\n"
                "        self._app = app\n"
                "    async def __call__(self, scope, receive, send):\n"
                "        await self._app(scope, receive, send)\n"
            ),
            "app/audit.py": "from app.audit_base import BaseAudit\nclass AuditMiddleware(BaseAudit):\n    pass\n",
            "app/unrelated.py": "class Unrelated:\n    value = 1\n",
            "app/main.py": (
                "from fastapi import FastAPI\n"
                "from fastapi.middleware.cors import CORSMiddleware\n"
                "from app.audit import AuditMiddleware\n"
                "from app.gate import ApiKeyGate\n"
                "app = FastAPI()\n"
                "app.add_middleware(CORSMiddleware)\n"
                "app.add_middleware(ApiKeyGate)\n"
                "app.add_middleware(AuditMiddleware)\n"
            ),
        },
    )
    main_path = tmp_path / "app/main.py"
    findings = analyze([NoResponseMiddlewareAfterCors.id], [main_path])
    assert [(f.path.name, f.line, f.code) for f in findings] == [("main.py", 7, "SARJ888")]

    project = ProjectIndexSet.build([main_path], {main_path: main_path.read_text(encoding="utf-8")})
    unrelated = project.unit(tmp_path / "app/unrelated.py")
    assert unrelated is not None
    assert unrelated.parsed_tree_if_loaded() is None


def test_skips_tests_and_respects_suppression() -> None:
    bad = (
        "from fastapi import FastAPI\n"
        "from fastapi.middleware.cors import CORSMiddleware\n"
        "from starlette.middleware.trustedhost import TrustedHostMiddleware\n"
        "app = FastAPI()\n"
        "app.add_middleware(CORSMiddleware)\n"
        "app.add_middleware(TrustedHostMiddleware)\n"
    )
    assert _lines(bad, "tests/test_app.py") == []
    suppressed = bad.replace(
        "app.add_middleware(TrustedHostMiddleware)",
        "app.add_middleware(TrustedHostMiddleware)  # sarj-noqa: SARJ888 — intentional",
    )
    assert _lines(suppressed) == []
