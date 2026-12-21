from __future__ import annotations

from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_method_contradicting_route import NoMethodContradictingRoute


_PATH = Path("app/tickets.py")
_HEADER = "from fastapi import APIRouter\nrouter = APIRouter()\n"


def _check(body: str, path: Path = _PATH, header: str = _HEADER) -> list[int]:
    return [issue.line for issue in NoMethodContradictingRoute().check(path, header + body)]


@pytest.mark.parametrize(
    "body",
    [
        pytest.param("@router.put('/tickets/create')\nasync def save() -> None: ...\n", id="put-create-path"),
        pytest.param("@router.put('/tickets/create/')\nasync def save() -> None: ...\n", id="put-trailing-slash"),
        pytest.param("@router.patch('/tickets/create')\nasync def save() -> None: ...\n", id="patch-create-path"),
        pytest.param(
            "@router.delete('/tickets/{id}')\nasync def update_ticket(id: str) -> None: ...\n", id="delete-update"
        ),
        pytest.param(
            "@router.delete('/tickets/{id}')\ndef Create_ticket(id: str) -> None: ...\n", id="delete-capitalised"
        ),
        pytest.param(
            "@router.patch('/tickets/{id}')\nasync def delete_ticket(id: str) -> None: ...\n", id="patch-delete"
        ),
        pytest.param(
            "@router.patch('/tickets/{id}')\nasync def remove_ticket(id: str) -> None: ...\n", id="patch-remove"
        ),
        pytest.param(
            "@router.patch('/tickets/{id}')\nasync def _create_ticket(id: str) -> None: ...\n", id="patch-private"
        ),
        pytest.param(
            "@router.api_route('/tickets/{id}', methods=['DELETE'])\nasync def add_ticket(id: str) -> None: ...\n",
            id="api-route-delete",
        ),
        pytest.param(
            "@router.put('/tickets/{id}')\nasync def delete_ticket(id: str) -> None: ...\n",
            id="put-delete-handler",
        ),
        pytest.param(
            "@router.put('/tickets/{id}')\nasync def remove_ticket(id: str) -> None: ...\n",
            id="put-remove-handler",
        ),
        pytest.param(
            "@router.delete('/tickets/create')\nasync def clear_tickets() -> None: ...\n",
            id="delete-create-path",
        ),
    ],
)
def test_reports_contradictions(body: str) -> None:
    assert _check(body) == [3]


def test_reports_through_alias_and_nested_router() -> None:
    header = "import fastapi as api\nouter = api.APIRouter()\nrouter = api.APIRouter(prefix='/v1')\nouter.include_router(router)\n"
    body = "@router.delete('/tickets/{id}')\nasync def update_ticket(id: str) -> None: ...\n"

    assert _check(body, header=header) == [5]


@pytest.mark.parametrize(
    ("header", "body", "expected"),
    [
        pytest.param(
            "from fastapi import APIRouter\nrouter = APIRouter(prefix='/tickets/create')\n",
            "@router.put('')\nasync def save() -> None: ...\n",
            [3],
            id="prefixed-put-empty-path",
        ),
        pytest.param(
            "from fastapi import APIRouter\nrouter = APIRouter(prefix='/tickets/create')\n",
            "@router.delete('/')\nasync def clear() -> None: ...\n",
            [3],
            id="prefixed-delete-root-path",
        ),
        pytest.param(
            "from fastapi import APIRouter\nrouter = APIRouter(prefix='/tickets/create')\n",
            "@router.put('/{ticket_id}')\nasync def replace(ticket_id: str) -> None: ...\n",
            [],
            id="prefixed-put-item-subpath",
        ),
        pytest.param(
            "from fastapi import APIRouter\nrouter = APIRouter(prefix=PREFIX)\n",
            "@router.put('')\nasync def save() -> None: ...\n",
            [],
            id="dynamic-prefix-unresolved",
        ),
    ],
)
def test_prefixed_router_root_paths(header: str, body: str, expected: list[int]) -> None:
    assert _check(body, header=header) == expected


@pytest.mark.parametrize(
    ("constructor", "path"),
    [("APIRouter(prefix='/tickets')", ""), ("FastAPI()", "/")],
)
def test_deprecated_put_alias_and_collection_post_share_a_handler(constructor: str, path: str) -> None:
    header = f"from fastapi import APIRouter, FastAPI\nrouter = {constructor}\n"
    body = (
        f"@router.post({path!r})\n"
        "@router.put('/create', deprecated=True, include_in_schema=False)\n"
        "async def create_ticket() -> None: ...\n"
    )

    assert not _check(body, header=header)


def test_prefixed_router_with_trailing_slash_post_does_not_exempt_put() -> None:
    header = "from fastapi import APIRouter\nrouter = APIRouter(prefix='/tickets')\n"
    body = "@router.post('/')\n@router.put('/create', deprecated=True)\nasync def create_ticket() -> None: ...\n"

    assert _check(body, header=header) == [4]


def test_included_router_with_trailing_slash_post_does_not_exempt_put() -> None:
    header = "from fastapi import APIRouter, FastAPI\nrouter = APIRouter()\napp = FastAPI(redirect_slashes=False)\n"
    body = (
        "@router.post('/')\n"
        "@router.put('/create', deprecated=True)\n"
        "async def create_ticket() -> None: ...\n"
        "app.include_router(router, prefix='/tickets')\n"
    )

    assert _check(body, header=header) == [5]


def test_deprecated_put_and_post_must_register_the_same_callable() -> None:
    body = (
        "@router.post('/tickets')\n"
        "@replace_handler\n"
        "@router.put('/tickets/create', deprecated=True)\n"
        "async def create_ticket() -> None: ...\n"
    )

    assert _check(body) == [5]


@pytest.mark.parametrize(
    "replacement",
    [
        pytest.param("", id="missing-replacement"),
        pytest.param("@router.post('/other')\n", id="different-collection"),
        pytest.param("@router.post('/tickets/')\n", id="different-trailing-slash"),
        pytest.param("@other.post('/tickets')\n", id="different-router"),
        pytest.param("@router.post('/tickets')\nasync def create_ticket() -> None: ...\n", id="different-handler"),
    ],
)
def test_deprecated_put_create_requires_a_matching_post(replacement: str) -> None:
    header = _HEADER + "other = APIRouter()\n"
    body = replacement + "@router.put('/tickets/create', deprecated=True)\nasync def save() -> None: ...\n"

    assert _check(body, header=header) == [4 + replacement.count("\n")]


def test_hidden_router_mount_keeps_the_same_method_and_parent_path() -> None:
    header = "from fastapi import APIRouter, FastAPI\nrouter = APIRouter()\napp = FastAPI()\n"
    body = (
        "@router.post('')\n"
        "@router.put('/create', deprecated=True)\n"
        "async def create_ticket() -> None: ...\n"
        "app.include_router(router, prefix='/tickets', include_in_schema=False)\n"
    )

    assert not _check(body, header=header)


def test_non_deprecated_put_create_still_conflicts_with_its_path() -> None:
    body = "@router.post('/tickets')\n@router.put('/tickets/create')\nasync def create_ticket() -> None: ...\n"

    assert _check(body) == [4]


def test_deprecated_alias_does_not_mask_a_handler_name_conflict() -> None:
    body = (
        "@router.post('/tickets')\n"
        "@router.put('/tickets/create', deprecated=True)\n"
        "async def delete_ticket() -> None: ...\n"
    )

    assert _check(body) == [4]


def test_reports_route_built_inside_a_method() -> None:
    header = "from fastapi import APIRouter\nclass Routes:\n    def build(self):\n        router = APIRouter()\n"
    body = "        @router.delete('/x')\n        async def update_x(): ...\n        return router\n"

    assert _check(body, header=header) == [5]


def test_severity_and_no_autofix() -> None:
    diagnostics = NoMethodContradictingRoute().check(
        _PATH, _HEADER + "@router.put('/tickets/create')\nasync def save() -> None: ...\n"
    )

    assert diagnostics[0].severity is Severity.ERROR
    assert not diagnostics[0].fixes


@pytest.mark.parametrize(
    "body",
    [
        pytest.param("@router.put('/tickets/{id}')\nasync def replace_ticket(id: str) -> None: ...\n", id="put-item"),
        pytest.param("@router.put('/tickets/created')\nasync def save() -> None: ...\n", id="put-created-word"),
        pytest.param(
            "@router.delete('/tickets/{id}')\nasync def delete_ticket(id: str) -> None: ...\n", id="delete-delete"
        ),
        pytest.param(
            "@router.delete('/tickets/{id}')\nasync def remove_ticket(id: str) -> None: ...\n", id="delete-remove"
        ),
        pytest.param(
            "@router.delete('/tickets/{id}')\nasync def settle_ticket(id: str) -> None: ...\n", id="delete-set-prefix"
        ),
        pytest.param(
            "@router.patch('/tickets/{id}')\nasync def update_ticket(id: str) -> None: ...\n", id="patch-update"
        ),
        pytest.param(
            "@router.patch('/tickets/{id}')\nasync def removed_flag(id: str) -> None: ...\n", id="patch-removed-word"
        ),
        pytest.param(
            "@router.post('/tickets/create')\nasync def create_ticket() -> None: ...\n", id="post-owned-elsewhere"
        ),
        pytest.param("@router.get('/tickets/create')\nasync def create_ticket() -> None: ...\n", id="get-ignored"),
        pytest.param("async def update_ticket() -> None: ...\n", id="not-a-route"),
    ],
)
def test_near_misses(body: str) -> None:
    assert not _check(body)


def test_suppression_on_the_decorator_line() -> None:
    body = "@router.put('/x/create')  # sarj-noqa: SARJ690 -- external contract\nasync def save() -> None: ...\n"

    assert not _check(body)


@pytest.mark.parametrize(("path", "prefix"), [("tests/test_tickets.py", ""), ("app/tickets.py", "# @generated\n")])
def test_file_exclusions(path: str, prefix: str) -> None:
    body = "@router.put('/tickets/create')\nasync def save() -> None: ...\n"

    assert not _check(body, Path(path), prefix + _HEADER)


@pytest.mark.parametrize(
    "body",
    [
        pytest.param(
            "@router.patch('/tickets/{i}/hold')\nasync def put_on_hold(i: str) -> None: ...\n", id="patch-put-on-hold"
        ),
        pytest.param(
            "@router.delete('/tickets/{i}')\nasync def post_delete_cleanup(i: str) -> None: ...\n",
            id="delete-post-cleanup",
        ),
        pytest.param(
            "@router.delete('/tickets/{i}')\nasync def set_aside(i: str) -> None: ...\n", id="delete-set-aside"
        ),
        pytest.param(
            "@router.put('/tickets/create-or-update')\nasync def upsert() -> None: ...\n", id="put-create-or-update"
        ),
        pytest.param("@router.put('/tickets/create-batch')\nasync def save() -> None: ...\n", id="put-create-batch"),
    ],
)
def test_verbs_that_do_not_contradict(body: str) -> None:
    assert not _check(body)


def test_documented_examples() -> None:
    verify_native_rule(NoMethodContradictingRoute, analyze)
