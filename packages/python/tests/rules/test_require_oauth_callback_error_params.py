from __future__ import annotations

from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.require_oauth_callback_error_params import RequireOauthCallbackErrorParams


_PATH = Path("app/oauth.py")
_HEADER = "from typing import Annotated\nfrom fastapi import APIRouter, Depends, Query\nrouter = APIRouter()\n"


@pytest.mark.parametrize(
    ("signature", "fragment"),
    [
        pytest.param("code: str, state: str", "requires `code`", id="required-code"),
        pytest.param(
            "state: str, code: str = Query(), error: str | None = None", "requires `code`", id="query-without-default"
        ),
        pytest.param(
            "state: str, code: str = Query(...), error: str | None = None", "requires `code`", id="query-ellipsis"
        ),
        pytest.param(
            "state: Annotated[str, Query()], code: Annotated[str, Query()], error: str | None = None",
            "requires `code`",
            id="annotated-required",
        ),
        pytest.param("state: str, code: str | None = None", "does not declare `error`", id="missing-error"),
        pytest.param(
            "*, state: str, code: Annotated[str | None, Query()] = None",
            "does not declare `error`",
            id="keyword-only-missing-error",
        ),
    ],
)
def test_reports_callbacks(signature: str, fragment: str) -> None:
    source = f"{_HEADER}@router.get('/callback')\nasync def callback({signature}) -> None: ...\n"

    diagnostics = RequireOauthCallbackErrorParams().check(_PATH, source)

    assert [issue.line for issue in diagnostics] == [5]
    assert fragment in diagnostics[0].message
    assert diagnostics[0].severity is Severity.WARNING
    assert not diagnostics[0].fixes


def test_reports_callback_on_router_built_in_method() -> None:
    source = (
        "import fastapi as api\n"
        "class OauthRoutes:\n"
        "    def build(self) -> api.APIRouter:\n"
        "        router = api.APIRouter(prefix='/oauth')\n"
        "        @router.get('/callback')\n"
        "        async def callback(code: str, state: str) -> None: ...\n"
        "        return router\n"
    )

    assert [issue.line for issue in RequireOauthCallbackErrorParams().check(_PATH, source)] == [6]


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            f"{_HEADER}@router.get('/callback')\n"
            "async def callback(state: str, code: str | None = None, error: str | None = None) -> None: ...\n",
            id="optional-code-with-error",
        ),
        pytest.param(
            f"{_HEADER}@router.get('/callback')\n"
            "async def callback(state: str, code: str = Query(None), error: str = Query(default='')) -> None: ...\n",
            id="query-defaults",
        ),
        pytest.param(
            f"{_HEADER}@router.get('/verify')\nasync def verify(code: str) -> None: ...\n", id="code-without-state"
        ),
        pytest.param(
            f"{_HEADER}@router.get('/callback')\n"
            "async def callback(code: str = Depends(read_code), state: str = Depends(read_state)) -> None: ...\n",
            id="injected-parameters",
        ),
        pytest.param("async def callback(code: str, state: str) -> None: ...\n", id="not-a-route"),
        pytest.param(
            f"{_HEADER}@router.get('/callback')\n"
            f"async def callback(code: str, state: str) -> None: ...  # sarj-noqa: "
            f"{RequireOauthCallbackErrorParams.code} -- provider never returns errors here\n",
            id="suppressed",
        ),
        pytest.param(
            f"{_HEADER}@router.get('/regions')\nasync def regions(state: str, code: str) -> None: ...\n",
            id="non-callback-path",
        ),
        pytest.param(
            f"{_HEADER}@router.post('/oauth/callback')\nasync def callback(code: str, state: str) -> None: ...\n",
            id="post-handler",
        ),
        pytest.param(
            f"{_HEADER}@router.get('/callback')\n"
            "async def callback(state: str, code: str | None = None, "
            "provider_error: str | None = Query(None, alias='error')) -> None: ...\n",
            id="error-declared-by-alias",
        ),
        pytest.param(
            f"{_HEADER}@router.get('/callback')\n"
            "async def callback(state: str, code: str = Query(default_factory=str), "
            "error: str | None = None) -> None: ...\n",
            id="code-default-factory",
        ),
    ],
)
def test_near_misses(source: str) -> None:
    assert not RequireOauthCallbackErrorParams().check(_PATH, source)


@pytest.mark.parametrize(("path", "prefix"), [("tests/test_oauth.py", ""), ("app/oauth.py", "# @generated\n")])
def test_file_exclusions(path: str, prefix: str) -> None:
    source = prefix + _HEADER + "@router.get('/callback')\nasync def callback(code: str, state: str) -> None: ...\n"

    assert not RequireOauthCallbackErrorParams().check(Path(path), source)


def test_documented_examples() -> None:
    verify_native_rule(RequireOauthCallbackErrorParams, analyze)
