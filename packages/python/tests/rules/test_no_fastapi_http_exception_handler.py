from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Diagnostic
from sarj_python_lint.rules.no_fastapi_http_exception_handler import NoFastapiHttpExceptionHandler


def _check(tmp_path: Path, source: str, *, filename: str = "app.py") -> list[Diagnostic]:
    path = tmp_path / filename
    path.write_text(source, encoding="utf-8")
    return analyze([NoFastapiHttpExceptionHandler.id], [path])


def test_documented_examples() -> None:
    verify_native_rule(NoFastapiHttpExceptionHandler, analyze)


@pytest.mark.parametrize(
    ("source", "expected_line", "expected_substring"),
    [
        pytest.param(
            "from fastapi import FastAPI, HTTPException, Request\n"
            "app = FastAPI()\n"
            "@app.exception_handler(HTTPException)\n"
            "async def handle(request: Request, exc: HTTPException):\n"
            "    return None\n",
            3,
            "misses Starlette HTTP exceptions",
            id="decorator-fastapi-import",
        ),
        pytest.param(
            "from fastapi.exceptions import HTTPException as FastApiHttpError\n"
            "from fastapi import FastAPI\n"
            "app = FastAPI()\n"
            "@app.exception_handler(FastApiHttpError)\n"
            "async def handle(request, exc):\n"
            "    return None\n",
            4,
            "misses Starlette HTTP exceptions",
            id="decorator-fastapi-exceptions-aliased",
        ),
        pytest.param(
            "import fastapi\napp = fastapi.FastAPI()\napp.exception_handler(fastapi.HTTPException)(handle)\n",
            3,
            "misses Starlette HTTP exceptions",
            id="curried-module-attribute",
        ),
        pytest.param(
            "from fastapi import exceptions\n"
            "app = object()\n"
            "app.add_exception_handler(exceptions.HTTPException, handle)\n",
            3,
            "misses Starlette HTTP exceptions",
            id="add-exception-handler-subpackage-import",
        ),
        pytest.param(
            "import fastapi.exceptions\n"
            "app = object()\n"
            "app.add_exception_handler(\n"
            "    exc_class_or_status_code=fastapi.exceptions.HTTPException,\n"
            "    handler=handle,\n"
            ")\n",
            3,
            "misses Starlette HTTP exceptions",
            id="add-exception-handler-keyword-arg",
        ),
        pytest.param(
            "from fastapi import FastAPI, HTTPException\n"
            "app = FastAPI(\n"
            "    exception_handlers={HTTPException: handle},\n"
            ")\n",
            3,
            "misses Starlette HTTP exceptions",
            id="constructor-exception-handlers-dict",
        ),
        pytest.param(
            "from fastapi import HTTPException\napp = create_app(exception_handlers={HTTPException: handle})\n",
            2,
            "misses Starlette HTTP exceptions",
            id="factory-wrapper-exception-handlers-dict",
        ),
        pytest.param(
            "from fastapi import FastAPI, HTTPException\n"
            "from starlette.exceptions import HTTPException as StarletteHTTPException\n"
            "app = FastAPI()\n"
            "@app.exception_handler(HTTPException)\n"
            "@app.exception_handler(StarletteHTTPException)\n"
            "async def handle(request, exc):\n"
            "    return None\n",
            4,
            "Redundant `fastapi.HTTPException`",
            id="redundant-stacked-decorators",
        ),
        pytest.param(
            "from fastapi import FastAPI, HTTPException\n"
            "from starlette.exceptions import HTTPException as StarletteHTTPException\n"
            "app = FastAPI(\n"
            "    exception_handlers={\n"
            "        StarletteHTTPException: handle_http,\n"
            "        HTTPException: handle_http,\n"
            "    }\n"
            ")\n",
            6,
            "Redundant `fastapi.HTTPException`",
            id="redundant-same-handler-in-dict",
        ),
        pytest.param(
            "from fastapi import FastAPI, HTTPException\n"
            "from starlette.exceptions import HTTPException as StarletteHTTPException\n"
            "app = FastAPI()\n"
            "app.add_exception_handler(StarletteHTTPException, handle_http)\n"
            "app.add_exception_handler(HTTPException, handle_http)\n",
            5,
            "Redundant `fastapi.HTTPException`",
            id="redundant-add-exception-handler",
        ),
        pytest.param(
            "from fastapi import FastAPI, HTTPException\n"
            "from starlette.exceptions import HTTPException as StarletteHTTPException\n"
            "app1 = FastAPI()\n"
            "app2 = FastAPI()\n"
            "app1.add_exception_handler(StarletteHTTPException, handle_a)\n"
            "app2.add_exception_handler(HTTPException, handle_b)\n",
            6,
            "misses Starlette HTTP exceptions",
            id="different-app-targets-still-flagged",
        ),
    ],
)
def test_reports_fastapi_http_exception_registrations(
    tmp_path: Path, source: str, expected_line: int, expected_substring: str
) -> None:
    (finding,) = _check(tmp_path, source)
    assert finding.line == expected_line
    assert expected_substring in finding.message


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            "from fastapi import FastAPI\n"
            "from starlette.exceptions import HTTPException\n"
            "app = FastAPI()\n"
            "@app.exception_handler(HTTPException)\n"
            "async def handle(request, exc):\n"
            "    return None\n",
            id="starlette-unaliased-import",
        ),
        pytest.param(
            "from fastapi import FastAPI\n"
            "from starlette import exceptions\n"
            "app = FastAPI()\n"
            "app.add_exception_handler(exceptions.HTTPException, handle)\n",
            id="starlette-subpackage-import",
        ),
        pytest.param(
            "from fastapi import FastAPI, HTTPException\n"
            "from starlette.exceptions import HTTPException as StarletteHTTPException\n"
            "app = FastAPI(exception_handlers={StarletteHTTPException: handle_starlette})\n"
            "app.add_exception_handler(HTTPException, handle_fastapi)\n",
            id="intentional-split-constructor-and-method",
        ),
        pytest.param(
            "from fastapi import FastAPI, HTTPException\n"
            "from starlette.exceptions import HTTPException as StarletteHTTPException\n"
            "app = FastAPI()\n"
            "@app.exception_handler(StarletteHTTPException)\n"
            "async def handle_starlette(request, exc):\n"
            "    return None\n"
            "@app.exception_handler(HTTPException)\n"
            "async def handle_fastapi(request, exc):\n"
            "    return None\n",
            id="intentional-split-decorators",
        ),
        pytest.param(
            "from fastapi import FastAPI, HTTPException\n"
            "app = FastAPI()\n"
            "@app.get('/items')\n"
            "def read_items():\n"
            "    raise HTTPException(status_code=404, detail='missing')\n",
            id="raising-fastapi-http-exception",
        ),
        pytest.param(
            "from http import HTTPStatus\n"
            "from fastapi import FastAPI, HTTPException\n"
            "app = FastAPI()\n"
            "@app.exception_handler(HTTPStatus.NOT_FOUND)\n"
            "async def handle_404(request, exc: HTTPException):\n"
            "    return None\n",
            id="status-code-handler",
        ),
        pytest.param(
            "from fastapi import FastAPI\n"
            "class HTTPException(Exception):\n"
            "    pass\n"
            "app = FastAPI()\n"
            "@app.exception_handler(HTTPException)\n"
            "async def handle(request, exc):\n"
            "    return None\n",
            id="custom-local-http-exception-class",
        ),
        pytest.param(
            "from fastapi import FastAPI, HTTPException\n"
            "app = FastAPI()\n"
            "@app.exception_handler(HTTPException)  # sarj-noqa: SARJ892 -- pinned legacy contract\n"
            "async def handle(request, exc):\n"
            "    return None\n",
            id="suppressed-line",
        ),
    ],
)
def test_accepts_valid_and_near_miss_cases(tmp_path: Path, source: str) -> None:
    assert _check(tmp_path, source) == []


def test_ignores_generated_file(tmp_path: Path) -> None:
    source = (
        "# Code generated by tool. DO NOT EDIT.\n"
        "from fastapi import FastAPI, HTTPException\n"
        "app = FastAPI()\n"
        "app.add_exception_handler(HTTPException, handle)\n"
    )
    assert _check(tmp_path, source) == []
