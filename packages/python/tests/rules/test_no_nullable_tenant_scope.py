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
    [finding] = analyze([_RULE], [path])
    assert finding.code == "SARJ725"
    assert finding.severity is Severity.ERROR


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


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        (
            'if len(organization_ids) > 100:\n        raise ValueError\n    if organization_ids:\n        where.append("organization_id = ANY(%s)")',
            1,
        ),
        (
            'if organization_ids is None:\n        organization_ids = []\n    if organization_ids:\n        where.append("organization_id = ANY(%s)")',
            1,
        ),
        ('if len(organization_ids) >= 1:\n        where.append("organization_id::text = ANY(%s)")', 1),
        ('assert organization_ids\n    if organization_ids:\n        where.append("organization_id = ANY(%s)")', 0),
        (
            'if organization_ids:\n        await conn.execute("DELETE FROM docs WHERE organization_id = ANY(%s)", organization_ids)',
            0,
        ),
        (
            'if organization_ids:\n        return await conn.execute(t"SELECT {fields} FROM docs WHERE organization_id = ANY({organization_ids})")',
            0,
        ),
        ('if excluded_organization_ids:\n        where.append("NOT (d.organization_id = ANY(%s))")', 0),
        ('if excluded_organization_ids:\n        where.append("NOT d.organization_id = ANY(%s)")', 0),
        ('if args.organization_ids:\n        where.append(t"s.organization_id = ANY({args.organization_ids})")', 1),
        ('if organization_ids:\n        where.append(SQL("(s.organization_id = ANY(%s) OR s.id = %s)"))', 1),
        ('if org_ids and active:\n        where.append("org_id IN %(org_ids)s")', 1),
        ('if len(tenant_ids) > 0:\n        where += " AND tenant_id = ANY(%s)"', 1),
        ('if ids := args.organization_ids:\n        where.append(f"organization_id = ANY({ids})")', 1),
        ('where += " AND organization_id = ANY(%s)" if organization_ids else ""', 1),
        ('if args.call_organization_ids:\n        where.append("c.organization_id = ANY(%s)")', 1),
        (
            'allowed = owner in organization_ids\n    if organization_ids:\n        where.append("organization_id = ANY(%s)")',
            1,
        ),
        ('if args.organization_ids is not None:\n        where.append("organization_id = ANY(%s)")', 0),
        (
            'if organization_ids:\n        where.append("organization_id = ANY(%s)")\n    else:\n        where.append("FALSE")',
            0,
        ),
        (
            'if not organization_ids:\n        return\n    if organization_ids:\n        where.append("organization_id = ANY(%s)")',
            0,
        ),
        (
            'if organization_ids == []:\n        return\n    if organization_ids:\n        where.append("organization_id = ANY(%s)")',
            0,
        ),
        ('where += " AND organization_id = ANY(%s)" if organization_ids else " AND FALSE"', 0),
        ('if excluded_organization_ids:\n        where.append("organization_id <> ALL(%s)")', 0),
        ('if excluded_organization_ids:\n        where.append("NOT (organization_id = ANY(%s))")', 0),
        ('if excluded_organization_ids:\n        where.append("organization_id NOT IN %(ids)s")', 0),
        (
            "if outbound_organization_ids:\n        await cur.execute(ADD_ORGANIZATIONS_SQL, outbound_organization_ids)",
            0,
        ),
        ('if statuses:\n        where.append("status = ANY(%s) AND organization_id = %s")', 0),
        ('if not organization_ids:\n        where.append("organization_id = %s")', 0),
    ],
    ids=[
        "size-cap",
        "none-becomes-empty",
        "at-least-one",
        "asserted",
        "skips-delete",
        "skips-template-select",
        "excluded-alias",
        "excluded-alias-bare",
        "template",
        "composed",
        "second-condition",
        "length",
        "walrus",
        "conditional-expression",
        "prefixed-name",
        "membership-elsewhere",
        "is-not-none",
        "else-branch",
        "returns-early",
        "compares-with-empty",
        "else-matches-nothing",
        "excluded-all",
        "excluded-not",
        "excluded-not-in",
        "insert",
        "other-list",
        "negated",
    ],
)
def test_warns_when_an_empty_tenant_list_drops_the_condition(tmp_path: Path, body: str, expected: int) -> None:
    path = tmp_path / "orders.py"
    path.write_text(f"async def find(args, where):\n    {body}\n", encoding="utf-8")
    findings = analyze([_RULE], [path])
    assert [finding.severity for finding in findings] == [Severity.WARNING] * expected


def test_dropped_tenant_condition_can_be_suppressed_and_skips_tests(tmp_path: Path) -> None:
    source = (
        "def find(organization_ids, where):\n"
        "    if organization_ids:{comment}\n"
        '        where.append("organization_id = ANY(%s)")\n'
    )
    assert _run(tmp_path, source.format(comment="")) == [(2, "SARJ725")]
    assert _run(tmp_path, source.format(comment="  # sarj-noqa: SARJ725 -- staff only")) == []
    assert _run(tmp_path, source.format(comment=""), rel="tests/test_orders.py") == []
