from pathlib import Path

from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_permissive_pydantic_input_config import NoPermissivePydanticInputConfig


def test_documented_examples() -> None:
    verify_native_rule(NoPermissivePydanticInputConfig, analyze)


def test_reports_error_severity() -> None:
    source = (
        "from pydantic import BaseModel, ConfigDict\n"
        "class Settings(BaseModel):\n"
        "    model_config = ConfigDict(use_enum_values=True)\n"
    )
    findings = NoPermissivePydanticInputConfig().check(Path("app/settings.py"), source)
    assert len(findings) == 1
    assert findings[0].code == "SARJ708"
    assert findings[0].severity is Severity.ERROR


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
