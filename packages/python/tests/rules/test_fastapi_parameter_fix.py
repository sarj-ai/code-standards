from pathlib import Path
import subprocess

import pytest

from sarj_python_lint.autofix import fix_source


_PATH = Path("app/api.py")
_RULE = "fastapi-explicit-openapi-contract"
_IMPORTS = """\
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Body, Depends, File, Form, Header, Path, Query, UploadFile

from app.services import Kind, Service, get_service

LIMIT = 10
router = APIRouter()
"""


def _fixed(source: str) -> str:
    fixed = fix_source(_PATH, source, rule_ids=[_RULE])
    assert fix_source(_PATH, fixed, rule_ids=[_RULE]) == fixed
    return fixed


def _route(parameters: str, *, path: str = "/calls/{call_id}", method: str = "post") -> str:
    return f'{_IMPORTS}\n\n@router.{method}("{path}", status_code=200)\nasync def handle({parameters}): ...\n'


def test_markers_move_into_annotated(subtests: pytest.Subtests) -> None:
    for case, before, after in [
        ("path", "call_id: UUID", "call_id: Annotated[UUID, Path()]"),
        ("path-marker", "call_id: str = Path(..., min_length=3)", "call_id: Annotated[str, Path(min_length=3)]"),
        ("positional-default", "a: int | None = Query(None, ge=1)", "a: Annotated[int | None, Query(ge=1)] = None"),
        ("named-default", "a: float = Form(gt=0, default=-1.5)", "a: Annotated[float, Form(gt=0)] = -1.5"),
        ("required", "a: str = Form(...)", "a: Annotated[str, Form()]"),
        ("no-default", "a: UploadFile = File()", "a: Annotated[UploadFile, File()]"),
        ("dependency", "a: Service = Depends(get_service)", "a: Annotated[Service, Depends(get_service)]"),
        ("parenthesized-argument", "a: int = Query(1, le=(LIMIT))", "a: Annotated[int, Query(le=(LIMIT))] = 1"),
        (
            "non-ascii-text",
            'a: str = Query("é", description="ü"), b: str = Query("ö")',
            'a: Annotated[str, Query(description="ü")] = "é", b: Annotated[str, Query()] = "ö"',
        ),
        (
            "literal-alias",
            'a: str | None = Header(None, alias="X-Trace")',
            'a: Annotated[str | None, Header(alias="X-Trace")] = None',
        ),
        (
            "several-lines",
            "\n    a: str | None = Header(\n        None,\n        max_length=LIMIT,\n    ),\n",
            "\n    a: Annotated[str | None, Header(max_length=LIMIT)] = None,\n",
        ),
        (
            "dependencies-in-a-row",
            "a: Service = Depends(get_service), b: Service = Depends(get_service)",
            "a: Annotated[Service, Depends(get_service)], b: Annotated[Service, Depends(get_service)]",
        ),
        (
            "keyword-only-parameters-in-any-order",
            "*, a: int = Query(1), b: Service = Depends(get_service)",
            "*, a: Annotated[int, Query()] = 1, b: Annotated[Service, Depends(get_service)]",
        ),
        (
            "required-after-optional-stays",
            "a: int = Query(1), b: Service = Depends(get_service)",
            "a: Annotated[int, Query()] = 1, b: Service = Depends(get_service)",
        ),
    ]:
        with subtests.test(case=case):
            assert _fixed(_route(before)) == _route(after)


def test_unproven_parameters_stay(subtests: pytest.Subtests) -> None:
    for case, parameters in [
        ("inferred-query", "limit: int = 10"),
        ("inferred-body", "body: Service"),
        ("imported-type-may-carry-metadata", "a: Kind = Form(None)"),
        ("imported-path-type", "call_id: Kind"),
        ("quoted-type", 'a: "str" = Form("x")'),
        ("wrong-default-type", "a: str = Form(None)"),
        ("mutable-default", "a: list[str] = Query([])"),
        ("named-default", "a: int = Query(LIMIT)"),
        ("union-with-an-imported-name", "a: Service | None = Depends(get_service)"),
        ("default-factory", "a: int = Query(default_factory=int)"),
        ("call-in-marker", "a: Service = Depends(get_service())"),
        ("lambda", "a: Service = Depends(lambda: None)"),
        ("unpacked-arguments", "a: int = Query(1, **{'ge': 1})"),
        ("comment", "\n    a: int = Query(  # page size\n        1\n    ),\n"),
        ("suppression", "\n    a: int = Query(1),  # type: ignore[assignment]\n"),
        ("parenthesized-default", "a: int = (Query(1))"),
        ("parenthesized-type", "a: (int) = Query(1)"),
        ("dependency-on-a-path-name", "call_id: UUID = Depends(get_service)"),
        ("alias-from-a-constant", "a: str | None = Header(None, alias=LIMIT)"),
        ("alias-of-a-path-name", "a: str | None = Header(None, alias='call_id')"),
        ("nullable-path", "call_id: str | None"),
        ("path-marker-outside-the-route", "a: str = Path(...)"),
        ("schema-erasing-type", "a: dict[str, str] = Body(...)"),
    ]:
        with subtests.test(case=case):
            source = _route(parameters)
            assert _fixed(source) == source


def test_body_marker_on_get_stays() -> None:
    source = _route("a: str = Form('x')", method="get")
    assert _fixed(source) == source


def test_unproven_modules_stay(subtests: pytest.Subtests) -> None:
    route = _route("a: Service = Depends(get_service)")
    header = "from app.services import Kind, Service, get_service\n"
    for case, source in [
        (
            "type-checking-import",
            route.replace(header, f"from typing import TYPE_CHECKING\n\nif TYPE_CHECKING:\n    {header}"),
        ),
        ("rebound-provider", f"{route}\n\nget_service = None\n"),
        ("type-defined-below", f"{route.replace('Kind, Service', 'Kind')}\n\nclass Service: ...\n"),
        ("string-alias", route.replace(header, f"{header.replace('Service, ', '')}Service = 'app.Service'\n")),
        ("other-decorator", route.replace("async def", "@traced\nasync def")),
        ("handler-called", f"{route}\n\nasync def again():\n    return await handle()\n"),
        ("registered-again", f"{route}\n\nrouter.add_api_route('/other', handle)\n"),
        (
            "suppressed",
            route.replace("status_code=200)\nasync def", "status_code=200)\nasync def").replace(
                "): ...", "): ...  # sarj-noqa: SARJ094 -- pinned."
            ),
        ),
        ("annotated-taken", route.replace("Annotated, ", "").replace("LIMIT", "Annotated")),
        (
            "parameters-class",
            route.replace("Depends, File", "File").replace("LIMIT", "from fastapi.params import Depends\nLIMIT"),
        ),
    ]:
        with subtests.test(case=case):
            assert _fixed(source) == source


def test_method_called_through_its_class_stays() -> None:
    source = (
        f"{_IMPORTS}\n\nclass Api:\n"
        '    @router.get("/calls/{call_id}", status_code=200)\n'
        "    def one(call_id: str, _user: Service = Depends(get_service)) -> str: ...\n\n"
        '    @router.get("/calls", status_code=200)\n'
        "    def many() -> list[str]:\n"
        '        return [Api.one("a")]\n'
    )
    assert _fixed(source) == source


def test_local_provider_in_an_enclosing_function_stays() -> None:
    source = (
        f"{_IMPORTS}\n\ndef build(get_service):\n"
        '    @router.get("/calls", status_code=200)\n'
        "    async def handle(a: Service = Depends(get_service)): ...\n"
    )
    assert _fixed(source) == source


def test_every_route_must_name_the_path_parameter() -> None:
    source = _route("call_id: str").replace("@router", '@router.get("/calls", status_code=200)\n@router', 1)
    assert _fixed(source) == source


def test_missing_imports_are_added(subtests: pytest.Subtests) -> None:
    handler = '\n\n@router.get("/calls/{call_id}", status_code=200)\nasync def handle(call_id: str): ...\n'
    fixed_handler = handler.replace("str", "Annotated[str, Path()]")
    for case, imports, fixed in [
        (
            "both",
            "import re\n\nfrom fastapi import APIRouter, Query\n\nrouter = APIRouter()\n",
            (
                "import re\nfrom typing import Annotated\n\nfrom fastapi import APIRouter, Path, Query\n\n"
                "router = APIRouter()\n"
            ),
        ),
        (
            "crlf",
            "import re\r\n\r\nfrom fastapi import APIRouter\r\n\r\nrouter = APIRouter()\r\n",
            (
                "import re\r\nfrom typing import Annotated\r\n\r\nfrom fastapi import APIRouter, Path\r\n\r\n"
                "router = APIRouter()\r\n"
            ),
        ),
    ]:
        with subtests.test(case=case):
            assert _fixed(imports + handler) == fixed + fixed_handler


def test_existing_aliases_are_used_and_other_paths_refused(subtests: pytest.Subtests) -> None:
    handler = '\n\nrouter = APIRouter()\n\n\n@router.get("/calls/{call_id}", status_code=200)\nasync def handle(call_id: str): ...\n'
    for case, imports, marker in [
        ("alias", "from typing import Annotated\n\nfrom fastapi import APIRouter, Path as Route\n", "Route()"),
        ("pathlib", "from pathlib import Path\nfrom typing import Annotated\n\nfrom fastapi import APIRouter\n", None),
        ("no-fastapi-import", "from typing import Annotated\n\nfrom fastapi.routing import APIRouter\n", None),
    ]:
        with subtests.test(case=case):
            expected = handler if marker is None else handler.replace("str", f"Annotated[str, {marker}]")
            assert _fixed(imports + handler) == imports + expected


_ROUTER = """\
from typing import Annotated

from fastapi import APIRouter, Body, Path

from app.models import AnyId, CallId, Generic, Maybe, Mixed, Plain, Row, Settings, Tagged
from elsewhere import Unknown

router = APIRouter()


@router.{method}("/calls/{{call_id}}", status_code=200)
async def handle({parameters}): ...
"""
_MODELS = """\
from typing import Annotated, NewType

from fastapi import Path
from pydantic import AfterValidator, BaseModel, Field
from pydantic_settings import BaseSettings

RawId = NewType("RawId", str)
CallId = Annotated[RawId, AfterValidator(str)]
Maybe = Annotated[str | None, AfterValidator(str)]
Tagged = Annotated[str, Path(min_length=3)]
AnyId = Annotated[str, Field(min_length=3)]


class Base(BaseModel):
    name: str


class Row(Base, frozen=True):
    pass


class Generic[T](BaseModel):
    item: T


class Mixed(BaseModel, str):
    pass


class Plain:
    pass


class Settings(BaseSettings):
    pass
"""


def _fixed_checkout(root: Path, parameters: str, method: str) -> str:
    (root / "app").mkdir(exist_ok=True)
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    (root / "app/models.py").write_text(_MODELS, encoding="utf-8")
    source = _ROUTER.format(parameters=parameters, method=method)
    path = root / "app/api.py"
    path.write_text(source, encoding="utf-8")
    fixed = fix_source(path, source, rule_ids=[_RULE])
    assert fix_source(path, fixed, rule_ids=[_RULE]) == fixed
    return fixed


def test_marks_bodies_and_paths_whose_type_another_file_declares(tmp_path: Path, subtests: pytest.Subtests) -> None:
    for before, after in (
        ("body: Row", "body: Annotated[Row, Body()]"),
        ("body: Row, other: Row", "body: Annotated[Row, Body()], other: Annotated[Row, Body()]"),
        ("call_id: CallId", "call_id: Annotated[CallId, Path()]"),
    ):
        with subtests.test(before):
            expected = _ROUTER.format(parameters=after, method="post")
            assert _fixed_checkout(tmp_path, before, "post") == expected


def test_leaves_types_that_prove_no_body_or_path(tmp_path: Path, subtests: pytest.Subtests) -> None:
    for parameters, method in (
        ("body: Row", "get"),
        ("body: Generic", "post"),
        ("body: Mixed", "post"),
        ("body: Plain", "post"),
        ("body: Settings", "post"),
        ("body: Unknown", "post"),
        ("body: list[Row]", "post"),
        ("body: Row | None", "post"),
        ("body: CallId", "post"),
        ("call_id: Row", "post"),
        ("call_id: Maybe", "get"),
        ("call_id: Tagged", "get"),
        ("call_id: AnyId", "get"),
        ("call_id: Unknown", "get"),
    ):
        with subtests.test(parameters, method=method):
            expected = _ROUTER.format(parameters=parameters, method=method)
            assert _fixed_checkout(tmp_path, parameters, method) == expected


def test_never_overrides_a_marker_behind_an_alias(tmp_path: Path, subtests: pytest.Subtests) -> None:
    (tmp_path / "app").mkdir()
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    head = "from typing import Annotated, NewType\nfrom fastapi import Depends, Form, Path, Query\n"
    head += "from pydantic import AfterValidator, BaseModel\n\n\nclass User(BaseModel):\n    name: str\n\n\n"
    head += "def require(): ...\n\n\nAUTH = Depends(require)\n"
    for alias in (
        "Own = User",
        "Own = Annotated[User, Query()]",
        "Own = Annotated[User, Form()]",
        "Own = Annotated[User, AUTH]",
        "Own = Annotated[User, require()]",
        "Base = Annotated[User, Depends(require)]\nOwn = Annotated[Base, 'admin']",
        "type Own = Annotated[User, Query()]",
        "Tagged = Annotated[str, Query()]\nOwn = Annotated[Tagged, AfterValidator(str)]",
        "Tagged = NewType('Tagged', Annotated[str, Query()])\nOwn = Annotated[Tagged, AfterValidator(str)]",
    ):
        (tmp_path / "app/auth.py").write_text(f"{head}{alias}\n", encoding="utf-8")
        for name in ("user", "call_id"):
            source = _ROUTER.format(parameters=f"{name}: Own", method="post").replace("elsewhere", "app.auth")
            source = source.replace("import Unknown", "import Own")
            with subtests.test(alias, name=name):
                assert fix_source(tmp_path / "app/api.py", source, rule_ids=[_RULE]) == source


@pytest.mark.parametrize(
    ("before", "after", "more", "written"),
    [
        pytest.param("", "", {}, "Annotated[User, Body()]", id="plain"),
        pytest.param("def authed(c): ...\n\n\n@authed\n", "", {}, "User", id="decorated"),
        pytest.param("", "\n\nglobals()['User'] = wrap(User)\n", {}, "User", id="rebound"),
        pytest.param("", "\n\ndef __getattr__(name): ...\n", {}, "User", id="built on access"),
        pytest.param("", "", {"libs/src/shared/auth.py": "User = object\n"}, "User", id="two files of that name"),
    ],
)
def test_leaves_a_model_that_may_be_another_object(
    tmp_path: Path, before: str, after: str, more: dict[str, str], written: str
) -> None:
    model = f"from pydantic import BaseModel\n\n\n{before}class User(BaseModel):\n    name: str\n{after}"
    head = "from fastapi import APIRouter, Body\nfrom typing import Annotated\n\nfrom shared.auth import User\n\n"
    api = (
        head + "router = APIRouter()\n\n\n@router.post('/users', status_code=200)\nasync def handle(user: User): ...\n"
    )
    for name, text in {"app/shared/auth.py": model, "app/api.py": api, "app/shared/routes.py": api, **more}.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text, encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "add", "."], check=True)
    for name in ("app/api.py", "app/shared/routes.py"):
        fixed = fix_source(tmp_path / name, api, rule_ids=[_RULE])
        assert fixed == api.replace("user: User", f"user: {written}")


def test_every_route_must_take_a_body(subtests: pytest.Subtests) -> None:
    model = "class Row(BaseModel):\n    name: str\n\n\n"
    for case, routes, name, fixable in (
        ("two posts", ('post("/a"', 'put("/b"'), "row", True),
        ("get and post", ('post("/a"', 'get("/b"'), "row", False),
        ("named in one path", ('post("/a"', 'post("/b/{row}"'), "row", False),
    ):
        head = _IMPORTS.replace("from fastapi", "from pydantic import BaseModel\nfrom fastapi", 1) + "\n\n" + model
        source = head + "".join(f"@router.{route}, status_code=200)\n" for route in routes)
        source += f"async def handle({name}: Row): ...\n"
        with subtests.test(case):
            expected = source.replace("row: Row", "row: Annotated[Row, Body()]") if fixable else source
            assert _fixed(source) == expected
