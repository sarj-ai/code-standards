from __future__ import annotations

from types import MappingProxyType
from typing import TYPE_CHECKING

from sarj_sql_lint.rules.add_constraint_requires_not_valid import AddConstraintRequiresNotValid
from sarj_sql_lint.rules.clickhouse_single_statement_migration import ClickhouseSingleStatementMigration
from sarj_sql_lint.rules.combine_alter_table import CombineAlterTable
from sarj_sql_lint.rules.declared_column_bounds import DeclaredColumnBounds
from sarj_sql_lint.rules.enforce_timestamptz import EnforceTimestamptz
from sarj_sql_lint.rules.idempotent_ddl import IdempotentDdl
from sarj_sql_lint.rules.index_budget import IndexBudget
from sarj_sql_lint.rules.index_concurrently import IndexConcurrently
from sarj_sql_lint.rules.insert_requires_on_conflict import InsertRequiresOnConflict
from sarj_sql_lint.rules.invalid_concurrent_ddl import InvalidConcurrentDdl
from sarj_sql_lint.rules.invalid_postgres_ddl import InvalidPostgresDdl
from sarj_sql_lint.rules.mixed_migration_phases import MixedMigrationPhases
from sarj_sql_lint.rules.new_table_inline_constraints import NewTableInlineConstraints
from sarj_sql_lint.rules.no_analytical_queries_in_transactional_db import NoAnalyticalQueriesInTransactionalDb
from sarj_sql_lint.rules.no_application_schema_check import NoApplicationSchemaCheck
from sarj_sql_lint.rules.no_comment_cruft import NoCommentCruft
from sarj_sql_lint.rules.no_create_trigger import NoCreateTrigger
from sarj_sql_lint.rules.no_database_functions import NoDatabaseFunctions
from sarj_sql_lint.rules.no_duplicate_index import NoDuplicateIndex
from sarj_sql_lint.rules.no_empty_string_default_sql import NoEmptyStringDefaultSql
from sarj_sql_lint.rules.no_file_metadata_outside_files_table import NoFileMetadataOutsideFilesTable
from sarj_sql_lint.rules.no_leaked_migration_session_setting import NoLeakedMigrationSessionSetting
from sarj_sql_lint.rules.no_migration_comments import NoMigrationComments
from sarj_sql_lint.rules.no_nan_vulnerable_numeric_check import NoNanVulnerableNumericCheck
from sarj_sql_lint.rules.no_narrow_one_to_one_table import NoNarrowOneToOneTable
from sarj_sql_lint.rules.no_noop_migration_down import NoNoopMigrationDown
from sarj_sql_lint.rules.no_null_comparison import NoNullComparison
from sarj_sql_lint.rules.no_offset_pagination import NoOffsetPagination
from sarj_sql_lint.rules.no_pg_enum import NoPgEnum
from sarj_sql_lint.rules.no_redundant_nullability import NoRedundantNullability
from sarj_sql_lint.rules.no_single_arg_trim_in_check import NoSingleArgTrimInCheck
from sarj_sql_lint.rules.no_transaction_clock_after_lock import NoTransactionClockAfterLock
from sarj_sql_lint.rules.no_unscoped_unique_on_soft_delete_table import NoUnscopedUniqueOnSoftDeleteTable
from sarj_sql_lint.rules.prefer_constrained_status import PreferConstrainedStatus
from sarj_sql_lint.rules.prefer_jsonb import PreferJsonb
from sarj_sql_lint.rules.prefer_text_over_varchar import PreferTextOverVarchar
from sarj_sql_lint.rules.prefer_timestamp_range_predicate import PreferTimestampRangePredicate
from sarj_sql_lint.rules.prefer_uuidv7_default import PreferUuidv7Default
from sarj_sql_lint.rules.require_check_on_defaulted_status_text import RequireCheckOnDefaultedStatusText
from sarj_sql_lint.rules.require_explicit_nulls_in_unique import RequireExplicitNullsInUnique
from sarj_sql_lint.rules.require_fk_index import RequireFkIndex
from sarj_sql_lint.rules.require_fk_on_delete import RequireFkOnDelete
from sarj_sql_lint.rules.require_not_null_with_default import RequireNotNullWithDefault
from sarj_sql_lint.rules.require_ordered_range_check import RequireOrderedRangeCheck
from sarj_sql_lint.rules.require_org_column_on_child import RequireOrgColumnOnChild
from sarj_sql_lint.rules.require_org_composite_fk import RequireOrgCompositeFk
from sarj_sql_lint.rules.set_not_null_requires_validated_constraint import SetNotNullRequiresValidatedConstraint
from sarj_sql_lint.rules.validate_new_column_constraint import ValidateNewColumnConstraint


if TYPE_CHECKING:
    from collections.abc import Mapping

    from sarj_sql_lint.rule_base import Rule


REGISTRY: Mapping[str, type[Rule]] = MappingProxyType(
    {
        NoNanVulnerableNumericCheck.id: NoNanVulnerableNumericCheck,
        NoSingleArgTrimInCheck.id: NoSingleArgTrimInCheck,
        NoLeakedMigrationSessionSetting.id: NoLeakedMigrationSessionSetting,
        ValidateNewColumnConstraint.id: ValidateNewColumnConstraint,
        SetNotNullRequiresValidatedConstraint.id: SetNotNullRequiresValidatedConstraint,
        NoNarrowOneToOneTable.id: NoNarrowOneToOneTable,
        NoUnscopedUniqueOnSoftDeleteTable.id: NoUnscopedUniqueOnSoftDeleteTable,
        NoEmptyStringDefaultSql.id: NoEmptyStringDefaultSql,
        RequireOrderedRangeCheck.id: RequireOrderedRangeCheck,
        RequireExplicitNullsInUnique.id: RequireExplicitNullsInUnique,
        RequireCheckOnDefaultedStatusText.id: RequireCheckOnDefaultedStatusText,
        RequireNotNullWithDefault.id: RequireNotNullWithDefault,
        RequireOrgColumnOnChild.id: RequireOrgColumnOnChild,
        RequireOrgCompositeFk.id: RequireOrgCompositeFk,
        RequireFkOnDelete.id: RequireFkOnDelete,
        PreferTimestampRangePredicate.id: PreferTimestampRangePredicate,
        NoRedundantNullability.id: NoRedundantNullability,
        DeclaredColumnBounds.id: DeclaredColumnBounds,
        NoMigrationComments.id: NoMigrationComments,
        NoNoopMigrationDown.id: NoNoopMigrationDown,
        PreferConstrainedStatus.id: PreferConstrainedStatus,
        InvalidPostgresDdl.id: InvalidPostgresDdl,
        InvalidConcurrentDdl.id: InvalidConcurrentDdl,
        NoNullComparison.id: NoNullComparison,
        CombineAlterTable.id: CombineAlterTable,
        NewTableInlineConstraints.id: NewTableInlineConstraints,
        NoAnalyticalQueriesInTransactionalDb.id: NoAnalyticalQueriesInTransactionalDb,
        NoDatabaseFunctions.id: NoDatabaseFunctions,
        EnforceTimestamptz.id: EnforceTimestamptz,
        IdempotentDdl.id: IdempotentDdl,
        NoPgEnum.id: NoPgEnum,
        PreferTextOverVarchar.id: PreferTextOverVarchar,
        InsertRequiresOnConflict.id: InsertRequiresOnConflict,
        PreferJsonb.id: PreferJsonb,
        NoOffsetPagination.id: NoOffsetPagination,
        IndexConcurrently.id: IndexConcurrently,
        IndexBudget.id: IndexBudget,
        NoDuplicateIndex.id: NoDuplicateIndex,
        NoApplicationSchemaCheck.id: NoApplicationSchemaCheck,
        PreferUuidv7Default.id: PreferUuidv7Default,
        AddConstraintRequiresNotValid.id: AddConstraintRequiresNotValid,
        RequireFkIndex.id: RequireFkIndex,
        NoCommentCruft.id: NoCommentCruft,
        NoCreateTrigger.id: NoCreateTrigger,
        MixedMigrationPhases.id: MixedMigrationPhases,
        NoTransactionClockAfterLock.id: NoTransactionClockAfterLock,
        NoFileMetadataOutsideFilesTable.id: NoFileMetadataOutsideFilesTable,
        ClickhouseSingleStatementMigration.id: ClickhouseSingleStatementMigration,
    }
)
