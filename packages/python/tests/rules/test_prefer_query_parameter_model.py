from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from sarj_python_lint._file_context import PythonFileContext
from sarj_python_lint.rule_base import Severity, recorded_suppressions
from sarj_python_lint.rules.prefer_query_parameter_model import PreferQueryParameterModel


if TYPE_CHECKING:
    from pathlib import Path


_ROUTER = """\
from typing import Annotated
from fastapi import APIRouter, Query
router = APIRouter()
"""
_FORM_ROUTER = """\
from typing import Annotated
from fastapi import APIRouter, Form
router = APIRouter()
"""
_ANNOTATED = ", ".join(f"{name}: Annotated[str | None, Query()] = None" for name in "abcde")
_ANNOTATED_FORM = ", ".join(f"{name}: Annotated[str | None, Form()] = None" for name in "abcde")
_KEYWORDS = "a=a, b=b, c=c, d=d, e=e"


def _route(body: str, *, parameters: str = _ANNOTATED, decorator: str = "@router.get('/orders')") -> str:
    return f"{_ROUTER}{decorator}\nasync def list_orders({parameters}):\n    {body}\n"


def _form_route(body: str, *, parameters: str = _ANNOTATED_FORM, decorator: str = "@router.post('/orders')") -> str:
    return f"{_FORM_ROUTER}{decorator}\nasync def create_order({parameters}):\n    {body}\n"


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
    assert finding.severity is Severity.WARNING
    assert "Annotated[Model, Query()]" in finding.message
    assert source.splitlines()[finding.line - 1].startswith("async def list_orders(")


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(_form_route(f"return await save({_KEYWORDS})"), id="annotated-form-keywords"),
        pytest.param(
            _form_route(
                f"return await save({_KEYWORDS})",
                parameters=", ".join(f"{name}: str | None = Form(default=None)" for name in "abcde"),
            ),
            id="form-marker-as-default",
        ),
        pytest.param(
            _form_route(f"return await save({_KEYWORDS})")
            .replace("from fastapi import APIRouter, Form", "from fastapi import APIRouter, Form as F")
            .replace("Form()", "F()"),
            id="form-import-alias",
        ),
        pytest.param(
            _form_route(
                f"return await save({_KEYWORDS})",
                parameters=", ".join(f"{name}: Text = None" for name in "abcde"),
            ).replace("router =", "Text = Annotated[str | None, Form()]\nrouter ="),
            id="form-alias-in-file",
        ),
    ],
)
def test_reports_copied_form_parameters(tmp_path: Path, source: str) -> None:
    _project(tmp_path, "fastapi>=0.115")
    (finding,) = PreferQueryParameterModel().check(tmp_path / "api.py", source)
    assert finding.severity is Severity.WARNING
    assert "form parameters" in finding.message
    assert "Annotated[Model, Form()]" in finding.message
    assert source.splitlines()[finding.line - 1].startswith("async def create_order(")


@pytest.mark.parametrize(
    ("source", "expected_marker"),
    [
        pytest.param(
            (
                f"{_ROUTER}"
                f"async def list_orders({_ANNOTATED}):\n"
                f"    return await find({_KEYWORDS})\n"
                "router.add_api_route('/orders', list_orders, methods=['GET'])\n"
            ),
            "Query",
            id="top-level-add-api-route-query",
        ),
        pytest.param(
            (
                f"{_FORM_ROUTER}"
                f"async def create_order({_ANNOTATED_FORM}):\n"
                f"    return await save({_KEYWORDS})\n"
                "router.add_api_route('/orders', endpoint=create_order, methods=['POST'])\n"
            ),
            "Form",
            id="keyword-endpoint-add-api-route-form",
        ),
        pytest.param(
            (
                "from typing import Annotated\n"
                "from fastapi import APIRouter, Form\n"
                "class OrderRoutes:\n"
                f"    async def create_order(self, {_ANNOTATED_FORM}):\n"
                f"        return await save({_KEYWORDS})\n"
                "    def build(self) -> APIRouter:\n"
                "        router = APIRouter()\n"
                "        router.add_api_route('/orders', self.create_order, methods=['POST'])\n"
                "        return router\n"
            ),
            "Form",
            id="class-method-add-api-route-form",
        ),
        pytest.param(
            (
                f"{_ROUTER}"
                "def mount() -> None:\n"
                f"    async def list_orders({_ANNOTATED}):\n"
                f"        return await find({_KEYWORDS})\n"
                "    router.add_api_route('/orders', list_orders, methods=['GET'])\n"
            ),
            "Query",
            id="nested-function-add-api-route-query",
        ),
        pytest.param(
            (
                f"{_ROUTER}"
                "@router.get('/orders')\n"
                f"async def list_orders({_ANNOTATED}):\n"
                f"    return await find({_KEYWORDS})\n"
                "router.add_api_route('/orders-alias', list_orders, methods=['GET'])\n"
            ),
            "Query",
            id="decorated-and-add-api-route-deduplicated",
        ),
        pytest.param(
            (
                f"{_ROUTER}"
                "if True:\n"
                f"    async def list_orders({_ANNOTATED}):\n"
                f"        return await find({_KEYWORDS})\n"
                "    router.add_api_route('/orders', list_orders, methods=['GET'])\n"
            ),
            "Query",
            id="compound-if-add-api-route-query",
        ),
        pytest.param(
            (
                "from typing import Annotated\n"
                "from fastapi import APIRouter, Form\n"
                "class OrderRoutes:\n"
                "    router = APIRouter()\n"
                f"    async def create_order({_ANNOTATED_FORM}):\n"
                f"        return await save({_KEYWORDS})\n"
                "    router.add_api_route('/orders', create_order, methods=['POST'])\n"
            ),
            "Form",
            id="class-body-direct-add-api-route-form",
        ),
        pytest.param(
            (
                f"{_ROUTER}"
                "@router.get('/orders')\n"
                f"async def list_orders({_ANNOTATED}):\n"
                f"    return await find({_KEYWORDS})\n"
                "router.add_api_route('/orders-alias', list_orders, methods=['GET'])  # sarj-noqa: SARJ880 - alias\n"
            ),
            "Query",
            id="decorated-route-not-suppressed-by-add-api-route-comment",
        ),
    ],
)
def test_reports_add_api_route_handlers(tmp_path: Path, source: str, expected_marker: str) -> None:
    _project(tmp_path, "fastapi>=0.115")
    (finding,) = PreferQueryParameterModel().check(tmp_path / "api.py", source)
    assert finding.severity is Severity.WARNING
    assert f"Annotated[Model, {expected_marker}()]" in finding.message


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
            _form_route(f"return await save({_KEYWORDS})").replace(
                "from fastapi import APIRouter, Form", "from fastapi import APIRouter\nfrom forms import Form"
            ),
            id="form-of-another-library",
        ),
        pytest.param(
            (
                "from typing import Annotated\n"
                "from fastapi import APIRouter, Form, Query\n"
                "router = APIRouter()\n"
                "@router.post('/mixed')\n"
                "async def mixed(\n"
                "    a: Annotated[str | None, Query()] = None,\n"
                "    b: Annotated[str | None, Query()] = None,\n"
                "    c: Annotated[str | None, Query()] = None,\n"
                "    d: Annotated[str | None, Form()] = None,\n"
                "    e: Annotated[str | None, Form()] = None,\n"
                "):\n"
                f"    return await save({_KEYWORDS})\n"
            ),
            id="mixed-query-and-form-below-threshold-each",
        ),
        pytest.param(
            (
                "from typing import Annotated\n"
                "from fastapi import Form\n"
                "registry = CustomRegistry()\n"
                f"async def create_order({_ANNOTATED_FORM}):\n"
                f"    return await save({_KEYWORDS})\n"
                "registry.add_api_route('/orders', create_order, methods=['POST'])\n"
            ),
            id="non-fastapi-add-api-route",
        ),
        pytest.param(
            _route(f"return await find({_KEYWORDS})").replace(
                "async def list_orders(", "async def list_orders(  # sarj-noqa: SARJ880 - reason\n    "
            ),
            id="suppressed-on-def",
        ),
        pytest.param(
            _route(f"return await find({_KEYWORDS})").replace(
                "@router.get('/orders')", "@router.get('/orders')  # sarj-noqa: SARJ880 - reason"
            ),
            id="suppressed-on-decorator",
        ),
        pytest.param(
            (
                f"{_FORM_ROUTER}"
                f"async def create_order({_ANNOTATED_FORM}):\n"
                f"    return await save({_KEYWORDS})\n"
                "def mount(create_order) -> None:\n"
                "    router.add_api_route('/orders', create_order, methods=['POST'])\n"
            ),
            id="shadowed-add-api-route-endpoint",
        ),
        pytest.param(
            (
                f"{_FORM_ROUTER}"
                f"async def create_order({_ANNOTATED_FORM}):\n"
                f"    return await save({_KEYWORDS})\n"
                "def mount(routes) -> None:\n"
                "    for path, create_order in routes:\n"
                "        router.add_api_route(path, create_order, methods=['POST'])\n"
            ),
            id="for-target-shadows-add-api-route-endpoint",
        ),
        pytest.param(
            (
                f"{_FORM_ROUTER}"
                f"async def create_order({_ANNOTATED_FORM}):\n"
                f"    return await save({_KEYWORDS})\n"
                "def mount(routes) -> None:\n"
                "    _ = [router.add_api_route(p, create_order, methods=['POST']) for p, create_order in routes]\n"
            ),
            id="comprehension-shadows-add-api-route-endpoint",
        ),
        pytest.param(
            (
                f"{_FORM_ROUTER}"
                f"async def create_order({_ANNOTATED_FORM}):\n"
                f"    return await save({_KEYWORDS})\n"
                "register = lambda create_order: router.add_api_route('/orders', create_order, methods=['POST'])\n"
            ),
            id="lambda-shadows-add-api-route-endpoint",
        ),
        pytest.param(
            (
                f"{_FORM_ROUTER}"
                f"async def create_order({_ANNOTATED_FORM}):\n"
                f"    return await save({_KEYWORDS})\n"
                "router.add_api_route(*args, create_order, methods=['POST'])\n"
            ),
            id="starred-first-arg-in-add-api-route",
        ),
        pytest.param(
            (
                "from typing import Annotated\n"
                "from fastapi import APIRouter, Form\n"
                "class OrderRoutes:\n"
                f"    async def create_order(self, {_ANNOTATED_FORM}):\n"
                f"        return await save({_KEYWORDS})\n"
                "    @staticmethod\n"
                "    def build(self) -> APIRouter:\n"
                "        router = APIRouter()\n"
                "        router.add_api_route('/orders', self.create_order, methods=['POST'])\n"
                "        return router\n"
            ),
            id="staticmethod-self-not-class-receiver",
        ),
        pytest.param(
            (
                f"{_ROUTER}"
                "@router.get('/orders')\n"
                "async def list_orders(\n"
                f"    {_ANNOTATED},\n"
                "):  # sarj-noqa: SARJ880 - reason\n"
                f"    return await find({_KEYWORDS})\n"
            ),
            id="suppressed-on-closing-signature-line",
        ),
        pytest.param(
            (
                f"{_FORM_ROUTER}"
                f"async def create_order({_ANNOTATED_FORM}):\n"
                f"    return await save({_KEYWORDS})\n"
                "router.add_api_route('/orders', create_order, methods=['POST'])  # sarj-noqa: SARJ880 - reason\n"
            ),
            id="suppressed-on-add-api-route",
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


def test_old_fastapi_does_not_consume_suppression(tmp_path: Path) -> None:
    _project(tmp_path, "fastapi>=0.100")
    source = _route(f"return await find({_KEYWORDS})").replace(
        "async def list_orders(", "async def list_orders(  # sarj-noqa: SARJ880 - stale\n    "
    )
    context = PythonFileContext(tmp_path / "api.py", source)
    with recorded_suppressions() as uses:
        assert not PreferQueryParameterModel().check_context(context)
    assert not uses


def test_skips_syntax_error(tmp_path: Path) -> None:
    _project(tmp_path, "fastapi>=0.115")
    assert not PreferQueryParameterModel().check(tmp_path / "api.py", "from fastapi import Query\ndef broken(:\n")


@pytest.mark.parametrize("name", ["test_api.py", "tests/api.py", "conftest.py"])
def test_skips_tests(tmp_path: Path, name: str) -> None:
    _project(tmp_path, "fastapi>=0.115")
    assert not PreferQueryParameterModel().check(tmp_path / name, _route(f"return await find({_KEYWORDS})"))
