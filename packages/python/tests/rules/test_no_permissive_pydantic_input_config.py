from pathlib import Path

import pytest

from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_permissive_pydantic_input_config import NoPermissivePydanticInputConfig


def test_reports_error_severity() -> None:
    source = (
        "from pydantic import BaseModel, ConfigDict\n"
        "class Settings(BaseModel):\n"
        "    model_config = ConfigDict(use_enum_values=True)\n"
    )
    [finding] = NoPermissivePydanticInputConfig().check(Path("app/settings.py"), source)
    assert finding.code == "SARJ708"
    assert finding.severity is Severity.ERROR


def test_resolves_module_config_constants_and_spread_overrides() -> None:
    flagged = (
        "from pydantic import BaseModel, ConfigDict\n"
        "_BASE = ConfigDict(use_enum_values=True)\n"
        "class Payload(BaseModel):\n"
        "    model_config = _BASE\n"
        "    name: str\n"
    )
    findings = NoPermissivePydanticInputConfig().check(Path("app/payload.py"), flagged)
    assert [(f.line, f.code) for f in findings] == [(3, "SARJ708")]

    overridden = (
        "from pydantic import BaseModel, ConfigDict\n"
        "_BASE = ConfigDict(use_enum_values=True)\n"
        "class Payload(BaseModel):\n"
        "    model_config = ConfigDict(**_BASE, use_enum_values=False)\n"
        "    name: str\n"
    )
    assert NoPermissivePydanticInputConfig().check(Path("app/payload.py"), overridden) == []


def test_generic_base_inherits_forbid_and_flags_permissive_defaulted_subclass() -> None:
    strict_child = (
        "from pydantic import BaseModel, ConfigDict\n"
        "class Envelope[T](BaseModel):\n"
        "    model_config = ConfigDict(frozen=True, extra='forbid')\n"
        "    item: T | None = None\n"
        "class StringEnvelope(Envelope[str]):\n"
        "    pass\n"
        "tool = pydantic_function_tool(StringEnvelope)\n"
    )
    assert NoPermissivePydanticInputConfig().check(Path("app/envelope.py"), strict_child) == []

    permissive_child = (
        "from pydantic import BaseModel\n"
        "class Envelope[T](BaseModel):\n"
        "    item: T | None = None\n"
        "class StringEnvelope(Envelope[str]):\n"
        "    pass\n"
        "tool = pydantic_function_tool(StringEnvelope)\n"
    )
    findings = NoPermissivePydanticInputConfig().check(Path("app/envelope.py"), permissive_child)
    assert [(f.line, f.code) for f in findings] == [(4, "SARJ708")]


def test_unwraps_nullable_union_batch_and_annotated_route_bodies() -> None:
    source = (
        "from typing import Annotated, Sequence\n"
        "from fastapi import APIRouter, Body, Depends\n"
        "from pydantic import BaseModel\n"
        "router = APIRouter()\n"
        "class CreateA(BaseModel):\n    name: str = 'a'\n"
        "class CreateB(BaseModel):\n    name: str = 'b'\n"
        "class BatchItem(BaseModel):\n    name: str = 'c'\n"
        "class NullableItem(BaseModel):\n    name: str = 'd'\n"
        "class InjectedContext(BaseModel):\n    tenant: str = 't'\n"
        "@router.post('/items')\n"
        "async def create(\n"
        "    union_body: CreateA | CreateB,\n"
        "    batch_body: Sequence[BatchItem],\n"
        "    dep_ann: Annotated[InjectedContext, Depends(get_ctx)],\n"
        "    optional_body: Annotated[NullableItem | None, Body(), 'meta'] = None,\n"
        "    ctx: InjectedContext = Depends(get_ctx),\n"
        ") -> None: ...\n"
    )
    findings = NoPermissivePydanticInputConfig().check(Path("app/routes.py"), source)
    assert [(f.line, f.code) for f in findings] == [(5, "SARJ708"), (7, "SARJ708"), (9, "SARJ708"), (11, "SARJ708")]


def test_checks_posonly_route_bodies_keyword_tool_models_and_aliased_markers() -> None:
    source = (
        "from typing import Annotated\n"
        "from fastapi import APIRouter, Depends as Dep\n"
        "from pydantic import BaseModel\n"
        "router = APIRouter()\n"
        "class PosBody(BaseModel):\n    name: str = 'a'\n"
        "class ToolArg(BaseModel):\n    query: str = 'b'\n"
        "class InjectedCtx(BaseModel):\n    tenant: str = 't'\n"
        "@router.post('/items')\n"
        "async def create(\n"
        "    body: PosBody,\n"
        "    /,\n"
        "    ctx_ann: Annotated[InjectedCtx, Dep(get_ctx)],\n"
        "    ctx_def: InjectedCtx = Dep(get_ctx),\n"
        ") -> None: ...\n"
        "tool = pydantic_function_tool(model=ToolArg)\n"
    )
    findings = NoPermissivePydanticInputConfig().check(Path("app/routes.py"), source)
    assert [(f.line, f.code) for f in findings] == [(5, "SARJ708"), (7, "SARJ708")]


def test_body_message_asks_for_a_caller_check_and_settings_message_names_dotenv_only() -> None:
    source = (
        "from pydantic import BaseModel\n"
        "from pydantic_settings import BaseSettings, SettingsConfigDict\n"
        "class ToolArg(BaseModel):\n    query: str = 'b'\n"
        "class Settings(BaseSettings):\n    model_config = SettingsConfigDict(extra='allow')\n"
        "tool = pydantic_function_tool(ToolArg)\n"
    )
    settings, body = NoPermissivePydanticInputConfig().check(Path("app/tools.py"), source)
    assert "every unrelated dotenv key is kept" in settings.message
    assert body.message.endswith("First check what deployed callers send: an unlisted key will be rejected.")


_ROUTE = (
    "from fastapi import APIRouter\n"
    "from {module} import {name}\n"
    "router = APIRouter()\n"
    "@router.post('/orders')\n"
    "async def create(\n"
    "    body: {annotation},\n"
    ") -> None: ...\n"
)
_FORBID = "    model_config = ConfigDict(extra='forbid')\n"
_MODEL = "from pydantic import BaseModel, ConfigDict\nclass Order(BaseModel):\n{config}    note: str = ''\n"


def _write(root: Path, files: dict[str, str]) -> None:
    (root / ".git").mkdir()
    for name, source in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")


def _route_findings(
    root: Path, files: dict[str, str], *, module: str = "shop.models", name: str = "Order", annotation: str = "Order"
) -> list[tuple[int, Severity]]:
    route = "api/shop/routes.py"
    source = _ROUTE.format(module=module, name=name, annotation=annotation)
    _write(root, {route: source, **files})
    return [(f.line, f.severity) for f in NoPermissivePydanticInputConfig().check(root / route, source)]


@pytest.mark.parametrize(
    ("name", "annotation"),
    [
        ("Order", "Order"),
        ("Order", "'Order'"),
        ("Order as Payload", "list[Payload] | None"),
    ],
    ids=["plain", "quoted", "renamed-batch"],
)
def test_warns_at_the_parameter_for_an_imported_body_model(tmp_path: Path, name: str, annotation: str) -> None:
    models = {"api/shop/models.py": _MODEL.format(config="")}
    assert _route_findings(tmp_path, models, name=name, annotation=annotation) == [(6, Severity.WARNING)]


def test_warns_for_a_model_reached_through_its_module(tmp_path: Path) -> None:
    models = {"api/shop/models.py": _MODEL.format(config="")}
    found = _route_findings(tmp_path, models, module="shop", name="models", annotation="models.Order")
    assert found == [(6, Severity.WARNING)]


@pytest.mark.parametrize(
    ("config", "expected"), [("    pass\n", [(6, Severity.WARNING)]), (_FORBID, [])], ids=["loose-base", "strict-base"]
)
def test_follows_a_reexport_and_reads_configuration_from_an_imported_base(
    tmp_path: Path, config: str, expected: list[tuple[int, Severity]]
) -> None:
    child = "from shop.base import Base\nclass Order(Base):\n    note: str = ''\n"
    files = {
        "api/shop/models.py": "from shop.orders import Order\n",
        "api/shop/orders.py": child,
        "api/shop/base.py": f"from pydantic import BaseModel, ConfigDict\nclass Base(BaseModel):\n{config}",
    }
    assert _route_findings(tmp_path, files) == expected


def test_finds_a_model_in_a_neighbouring_workspace_project(tmp_path: Path) -> None:
    files = {
        "api/pyproject.toml": "",
        "common/pyproject.toml": "",
        "common/shop/common/models.py": _MODEL.format(config=""),
    }
    assert _route_findings(tmp_path, files, module="shop.common.models") == [(6, Severity.WARNING)]


def test_stays_silent_when_two_neighbouring_projects_hold_the_module(tmp_path: Path) -> None:
    files = {"api/pyproject.toml": ""}
    for project in ("common", "legacy"):
        files[f"{project}/pyproject.toml"] = ""
        files[f"{project}/shop/common/models.py"] = _MODEL.format(config="")
    assert _route_findings(tmp_path, files, module="shop.common.models") == []


@pytest.mark.parametrize(
    "source",
    [
        "from vendor import CONFIG\nfrom pydantic import BaseModel\nclass Order(BaseModel, **CONFIG):\n    note: str = ''\n",
        "from vendor import Strict\n" + _MODEL.format(config="    class Config(Strict):\n        pass\n"),
        (
            "from pydantic import BaseModel\nclass Base(BaseModel):\n    note: str = ''\n"
            "class Order(Base):\n    note: str\n"
        ),
        _MODEL.format(config=_FORBID),
        _MODEL.format(config="    model_config = ConfigDict(extra='ignore')\n"),
        "from vendor import CONFIG\n" + _MODEL.format(config="    model_config = CONFIG\n"),
        "from vendor import Base\nclass Order(Base):\n    note: str = ''\n",
        "from pydantic import BaseModel\nclass Order(BaseModel):\n    note: str\n",
        "from dataclasses import dataclass\n@dataclass\nclass Order:\n    note: str = ''\n",
        "from pydantic import RootModel\nclass Order(RootModel[list[str]]):\n    root: list[str] = []\n",
    ],
    ids=[
        "unpacked-class-keywords",
        "inner-config-with-a-base",
        "default-dropped-by-the-child",
        "forbid",
        "explicit-ignore",
        "imported-config",
        "unknown-base",
        "no-default",
        "dataclass",
        "root-model",
    ],
)
def test_accepts_imported_body_types_it_cannot_fault(tmp_path: Path, source: str) -> None:
    assert _route_findings(tmp_path, {"api/shop/models.py": source}) == []


def test_ignores_an_imported_model_filled_by_a_dependency(tmp_path: Path) -> None:
    models = {"api/shop/models.py": _MODEL.format(config="")}
    assert _route_findings(tmp_path, models, annotation="Order = Depends(load)") == []


def test_ignores_a_model_filled_by_a_named_dependency(tmp_path: Path) -> None:
    source = (
        "from typing import Annotated\n"
        "from fastapi import APIRouter, Depends\n"
        "from shop.models import Order\n"
        "router = APIRouter()\n"
        "loaded = Depends(load)\n"
        "@router.post('/orders')\n"
        "async def create(first: Annotated[Order, loaded], second: Order = loaded) -> None: ...\n"
    )
    _write(tmp_path, {"api/shop/orders.py": source, "api/shop/models.py": _MODEL.format(config="")})
    assert NoPermissivePydanticInputConfig().check(tmp_path / "api/shop/orders.py", source) == []


def test_ignores_a_neighbouring_project_when_the_package_is_not_shared(tmp_path: Path) -> None:
    files = {
        "api/pyproject.toml": "",
        "api/shop/__init__.py": "",
        "common/pyproject.toml": "",
        "common/shop/common/models.py": _MODEL.format(config=""),
    }
    assert _route_findings(tmp_path, files, module="shop.common.models") == []


def test_leaves_settings_to_files_that_name_pydantic(tmp_path: Path) -> None:
    source = (
        "from fastapi import APIRouter\n"
        "from app.config import Base, SettingsConfigDict\n"
        "class Settings(Base):\n"
        "    model_config = SettingsConfigDict(extra='allow')\n"
    )
    assert NoPermissivePydanticInputConfig().check(tmp_path / "app/settings.py", source) == []


def test_warns_for_a_local_body_model_on_an_imported_base(tmp_path: Path) -> None:
    source = (
        "from fastapi import APIRouter\n"
        "from shop.models import Order\n"
        "class GiftOrder(Order):\n"
        "    wrap: bool = False\n"
        "router = APIRouter()\n"
        "@router.post('/gifts')\n"
        "async def create(body: GiftOrder) -> None: ...\n"
    )
    _write(tmp_path, {"api/shop/gifts.py": source, "api/shop/models.py": _MODEL.format(config="")})
    findings = NoPermissivePydanticInputConfig().check(tmp_path / "api/shop/gifts.py", source)
    assert [(f.line, f.severity) for f in findings] == [(7, Severity.WARNING)]
