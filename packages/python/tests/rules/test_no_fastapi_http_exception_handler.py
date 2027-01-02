from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Diagnostic
from sarj_python_lint.rules.no_fastapi_http_exception_handler import NoFastapiHttpExceptionHandler


def _check(tmp_path: Path, source: str, *, filename: str = "app.py") -> list[Diagnostic]:
    path = tmp_path / filename
    path.parent.mkdir(parents=True, exist_ok=True)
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
        pytest.param(
            "from fastapi import HTTPException\n"
            "def call(fn):\n"
            "    try:\n"
            "        return fn()\n"
            "    except HTTPException:\n"
            "        raise\n",
            5,
            "Catching `fastapi.HTTPException` misses",
            id="except-single-fastapi",
        ),
        pytest.param(
            "from fastapi import HTTPException\n"
            "def call(fn):\n"
            "    try:\n"
            "        return fn()\n"
            "    except (HTTPException, ValueError):\n"
            "        raise\n",
            5,
            "Catching `fastapi.HTTPException` misses",
            id="except-tuple-fastapi",
        ),
        pytest.param(
            "from fastapi import HTTPException\n"
            "def call(fn):\n"
            "    try:\n"
            "        return fn()\n"
            "    except* HTTPException:\n"
            "        raise\n",
            5,
            "Catching `fastapi.HTTPException` misses",
            id="except-star-fastapi",
        ),
        pytest.param(
            "from fastapi import HTTPException\n"
            "from starlette.exceptions import HTTPException as StarletteHTTPException\n"
            "def call(fn):\n"
            "    try:\n"
            "        return fn()\n"
            "    except (StarletteHTTPException, HTTPException):\n"
            "        raise\n",
            6,
            "Redundant `fastapi.HTTPException` in `except`",
            id="except-redundant-same-tuple",
        ),
        pytest.param(
            "from fastapi import HTTPException\n"
            "from starlette.exceptions import HTTPException as StarletteHTTPException\n"
            "def call(fn):\n"
            "    try:\n"
            "        return fn()\n"
            "    except StarletteHTTPException:\n"
            "        raise\n"
            "    except HTTPException:\n"
            "        raise\n",
            8,
            "Redundant `fastapi.HTTPException` in `except`",
            id="except-redundant-after-starlette",
        ),
        pytest.param(
            "from fastapi import HTTPException\n"
            "def guard(exc: Exception) -> bool:\n"
            "    return isinstance(exc, HTTPException)\n",
            3,
            "Checking `isinstance(..., fastapi.HTTPException)` misses",
            id="isinstance-fastapi",
        ),
        pytest.param(
            "from fastapi import HTTPException\n"
            "def guard(exc: Exception) -> bool:\n"
            "    return isinstance(exc, HTTPException | ValueError)\n",
            3,
            "Checking `isinstance(..., fastapi.HTTPException)` misses",
            id="isinstance-union-fastapi",
        ),
        pytest.param(
            "from fastapi import HTTPException\n"
            "from starlette.exceptions import HTTPException as StarletteHTTPException\n"
            "def guard(exc: Exception) -> bool:\n"
            "    return isinstance(exc, (StarletteHTTPException, HTTPException))\n",
            4,
            "Redundant `fastapi.HTTPException` in type check",
            id="isinstance-redundant-tuple",
        ),
        pytest.param(
            "from fastapi import HTTPException\n"
            "def guard(exc_cls: type[Exception]) -> bool:\n"
            "    return issubclass(exc_cls, HTTPException)\n",
            3,
            "Checking `issubclass(..., fastapi.HTTPException)` misses",
            id="issubclass-fastapi",
        ),
        pytest.param(
            "from contextlib import suppress\n"
            "from fastapi import HTTPException\n"
            "def ignore(fn):\n"
            "    with suppress(HTTPException):\n"
            "        fn()\n",
            4,
            "Suppressing `fastapi.HTTPException` misses",
            id="contextlib-suppress-fastapi",
        ),
        pytest.param(
            "from contextlib import suppress\n"
            "from fastapi import HTTPException\n"
            "from starlette.exceptions import HTTPException as StarletteHTTPException\n"
            "def ignore(fn):\n"
            "    with suppress(StarletteHTTPException, HTTPException):\n"
            "        fn()\n",
            5,
            "Redundant `fastapi.HTTPException` in `contextlib.suppress`",
            id="contextlib-suppress-redundant",
        ),
        pytest.param(
            "from fastapi import HTTPException\n"
            "def classify(exc: BaseException) -> str:\n"
            "    match exc:\n"
            "        case HTTPException(detail=str() as detail):\n"
            "            return detail\n"
            "        case _:\n"
            '            return "other"\n',
            4,
            "Matching `fastapi.HTTPException` misses",
            id="match-case-fastapi",
        ),
        pytest.param(
            "from fastapi import HTTPException\n"
            "from starlette.exceptions import HTTPException as StarletteHTTPException\n"
            "def classify(exc: BaseException) -> str:\n"
            "    match exc:\n"
            "        case StarletteHTTPException():\n"
            '            return "starlette"\n'
            "        case HTTPException():\n"
            '            return "fastapi"\n',
            7,
            "Redundant `fastapi.HTTPException` case",
            id="match-case-redundant-after-starlette",
        ),
        pytest.param(
            "from fastapi import HTTPException\n"
            "from starlette.exceptions import HTTPException as StarletteHTTPException\n"
            "def call(fn) -> str:\n"
            "    try:\n"
            "        return fn()\n"
            "    except (StarletteHTTPException, KeyError) as error:\n"
            "        return error.detail if isinstance(error, HTTPException) else str(error)\n",
            7,
            "Checking `isinstance(..., fastapi.HTTPException)` misses",
            id="except-tuple-with-starlette-not-narrowed",
        ),
        pytest.param(
            "from fastapi import HTTPException\n"
            "from starlette.exceptions import HTTPException as StarletteHTTPException\n"
            "def call(fn) -> bool:\n"
            "    try:\n"
            "        return fn()\n"
            "    except* StarletteHTTPException as eg:\n"
            "        return isinstance(eg, HTTPException)\n",
            7,
            "Checking `isinstance(..., fastapi.HTTPException)` misses",
            id="except-star-exception-group-not-narrowed",
        ),
        pytest.param(
            "from fastapi import HTTPException\n"
            "from starlette.exceptions import HTTPException as StarletteHTTPException\n"
            "def handle(exc: StarletteHTTPException | ValueError) -> bool:\n"
            "    return isinstance(exc, HTTPException)\n",
            4,
            "Checking `isinstance(..., fastapi.HTTPException)` misses",
            id="union-annotation-with-starlette-not-narrowed",
        ),
        pytest.param(
            "from fastapi import HTTPException\n"
            "from starlette.exceptions import HTTPException as StarletteHTTPException\n"
            "def classify(exc: Exception) -> str:\n"
            "    if isinstance(exc, StarletteHTTPException):\n"
            '        return "starlette"\n'
            "    elif isinstance(exc, HTTPException):\n"
            '        return "fastapi"\n'
            '    return "other"\n',
            6,
            "Redundant `fastapi.HTTPException` in type check",
            id="elif-isinstance-redundant-after-starlette",
        ),
        pytest.param(
            "from fastapi import HTTPException\n"
            "from starlette.exceptions import HTTPException as StarletteHTTPException\n"
            "def classify(exc: Exception) -> str:\n"
            "    if isinstance(exc, HTTPException):\n"
            '        return "fastapi"\n'
            "    elif not isinstance(exc, StarletteHTTPException):\n"
            '        return "other"\n'
            '    return "starlette"\n',
            4,
            "Checking `isinstance(..., fastapi.HTTPException)` misses",
            id="negated-elif-starlette-does-not-suppress",
        ),
        pytest.param(
            "from fastapi import HTTPException\n"
            "from starlette.exceptions import HTTPException as StarletteHTTPException\n"
            "def classify(exc: Exception) -> str:\n"
            "    if isinstance(exc, HTTPException):\n"
            '        return "fastapi"\n'
            "    elif isinstance(exc, StarletteHTTPException) and exc.status_code == 404:\n"
            '        return "not-found"\n'
            '    return "other"\n',
            4,
            "Checking `isinstance(..., fastapi.HTTPException)` misses",
            id="guarded-elif-starlette-does-not-suppress",
        ),
        pytest.param(
            "from fastapi import HTTPException\n"
            "from starlette.exceptions import HTTPException as StarletteHTTPException\n"
            "def classify(exc: BaseException) -> str:\n"
            "    match exc:\n"
            "        case StarletteHTTPException(status_code=404):\n"
            '            return "not-found"\n'
            "        case HTTPException():\n"
            '            return "fastapi"\n',
            7,
            "Matching `fastapi.HTTPException` misses",
            id="constrained-starlette-case-does-not-make-fastapi-redundant",
        ),
        pytest.param(
            "from fastapi import HTTPException\n"
            "from starlette.exceptions import HTTPException as StarletteHTTPException\n"
            "def classify(exc: BaseException) -> str:\n"
            "    match exc:\n"
            "        case StarletteHTTPException() if exc.status_code == 404:\n"
            '            return "not-found"\n'
            "        case HTTPException():\n"
            '            return "fastapi"\n',
            7,
            "Matching `fastapi.HTTPException` misses",
            id="guarded-starlette-case-does-not-make-fastapi-redundant",
        ),
        pytest.param(
            "from fastapi import HTTPException\n"
            "from starlette.exceptions import HTTPException as StarletteHTTPException\n"
            "def classify(exc: BaseException) -> str:\n"
            "    match exc:\n"
            "        case HTTPException():\n"
            '            return "fastapi"\n'
            "        case StarletteHTTPException(status_code=404):\n"
            '            return "not-found"\n',
            5,
            "Matching `fastapi.HTTPException` misses",
            id="later-constrained-starlette-case-does-not-suppress",
        ),
        pytest.param(
            "from fastapi import HTTPException\n"
            "def classify(exc: BaseException) -> str:\n"
            "    match exc:\n"
            "        case(HTTPException()):\n"
            '            return "fastapi"\n',
            4,
            "Matching `fastapi.HTTPException` misses",
            id="match-case-without-space-after-case",
        ),
    ],
)
def test_reports_fastapi_http_exception_handlers(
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
        pytest.param(
            "from fastapi import HTTPException\n"
            "from starlette.exceptions import HTTPException as StarletteHTTPException\n"
            "def call(fn):\n"
            "    try:\n"
            "        return fn()\n"
            "    except HTTPException:\n"
            '        return "fastapi"\n'
            "    except StarletteHTTPException:\n"
            '        return "starlette"\n',
            id="intentional-split-except-order",
        ),
        pytest.param(
            "from fastapi import HTTPException\n"
            "from starlette.exceptions import HTTPException as StarletteHTTPException\n"
            "def handle(exc: StarletteHTTPException) -> str:\n"
            "    if isinstance(exc, HTTPException):\n"
            '        return "fastapi"\n'
            '    return "starlette"\n',
            id="narrowing-starlette-param-with-isinstance",
        ),
        pytest.param(
            "from fastapi import HTTPException\n"
            "from starlette.exceptions import HTTPException as StarletteHTTPException\n"
            "def call(fn) -> str:\n"
            "    try:\n"
            "        return fn()\n"
            "    except StarletteHTTPException as exc:\n"
            "        if isinstance(exc, HTTPException):\n"
            '            return "fastapi"\n'
            '        return "starlette"\n',
            id="narrowing-except-starlette-var-with-isinstance",
        ),
        pytest.param(
            "from fastapi import HTTPException\n"
            "from starlette.exceptions import HTTPException as StarletteHTTPException\n"
            "def classify(exc: Exception) -> str:\n"
            "    if isinstance(exc, HTTPException):\n"
            '        return "fastapi"\n'
            "    elif isinstance(exc, StarletteHTTPException):\n"
            '        return "starlette"\n'
            '    return "other"\n',
            id="intentional-split-if-elif-isinstance",
        ),
        pytest.param(
            "from fastapi import HTTPException\n"
            "from starlette.exceptions import HTTPException as StarletteHTTPException\n"
            "def classify(exc: Exception) -> str:\n"
            "    if isinstance(exc, HTTPException) and isinstance(exc.detail, dict):\n"
            '        return "fastapi-dict"\n'
            "    elif isinstance(exc, StarletteHTTPException):\n"
            '        return "starlette"\n'
            '    return "other"\n',
            id="intentional-guarded-split-if-elif-isinstance",
        ),
        pytest.param(
            "from fastapi import HTTPException\n"
            "from starlette.exceptions import HTTPException as StarletteHTTPException\n"
            "def classify(exc_cls: type[Exception]) -> str:\n"
            "    if issubclass(exc_cls, HTTPException):\n"
            '        return "fastapi"\n'
            "    elif issubclass(exc_cls, StarletteHTTPException):\n"
            '        return "starlette"\n'
            '    return "other"\n',
            id="intentional-split-if-elif-issubclass",
        ),
        pytest.param(
            "from fastapi import HTTPException\n"
            "from starlette.exceptions import HTTPException as StarletteHTTPException\n"
            "def classify(exc: Exception) -> str:\n"
            "    match exc:\n"
            "        case HTTPException():\n"
            '            return "fastapi"\n'
            "        case StarletteHTTPException():\n"
            '            return "starlette"\n'
            "        case _:\n"
            '            return "other"\n',
            id="intentional-split-match-cases",
        ),
        pytest.param(
            "from fastapi import HTTPException\n"
            "from starlette.exceptions import HTTPException as StarletteHTTPException\n"
            "def classify(exc: StarletteHTTPException) -> str:\n"
            "    match exc:\n"
            "        case HTTPException():\n"
            '            return "fastapi"\n'
            "        case _:\n"
            '            return "starlette"\n',
            id="narrowing-starlette-param-with-match",
        ),
        pytest.param(
            "from http.client import HTTPException\n"
            "def call(fn):\n"
            "    try:\n"
            "        return fn()\n"
            "    except HTTPException:\n"
            "        raise\n",
            id="stdlib-http-client-exception-ignored",
        ),
        pytest.param(
            "from fastapi import HTTPException\n"
            "def call(fn):\n"
            "    try:\n"
            "        return fn()\n"
            "    except HTTPException:  # sarj-noqa: SARJ892 -- intentional narrow catch\n"
            "        raise\n",
            id="suppressed-except-line",
        ),
    ],
)
def test_accepts_valid_and_near_miss_cases(tmp_path: Path, source: str) -> None:
    assert _check(tmp_path, source) == []


def test_ignores_runtime_checks_in_test_files(tmp_path: Path) -> None:
    source = (
        "from contextlib import suppress\n"
        "from fastapi import HTTPException\n"
        "def test_dep(fn):\n"
        "    with suppress(HTTPException):\n"
        "        fn()\n"
        "    try:\n"
        "        fn()\n"
        "    except HTTPException as exc:\n"
        "        assert isinstance(exc, HTTPException)\n"
    )
    assert _check(tmp_path, source, filename="tests/test_dep.py") == []


def test_ignores_generated_file(tmp_path: Path) -> None:
    source = (
        "# Code generated by tool. DO NOT EDIT.\n"
        "from fastapi import FastAPI, HTTPException\n"
        "app = FastAPI()\n"
        "app.add_exception_handler(HTTPException, handle)\n"
    )
    assert _check(tmp_path, source) == []
