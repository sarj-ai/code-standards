from __future__ import annotations

from types import MappingProxyType
from typing import TYPE_CHECKING, NamedTuple, final, override

from sarj_iac_lint._hcl import (
    blocks,
    conditional_branches,
    literal_string,
    literal_token,
    strip_outer_parentheses,
    tokens,
)
from sarj_iac_lint.rule_base import (
    AutofixPolicy,
    DefaultLevel,
    Diagnostic,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
)
from sarj_iac_lint.rules._deletion_guard import unresolved_deletion_guard


if TYPE_CHECKING:
    from pathlib import Path

    from sarj_iac_lint._hcl import Block

PROTECTED_TYPES = frozenset(
    {
        "google_sql_database_instance",
        "google_sql_database",
        "google_container_cluster",
        "google_bigquery_table",
        "google_bigquery_dataset",
        "google_spanner_database",
        "google_alloydb_cluster",
        "google_bigtable_instance",
        "google_redis_instance",
        "google_filestore_instance",
        "aws_db_instance",
        "aws_rds_cluster",
        "aws_rds_global_cluster",
        "aws_redshift_cluster",
        "aws_dynamodb_table",
        "aws_elasticache_replication_group",
        "aws_elasticache_cluster",
        "aws_docdb_cluster",
        "aws_neptune_cluster",
        "azurerm_postgresql_flexible_server",
        "azurerm_postgresql_server",
        "azurerm_mysql_flexible_server",
        "azurerm_mysql_server",
        "azurerm_mssql_server",
        "azurerm_mssql_database",
        "azurerm_cosmosdb_account",
    }
)

_RESOURCE = "resource"
_LIFECYCLE = "lifecycle"
_PREVENT_DESTROY = "prevent_destroy"

_ROWLESS_CHILDREN: MappingProxyType[str, tuple[str, ...]] = MappingProxyType(
    {
        "google_bigquery_dataset": ("external_dataset_reference",),
        "google_bigquery_table": ("view", "materialized_view", "external_data_configuration"),
    }
)
_ELASTICACHE_CLUSTER = "aws_elasticache_cluster"

_RESOURCE_PROTECTION_ATTRS: MappingProxyType[str, tuple[str, ...]] = MappingProxyType(
    {
        "google_sql_database_instance": ("deletion_protection",),
        "google_sql_database": (),
        "google_container_cluster": ("deletion_protection",),
        "google_bigquery_table": ("deletion_protection",),
        "google_bigquery_dataset": (),
        "google_spanner_database": ("deletion_protection", "enable_drop_protection"),
        "google_alloydb_cluster": ("deletion_protection",),
        "google_bigtable_instance": ("deletion_protection",),
        "google_redis_instance": ("deletion_protection",),
        "google_filestore_instance": ("deletion_protection_enabled",),
        "aws_db_instance": ("deletion_protection",),
        "aws_rds_cluster": ("deletion_protection",),
        "aws_rds_global_cluster": ("deletion_protection",),
        "aws_redshift_cluster": (),
        "aws_dynamodb_table": ("deletion_protection_enabled",),
        "aws_elasticache_replication_group": (),
        "aws_elasticache_cluster": (),
        "aws_docdb_cluster": ("deletion_protection",),
        "aws_neptune_cluster": ("deletion_protection",),
        "azurerm_postgresql_flexible_server": (),
        "azurerm_postgresql_server": (),
        "azurerm_mysql_flexible_server": (),
        "azurerm_mysql_server": (),
        "azurerm_mssql_server": (),
        "azurerm_mssql_database": (),
        "azurerm_cosmosdb_account": (),
    }
)
_DELETION_POLICY_TYPES = frozenset(
    {
        "google_bigquery_dataset",
        "google_bigquery_table",
        "google_bigtable_instance",
        "google_container_cluster",
        "google_filestore_instance",
        "google_redis_instance",
        "google_spanner_database",
        "google_sql_database",
        "google_sql_database_instance",
    }
)
_DEFAULT_PROTECTED_TYPES = frozenset(
    {
        "google_alloydb_cluster",
        "google_bigquery_table",
        "google_bigtable_instance",
        "google_container_cluster",
        "google_redis_instance",
        "google_spanner_database",
        "google_sql_database_instance",
    }
)
_DELETION_POLICY = "deletion_policy"
_DELETION_PROTECTION = "deletion_protection"
_ALLOYDB_CLUSTER = "google_alloydb_cluster"
_SQL_INSTANCE = "google_sql_database_instance"
_OPENERS = frozenset("([{")
_CLOSERS = frozenset(")]}")

_FIXTURE_PARTS = frozenset({"fixture", "fixtures", "generated", "testdata"})


@final
class RequireDeletionProtection(Rule):
    id = "require-deletion-protection"
    code = "SARJ201"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.ERROR,
        summary=(
            "Require a curated stateful Terraform resource to declare a proven provider-native deletion guard or literal "
            "lifecycle destroy guard."
        ),
        rationale=(
            "Stateful services can lose durable production data when an accidental Terraform change or destroy is "
            "allowed to delete the backing resource."
        ),
        remediation=(
            "Use the exact provider guard supported by that resource. Where none exists, consider lifecycle "
            "{ prevent_destroy = true }, which no longer protects the resource after its block is removed."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Only curated resource-specific guard spellings with stable provider semantics are recognized.",
            (
                "Provider versions can change defaults; unresolved expressions are advisory because protection cannot "
                "be proven within one file."
            ),
            (
                "A lifecycle prevent_destroy guard is accepted as Terraform plan-time protection but does not survive "
                "removal of the resource block."
            ),
        ),
        examples={
            "unguarded-child-database": RuleExample(
                title="Cloud SQL child database uses its deletable default",
                outcome=ExampleOutcome.MATCH,
                files={
                    "database.tf": 'resource "google_sql_database" "app" {\n'
                    '  name     = "app"\n'
                    "  instance = google_sql_database_instance.main.name\n"
                    "}\n"
                },
                focus_path="database.tf",
                expected_count=1,
                public=True,
            ),
            "protected-child-database": RuleExample(
                title="Cloud SQL child database uses its provider guard",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "database.tf": 'resource "google_sql_database" "app" {\n'
                    '  name            = "app"\n'
                    "  instance        = google_sql_database_instance.main.name\n"
                    '  deletion_policy = "PREVENT"\n'
                    "}\n"
                },
                focus_path="database.tf",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        if path.suffix.lower() != ".tf" or any(part.lower() in _FIXTURE_PARTS for part in path.parts):
            return []
        diags: list[Diagnostic] = []
        try:
            top_level = blocks(source)
        except ValueError:
            return []
        for block in top_level:
            if (
                block.type != _RESOURCE
                or not block.labels
                or block.labels[0] not in PROTECTED_TYPES
                or _holds_no_durable_data(block)
            ):
                continue
            detail = _violation(block)
            if detail is None:
                continue
            rtype, rname = block.labels[0], block.labels[-1]
            diags.append(
                Diagnostic(
                    path=path,
                    line=block.line,
                    col=block.col,
                    code=self.code,
                    message=f'resource "{rtype}" "{rname}" has {detail} — {_remediation_for(rtype)}',
                    severity=(
                        DefaultLevel.WARNING
                        if unresolved_deletion_guard(
                            block,
                            _RESOURCE_PROTECTION_ATTRS[rtype],
                            policy=rtype in _DELETION_POLICY_TYPES,
                            default_protected=_keeps_provider_default(block),
                        )
                        or (rtype == _SQL_INSTANCE and _settings_protection(block) is None)
                        else DefaultLevel.ERROR
                    ),
                )
            )
        return diags


def _holds_no_durable_data(block: Block) -> bool:
    resource_type = block.labels[0]
    if resource_type == _ELASTICACHE_CLUSTER:
        engine = block.attribute("engine")
        return engine is not None and literal_string(engine.value) == "memcached"
    return any(block.child(name) is not None for name in _ROWLESS_CHILDREN.get(resource_type, ()))


class _AttributeGuardResult(NamedTuple):
    protected: bool
    problem: str | None


def _violation(block: Block) -> str | None:
    if _has_prevent_destroy(block):
        return None
    resource_type = block.labels[0]
    if resource_type == _SQL_INSTANCE and _settings_protection(block):
        return None
    policy_problem: str | None = None
    if resource_type in _DELETION_POLICY_TYPES and (policy := block.attribute(_DELETION_POLICY)) is not None:
        if literal_string(policy.value) == "PREVENT":
            return None
        policy_problem = f"deletion_policy = {policy.value.strip()} is not literal PREVENT"
    elif block.attribute(_DELETION_PROTECTION) is None and _keeps_provider_default(block):
        return None
    attr_guard = _protection_attribute_guard(block, _RESOURCE_PROTECTION_ATTRS[resource_type])
    if attr_guard.protected:
        return None
    if attr_guard.problem is not None:
        return attr_guard.problem
    if policy_problem is not None:
        return policy_problem
    nested = _nested_protection(block)
    if nested is not None:
        return (
            f"deletion_protection only inside `{nested}` — that is the API-side flag; the "
            "instance-level argument, which is what refuses a terraform destroy, is missing"
        )
    return "no deletion_protection / prevent_destroy"


def _keeps_provider_default(block: Block) -> bool:
    resource_type = block.labels[0]
    if resource_type not in _DEFAULT_PROTECTED_TYPES or (
        resource_type == _ALLOYDB_CLUSTER and block.attribute(_DELETION_POLICY) is not None
    ):
        return False
    guard = block.attribute(_DELETION_PROTECTION)
    return guard is None or literal_token(guard.value) == "null"


def _has_prevent_destroy(block: Block) -> bool:
    lifecycle = block.child(_LIFECYCLE)
    guard = lifecycle.attribute(_PREVENT_DESTROY) if lifecycle is not None else None
    return guard is not None and literal_token(guard.value) == "true"


def _protection_attribute_guard(block: Block, attrs: tuple[str, ...]) -> _AttributeGuardResult:
    problems: list[str] = []
    for name in attrs:
        if (attr := block.attribute(name)) is None:
            continue
        literal = literal_token(attr.value)
        if literal == "true":
            return _AttributeGuardResult(protected=True, problem=None)
        if literal == "false":
            problems.append(f"{attr.name} = false")
        else:
            problems.append(f"{attr.name} = {attr.value.strip()} is not a literal true")
    return _AttributeGuardResult(protected=False, problem="; and ".join(problems) if problems else None)


def _nested_protection(block: Block) -> str | None:
    for child in block.blocks:
        attr = child.attribute("deletion_protection", "deletion_protection_enabled")
        if attr is not None and literal_token(attr.value) != "false":
            return child.type
        deeper = _nested_protection(child)
        if deeper is not None:
            return f"{child.type}.{deeper}"
    return None


def _settings_protection(block: Block) -> bool | None:
    protection: bool | None = False
    for child in block.blocks:
        match child.type, child.labels:
            case "settings", _:
                emitted, body = True, child
            case "dynamic", ("settings",):
                each = child.attribute("for_each")
                emitted = _expands(strip_outer_parentheses(tokens(each.value))) if each is not None else None
                body = child.child("content")
            case _:
                continue
        guard = body.attribute("deletion_protection_enabled") if body is not None and emitted is not False else None
        if guard is None:
            continue
        literal = literal_token(guard.value)
        if literal in {"false", "null"} or literal_string(guard.value) == "false":
            continue
        if emitted and literal == "true":
            return True
        protection = None
    return protection


def _expands(parts: tuple[str, ...]) -> bool | None:
    if branches := conditional_branches(parts):
        then, otherwise = (_expands(strip_outer_parentheses(branch)) for branch in branches)
        return then if then == otherwise else None
    match parts:
        case ("[", "]") | ("{", "}"):
            return False
        case ("[", first, *_, "]") | ("{", first, *_, "}") if first != "for":
            depth = 0
            for index, part in enumerate(parts):
                depth += (part in _OPENERS) - (part in _CLOSERS)
                if depth == 0:
                    return index == len(parts) - 1 or None
            return None
        case _:
            return None


def _remediation_for(resource_type: str) -> str:
    options = [f"{name} = true" for name in _RESOURCE_PROTECTION_ATTRS[resource_type]]
    if resource_type in _DELETION_POLICY_TYPES:
        options.append('deletion_policy = "PREVENT"')
    options.append("lifecycle.prevent_destroy = true (plan-time only; removing the resource block removes this guard)")
    return "use " + " or ".join(options) + "."
