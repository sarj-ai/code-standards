from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rules._project_index import ProjectIndexSet
from sarj_python_lint.rules.require_crash_safe_validation_response import RequireCrashSafeValidationResponse


_ROUTER = (
    "from fastapi import APIRouter\nfrom pydantic import BaseModel\n\n"
    "class Order(BaseModel):\n    note: str\n\n"
    "class OrderRouter:\n    def build(self) -> APIRouter:\n        router = APIRouter()\n\n"
    "        @router.post('/orders')\n        async def create(order: Order) -> None: ...\n\n"
    "        return router\n"
)
_APP = (
    "from fastapi import FastAPI\nfrom app.orders import OrderRouter\n\n"
    "def create_app() -> FastAPI:\n    app = FastAPI()\n    app.include_router(OrderRouter().build())\n    return app\n"
)
_HANDLER = (
    "from fastapi.exceptions import RequestValidationError\n\n"
    "def add_handlers(app):\n    app.add_exception_handler(RequestValidationError, answer)\n"
)
_IMPORTS = (
    "from fastapi.encoders import jsonable_encoder\n"
    "from fastapi.exception_handlers import request_validation_exception_handler\n"
    "from fastapi.exceptions import RequestValidationError\n"
    "from fastapi.responses import JSONResponse\n\n"
)


def _lines(root: Path, files: dict[str, str], focus: str = "app/main.py") -> list[int]:
    for name, source in {"pyproject.toml": "[project]\nname = 'app'\n", "app/__init__.py": "", **files}.items():
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(source, encoding="utf-8")
    sources = {root / name: source for name, source in files.items()}
    rule = RequireCrashSafeValidationResponse()
    rule.project_indexes = ProjectIndexSet.build(list(sources), sources)
    return [finding.line for finding in rule.check(root / focus, files[focus])]


def _handler(body: str, signature: str = "request, exc: RequestValidationError") -> str:
    return f"{_IMPORTS}async def answer({signature}):\n{body}"


def test_documented_examples() -> None:
    verify_native_rule(RequireCrashSafeValidationResponse, analyze)


@pytest.mark.parametrize(
    "files",
    [
        {"app/main.py": _APP, "app/orders.py": _ROUTER},
        {
            "app/main.py": _APP.replace("app.orders import OrderRouter", "app.api import api_router").replace(
                "OrderRouter().build()", "api_router"
            ),
            "app/api.py": (
                "from fastapi import APIRouter\nfrom app.orders import OrderRouter\n"
                "api_router = APIRouter()\napi_router.include_router(OrderRouter().build())\n"
            ),
            "app/orders.py": _ROUTER,
        },
        {
            "app/main.py": _APP.replace("    return app", "    publish(app)\n    return app").replace(
                "\ndef", "from app.schema import publish\n\ndef"
            ),
            "app/orders.py": _ROUTER,
            "app/schema.py": "def publish(app):\n    app.openapi = lambda: {}\n",
        },
        {
            "app/main.py": _APP.replace("    return app", "    Mcp(app).mount()\n    return app").replace(
                "\ndef", "from fastapi_mcp import Mcp\n\ndef"
            ),
            "app/orders.py": _ROUTER,
        },
    ],
    ids=["router-class", "nested-router", "harmless-helper", "third-party-helper"],
)
def test_reports_an_application_that_keeps_the_default_answer(tmp_path: Path, files: dict[str, str]) -> None:
    assert _lines(tmp_path, files) == [
        next(number for number, line in enumerate(files["app/main.py"].splitlines(), 1) if "= FastAPI()" in line)
    ]


@pytest.mark.parametrize(
    "files",
    [
        {
            "app/main.py": _APP.replace("    return app", "    add_handlers(app)\n    return app").replace(
                "\ndef", "from app.errors import add_handlers\n\ndef"
            ),
            "app/orders.py": _ROUTER,
            "app/errors.py": _HANDLER,
        },
        {
            "app/main.py": _APP.replace("    return app", "    install(app)\n    return app").replace(
                "\ndef", "from app.setup import install\n\ndef"
            ),
            "app/orders.py": _ROUTER,
            "app/setup.py": "from app.errors import add_handlers\n\ndef install(app):\n    add_handlers(app)\n",
            "app/errors.py": _HANDLER,
        },
        {
            "app/main.py": _APP.replace("    return app", "    install(app)\n    return app").replace(
                "\ndef", "from app.not_here import install\n\ndef"
            ),
            "app/orders.py": _ROUTER,
        },
        {
            "app/main.py": _APP,
            "app/orders.py": _ROUTER,
            "app/serve.py": f"from app.main import create_app\n{_HANDLER}\nadd_handlers(create_app())\n",
        },
        {"app/main.py": _APP.replace("FastAPI()", "FastAPI(exception_handlers=HANDLERS)"), "app/orders.py": _ROUTER},
        {"app/main.py": _APP.replace("FastAPI()", "FastAPI(**options)"), "app/orders.py": _ROUTER},
        {"app/main.py": _APP, "app/orders.py": _ROUTER.replace("APIRouter()\n", "APIRouter(route_class=Safe)\n")},
        {"app/main.py": _APP, "app/orders.py": _ROUTER.replace("router.post", "router.get")},
        {"app/main.py": _APP, "app/orders.py": _ROUTER.replace("order: Order", "order: str")},
        {
            "app/main.py": _APP,
            "app/orders.py": _ROUTER.replace("order: Order", "order: Annotated[Order, Form()]").replace(
                "import APIRouter", "import APIRouter, Form"
            ),
        },
    ],
    ids=[
        "helper",
        "helper-of-a-helper",
        "unreadable-helper",
        "registered-by-the-importer",
        "constructor-handlers",
        "unknown-options",
        "route-class",
        "no-body-method",
        "no-model",
        "form",
    ],
)
def test_accepts_an_application_that_may_answer_itself(tmp_path: Path, files: dict[str, str]) -> None:
    assert _lines(tmp_path, files) == []


@pytest.mark.parametrize(
    "source",
    [
        _handler("    return JSONResponse(status_code=422, content={'detail': exc.errors()})\n"),
        _handler("    return JSONResponse(jsonable_encoder({'detail': exc.errors(), 'body': exc.body}))\n"),
        _handler("    return JSONResponse({'code': 1} | {'detail': list(exc.errors())})\n"),
        _handler("    return JSONResponse([{**error, 'url': None} for error in exc.errors()])\n"),
        _handler("    return JSONResponse({'sent': exc.body})\n"),
        _handler("    return await request_validation_exception_handler(request, exc)\n"),
        _handler(
            "    try:\n        errors = exc.errors()\n    except Exception:\n        errors = []\n"
            "    return JSONResponse({'detail': errors})\n"
        ),
        _handler("    return JSONResponse({'detail': exc.errors()})\n", "request, exc").replace(
            "async def", "@app.exception_handler(RequestValidationError)\nasync def"
        ),
    ],
    ids=["direct", "encoder", "merged", "spread", "body", "default-handler", "variable", "decorator"],
)
def test_reports_a_handler_that_repeats_the_input(tmp_path: Path, source: str) -> None:
    [line] = _lines(tmp_path, {"app/main.py": source})
    assert line == len(source.splitlines())


@pytest.mark.parametrize(
    "source",
    [
        _handler("    return JSONResponse({'detail': [{'msg': error['msg']} for error in exc.errors()]})\n"),
        _handler("    return JSONResponse({'detail': scrub(exc.errors())})\n"),
        _handler("    return JSONResponse({'count': len(exc.errors()), 'text': str(exc.errors())})\n"),
        _handler("    log(exc.errors())\n    return JSONResponse({'detail': 'invalid'})\n"),
        _handler("    return Response(to_json(exc.errors(), inf_nan_mode='strings', fallback=str))\n"),
        _handler(
            "    try:\n        return await request_validation_exception_handler(request, exc)\n"
            "    except (ValueError, RecursionError):\n        return JSONResponse({'detail': 'invalid'})\n"
        ),
        _handler("    return JSONResponse({'detail': exc.errors()})\n", "request, exc: PaymentError"),
    ],
    ids=["chosen-fields", "helper", "text", "log-only", "own-writer", "guarded", "other-error"],
)
def test_accepts_a_handler_that_json_can_carry(tmp_path: Path, source: str) -> None:
    assert _lines(tmp_path, {"app/main.py": source}) == []
