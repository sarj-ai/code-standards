from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from sarj_python_lint.rules.prefer_query_parameter_model import PreferQueryParameterModel


if TYPE_CHECKING:
    from pathlib import Path


_ROUTER = """\
from typing import Annotated
from fastapi import APIRouter, Query
router = APIRouter()
"""
_ANNOTATED = ", ".join(f"{name}: Annotated[str | None, Query()] = None" for name in "abcde")
_KEYWORDS = "a=a, b=b, c=c, d=d, e=e"


def _route(body: str, *, parameters: str = _ANNOTATED, decorator: str = "@router.get('/orders')") -> str:
    return f"{_ROUTER}{decorator}\nasync def list_orders({parameters}):\n    {body}\n"


def _project(root: Path, *dependencies: str) -> None:
    root.mkdir(exist_ok=True)
    (root / "pyproject.toml").write_text(
        f'[project]\nname = "example"\nversion = "0.1"\ndependencies = {list(dependencies)}\n'
    )


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(_route(f"return await find({_KEYWORDS})"), id="keywords"),
        pytest.param(_route("return await find(Filters(a, b, c, d, e))"), id="positional"),
        pytest.param(_route("return await find(a, b, c=c, d=d, e=e)"), id="mixed"),
        pytest.param(_route(f"return await find({_KEYWORDS}, tenant=tenant)"), id="more-arguments"),
        pytest.param(
            _route("return Filters.model_validate({'a': a, 'b': b, 'c': c, 'd': d, 'e': e, 'limit': 1})"),
            id="dictionary",
        ),
        pytest.param(
            _route(f"def compute():\n        return find({_KEYWORDS})\n    return await cached(compute)"), id="closure"
        ),
        pytest.param(
            _route(f"return find({_KEYWORDS})", parameters=", ".join(f"{name}: str = Query('')" for name in "abcde")),
            id="marker-as-default",
        ),
        pytest.param(
            _route(
                f"return find({_KEYWORDS})", parameters=", ".join(f"{name}: Text = None" for name in "abcde")
            ).replace("router =", "Text = Annotated[str | None, Query()]\nrouter ="),
            id="alias-in-the-file",
        ),
        pytest.param(
            _route(f"return find({_KEYWORDS})")
            .replace("from fastapi import APIRouter, Query", "from fastapi import APIRouter, Query as Q")
            .replace("Query()", "Q()"),
            id="import-alias",
        ),
    ],
)
def test_reports_copied_query_parameters(tmp_path: Path, source: str) -> None:
    _project(tmp_path, "fastapi>=0.115")
    (finding,) = PreferQueryParameterModel().check(tmp_path / "api.py", source)
    assert source.splitlines()[finding.line - 1].startswith("async def list_orders(")


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(_route("return await find(a=a, b=b, c=c, d=d)"), id="four-copied"),
        pytest.param(_route("find(a, b, c)\n    return await count(d, e)"), id="spread-over-two-calls"),
        pytest.param(_route("return await find(a=a, b=b, c=c, d=d, since=e)"), id="renamed"),
        pytest.param(_route("return await find(a=a, b=b, c=c, d=d, e=int(e))"), id="converted"),
        pytest.param(_route(f"e = e or 'x'\n    return await find({_KEYWORDS})"), id="assigned-again"),
        pytest.param(_route(f"return await find({_KEYWORDS})", decorator="@cached"), id="not-a-route"),
        pytest.param(
            _route(f"return await find({_KEYWORDS})", parameters=_ANNOTATED.replace("Query()", "Header()")).replace(
                "APIRouter, Query", "APIRouter, Header, Query"
            ),
            id="headers",
        ),
        pytest.param(
            _route(f"return await find({_KEYWORDS})").replace(
                "from fastapi import APIRouter, Query", "from fastapi import APIRouter\nfrom graph import Query"
            ),
            id="query-of-another-library",
        ),
        pytest.param(
            _route(f"return await find({_KEYWORDS})").replace(
                "async def list_orders(", "async def list_orders(  # sarj-noqa: SARJ880 - reason\n    "
            ),
            id="suppressed",
        ),
    ],
)
def test_accepts_other_routes(tmp_path: Path, source: str) -> None:
    _project(tmp_path, "fastapi>=0.115")
    assert not PreferQueryParameterModel().check(tmp_path / "api.py", source)


@pytest.mark.parametrize(
    ("requirement", "count"),
    [("fastapi>=0.115.2", 1), ("fastapi[standard]==0.168.3", 1), ("fastapi>=0.100", 0), ("starlette>=1", 0)],
)
def test_needs_a_fastapi_with_query_models(tmp_path: Path, requirement: str, count: int) -> None:
    _project(tmp_path, requirement)
    source = _route(f"return await find({_KEYWORDS})")
    assert len(PreferQueryParameterModel().check(tmp_path / "api.py", source)) == count


@pytest.mark.parametrize("name", ["test_api.py", "tests/api.py", "conftest.py"])
def test_skips_tests(tmp_path: Path, name: str) -> None:
    _project(tmp_path, "fastapi>=0.115")
    assert not PreferQueryParameterModel().check(tmp_path / name, _route(f"return await find({_KEYWORDS})"))
