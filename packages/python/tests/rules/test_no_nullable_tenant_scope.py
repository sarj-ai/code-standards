from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_nullable_tenant_scope import NoNullableTenantScope


if TYPE_CHECKING:
    from pathlib import Path


_RULE = NoNullableTenantScope.id


def _run(tmp_path: Path, source: str, *, rel: str = "app/document_store.py") -> list[tuple[int, str]]:
    path = tmp_path / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")
    return [(d.line, d.code) for d in analyze([_RULE], [path])]


@pytest.mark.parametrize(
    ("source", "rel"),
    [
        (
            (
                'from typing import NewType\n\nOrganizationId = NewType("OrganizationId", str)\n\n'
                "class InvoiceStore:\n"
                "    def list_page(self, organization_id: OrganizationId | None) -> list[str]:\n"
                "        return []\n"
            ),
            "app/invoices.py",
        ),
        (
            (
                'from typing import NewType, Optional\n\nTenantId = NewType("TenantId", str)\n\n'
                "class AuditService:\n"
                "    async def purge(self, tenant_id: Optional[TenantId]) -> int:\n"
                "        return 0\n"
            ),
            "app/audit.py",
        ),
        (
            (
                'from typing import NewType\nfrom pydantic import BaseModel\n\nOrganizationId = NewType("OrganizationId", str)\n\n'
                "class ListReportsFilter(BaseModel):\n"
                "    organization_id: OrganizationId | None = None\n"
            ),
            "app/models.py",
        ),
        (
            (
                'from typing import NewType\nfrom dataclasses import dataclass\n\nOrganizationId = NewType("OrganizationId", str)\n\n'
                "@dataclass(frozen=True, slots=True)\n"
                "class ListOrdersInput:\n"
                "    organization_id: OrganizationId | None = None\n"
            ),
            "app/models.py",
        ),
        (
            (
                'from typing import NewType\n\nOrganizationId = NewType("OrganizationId", str)\n\n'
                "def fetch_active(organization_id: OrganizationId | None) -> list[str]:\n"
                "    return []\n"
            ),
            "app/order_store.py",
        ),
    ],
    ids=[
        "store-method-org-id",
        "service-method-optional-tenant-id",
        "filter-pydantic-model",
        "list-input-dataclass",
        "store-module-function",
    ],
)
def test_flags_nullable_tenant_scopes(tmp_path: Path, source: str, rel: str) -> None:
    path = tmp_path / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")
    findings = analyze([_RULE], [path])
    assert len(findings) == 1
    assert findings[0].code == "SARJ725"
    assert findings[0].severity is Severity.ERROR


@pytest.mark.parametrize(
    ("source", "rel"),
    [
        (
            (
                'from typing import NewType\nfrom pydantic import BaseModel\n\nOrganizationId = NewType("OrganizationId", str)\n\n'
                "class UserProfile(BaseModel):\n"
                "    organization_id: OrganizationId | None = None\n"
            ),
            "app/users.py",
        ),
        (
            (
                'from typing import NewType\n\nOrganizationId = NewType("OrganizationId", str)\n\n'
                "class InvoiceStore:\n"
                "    def list_page(self, organization_id: OrganizationId) -> list[str]:\n"
                "        return []\n"
            ),
            "app/invoice_store.py",
        ),
        (
            (
                'from typing import NewType\n\nOrganizationId = NewType("OrganizationId", str)\n\n'
                "def state_from_columns(organization_id: OrganizationId | None) -> str:\n"
                '    return "" if organization_id is None else str(organization_id)\n'
            ),
            "app/number_store.py",
        ),
        (
            (
                'from typing import NewType\n\nOrganizationId = NewType("OrganizationId", str)\n\n'
                "def require_scope(organization_id: OrganizationId | None) -> OrganizationId:\n"
                "    if organization_id is None:\n"
                "        raise ValueError('missing')\n"
                "    return organization_id\n"
            ),
            "app/membership_service.py",
        ),
        (
            (
                "from typing import Annotated\nfrom uuid import UUID\n\n"
                "class Query:\n"
                "    def __init__(self, description: str = '') -> None: ...\n\n"
                "def dependency(organization_id: Annotated[UUID | None, Query(description='org')]) -> UUID | None:\n"
                "    return organization_id\n"
            ),
            "app/auth_service.py",
        ),
        (
            (
                'from typing import NewType\n\nOrganizationId = NewType("OrganizationId", str)\n\n'
                "def feature_available(environment: str, organization_id: OrganizationId | None) -> bool:\n"
                '    return environment == "dev" or organization_id == "org_1"\n'
            ),
            "app/feature_service.py",
        ),
        (
            (
                'from typing import NewType\nfrom pydantic import BaseModel\n\nOrganizationId = NewType("OrganizationId", str)\n\n'
                "class ListProfilesRequest(BaseModel):\n"
                "    organization_id: OrganizationId | None = None\n"
            ),
            "app/routers/profile_router.py",
        ),
    ],
    ids=[
        "entity-model-unowned-record",
        "non-nullable-store-param",
        "row-mapper-helper",
        "require-scope-guard",
        "fastapi-query-adapter",
        "sync-bool-eligibility-predicate",
        "http-router-request-dto",
    ],
)
def test_allows_entities_mappers_and_non_nullable_scopes(tmp_path: Path, source: str, rel: str) -> None:
    assert _run(tmp_path, source, rel=rel) == []


def test_skips_tests_and_respects_suppression(tmp_path: Path) -> None:
    source = (
        'from typing import NewType\n\nOrganizationId = NewType("OrganizationId", str)\n\n'
        "class OrderStore:\n"
        "    def delete_many(self, organization_id: OrganizationId | None) -> int:\n"
        "        return 0\n"
    )
    assert _run(tmp_path, source, rel="tests/test_order_store.py") == []

    suppressed = (
        'from typing import NewType\n\nOrganizationId = NewType("OrganizationId", str)\n\n'
        "class OrderStore:\n"
        "    def delete_many(self, organization_id: OrganizationId | None) -> int:  # sarj-noqa: SARJ725 -- legacy API\n"
        "        return 0\n"
    )
    assert _run(tmp_path, suppressed) == []


def test_reports_stringified_and_aliased_tenant_scope_and_allows_nested_fastapi_marker(tmp_path: Path) -> None:
    stringified = (
        'from typing import NewType\n\nOrganizationId = NewType("OrganizationId", str)\n\n'
        "class OrderStore:\n"
        '    def list_orders(self, organization_id: "OrganizationId | None" = None) -> list[str]:\n'
        "        return []\n"
    )
    assert len(_run(tmp_path, stringified)) == 1

    aliased = (
        "from app.types import OrganizationId as _OrgRef\n\n"
        "class OrderStore:\n"
        "    def list_orders(self, organization_id: _OrgRef | None = None) -> list[str]:\n"
        "        return []\n"
    )
    assert len(_run(tmp_path, aliased)) == 1

    nested_fastapi = (
        'from typing import Annotated, NewType\n\nOrganizationId = NewType("OrganizationId", str)\n\n'
        "class Query:\n"
        "    def __init__(self, description: str = '') -> None: ...\n\n"
        "def dependency(organization_id: Annotated[OrganizationId, Query(description='org')] | None = None) -> str | None:\n"
        "    return organization_id\n"
    )
    assert _run(tmp_path, nested_fastapi, rel="app/auth_service.py") == []


@pytest.mark.parametrize(
    ("declaration", "expected"),
    [
        ("class OrderStore:\n    def find(self, organization_ids: Collection[OrganizationId] | None) -> int: ...\n", 1),
        ("class OrderStore:\n    def find(self, organization_ids: tuple[OrganizationId, ...] | None) -> int: ...\n", 1),
        ("class OrderSweepImpl:\n    def find(self, tenant_ids: list[OrganizationId] | None) -> int: ...\n", 1),
        ("@dataclass\nclass ListOrdersInput:\n    organization_ids: list[OrganizationId] | None = None\n", 1),
        ("class OrderStore:\n    def find(self, organization_ids: 'list[\"OrganizationId\"] | None') -> int: ...\n", 1),
        ("class OrderStore:\n    def find(self, allowed_ids: Collection[OrganizationId] | None) -> int: ...\n", 1),
        ("class OrderStore:\n    def find(self, buyer_organization_ids: list[_OrgRef] | None) -> int: ...\n", 1),
        ("class OrderStore:\n    def find(self, organization_ids: Collection[OrganizationId]) -> int: ...\n", 0),
        ("class OrderStore:\n    def find(self, allowed_ids: Collection[OrganizationId]) -> int: ...\n", 0),
        ("class OrderStore:\n    def find(self, allowed_ids: Collection[ScenarioId] | None) -> int: ...\n", 0),
        ("class OrderStore:\n    def find(self, names: dict[OrganizationId, str] | None) -> int: ...\n", 0),
        ("def allow(requested: list[OrganizationId] | None) -> list[OrganizationId]: ...\n", 0),
        ("class OrderStore:\n    def find(self, organization_ids: dict[OrganizationId, str] | None) -> int: ...\n", 0),
        ("class OrderStore:\n    def find(self, organization_ids: Collection[str] | None) -> int: ...\n", 0),
        ("class OrderStore:\n    def find(self, scenario_ids: Collection[ScenarioId] | None) -> int: ...\n", 0),
        ("class Report:\n    def find(self, organization_ids: Collection[OrganizationId] | None) -> int: ...\n", 0),
    ],
    ids=[
        "collection",
        "tuple",
        "impl-owner",
        "filter-model",
        "quoted",
        "other-name",
        "aliased-type",
        "required",
        "other-name-required",
        "other-name-other-ids",
        "other-name-mapping",
        "module-function",
        "mapping",
        "plain-strings",
        "other-ids",
        "not-an-owner",
    ],
)
def test_warns_on_nullable_tenant_collections(tmp_path: Path, declaration: str, expected: int) -> None:
    path = tmp_path / "orders.py"
    path.write_text(
        "from collections.abc import Collection\nfrom dataclasses import dataclass\n"
        f"from app.types import OrganizationId, OrganizationId as _OrgRef, ScenarioId\n\n{declaration}",
        encoding="utf-8",
    )
    findings = analyze([_RULE], [path])
    assert [finding.severity for finding in findings] == [Severity.WARNING] * expected


def test_impl_sweeps_with_one_nullable_tenant_are_errors(tmp_path: Path) -> None:
    source = (
        "from app.types import OrganizationId\n\n"
        "class OrderSweepImpl:\n"
        "    def run(self, organization_id: OrganizationId | None) -> None: ...\n"
    )
    assert _run(tmp_path, source, rel="app/sweeps.py") == [(4, "SARJ725")]
