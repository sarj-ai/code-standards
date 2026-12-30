from pathlib import Path

import pytest

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.autofix import fix_source
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.route_nominal_parameter import PreferNominalRouteParameter


_IDS = (
    "from typing import NewType\n"
    "from uuid import UUID\n\n"
    'ShipmentId = NewType("ShipmentId", str)\n'
    'DepotId = NewType("DepotId", UUID)\n'
    'CarrierId = NewType("CarrierId", str)\n'
)
_VALIDATION = (
    "from typing import Annotated\n"
    "import uuid\n\n"
    "from pydantic import AfterValidator\n\n"
    "from app.ids import ShipmentId\n\n\n"
    "def _canonical(value: str) -> str:\n"
    "    return str(uuid.UUID(value))\n\n\n"
    "ValidatedUuidStr = Annotated[str, AfterValidator(_canonical)]\n"
    "ValidatedShipmentId = Annotated[ShipmentId, AfterValidator(_canonical)]\n"
)
_DEPENDENCIES = """\
from typing import Annotated

from fastapi import Security as Provide


def current() -> str:
    return "shipment"


def imported(value: object) -> object:
    return value


Current = Annotated[str, Provide(current)]
Chained = Annotated[Current, "shipment"]
"""


def _analyze(tmp_path: Path, routes: str, severity: Severity = Severity.ERROR) -> list[str]:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "fixture"\n', encoding="utf-8")
    files = {
        "app/__init__.py": "",
        "app/dependencies.py": _DEPENDENCIES,
        "app/ids.py": _IDS,
        "app/validation.py": _VALIDATION,
        "app/routes.py": routes,
    }
    paths: list[Path] = []
    for name, source in files.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source)
        paths.append(path)
    diagnostics = analyze([PreferNominalRouteParameter.id], paths)
    assert all(diagnostic.severity is severity for diagnostic in diagnostics)
    return sorted(f"{diagnostic.path.name}:{diagnostic.line}" for diagnostic in diagnostics)


def test_reports_imported_validated_alias_and_uuid_query(tmp_path: Path) -> None:
    routes = (
        "from typing import Annotated\n"
        "from uuid import UUID\n\n"
        "from fastapi import APIRouter, Path, Query\n\n"
        "from app.ids import DepotId, ShipmentId\n"
        "from app.validation import ValidatedUuidStr\n\n"
        "router = APIRouter()\n"
        'ShipmentIdPath = Annotated[ValidatedUuidStr, Path(description="Shipment id.")]\n\n\n'
        "def load(shipment_id: ShipmentId, depot_id: DepotId | None = None) -> None: ...\n\n\n"
        '@router.get("/shipments/{shipment_id}")\n'
        "async def show(shipment_id: ValidatedUuidStr) -> None:\n"
        "    load(ShipmentId(shipment_id))\n\n\n"
        '@router.delete(path="/shipments/{shipment_id}")\n'
        "async def remove(shipment_id: ShipmentIdPath, depot: Annotated[UUID, Query()]) -> None:\n"
        "    load(ShipmentId(shipment_id), DepotId(depot))\n"
    )
    assert _analyze(tmp_path, routes) == ["routes.py:17", "routes.py:22", "routes.py:22"]


def test_silent_on_nominal_optional_injected_reassigned_and_mismatched(tmp_path: Path) -> None:
    routes = (
        "from typing import Annotated\n\n"
        "from fastapi import APIRouter, Depends\n\n"
        "from app.ids import DepotId, ShipmentId\n"
        "from app.validation import ValidatedShipmentId\n\n"
        "router = APIRouter()\n\n\n"
        "def current_shipment() -> str:\n"
        '    return "s"\n\n\n'
        "def load(shipment_id: ShipmentId) -> None: ...\n\n\n"
        '@router.get("/a/{shipment_id}")\n'
        "async def nominal(shipment_id: ValidatedShipmentId) -> None:\n"
        "    load(ShipmentId(shipment_id))\n\n\n"
        '@router.get("/b")\n'
        "async def optional(shipment_id: str | None = None) -> None:\n"
        "    if shipment_id is not None:\n"
        "        load(ShipmentId(shipment_id))\n\n\n"
        '@router.get("/c")\n'
        "async def injected(shipment_id: Annotated[str, Depends(current_shipment)]) -> None:\n"
        "    load(ShipmentId(shipment_id))\n\n\n"
        '@router.get("/d/{shipment_id}")\n'
        "async def reassigned(shipment_id: str) -> None:\n"
        "    shipment_id = shipment_id.strip()\n"
        "    load(ShipmentId(shipment_id))\n\n\n"
        '@router.get("/e/{depot_id}")\n'
        "async def mismatched(depot_id: str) -> None:\n"
        "    print(DepotId(depot_id))\n\n\n"
        '@router.get("/f/{shipment_id}")\n'
        "async def shadowed(shipment_id: str) -> None:\n"
        "    load(ShipmentId(shipment_id))\n"
        "    print([shipment_id for shipment_id in ()])\n\n\n"
        '@router.get("/g/{shipment_id}")\n'
        "async def unused(shipment_id: str) -> None: ...\n"
    )
    assert _analyze(tmp_path, routes) == []


def test_excludes_injection_through_annotation_layers(tmp_path: Path) -> None:
    routes = """\
from typing import Annotated

from fastapi import APIRouter, Depends as Inject, Path, Security

from app.dependencies import Chained
from app.ids import ShipmentId

router = APIRouter()


def current() -> str:
    return "shipment"


Current = Annotated[str, Security(current)]
ChainedCurrent = Annotated[Current, "shipment"]


@router.get("/shipments/{path_id}")
def show(
    path_id: Annotated[str, Path()],
    local: Current,
    chained: ChainedCurrent,
    imported: Chained,
    renamed: Annotated[str, Inject(current)],
    nested: Annotated[Annotated[str, Inject(current)], "shipment"],
    default: str = Security(current),
) -> tuple[ShipmentId, ...]:
    return (
        ShipmentId(path_id),
        ShipmentId(local),
        ShipmentId(chained),
        ShipmentId(imported),
        ShipmentId(renamed),
        ShipmentId(nested),
        ShipmentId(default),
    )
"""
    assert _analyze(tmp_path, routes) == ["routes.py:21"]


def test_keeps_non_fastapi_metadata_and_skips_unresolved_aliases(tmp_path: Path) -> None:
    routes = """\
from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter

from app.ids import ShipmentId
from app.unavailable import Unavailable

router = APIRouter()


def Depends() -> str:
    return "metadata"


Client = Annotated[str, Depends()]
CycleA = Annotated["CycleB", "a"]
CycleB = Annotated[CycleA, "b"]


@router.get("/shipments/{client}")
def show(client: Client, cycle: CycleA, unavailable: Unavailable) -> tuple[ShipmentId, ...]:
    return ShipmentId(client), ShipmentId(cycle), ShipmentId(unavailable)
"""
    assert _analyze(tmp_path, routes) == ["routes.py:23"]


def test_skips_aliased_default_depends_and_handles_qualified_builtins_carrier(tmp_path: Path) -> None:
    routes = """\
import builtins

from fastapi import APIRouter, Depends as Dep

from app.ids import ShipmentId

router = APIRouter()


def current() -> str:
    return "shipment"


def load(shipment_id: ShipmentId) -> None: ...


@router.get("/shipments/{shipment_id}")
async def show(shipment_id: builtins.str, injected: str = Dep(current)) -> None:
    load(ShipmentId(shipment_id))
    load(ShipmentId(injected))
"""
    assert _analyze(tmp_path, routes) == ["routes.py:18"]


def _fixed(tmp_path: Path, routes: str) -> str:
    _analyze(tmp_path, routes)
    path = tmp_path / "app" / "routes.py"
    fixed = fix_source(path, routes, rule_ids=[PreferNominalRouteParameter.id])
    path.write_text(fixed)
    assert fix_source(path, fixed, rule_ids=[PreferNominalRouteParameter.id]) == fixed
    return fixed


def test_fix_declares_the_imported_newtype_and_drops_every_wrap(tmp_path: Path) -> None:
    routes = """\
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Path

from app.ids import DepotId, ShipmentId


class Routes:
    def build(self) -> APIRouter:
        router = APIRouter()

        @router.get("/é/{shipment_id}/{depot_id}")
        async def move(
            shipment_id: Annotated[str, Path(description="é")], depot_id: UUID, note: str
        ) -> str:
            await self.client.move(
                ShipmentId(
                    shipment_id
                ), DepotId(depot_id)
            )
            await self.client.log("é", ShipmentId(shipment_id))
            return note

        return router
"""
    assert _fixed(tmp_path, routes) == (
        routes.replace("Annotated[str,", "Annotated[ShipmentId,")
        .replace("ShipmentId(\n                    shipment_id\n                )", "shipment_id")
        .replace("ShipmentId(shipment_id)", "shipment_id")
        .replace("depot_id: UUID", "depot_id: DepotId")
        .replace("DepotId(depot_id)", "depot_id")
    )
    assert _analyze(tmp_path, _fixed(tmp_path, routes)) == []


_ROUTE = """\
from typing import Annotated

from fastapi import APIRouter

from app.ids import ShipmentId

router = APIRouter()


@router.get("/shipments/{shipment_id}")
async def show(shipment_id: str) -> ShipmentId:
    return ShipmentId(shipment_id)
"""


@pytest.mark.parametrize(
    ("before", "after"),
    [
        pytest.param("(shipment_id: str)", '(shipment_id: str = "s")', id="default"),
        pytest.param("(shipment_id: str)", '(*, shipment_id: str = "s")', id="keyword-default"),
        pytest.param("(shipment_id: str)", '(shipment_id: "str")', id="quoted-annotation"),
        pytest.param("return ShipmentId(shipment_id)", "return ShipmentId(  # raw\n        shipment_id)", id="comment"),
        pytest.param("@router.get(", "@traced\n@router.get(", id="other-decorator"),
        pytest.param("    return Ship", "    from app.ids import ShipmentId\n    return Ship", id="local-import"),
        pytest.param("router = APIRouter()\n", "router = APIRouter()\nhandlers = [lambda: show]\n", id="read-handler"),
    ],
)
def test_reports_without_a_fix(tmp_path: Path, before: str, after: str) -> None:
    routes = _ROUTE.replace(before, after)
    assert len(_analyze(tmp_path, routes)) == 1
    assert _fixed(tmp_path, routes) == routes


def test_no_fix_for_a_carrier_behind_an_alias(tmp_path: Path) -> None:
    routes = _ROUTE.replace("(shipment_id: str)", "(shipment_id: Shipment)").replace(
        "router = APIRouter()\n", "router = APIRouter()\nShipment = Annotated[str, 1]\n"
    )
    assert len(_analyze(tmp_path, routes)) == 1
    assert _fixed(tmp_path, routes) == routes


def test_no_fix_when_the_newtype_is_bound_below_the_handler(tmp_path: Path) -> None:
    routes = _ROUTE.replace("from app.ids import ShipmentId\n\n", "") + "\n\nfrom app.ids import ShipmentId\n"
    assert len(_analyze(tmp_path, routes)) == 1
    assert _fixed(tmp_path, routes) == routes


@pytest.mark.parametrize("shadow", ["ShipmentId = int", "ShipmentId: int = 3", "def ShipmentId(self) -> None: ..."])
def test_no_fix_when_a_class_attribute_shadows_the_newtype(tmp_path: Path, shadow: str) -> None:
    header, handler = _ROUTE.split("@router.get", maxsplit=1)
    body = f"{shadow}\n\n@router.get{handler}".replace("\n", "\n    ").rstrip()
    routes = f"{header}class Routes:\n    {body}\n"
    assert len(_analyze(tmp_path, routes)) == 1
    assert _fixed(tmp_path, routes) == routes


@pytest.mark.parametrize(
    "rebinding",
    [
        'match "a":\n        case str() as shipment_id:\n            pass',
        "try:\n        pass\n    except ValueError as shipment_id:\n        pass",
        "import json as shipment_id",
    ],
)
def test_no_fix_when_the_handler_rebinds_the_parameter(tmp_path: Path, rebinding: str) -> None:
    routes = _ROUTE.replace("    return Ship", f"    {rebinding}\n    return Ship")
    assert _fixed(tmp_path, routes) == routes


_DEPOT = """\
from fastapi import APIRouter

from app.ids import DepotId
{imported}
router = APIRouter()


{owner}
    {shadow}

    @router.get("/depots/{{depot}}")
    def show(depot: UUID) -> DepotId:
        return DepotId(depot)
"""


@pytest.mark.parametrize(
    ("imported", "owner", "shadow"),
    [
        pytest.param("from uuid import UUID", "class Routes:", "UUID = str", id="class-attribute"),
        pytest.param("from uuid import UUID", "def build() -> None:", "UUID = str", id="local"),
        pytest.param("from uuid import UUID", "def build() -> None:", "from app.compat import UUID", id="local-import"),
        pytest.param("from uuid import UUID", "class Routes[UUID]:", "pass", id="type-parameter"),
        pytest.param(
            "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    from uuid import UUID\n"
            "else:\n    from app.compat import UUID",
            "class Routes:",
            "pass",
            id="type-checking",
        ),
    ],
)
def test_no_fix_when_the_carrier_is_shadowed(tmp_path: Path, imported: str, owner: str, shadow: str) -> None:
    routes = _DEPOT.format(imported=imported, owner=owner, shadow=shadow)
    assert _fixed(tmp_path, routes) == routes


@pytest.mark.parametrize(
    "shadow",
    [
        "str = Annotated[int, 1]",
        "def str() -> None: ...",
        "class str: ...",
        "if router:\n    str = int",
        "def swap() -> None:\n    global str\n    str = int",
    ],
)
def test_no_fix_when_a_builtin_carrier_is_shadowed(tmp_path: Path, shadow: str) -> None:
    routes = _ROUTE.replace("router = APIRouter()\n", f"router = APIRouter()\n{shadow}\n")
    assert _fixed(tmp_path, routes) == routes


def test_fixes_a_uuid_handler_inside_a_builder(tmp_path: Path) -> None:
    routes = _DEPOT.format(imported="from uuid import UUID", owner="def build() -> None:", shadow="pass")
    assert _fixed(tmp_path, routes) == routes.replace("depot: UUID", "depot: DepotId").replace(
        "return DepotId(depot)", "return depot"
    )


def test_no_fix_for_a_dotted_newtype(tmp_path: Path) -> None:
    routes = _ROUTE.replace("from app.ids import ShipmentId", "from app import ids").replace(
        "ShipmentId", "ids.ShipmentId"
    )
    assert len(_analyze(tmp_path, routes)) == 1
    assert _fixed(tmp_path, routes) == routes


_RENDERED = """\
from typing import Annotated
import uuid
from uuid import UUID

from fastapi import APIRouter, Depends, Path, Query

from app.ids import CarrierId, DepotId, ShipmentId

router = APIRouter()


@router.get("/shipments/{shipment_id}")
async def show(shipment_id: Annotated[UUID, Path()]) -> ShipmentId:
    return ShipmentId(str(shipment_id))


{second}
"""


@pytest.mark.parametrize(
    "second",
    [
        pytest.param(
            '@router.delete("/shipments/{shipment_id}")\n'
            "async def remove(shipment_id: uuid.UUID) -> ShipmentId:\n"
            "    return ShipmentId(str(shipment_id))",
            id="qualified-uuid",
        ),
        pytest.param(
            '@router.get("/labels")\n'
            "async def labels(shipment: Annotated[UUID, Query()]) -> list[ShipmentId]:\n"
            "    return [ShipmentId(str(shipment)), ShipmentId(str(shipment))]",
            id="query-read-twice",
        ),
        pytest.param(
            "class Routes:\n"
            "    def build(self) -> None:\n"
            '        @router.get("/labels/{shipment_id}")\n'
            '        async def label(raw: Annotated[UUID, Path(alias="shipment_id")]) -> ShipmentId:\n'
            "            return ShipmentId(str(raw))",
            id="aliased-in-a-builder",
        ),
    ],
)
def test_warns_when_routes_repeat_a_uuid_rendering(tmp_path: Path, second: str) -> None:
    routes = _RENDERED.replace("{second}", second)
    assert len(_analyze(tmp_path, routes, Severity.WARNING)) == 2
    assert fix_source(tmp_path / "app" / "routes.py", routes, rule_ids=[PreferNominalRouteParameter.id]) == routes


@pytest.mark.parametrize(
    "second",
    [
        pytest.param("", id="single-conversion"),
        pytest.param(
            '@router.get("/a/{other}")\nasync def other(other: UUID) -> CarrierId:\n    return CarrierId(str(other))',
            id="another-newtype",
        ),
        pytest.param(
            '@router.get("/a/{other}")\nasync def other(other: UUID) -> tuple[ShipmentId, UUID]:\n'
            "    return ShipmentId(str(other)), other",
            id="raw-use-too",
        ),
        pytest.param(
            '@router.get("/a/{other}")\nasync def other(other: UUID) -> tuple[ShipmentId, DepotId]:\n'
            "    return ShipmentId(str(other)), DepotId(other)",
            id="uuid-newtype-too",
        ),
        pytest.param(
            '@router.get("/a/{other}")\nasync def other(other: UUID) -> tuple[ShipmentId, str]:\n'
            "    return ShipmentId(str(other)), str(other)",
            id="plain-text-too",
        ),
        pytest.param(
            '@router.get("/a/{other}")\nasync def other(other: UUID) -> ShipmentId:\n    return ShipmentId(other.hex)',
            id="another-rendering",
        ),
        pytest.param(
            '@router.get("/a")\nasync def other(other: UUID | None = None) -> ShipmentId | None:\n'
            "    return None if other is None else ShipmentId(str(other))",
            id="optional",
        ),
        pytest.param(
            'def chosen() -> UUID:\n    return UUID(int=1)\n\n\n@router.get("/a")\n'
            "async def other(other: Annotated[UUID, Depends(chosen)]) -> ShipmentId:\n"
            "    return ShipmentId(str(other))",
            id="injected",
        ),
        pytest.param(
            "def other(other: UUID) -> ShipmentId:\n    return ShipmentId(str(other))",
            id="helper-function",
        ),
        pytest.param(
            '@router.get("/a/{other}")\nasync def other(other: UUID) -> ShipmentId:\n    return ShipmentId(str(other))\n\n\n'
            "def str(value: object) -> object:\n    return value",
            id="shadowed-str",
        ),
        pytest.param(
            '@router.get("/a/{other}")\nasync def other(other: int) -> ShipmentId:\n    return ShipmentId(str(other))',
            id="integer-parameter",
        ),
    ],
)
def test_silent_unless_routes_repeat_the_same_uuid_rendering(tmp_path: Path, second: str) -> None:
    assert _analyze(tmp_path, _RENDERED.replace("{second}", second), Severity.WARNING) == []


def test_reports_a_wrap_as_an_error_beside_repeated_renderings(tmp_path: Path) -> None:
    second = (
        '@router.delete("/shipments/{shipment_id}")\nasync def remove(shipment_id: UUID, depot: UUID) -> DepotId:\n'
        "    show(ShipmentId(str(shipment_id)))\n    return DepotId(depot)"
    )
    _analyze(tmp_path, "", Severity.ERROR)
    path = tmp_path / "app" / "routes.py"
    path.write_text(_RENDERED.replace("{second}", second))
    diagnostics = analyze([PreferNominalRouteParameter.id], [path])
    assert sorted((diagnostic.line, diagnostic.severity) for diagnostic in diagnostics) == [
        (13, Severity.WARNING),
        (18, Severity.ERROR),
        (18, Severity.WARNING),
    ]


def test_a_suppressed_rendering_still_counts_for_the_other_route(tmp_path: Path) -> None:
    second = (
        '@router.delete("/shipments/{shipment_id}")\n'
        "async def remove(shipment_id: UUID) -> ShipmentId:  # sarj-noqa: SARJ743 -- example\n"
        "    return ShipmentId(str(shipment_id))"
    )
    assert _analyze(tmp_path, _RENDERED.replace("{second}", second), Severity.WARNING) == ["routes.py:13"]


_HANDED_ON = """\
from functools import cache
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Path

from app.dependencies import imported
from app.ids import CarrierId, ShipmentId

router = APIRouter()


{helpers}


@router.get("/shipments/{shipment_id}")
async def show(shipment_id: Annotated[UUID, Path()]) -> object:
    return {call}


@router.delete("/shipments/{shipment_id}")
async def remove(shipment_id: Annotated[UUID, Path()]) -> object:
    return {call}
"""
_CONVERTS = "    return ShipmentId(str(value))"


def _handed_on(helpers: str, call: str) -> str:
    return _HANDED_ON.replace("{helpers}", helpers).replace("{call}", call)


@pytest.mark.parametrize(
    ("helpers", "call"),
    [
        pytest.param(f"def found(value: UUID) -> object:\n{_CONVERTS}", "found(shipment_id)", id="function"),
        pytest.param(
            f"async def found(depot: str, *, value: UUID | ShipmentId) -> object:\n{_CONVERTS}",
            'await found("north", value=shipment_id)',
            id="keyword-argument",
        ),
        pytest.param(
            f"def found(value: UUID) -> object:\n{_CONVERTS}\n\n\ndef open_(raw: UUID) -> object:\n    return found(raw)",
            "open_(shipment_id)",
            id="helper-of-a-helper",
        ),
        pytest.param(
            f'@router.get("/labels/{{value}}")\nasync def found(value: UUID) -> object:\n{_CONVERTS}',
            "await found(shipment_id)",
            id="another-route",
        ),
        pytest.param(
            f"def found(value: UUID) -> object:\n{_CONVERTS}",
            "(found(shipment_id), ShipmentId(str(shipment_id)))",
            id="helper-and-direct",
        ),
    ],
)
def test_warns_when_routes_repeat_a_uuid_rendering_in_a_helper(tmp_path: Path, helpers: str, call: str) -> None:
    routes = _handed_on(helpers, call)
    lines = [number for number, line in enumerate(routes.splitlines(), 1) if "shipment_id: Annotated" in line]
    found = _analyze(tmp_path, routes, Severity.WARNING)
    assert {f"routes.py:{line}" for line in lines} <= set(found)
    assert fix_source(tmp_path / "app" / "routes.py", routes, rule_ids=[PreferNominalRouteParameter.id]) == routes


_ROUTER_CLASS = """\
from uuid import UUID

from fastapi import APIRouter

from app.ids import ShipmentId


class Shipments:
    def build(self) -> APIRouter:
        router = APIRouter()

        def nested(value: UUID) -> ShipmentId:
            return ShipmentId(str(value))

        @router.get("/{shipment_id}")
        async def show(shipment_id: UUID) -> object:
            return await {receiver}(shipment_id)

        @router.delete("/{shipment_id}")
        async def remove(shipment_id: UUID) -> object:
            return {second}(shipment_id)

        return router

    {decorator}
    async def _found(self, value: UUID) -> object:
        return ShipmentId(str(value))
"""


def _router_class(receiver: str, second: str, decorator: str = "") -> str:
    return (
        _ROUTER_CLASS.replace("{receiver}", receiver)
        .replace("{second}", second)
        .replace("    {decorator}\n", decorator)
    )


def test_follows_a_method_and_a_nested_function(tmp_path: Path) -> None:
    routes = _router_class("self._found", "nested")
    assert _analyze(tmp_path, routes, Severity.WARNING) == ["routes.py:16", "routes.py:20"]
    [first, second] = analyze([PreferNominalRouteParameter.id], [tmp_path / "app" / "routes.py"])
    assert "that `_found` only uses as `ShipmentId(str(...))`" in first.message
    assert "drop the conversion behind `nested`" in second.message


@pytest.mark.parametrize(
    ("receiver", "decorator"),
    [
        pytest.param("self.store._found", "", id="another-object"),
        pytest.param("self._missing", "", id="not-declared-here"),
        pytest.param("self._found", "    @retried\n", id="decorated-method"),
    ],
)
def test_silent_when_the_method_cannot_be_read(tmp_path: Path, receiver: str, decorator: str) -> None:
    assert _analyze(tmp_path, _router_class(receiver, "nested", decorator), Severity.WARNING) == []


@pytest.mark.parametrize(
    ("helpers", "call"),
    [
        pytest.param(
            "def found(value: UUID) -> object:\n    return ShipmentId(str(value)), value",
            "found(shipment_id)",
            id="helper-also-uses-the-uuid",
        ),
        pytest.param(
            "def found(value: UUID) -> object:\n    return ShipmentId(str(value)), CarrierId(str(value))",
            "found(shipment_id)",
            id="helper-makes-two-ids",
        ),
        pytest.param(
            f"def found(value: UUID) -> object:\n    value = UUID(int=1)\n{_CONVERTS}",
            "found(shipment_id)",
            id="helper-reassigns-it",
        ),
        pytest.param(
            f"@cache\ndef found(value: UUID) -> object:\n{_CONVERTS}", "found(shipment_id)", id="decorated-helper"
        ),
        pytest.param(
            "def found(value: UUID, again: bool = True) -> object:\n    return again and found(value)",
            "found(shipment_id)",
            id="recursive-helper",
        ),
        pytest.param(
            f"def found(*value: UUID) -> object:\n{_CONVERTS}", "found(shipment_id)", id="collected-arguments"
        ),
        pytest.param(
            f"def found(value: UUID, *rest: UUID) -> object:\n{_CONVERTS}", "found(*[], shipment_id)", id="star-call"
        ),
        pytest.param("", "imported(shipment_id)", id="imported-helper"),
        pytest.param(
            f"def found(value: UUID) -> object:\n{_CONVERTS}", "(found(shipment_id), shipment_id)", id="raw-use-too"
        ),
        pytest.param(
            f"def found(value: UUID) -> object:\n{_CONVERTS}",
            "(found(shipment_id), CarrierId(str(shipment_id)))",
            id="route-makes-another-id",
        ),
    ],
)
def test_silent_unless_the_helper_only_renders_the_uuid(tmp_path: Path, helpers: str, call: str) -> None:
    assert _analyze(tmp_path, _handed_on(helpers, call), Severity.WARNING) == []


def test_a_single_route_may_use_a_converting_helper(tmp_path: Path) -> None:
    routes = _handed_on(f"def found(value: UUID) -> object:\n{_CONVERTS}", "found(shipment_id)")
    assert _analyze(tmp_path, routes[: routes.index("@router.delete")], Severity.WARNING) == []
