from __future__ import annotations

from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_http_exception_not_found import NoHttpExceptionNotFound


_PATH = Path("app/tickets.py")


def _check(source: str, path: Path = _PATH) -> list[int]:
    return [issue.line for issue in NoHttpExceptionNotFound().check(path, source)]


@pytest.mark.parametrize(
    "source",
    [
        pytest.param("from fastapi import HTTPException\nraise HTTPException(status_code=404)\n", id="keyword"),
        pytest.param("from fastapi import HTTPException\nraise HTTPException(404, 'gone')\n", id="positional"),
        pytest.param("from fastapi import HTTPException\nraise HTTPException(404)\n", id="bare-status"),
        pytest.param(
            "from fastapi import HTTPException, status\nraise HTTPException(status_code=status.HTTP_404_NOT_FOUND)\n",
            id="starlette-constant",
        ),
        pytest.param(
            "from fastapi import HTTPException\nfrom http import HTTPStatus\n"
            "raise HTTPException(status_code=HTTPStatus.NOT_FOUND)\n",
            id="http-status",
        ),
        pytest.param(
            "from starlette.exceptions import HTTPException as Http\nraise Http(status_code=404)\n", id="imported-alias"
        ),
        pytest.param("import fastapi\nraise fastapi.HTTPException(status_code=404)\n", id="module-attribute"),
        pytest.param(
            "from fastapi import HTTPException\nerror = HTTPException(status_code=404)\nraise error\n",
            id="built-then-raised",
        ),
        pytest.param(
            "from fastapi import HTTPException\nasync def f():\n    raise HTTPException(status_code=404)\n",
            id="in-function",
        ),
    ],
)
def test_reports_not_found(source: str) -> None:
    assert _check(source)


def test_reports_starlette_status_import_and_returned_exception() -> None:
    source = (
        "from starlette import status\nfrom fastapi import HTTPException\n"
        "def build():\n    return HTTPException(status.HTTP_404_NOT_FOUND)\n"
    )

    assert _check(source) == [4]


def test_reports_the_call_line_with_error() -> None:
    source = "from fastapi import HTTPException\n\nraise HTTPException(\n    status_code=404,\n)\n"
    diagnostics = NoHttpExceptionNotFound().check(_PATH, source)

    assert [issue.line for issue in diagnostics] == [3]
    assert diagnostics[0].severity is Severity.ERROR
    assert not diagnostics[0].fixes


@pytest.mark.parametrize(
    "source",
    [
        pytest.param("from fastapi import HTTPException\nraise HTTPException(status_code=400)\n", id="other-status"),
        pytest.param(
            "from fastapi import HTTPException\nraise HTTPException(status_code=code)\n", id="variable-status"
        ),
        pytest.param("from fastapi import HTTPException\nraise HTTPException()\n", id="no-status"),
        pytest.param("from fastapi import HTTPException\nraise HTTPException(status_code=4040)\n", id="similar-number"),
        pytest.param("raise HTTPException(status_code=404)\n", id="unimported-name"),
        pytest.param("class HTTPException(Exception): ...\nraise HTTPException(status_code=404)\n", id="local-class"),
        pytest.param("from other import HTTPException\nraise HTTPException(status_code=404)\n", id="other-library"),
        pytest.param("class TicketNotFoundError(NotFoundError): ...\nraise TicketNotFoundError()\n", id="domain-error"),
        pytest.param(
            "from fastapi import HTTPException\nraise HTTPException(status_code=404)  # sarj-noqa: SARJ691 -- legacy\n",
            id="suppressed",
        ),
    ],
)
def test_near_misses(source: str) -> None:
    assert not _check(source)


@pytest.mark.parametrize(("path", "prefix"), [("tests/test_tickets.py", ""), ("app/tickets.py", "# @generated\n")])
def test_file_exclusions(path: str, prefix: str) -> None:
    source = prefix + "from fastapi import HTTPException\nraise HTTPException(status_code=404)\n"

    assert not _check(source, Path(path))


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            "from fastapi import HTTPException, status as st\nraise HTTPException(status_code=st.HTTP_404_NOT_FOUND)\n",
            id="aliased-status",
        ),
        pytest.param(
            "from fastapi import HTTPException\nfrom starlette.status import HTTP_404_NOT_FOUND\n"
            "raise HTTPException(status_code=HTTP_404_NOT_FOUND)\n",
            id="bare-constant",
        ),
        pytest.param(
            "from fastapi import HTTPException\nfrom http import HTTPStatus\n"
            "raise HTTPException(status_code=HTTPStatus.NOT_FOUND.value)\n",
            id="value",
        ),
        pytest.param(
            "from fastapi import HTTPException\nfrom http import HTTPStatus\n"
            "raise HTTPException(status_code=int(HTTPStatus.NOT_FOUND))\n",
            id="int-wrapped-http-status",
        ),
        pytest.param(
            "from fastapi import HTTPException, status\n"
            "raise HTTPException(status_code=int(status.HTTP_404_NOT_FOUND))\n",
            id="int-wrapped-starlette-status",
        ),
        pytest.param(
            "from fastapi import HTTPException\nfrom http import HTTPStatus\n"
            "raise HTTPException(status_code=HTTPStatus(404))\n",
            id="http-status-call",
        ),
        pytest.param(
            "from fastapi import HTTPException\nfrom http import HTTPStatus\n"
            "raise HTTPException(status_code=HTTPStatus(404).value)\n",
            id="http-status-call-value",
        ),
        pytest.param(
            "from fastapi import HTTPException\nimport http\nraise HTTPException(status_code=http.HTTPStatus.NOT_FOUND)\n",
            id="module-attribute",
        ),
        pytest.param(
            "from fastapi import HTTPException\nclass Gone(HTTPException): ...\nraise Gone(status_code=404)\n",
            id="local-subclass",
        ),
        pytest.param(
            "from fastapi import HTTPException\nclass Gone(HTTPException): ...\nclass Deeper(Gone): ...\n"
            "raise Deeper(404)\n",
            id="nested-subclass",
        ),
    ],
)
def test_reports_status_spellings_resolved_through_imports(source: str) -> None:
    assert _check(source)


def test_local_object_named_status_is_not_the_status_module() -> None:
    source = (
        "from fastapi import HTTPException\nclass Codes:\n    HTTP_404_NOT_FOUND = 404\nstatus = Codes()\n"
        "raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)\n"
    )

    assert not _check(source)


def test_shadowed_int_wrapper_is_not_resolved() -> None:
    source = (
        "from fastapi import HTTPException\nfrom http import HTTPStatus\n"
        "def int(value): return 400\n"
        "raise HTTPException(status_code=int(HTTPStatus.NOT_FOUND))\n"
    )

    assert not _check(source)


def test_service_modules_are_left_to_the_services_rule() -> None:
    source = "from fastapi import HTTPException\nraise HTTPException(status_code=404)\n"

    assert not _check(source, Path("app/services/tickets.py"))


def test_documented_examples() -> None:
    verify_native_rule(NoHttpExceptionNotFound, analyze)
