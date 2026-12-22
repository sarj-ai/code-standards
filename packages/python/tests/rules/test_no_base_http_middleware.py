from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from sarj_python_lint.rules.no_base_http_middleware import NoBaseHttpMiddleware


if TYPE_CHECKING:
    from sarj_python_lint.rule_base import Diagnostic, RuleExample


def _check(source: str, path: str = "app/middleware.py") -> list[Diagnostic]:
    return NoBaseHttpMiddleware().check(Path(path), source)


@pytest.mark.parametrize(
    "example",
    tuple(NoBaseHttpMiddleware.public_examples().values()),
    ids=tuple(NoBaseHttpMiddleware.public_examples()),
)
def test_public_documentation_examples_are_executable(example: RuleExample) -> None:
    assert len(NoBaseHttpMiddleware().check(Path(example.focus_path), example.focus_source)) == example.expected_count


@pytest.mark.parametrize(
    "source",
    [
        "from starlette.middleware.base import BaseHTTPMiddleware as Base\nclass Gate(Base):\n    pass\n",
        "import starlette.middleware.base\nclass Gate(starlette.middleware.base.BaseHTTPMiddleware):\n    pass\n",
        "from starlette.middleware.base import BaseHTTPMiddleware\nclass Gate(Mixin, BaseHTTPMiddleware):\n    pass\n",
        'def build(app):\n    @app.middleware("http")\n    def tag(request, call_next):\n        return call_next(request)\n',
        'def build(app):\n    @app.middleware(middleware_type="http")\n    async def tag(request, call_next):\n        return await call_next(request)\n',
        "from starlette.middleware.base import BaseHTTPMiddleware\nwrapped = BaseHTTPMiddleware(app, dispatch=dispatch)\n",
        "from starlette.middleware.base import BaseHTTPMiddleware\napp.add_middleware(BaseHTTPMiddleware, dispatch=dispatch)\n",
        "from starlette.middleware.base import BaseHTTPMiddleware\napp.add_middleware(middleware_class=BaseHTTPMiddleware, dispatch=dispatch)\n",
        "from starlette.middleware import Middleware\nfrom starlette.middleware.base import BaseHTTPMiddleware\nSTACK = [Middleware(BaseHTTPMiddleware, dispatch=dispatch)]\n",
        "from starlette.middleware import Middleware\nfrom starlette.middleware.base import BaseHTTPMiddleware\nSTACK = [Middleware(cls=BaseHTTPMiddleware, dispatch=dispatch)]\n",
        'def register(app, fn):\n    app.middleware("http")(fn)\n',
        'def register(app, fn):\n    app.middleware(middleware_type="http")(fn)\n',
        '@app.\uff4diddleware("http")\nasync def tag(request, call_next):\n    return await call_next(request)\n',
    ],
    ids=[
        "aliased",
        "qualified",
        "second-base",
        "nested-sync-decorator",
        "keyword-http-decorator",
        "direct-instantiation",
        "add-middleware-positional",
        "add-middleware-keyword",
        "middleware-wrapper-positional",
        "middleware-wrapper-keyword",
        "imperative-http-middleware-call",
        "imperative-keyword-http-middleware-call",
        "nfkc-normalized-attribute",
    ],
)
def test_reports_base_http_middleware_shapes(source: str) -> None:
    [finding] = _check(source)
    assert finding.code == "SARJ763"


@pytest.mark.parametrize(
    "source",
    [
        "class BaseHTTPMiddleware:\n    pass\nclass Gate(BaseHTTPMiddleware):\n    pass\n",
        "class BaseHTTPMiddleware:\n    pass\napp.add_middleware(BaseHTTPMiddleware, dispatch=dispatch)\n",
        "from fastmcp.server.middleware import Middleware\nclass Guard(Middleware):\n    pass\n",
        "from starlette.middleware.gzip import GZipMiddleware\napp.add_middleware(GZipMiddleware, minimum_size=1000)\n",
        "from starlette.middleware import Middleware\nfrom starlette.middleware.gzip import GZipMiddleware\nSTACK = [Middleware(GZipMiddleware, minimum_size=1000)]\n",
        '@mcp.middleware("tool")\nasync def tool(context, call_next):\n    return await call_next(context)\n',
        '@mcp.middleware(middleware_type="tool")\nasync def tool(context, call_next):\n    return await call_next(context)\n',
        "@app.middleware\nasync def tag(request, call_next):\n    return await call_next(request)\n",
    ],
    ids=[
        "local-name",
        "local-add-middleware",
        "other-framework-base",
        "add-middleware",
        "middleware-wrapper-other",
        "other-kind",
        "other-keyword-kind",
        "bare-decorator",
    ],
)
def test_ignores_look_alike_shapes(source: str) -> None:
    assert _check(source) == []


def test_ignores_test_files() -> None:
    source = 'from fastapi import FastAPI\napp = FastAPI()\n@app.middleware("http")\nasync def tag(request, call_next):\n    return await call_next(request)\n'
    assert _check(source, "tests/test_app.py") == []


def test_reports_same_file_subclass_and_respects_suppression_and_generated() -> None:
    subclass_source = (
        "from starlette.middleware.base import BaseHTTPMiddleware\n"
        "class BaseGate(BaseHTTPMiddleware):\n"
        "    pass\n"
        "class OrgGate(BaseGate):\n"
        "    pass\n"
    )
    findings = _check(subclass_source)
    assert [f.line for f in findings] == [2, 4]
    suppressed = 'app.middleware("http")(fn)  # sarj-noqa: SARJ763 -- legacy hook\n'
    assert _check(suppressed) == []
    generated = '# @generated\napp.middleware("http")(fn)\n'
    assert _check(generated) == []
