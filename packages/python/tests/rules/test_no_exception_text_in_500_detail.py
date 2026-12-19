from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rules.no_exception_text_in_500_detail import NoExceptionTextIn500Detail


_HEADER = (
    "import subprocess\nimport traceback\nfrom http import HTTPStatus\n\n"
    "import httpx\nfrom fastapi import HTTPException, status\n\n"
    "from . import errors\n\n\nclass DomainError(Exception):\n    pass\n\n\n"
)
_RAISE_LINE = 19


def _lines(raise_line: str, path: str = "api.py", caught: str = "Exception") -> list[int]:
    source = f"{_HEADER}def load(store):\n    try:\n        store.load()\n    except {caught} as exc:\n        {raise_line}\n"
    return [finding.line for finding in NoExceptionTextIn500Detail().check(Path(path), source)]


def test_documented_examples() -> None:
    verify_native_rule(NoExceptionTextIn500Detail, analyze)


@pytest.mark.parametrize(
    "raise_line",
    [
        pytest.param("raise HTTPException(status_code=500, detail=str(exc))", id="str"),
        pytest.param("raise HTTPException(500, f'failed: {exc!r}')", id="positional-fstring"),
        pytest.param("raise HTTPException(status_code=500, detail=repr(exc))", id="repr"),
        pytest.param("raise HTTPException(status_code=500, detail='failed: ' + str(exc))", id="concat"),
        pytest.param("raise HTTPException(status_code=500, detail={'error': str(exc)})", id="mapping"),
        pytest.param(
            "raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc))", id="starlette"
        ),
        pytest.param(
            "raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail=str(exc))", id="http-status"
        ),
        pytest.param("raise HTTPException(status_code=500, detail=traceback.format_exc())", id="traceback"),
        pytest.param("raise HTTPException(status_code=500, detail=f'in {__file__}')", id="source-path"),
    ],
)
def test_reports_leaking_server_error_detail(raise_line: str) -> None:
    assert _lines(raise_line) == [_RAISE_LINE]


@pytest.mark.parametrize(
    "raise_line",
    [
        pytest.param("raise HTTPException(status_code=500, detail='load failed') from exc", id="fixed"),
        pytest.param("raise HTTPException(status_code=404, detail=str(exc))", id="not-found"),
        pytest.param("raise HTTPException(status_code=500, detail=exc.code)", id="attribute"),
        pytest.param("raise HTTPException(status_code=code, detail=str(exc))", id="dynamic-status"),
        pytest.param("raise HTTPException(status_code=500, detail=str(other))", id="unbound-name"),
        pytest.param("raise RuntimeError(500, str(exc))", id="other-exception"),
    ],
)
def test_allows_fixed_or_non_server_details(raise_line: str) -> None:
    assert _lines(raise_line) == []


def test_skips_test_modules() -> None:
    assert _lines("raise HTTPException(status_code=500, detail=str(exc))", path="tests/test_api.py") == []


def test_allows_exception_class_name() -> None:
    assert _lines("raise HTTPException(status_code=500, detail=type(exc).__name__)") == []


@pytest.mark.parametrize(
    ("caught", "raise_line"),
    [
        pytest.param(
            "Exception", "raise HTTPException(status_code=503, detail=f'failed: {exc!s}')", id="exception-503"
        ),
        pytest.param("OSError", "raise HTTPException(status_code=502, detail=str(exc))", id="builtin-502"),
        pytest.param(
            "(OSError, subprocess.CalledProcessError)",
            "raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc))",
            id="stdlib-tuple",
        ),
        pytest.param(
            "httpx.HTTPError",
            "raise HTTPException(status_code=HTTPStatus.SERVICE_UNAVAILABLE, detail=str(exc))",
            id="third-party",
        ),
    ],
)
def test_reports_foreign_exception_text_in_other_server_errors(caught: str, raise_line: str) -> None:
    assert _lines(raise_line, caught=caught) == [_RAISE_LINE]


@pytest.mark.parametrize(
    ("caught", "raise_line"),
    [
        pytest.param("DomainError", "raise HTTPException(status_code=503, detail=str(exc))", id="local-domain"),
        pytest.param(
            "errors.QueueFullError", "raise HTTPException(status_code=503, detail=str(exc))", id="relative-domain"
        ),
        pytest.param("Exception", "raise HTTPException(status_code=404, detail=str(exc))", id="client-error"),
        pytest.param("Exception", "raise HTTPException(status_code=600, detail=str(exc))", id="out-of-range"),
    ],
)
def test_allows_domain_errors_and_non_server_statuses(caught: str, raise_line: str) -> None:
    assert _lines(raise_line, caught=caught) == []


def test_allows_first_party_domain_error_in_503(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text("")
    package = tmp_path / "space" / "app"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("")
    (package / "errors.py").write_text("class QueueFullError(Exception):\n    pass\n")
    source = (
        "from fastapi import HTTPException\n\nfrom space.app.errors import QueueFullError\n\n\ndef load(store):\n"
        "    try:\n        store.load()\n    except QueueFullError as exc:\n"
        "        raise HTTPException(status_code=503, detail=str(exc))\n"
    )
    assert NoExceptionTextIn500Detail().check(package / "api.py", source) == []


def test_inner_domain_handler_shadows_outer_exception() -> None:
    raise_line = (
        "try:\n            store.retry()\n        except DomainError as exc:\n"
        "            raise HTTPException(status_code=503, detail=str(exc))"
    )
    assert _lines(raise_line) == []


def _app_lines(hosts: str, status: int = 502) -> list[int]:
    source = (
        "from fastapi import FastAPI, HTTPException\nfrom fastapi.middleware.trustedhost import TrustedHostMiddleware\n\n\n"
        "def create_app(store) -> FastAPI:\n    app = FastAPI()\n"
        f"    app.add_middleware(TrustedHostMiddleware, allowed_hosts={hosts})\n\n"
        "    @app.get('/state')\n    def state():\n        try:\n            return store.load()\n"
        f"        except OSError as exc:\n            raise HTTPException({status}, f'failed: {{exc}}') from exc\n\n"
        "    return app\n"
    )
    return [finding.line for finding in NoExceptionTextIn500Detail().check(Path("api.py"), source)]


@pytest.mark.parametrize(
    ("hosts", "status", "expected"),
    [
        pytest.param("['127.0.0.1', 'localhost']", 502, [], id="loopback-gated"),
        pytest.param("['127.0.0.1', 'localhost']", 500, [14], id="loopback-500-unchanged"),
        pytest.param("['localhost', 'api.example.com']", 502, [14], id="public-host"),
        pytest.param("['*']", 502, [14], id="wildcard-host"),
        pytest.param("hosts", 502, [14], id="dynamic-hosts"),
    ],
)
def test_loopback_trusted_host_gate(hosts: str, status: int, expected: list[int]) -> None:
    assert _app_lines(hosts, status) == expected


@pytest.mark.parametrize(
    ("header", "raise_line", "expected"),
    [
        pytest.param(
            "from fastapi import HTTPException\nfrom fastapi.status import HTTP_500_INTERNAL_SERVER_ERROR\n\n",
            "raise HTTPException(status_code=HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc))",
            [8],
            id="direct-starlette-500",
        ),
        pytest.param(
            "from http import HTTPStatus as Code\nfrom fastapi import HTTPException\n\n",
            "raise HTTPException(status_code=Code.INTERNAL_SERVER_ERROR.value, detail=str(exc))",
            [8],
            id="aliased-http-status-value-500",
        ),
        pytest.param(
            "from fastapi import HTTPException\n\nclass ServiceError(HTTPException):\n    pass\n\n",
            "raise ServiceError(status_code=500, detail=str(exc))",
            [10],
            id="same-file-http-exception-subclass",
        ),
        pytest.param(
            "from fastapi import HTTPException\nfrom . import status\n\n",
            "raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc))",
            [],
            id="local-non-http-status-unresolved",
        ),
    ],
)
def test_resolves_imported_statuses_and_subclasses(header: str, raise_line: str, expected: list[int]) -> None:
    source = (
        f"{header}def load(store):\n    try:\n        store.load()\n"
        f"    except Exception as exc:\n        {raise_line}\n"
    )
    assert [finding.line for finding in NoExceptionTextIn500Detail().check(Path("api.py"), source)] == expected
