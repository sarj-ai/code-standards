from __future__ import annotations

from types import MappingProxyType
from typing import TYPE_CHECKING

from sarj_python_lint.rules._runtime_registry import DEFAULT_REGISTRY as DEFAULT_REGISTRY, REGISTRY as REGISTRY
from sarj_python_lint.rules.async_cleanup_registered_synchronously import AsyncCleanupRegisteredSynchronously
from sarj_python_lint.rules.async_mock_call_without_await_assertion import AsyncMockCallWithoutAwaitAssertion
from sarj_python_lint.rules.complex_postgres_query_requires_architecture_review import (
    ComplexPostgresQueryRequiresArchitectureReview,
)
from sarj_python_lint.rules.defect_xfail_requires_explicit_strict import DefectXfailRequiresExplicitStrict
from sarj_python_lint.rules.docstring_args_restate_signature import (
    DocstringArgsRestateSignature,
)
from sarj_python_lint.rules.docstring_returns_restate_signature import (
    DocstringReturnsRestateSignature,
)
from sarj_python_lint.rules.escape_like_pattern_input import EscapeLikePatternInput
from sarj_python_lint.rules.excessive_commentary import ExcessiveCommentary
from sarj_python_lint.rules.fakes_in_shared_location import FakesInSharedLocation
from sarj_python_lint.rules.fastapi_class_router_contract import FastapiClassRouterContract
from sarj_python_lint.rules.fastapi_explicit_openapi_contract import FastapiExplicitOpenapiContract
from sarj_python_lint.rules.http_exception_detail_is_code import HttpExceptionDetailIsCode
from sarj_python_lint.rules.iac_source_coupled_test import IacSourceCoupledTest
from sarj_python_lint.rules.invalid_pydantic_field_default import (
    InvalidPydanticFieldDefault,
)
from sarj_python_lint.rules.mock_without_spec import MockWithoutSpec
from sarj_python_lint.rules.named_record_at_boundaries import NamedRecordAtBoundaries
from sarj_python_lint.rules.negative_only_http_status_assertion import (
    NegativeOnlyHttpStatusAssertion,
)
from sarj_python_lint.rules.no_analytical_aggregation_in_postgres_store import (
    NoAnalyticalAggregationInPostgresStore,
)
from sarj_python_lint.rules.no_any_mapping_types import NoAnyMappingTypes
from sarj_python_lint.rules.no_async_function_cache import NoAsyncFunctionCache
from sarj_python_lint.rules.no_before_validator_input_mutation import NoBeforeValidatorInputMutation
from sarj_python_lint.rules.no_blanket_suppression import NoBlanketSuppression
from sarj_python_lint.rules.no_blob_bytes_response import NoBlobBytesResponse
from sarj_python_lint.rules.no_broad_keyword_capture import NoBroadKeywordCapture
from sarj_python_lint.rules.no_chained_logger_bind import NoChainedLoggerBind
from sarj_python_lint.rules.no_comment_cruft import NoCommentCruft
from sarj_python_lint.rules.no_conftest_test_module_import import NoConftestTestModuleImport
from sarj_python_lint.rules.no_copied_inherited_docstring import NoCopiedInheritedDocstring
from sarj_python_lint.rules.no_cors_wildcard_with_credentials import (
    NoCorsWildcardWithCredentials,
)
from sarj_python_lint.rules.no_credential_delete_on_any_error_status import NoCredentialDeleteOnAnyErrorStatus
from sarj_python_lint.rules.no_database_programmability import NoDatabaseProgrammability
from sarj_python_lint.rules.no_delete_statement import NoDeleteStatement
from sarj_python_lint.rules.no_discarded_validation_result import NoDiscardedValidationResult
from sarj_python_lint.rules.no_dual_shape_model_field_reader import NoDualShapeModelFieldReader
from sarj_python_lint.rules.no_dunder_all import NoDunderAll
from sarj_python_lint.rules.no_duplicate_dunder_all_entry import NoDuplicateDunderAllEntry
from sarj_python_lint.rules.no_excessive_cognitive_complexity import NoExcessiveCognitiveComplexity
from sarj_python_lint.rules.no_fail_open_settings import NoFailOpenSettings
from sarj_python_lint.rules.no_fastapi_on_event import NoFastapiOnEvent
from sarj_python_lint.rules.no_file_level_escape_hatch_suppression import (
    NoFileLevelEscapeHatchSuppression,
)
from sarj_python_lint.rules.no_first_party_private_import import (
    NoFirstPartyPrivateImport,
)
from sarj_python_lint.rules.no_fixed_sleep_before_assert import NoFixedSleepBeforeAssert
from sarj_python_lint.rules.no_fixed_sleep_in_loop import NoFixedSleepInLoop
from sarj_python_lint.rules.no_frozen_after_validator_field_write import (
    NoFrozenAfterValidatorFieldWrite,
)
from sarj_python_lint.rules.no_generic_json_parser import NoGenericJsonParser
from sarj_python_lint.rules.no_generic_single_export_module import NoGenericSingleExportModule
from sarj_python_lint.rules.no_hidden_constructor_fallback import (
    NoHiddenConstructorFallback,
)
from sarj_python_lint.rules.no_http_exception_not_found import NoHttpExceptionNotFound
from sarj_python_lint.rules.no_injected_module_loader import NoInjectedModuleLoader
from sarj_python_lint.rules.no_input_model_mutation import NoInputModelMutation
from sarj_python_lint.rules.no_interpreter_source_arguments import NoInterpreterSourceArguments
from sarj_python_lint.rules.no_invalid_argument_name_suppression import NoInvalidArgumentNameSuppression
from sarj_python_lint.rules.no_loguru_exc_info import NoLoguruExcInfo
from sarj_python_lint.rules.no_loguru_printf_format import NoLoguruPrintfFormat
from sarj_python_lint.rules.no_method_contradicting_route import NoMethodContradictingRoute
from sarj_python_lint.rules.no_missing_money_as_zero import NoMissingMoneyAsZero
from sarj_python_lint.rules.no_mocked_pydantic_value_object import NoMockedPydanticValueObject
from sarj_python_lint.rules.no_mutating_container_transform import NoMutatingContainerTransform
from sarj_python_lint.rules.no_mutating_input_with_result import NoMutatingInputWithResult
from sarj_python_lint.rules.no_naive_cursor_datetime import NoNaiveCursorDatetime
from sarj_python_lint.rules.no_nested_pydantic_field_validator import NoNestedPydanticFieldValidator
from sarj_python_lint.rules.no_nullable_dependency_fallback import NoNullableDependencyFallback
from sarj_python_lint.rules.no_offset_pagination import NoOffsetPagination
from sarj_python_lint.rules.no_permissive_pydantic_input_config import NoPermissivePydanticInputConfig
from sarj_python_lint.rules.no_positional_psycopg_row_escape import NoPositionalPsycopgRowEscape
from sarj_python_lint.rules.no_psycopg_execution_outside_injected_owner import (
    NoPsycopgExecutionOutsideInjectedOwner,
)
from sarj_python_lint.rules.no_random_uuid_in_sql import NoRandomUuidInSql
from sarj_python_lint.rules.no_raw_connection_in_tests import NoRawConnectionInTests
from sarj_python_lint.rules.no_raw_source_text_test_oracle import NoRawSourceTextTestOracle
from sarj_python_lint.rules.no_redundant_attribute_unpacking import NoRedundantAttributeUnpacking
from sarj_python_lint.rules.no_redundant_literal_description import NoRedundantLiteralDescription
from sarj_python_lint.rules.no_redundant_module_alias_exports import NoRedundantModuleAliasExports
from sarj_python_lint.rules.no_repeated_string_literal import NoRepeatedStringLiteral
from sarj_python_lint.rules.no_repeated_test_body import NoRepeatedTestBody
from sarj_python_lint.rules.no_restated_comment import NoRestatedComment
from sarj_python_lint.rules.no_secret_in_log import NoSecretInLog
from sarj_python_lint.rules.no_select_star import NoSelectStar
from sarj_python_lint.rules.no_service_behavior_in_settings import NoServiceBehaviorInSettings
from sarj_python_lint.rules.no_shallow_container_type_guard import NoShallowContainerTypeGuard
from sarj_python_lint.rules.no_string_concat_in_loop import NoStringConcatInLoop
from sarj_python_lint.rules.no_stringified_optional import NoStringifiedOptional
from sarj_python_lint.rules.no_swallowed_asyncio_cancellation import NoSwallowedAsyncioCancellation
from sarj_python_lint.rules.no_task_spawn_in_constructor import NoTaskSpawnInConstructor
from sarj_python_lint.rules.no_tautological_expect import NoTautologicalExpect
from sarj_python_lint.rules.no_test_comments import NoTestComments
from sarj_python_lint.rules.no_test_method_grafting import NoTestMethodGrafting
from sarj_python_lint.rules.no_transport_error_text_in_log import NoTransportErrorTextInLog
from sarj_python_lint.rules.no_typed_doc_sections import NoTypedDocSections
from sarj_python_lint.rules.no_uninspected_speech_handle_await import NoUninspectedSpeechHandleAwait
from sarj_python_lint.rules.no_unique_violation_message_match import (
    NoUniqueViolationMessageMatch,
)
from sarj_python_lint.rules.no_unnecessary_docstring import NoUnnecessaryDocstring
from sarj_python_lint.rules.no_unused_copy_result import NoUnusedCopyResult
from sarj_python_lint.rules.no_unused_suppression import NoUnusedSuppression
from sarj_python_lint.rules.no_unused_underscored_keyword_parameter import NoUnusedUnderscoredKeywordParameter
from sarj_python_lint.rules.no_unused_value_marker import NoUnusedValueMarker
from sarj_python_lint.rules.no_vague_suppression_description import (
    NoVagueSuppressionDescription,
)
from sarj_python_lint.rules.no_whole_request_response_payload_in_log import (
    NoWholeRequestResponsePayloadInLog,
)
from sarj_python_lint.rules.opaque_parametrize_case_needs_id import OpaqueParametrizeCaseNeedsId
from sarj_python_lint.rules.over_mocked_test import OverMockedTest
from sarj_python_lint.rules.phase_label_comment import TestPhaseLabelComment
from sarj_python_lint.rules.prefer_autospec_for_callable_mock import PreferAutospecForCallableMock
from sarj_python_lint.rules.prefer_class_row import PreferClassRow
from sarj_python_lint.rules.prefer_collection_comprehension import PreferCollectionComprehension
from sarj_python_lint.rules.prefer_configured_cloud_scope import PreferConfiguredCloudScope
from sarj_python_lint.rules.prefer_constant_time_secret_compare import (
    PreferConstantTimeSecretCompare,
)
from sarj_python_lint.rules.prefer_declarative_batch_validation import PreferDeclarativeBatchValidation
from sarj_python_lint.rules.prefer_fstring_over_concat import PreferFstringOverConcat
from sarj_python_lint.rules.prefer_immutable_module_constant import (
    PreferImmutableModuleConstant,
)
from sarj_python_lint.rules.prefer_injected_dependency_over_monkeypatch import (
    PreferInjectedDependencyOverMonkeypatch,
)
from sarj_python_lint.rules.prefer_injected_service import PreferInjectedService
from sarj_python_lint.rules.prefer_library_fake import PreferLibraryFake
from sarj_python_lint.rules.prefer_literal_over_choice_pattern import PreferLiteralOverChoicePattern
from sarj_python_lint.rules.prefer_match_assert_never import PreferMatchAssertNever
from sarj_python_lint.rules.prefer_match_exception_dispatch import PreferMatchExceptionDispatch
from sarj_python_lint.rules.prefer_match_type_dispatch import PreferMatchTypeDispatch
from sarj_python_lint.rules.prefer_match_value_dispatch import PreferMatchValueDispatch
from sarj_python_lint.rules.prefer_module_level_constant import (
    PreferModuleLevelConstant,
)
from sarj_python_lint.rules.prefer_monkeypatch_for_process_state_in_test import (
    PreferMonkeypatchForProcessStateInTest,
)
from sarj_python_lint.rules.prefer_monotonic_for_elapsed_time import PreferMonotonicForElapsedTime
from sarj_python_lint.rules.prefer_namedtuple_over_tuple_return import (
    PreferNamedtupleOverTupleReturn,
)
from sarj_python_lint.rules.prefer_native_string_check import PreferNativeStringCheck
from sarj_python_lint.rules.prefer_nominal_id_types import PreferNominalIdTypes
from sarj_python_lint.rules.prefer_non_nullable_collection import (
    PreferNonNullableCollection,
)
from sarj_python_lint.rules.prefer_or_pattern import PreferOrPattern
from sarj_python_lint.rules.prefer_pydantic_json_value import PreferPydanticJsonValue
from sarj_python_lint.rules.prefer_pytest_fixture_contract import PreferPytestFixtureContract
from sarj_python_lint.rules.prefer_pytest_fixture_injection import PreferPytestFixtureInjection
from sarj_python_lint.rules.prefer_regex_fullmatch import PreferRegexFullmatch
from sarj_python_lint.rules.prefer_required_constructor_parameters import PreferRequiredConstructorParameters
from sarj_python_lint.rules.prefer_self_documenting_constant import (
    PreferSelfDocumentingConstant,
)
from sarj_python_lint.rules.prefer_self_type_annotation import PreferSelfTypeAnnotation
from sarj_python_lint.rules.prefer_set_isdisjoint import PreferSetIsdisjoint
from sarj_python_lint.rules.prefer_str_enum import PreferStrEnum
from sarj_python_lint.rules.prefer_struct_over_namedtuple import (
    PreferStructOverNamedtuple,
)
from sarj_python_lint.rules.prefer_walrus_awaited_none_guard import PreferWalrusAwaitedNoneGuard
from sarj_python_lint.rules.prefer_walrus_comprehension_filter import (
    PreferWalrusComprehensionFilter,
)
from sarj_python_lint.rules.prefer_walrus_regex_match import PreferWalrusRegexMatch
from sarj_python_lint.rules.prefer_walrus_stream_loop import PreferWalrusStreamLoop
from sarj_python_lint.rules.production_derived_test_cases import ProductionDerivedTestCases
from sarj_python_lint.rules.psycopg_sql_format_field_mismatch import PsycopgSqlFormatFieldMismatch
from sarj_python_lint.rules.pytest_fixture_returns_bare_tuple import PytestFixtureReturnsBareTuple
from sarj_python_lint.rules.redundant_class_docstring import RedundantClassDocstring
from sarj_python_lint.rules.redundant_docstring import RedundantDocstring
from sarj_python_lint.rules.redundant_module_docstring import RedundantModuleDocstring
from sarj_python_lint.rules.repeated_kwarg_heavy_call_in_test import RepeatedKwargHeavyCallInTest
from sarj_python_lint.rules.repeated_static_call_cases import RepeatedStaticCallCases
from sarj_python_lint.rules.repeated_test_composition import RepeatedTestComposition
from sarj_python_lint.rules.require_constrained_api_integer import RequireConstrainedApiInteger
from sarj_python_lint.rules.require_explicit_contract_implementation import RequireExplicitContractImplementation
from sarj_python_lint.rules.require_explicit_psycopg_transaction import RequireExplicitPsycopgTransaction
from sarj_python_lint.rules.require_explicit_service_contract import RequireExplicitServiceContract
from sarj_python_lint.rules.require_injectable_retry_sleep import RequireInjectableRetrySleep
from sarj_python_lint.rules.require_keyword_only_swap_prone_params import (
    RequireKeywordOnlySwapProneParams,
)
from sarj_python_lint.rules.require_nodecode_for_splitting_settings_field import (
    RequireNoDecodeForSplittingSettingsField,
)
from sarj_python_lint.rules.require_port_for_service import RequirePortForService
from sarj_python_lint.rules.require_precise_factory_signature import RequirePreciseFactorySignature
from sarj_python_lint.rules.require_public_dependency_contract import RequirePublicDependencyContract
from sarj_python_lint.rules.require_pydantic_for_external_json import (
    RequirePydanticForExternalJson,
)
from sarj_python_lint.rules.require_pydantic_for_mapping_shape import RequirePydanticForMappingShape
from sarj_python_lint.rules.require_pydantic_for_structured_payload import RequirePydanticForStructuredPayload
from sarj_python_lint.rules.require_pydantic_ordinal_lower_bound import (
    RequirePydanticOrdinalLowerBound,
)
from sarj_python_lint.rules.restated_test_docstring import RestatedTestDocstring
from sarj_python_lint.rules.shared_mutable_pydantic_factory import SharedMutablePydanticFactory
from sarj_python_lint.rules.stepdown import Stepdown
from sarj_python_lint.rules.store_get_delegates_to_bulk_read import StoreGetDelegatesToBulkRead
from sarj_python_lint.rules.store_insert_requires_on_conflict import (
    StoreInsertRequiresOnConflict,
)
from sarj_python_lint.rules.subprocess_kill_without_reap import SubprocessKillWithoutReap
from sarj_python_lint.rules.timestamp_order_requires_tiebreaker import TimestampOrderRequiresTiebreaker
from sarj_python_lint.rules.trailing_value_narration import TrailingValueNarration
from sarj_python_lint.rules.uncontrolled_randomness_in_test import UncontrolledRandomnessInTest
from sarj_python_lint.rules.unused_mock_setup import UnusedMockSetup
from sarj_python_lint.rules.unused_test_factory_option import UnusedTestFactoryOption


if TYPE_CHECKING:
    from collections.abc import Mapping

    from sarj_python_lint.rule_base import Rule
from sarj_python_lint.rules.acquire_before_try import AcquireBeforeTry
from sarj_python_lint.rules.async_executor_shutdown import AsyncExecutorShutdown
from sarj_python_lint.rules.async_subprocess_cancellation_cleanup import AsyncSubprocessCancellationCleanup
from sarj_python_lint.rules.cancel_owned_task_without_join import CancelOwnedTaskWithoutJoin
from sarj_python_lint.rules.delete_route_returns_no_content import DeleteRouteReturnsNoContent
from sarj_python_lint.rules.duplicate_adjacent_exception_handler import DuplicateAdjacentExceptionHandler
from sarj_python_lint.rules.duplicate_closed_pure_helper import DuplicateClosedPureHelper
from sarj_python_lint.rules.duplicate_module_helper import DuplicateModuleHelper
from sarj_python_lint.rules.duplicate_pytest_fixture_params import DuplicatePytestFixtureParams
from sarj_python_lint.rules.exit_stack_requires_lifecycle_owner import ExitStackRequiresLifecycleOwner
from sarj_python_lint.rules.failed_probe_zero_threshold import FailedProbeZeroThreshold
from sarj_python_lint.rules.fastapi_route_declares_security import FastapiRouteDeclaresSecurity
from sarj_python_lint.rules.inline_single_use_fixture import InlineSingleUseFixture
from sarj_python_lint.rules.inline_single_use_local import InlineSingleUseLocal
from sarj_python_lint.rules.merge_converging_adjacent_guards import MergeConvergingAdjacentGuards
from sarj_python_lint.rules.nan_hidden_by_builtin_min import NanHiddenByBuiltinMin
from sarj_python_lint.rules.no_all_string_record import NoAllStringRecord
from sarj_python_lint.rules.no_async_client_in_constructor import NoAsyncClientInConstructor
from sarj_python_lint.rules.no_bool_coupled_nullable_slot import NoBoolCoupledNullableSlot
from sarj_python_lint.rules.no_boolean_state_soup import NoBooleanStateSoup
from sarj_python_lint.rules.no_call_recording_double import NoCallRecordingDouble
from sarj_python_lint.rules.no_call_time_credential_check import NoCallTimeCredentialCheck
from sarj_python_lint.rules.no_check_then_subscript import NoCheckThenSubscript
from sarj_python_lint.rules.no_collaborator_factory_parameter import NoCollaboratorFactoryParameter
from sarj_python_lint.rules.no_conflicting_pydantic_alias_validation import NoConflictingPydanticAliasValidation
from sarj_python_lint.rules.no_contradictory_type_guard import NoContradictoryTypeGuard
from sarj_python_lint.rules.no_create_verb_in_post_path import NoCreateVerbInPostPath
from sarj_python_lint.rules.no_custom_control_flow_exception import NoCustomControlFlowException
from sarj_python_lint.rules.no_defaulted_environment_setting import NoDefaultedEnvironmentSetting
from sarj_python_lint.rules.no_dict_literal_from_dict import NoDictLiteralFromDict
from sarj_python_lint.rules.no_discarded_tagged_outcome import NoDiscardedTaggedOutcome
from sarj_python_lint.rules.no_duplicate_enum_subset import NoDuplicateEnumSubset
from sarj_python_lint.rules.no_duplicate_field_validator_body import NoDuplicateFieldValidatorBody
from sarj_python_lint.rules.no_duplicate_type_alias import NoDuplicateTypeAlias
from sarj_python_lint.rules.no_dynamic_builtins import NoDynamicBuiltins
from sarj_python_lint.rules.no_eager_asyncio_task_fanout import NoEagerAsyncioTaskFanout
from sarj_python_lint.rules.no_empty_before_validator_return import NoEmptyBeforeValidatorReturn
from sarj_python_lint.rules.no_empty_nominal_id import NoEmptyNominalId
from sarj_python_lint.rules.no_empty_string_absence_default import NoEmptyStringAbsenceDefault
from sarj_python_lint.rules.no_empty_string_default import NoEmptyStringDefault
from sarj_python_lint.rules.no_enum_literal_comparison import NoEnumLiteralComparison
from sarj_python_lint.rules.no_enum_value_bridge import NoEnumValueBridge
from sarj_python_lint.rules.no_exception_text_in_500_detail import NoExceptionTextIn500Detail
from sarj_python_lint.rules.no_expired_entry_point import NoExpiredEntryPoint
from sarj_python_lint.rules.no_failure_conflated_with_absence import NoFailureConflatedWithAbsence
from sarj_python_lint.rules.no_false_default_in_patch_model import NoFalseDefaultInPatchModel
from sarj_python_lint.rules.no_field_by_field_model_copy import NoFieldByFieldModelCopy
from sarj_python_lint.rules.no_fixed_message_property_on_model import NoFixedMessagePropertyOnModel
from sarj_python_lint.rules.no_folded_bad_request_not_found import NoFoldedBadRequestNotFound
from sarj_python_lint.rules.no_formatted_error_return import NoFormattedErrorReturn
from sarj_python_lint.rules.no_future_annotations_py314 import NoFutureAnnotationsPy314
from sarj_python_lint.rules.no_gather_first_exception_reraise import NoGatherFirstExceptionReraise
from sarj_python_lint.rules.no_http_exception_in_services import NoHttpExceptionInServices
from sarj_python_lint.rules.no_imperative_enum_subset_rejection import NoImperativeEnumSubsetRejection
from sarj_python_lint.rules.no_impossible_pydantic_field_bounds import NoImpossiblePydanticFieldBounds
from sarj_python_lint.rules.no_impure_value_model_or_property import NoImpureValueModelOrProperty
from sarj_python_lint.rules.no_injected_dependency_close import NoInjectedDependencyClose
from sarj_python_lint.rules.no_invalid_pydantic_bypass import NoInvalidPydanticBypass
from sarj_python_lint.rules.no_invalid_pydantic_validator_return import NoInvalidPydanticValidatorReturn
from sarj_python_lint.rules.no_json_schema_example_values import NoJsonSchemaExampleValues
from sarj_python_lint.rules.no_keyed_accessor_helper import NoKeyedAccessorHelper
from sarj_python_lint.rules.no_literal_flag_argument import NoLiteralFlagArgument
from sarj_python_lint.rules.no_logical_or_fallback import NoLogicalOrFallback
from sarj_python_lint.rules.no_magic_arithmetic import NoMagicArithmetic
from sarj_python_lint.rules.no_model_dump_json_default import NoModelDumpJsonDefault
from sarj_python_lint.rules.no_model_dump_revalidate import NoModelDumpRevalidate
from sarj_python_lint.rules.no_model_fields_set_merge import NoModelFieldsSetMerge
from sarj_python_lint.rules.no_mutable_field_on_frozen_model import NoMutableFieldOnFrozenModel
from sarj_python_lint.rules.no_mutable_module_state import NoMutableModuleState
from sarj_python_lint.rules.no_nested_pool_acquisition import NoNestedPoolAcquisition
from sarj_python_lint.rules.no_nominal_rebrand import NoNominalRebrand
from sarj_python_lint.rules.no_none_passthrough_parameter import NoNonePassthroughParameter
from sarj_python_lint.rules.no_nonlocal_statement import NoNonlocalStatement
from sarj_python_lint.rules.no_nullable_collaborator import NoNullableCollaborator
from sarj_python_lint.rules.no_nullable_tenant_scope import NoNullableTenantScope
from sarj_python_lint.rules.no_optional_nominal_rewrap import NoOptionalNominalRewrap
from sarj_python_lint.rules.no_optional_status_enum_field import NoOptionalStatusEnumField
from sarj_python_lint.rules.no_partial_type_is import NoPartialTypeIs
from sarj_python_lint.rules.no_per_call_client import NoPerCallClient
from sarj_python_lint.rules.no_per_call_http_client import NoPerCallHttpClient
from sarj_python_lint.rules.no_per_call_type_adapter import NoPerCallTypeAdapter
from sarj_python_lint.rules.no_production_assert_narrowing import NoProductionAssertNarrowing
from sarj_python_lint.rules.no_psycopg_execution_in_loop import NoPsycopgExecutionInLoop
from sarj_python_lint.rules.no_pydantic_validation_opt_out import NoPydanticValidationOptOut
from sarj_python_lint.rules.no_pydantic_validator_decorator import NoPydanticValidatorDecorator
from sarj_python_lint.rules.no_raising_protocol_method import NoRaisingProtocolMethod
from sarj_python_lint.rules.no_raw_redirect_target_check import NoRawRedirectTargetCheck
from sarj_python_lint.rules.no_recording_store import NoRecordingStore
from sarj_python_lint.rules.no_redundant_local_alias import NoRedundantLocalAlias
from sarj_python_lint.rules.no_redundant_sql_alias import NoRedundantSqlAlias
from sarj_python_lint.rules.no_repeated_isinstance_unwrap import NoRepeatedIsinstanceUnwrap
from sarj_python_lint.rules.no_retained_feature_flag import NoRetainedFeatureFlag
from sarj_python_lint.rules.no_session_advisory_lock_on_pooled_connection import NoSessionAdvisoryLockOnPooledConnection
from sarj_python_lint.rules.no_shallow_record_type_guard import NoShallowRecordTypeGuard
from sarj_python_lint.rules.no_shared_mutable_default import NoSharedMutableDefault
from sarj_python_lint.rules.no_singleton_store_call_in_loop import NoSingletonStoreCallInLoop
from sarj_python_lint.rules.no_slash_collection_root_under_prefix import NoSlashCollectionRootUnderPrefix
from sarj_python_lint.rules.no_state_dependent_nullable import NoStateDependentNullable
from sarj_python_lint.rules.no_swallowed_exception import NoSwallowedException
from sarj_python_lint.rules.no_sys_path_mutation import NoSysPathMutation
from sarj_python_lint.rules.no_type_checking_only_model_annotation import NoTypeCheckingOnlyModelAnnotation
from sarj_python_lint.rules.no_unguarded_min_max import NoUnguardedMinMax
from sarj_python_lint.rules.no_unguarded_next import NoUnguardedNext
from sarj_python_lint.rules.no_unguarded_split_index import NoUnguardedSplitIndex
from sarj_python_lint.rules.no_unimplemented_test_double import NoUnimplementedTestDouble
from sarj_python_lint.rules.no_unknown_pydantic_validator_field import NoUnknownPydanticValidatorField
from sarj_python_lint.rules.no_unobserved_task_exception import NoUnobservedTaskException
from sarj_python_lint.rules.no_unscoped_async_client_factory import NoUnscopedAsyncClientFactory
from sarj_python_lint.rules.no_validation_error_text_in_log import NoValidationErrorTextInLog
from sarj_python_lint.rules.no_value_error_forwarder import NoValueErrorForwarder
from sarj_python_lint.rules.no_wall_clock_in_event_identity import NoWallClockInEventIdentity
from sarj_python_lint.rules.no_wide_interface import NoWideInterface
from sarj_python_lint.rules.no_work_verb_get_route import NoWorkVerbGetRoute
from sarj_python_lint.rules.numeric_literal_separators import NumericLiteralSeparators
from sarj_python_lint.rules.prefer_application_model_joins import PreferApplicationModelJoins
from sarj_python_lint.rules.prefer_bulk_upsert import PreferBulkUpsert
from sarj_python_lint.rules.prefer_coordinated_state_owner import PreferCoordinatedStateOwner
from sarj_python_lint.rules.prefer_dataclass_slots import PreferDataclassSlots
from sarj_python_lint.rules.prefer_decimal_money import PreferDecimalMoney
from sarj_python_lint.rules.prefer_defaultdict import PreferDefaultdict
from sarj_python_lint.rules.prefer_digest_field_type import PreferDigestFieldType
from sarj_python_lint.rules.prefer_direct_import_module import PreferDirectImportModule
from sarj_python_lint.rules.prefer_direct_iteration import PreferDirectIteration
from sarj_python_lint.rules.prefer_discriminated_model_union import PreferDiscriminatedModelUnion
from sarj_python_lint.rules.prefer_email_field_type import PreferEmailFieldType
from sarj_python_lint.rules.prefer_exception_propagation import PreferExceptionPropagation
from sarj_python_lint.rules.prefer_explicit_class_contract import PreferExplicitClassContract
from sarj_python_lint.rules.prefer_explicit_state_union import PreferExplicitStateUnion
from sarj_python_lint.rules.prefer_explicit_value_model_construction import PreferExplicitValueModelConstruction
from sarj_python_lint.rules.prefer_frozen_dataclass import PreferFrozenDataclass
from sarj_python_lint.rules.prefer_grouped_settings import PreferGroupedSettings
from sarj_python_lint.rules.prefer_itertools_batched import PreferItertoolsBatched
from sarj_python_lint.rules.prefer_match_none_check import PreferMatchNoneCheck
from sarj_python_lint.rules.prefer_model_validate_json import PreferModelValidateJson
from sarj_python_lint.rules.prefer_named_literal_alias import PreferNamedLiteralAlias
from sarj_python_lint.rules.prefer_named_sql_parameters import PreferNamedSqlParameters
from sarj_python_lint.rules.prefer_named_state_transition import PreferNamedStateTransition
from sarj_python_lint.rules.prefer_next_over_search_loop import PreferNextOverSearchLoop
from sarj_python_lint.rules.prefer_nominal_mapping_keys import PreferNominalMappingKeys
from sarj_python_lint.rules.prefer_nonempty_collection_contract import PreferNonemptyCollectionContract
from sarj_python_lint.rules.prefer_openai_sdk_client import PreferOpenaiSdkClient
from sarj_python_lint.rules.prefer_optional_composite import PreferOptionalComposite
from sarj_python_lint.rules.prefer_optional_field_group import PreferOptionalFieldGroup
from sarj_python_lint.rules.prefer_outcome_variants import PreferOutcomeVariants
from sarj_python_lint.rules.prefer_package_for_module_family import PreferPackageForModuleFamily
from sarj_python_lint.rules.prefer_precise_object_contract import PreferPreciseObjectContract
from sarj_python_lint.rules.prefer_pydantic_model_assertion import PreferPydanticModelAssertion
from sarj_python_lint.rules.prefer_pytest_dependency_fixtures import PreferPytestDependencyFixtures
from sarj_python_lint.rules.prefer_required_prerequisite import PreferRequiredPrerequisite
from sarj_python_lint.rules.prefer_result_over_caught_builtin_error import PreferResultOverCaughtBuiltinError
from sarj_python_lint.rules.prefer_result_over_nullable_exception import PreferResultOverNullableException
from sarj_python_lint.rules.prefer_runtime_validation import PreferRuntimeValidation
from sarj_python_lint.rules.prefer_secret_field_type import PreferSecretFieldType
from sarj_python_lint.rules.prefer_semantic_temporal_types import PreferSemanticTemporalTypes
from sarj_python_lint.rules.prefer_shared_nonempty_str import PreferSharedNonemptyStr
from sarj_python_lint.rules.prefer_single_parametrize_contract import PreferSingleParametrizeContract
from sarj_python_lint.rules.prefer_single_psycopg_cursor import PreferSinglePsycopgCursor
from sarj_python_lint.rules.prefer_typed_cli import PreferTypedCli
from sarj_python_lint.rules.prefer_typed_range_object import PreferTypedRangeObject
from sarj_python_lint.rules.prefer_typed_settings_field import PreferTypedSettingsField
from sarj_python_lint.rules.prefer_unique_collection_type import PreferUniqueCollectionType
from sarj_python_lint.rules.prefer_url_field_type import PreferUrlFieldType
from sarj_python_lint.rules.prefer_validated_uuid_comparison import PreferValidatedUuidComparison
from sarj_python_lint.rules.prefer_zoneinfo_type import PreferZoneinfoType
from sarj_python_lint.rules.preserve_json_merge_patch_nulls import PreserveJsonMergePatchNulls
from sarj_python_lint.rules.pytest_fixture_returns_closed_resource import PytestFixtureReturnsClosedResource
from sarj_python_lint.rules.pytest_test_size_budget import PytestTestSizeBudget
from sarj_python_lint.rules.redundant_test_constructor_forwarder import RedundantTestConstructorForwarder
from sarj_python_lint.rules.require_bounded_while_loop import RequireBoundedWhileLoop
from sarj_python_lint.rules.require_entry_point_lifecycle import RequireEntryPointLifecycle
from sarj_python_lint.rules.require_exp_on_jwt_decode import RequireExpOnJwtDecode
from sarj_python_lint.rules.require_explicit_frozen_settings_model import RequireExplicitFrozenSettingsModel
from sarj_python_lint.rules.require_explicit_pydantic_model_config import RequireExplicitPydanticModelConfig
from sarj_python_lint.rules.require_hidden_settings_input import RequireHiddenSettingsInput
from sarj_python_lint.rules.require_none_default_in_override_settings import RequireNoneDefaultInOverrideSettings
from sarj_python_lint.rules.require_oauth_callback_error_params import RequireOauthCallbackErrorParams
from sarj_python_lint.rules.require_request_model_length_bounds import RequireRequestModelLengthBounds
from sarj_python_lint.rules.require_total_enum_mapping import RequireTotalEnumMapping
from sarj_python_lint.rules.server_proxied_file_upload import ServerProxiedFileUpload
from sarj_python_lint.rules.service_singleton_delegates_to_bulk import ServiceSingletonDelegatesToBulk
from sarj_python_lint.rules.stable_retry_idempotency_key import StableRetryIdempotencyKey
from sarj_python_lint.rules.store_field_update_reuses_upsert import StoreFieldUpdateReusesUpsert
from sarj_python_lint.rules.store_insert_requires_explicit_conflict_policy import (
    StoreInsertRequiresExplicitConflictPolicy,
)
from sarj_python_lint.rules.store_method_repeats_entity import StoreMethodRepeatsEntity
from sarj_python_lint.rules.test_without_explicit_oracle import NoExplicitTestOracle
from sarj_python_lint.rules.validator_returns_witness import ValidatorReturnsWitness


_AUTHORING_REGISTRY: Mapping[str, type[Rule]] = MappingProxyType(
    {
        PreferLiteralOverChoicePattern.id: PreferLiteralOverChoicePattern,
        NoUnguardedMinMax.id: NoUnguardedMinMax,
        NoUnguardedSplitIndex.id: NoUnguardedSplitIndex,
        NoUnguardedNext.id: NoUnguardedNext,
        RequireBoundedWhileLoop.id: RequireBoundedWhileLoop,
        NoMutableModuleState.id: NoMutableModuleState,
        NoImpureValueModelOrProperty.id: NoImpureValueModelOrProperty,
        NoLogicalOrFallback.id: NoLogicalOrFallback,
        NoMutableFieldOnFrozenModel.id: NoMutableFieldOnFrozenModel,
        NoProductionAssertNarrowing.id: NoProductionAssertNarrowing,
        PreferNonemptyCollectionContract.id: PreferNonemptyCollectionContract,
        NoNullableTenantScope.id: NoNullableTenantScope,
        NoCheckThenSubscript.id: NoCheckThenSubscript,
        PreferTypedRangeObject.id: PreferTypedRangeObject,
        RequireExplicitPydanticModelConfig.id: RequireExplicitPydanticModelConfig,
        NoFutureAnnotationsPy314.id: NoFutureAnnotationsPy314,
        PreferModelValidateJson.id: PreferModelValidateJson,
        PreferDataclassSlots.id: PreferDataclassSlots,
        PreferOpenaiSdkClient.id: PreferOpenaiSdkClient,
        NoCallTimeCredentialCheck.id: NoCallTimeCredentialCheck,
        NoUnusedSuppression.id: NoUnusedSuppression,
        NoNaiveCursorDatetime.id: NoNaiveCursorDatetime,
        NoStringifiedOptional.id: NoStringifiedOptional,
        NoFailOpenSettings.id: NoFailOpenSettings,
        NoEmptyNominalId.id: NoEmptyNominalId,
        NoPermissivePydanticInputConfig.id: NoPermissivePydanticInputConfig,
        NoMissingMoneyAsZero.id: NoMissingMoneyAsZero,
        NoImperativeEnumSubsetRejection.id: NoImperativeEnumSubsetRejection,
        NoBooleanStateSoup.id: NoBooleanStateSoup,
        AcquireBeforeTry.id: AcquireBeforeTry,
        ValidatorReturnsWitness.id: ValidatorReturnsWitness,
        NoBoolCoupledNullableSlot.id: NoBoolCoupledNullableSlot,
        PreferExplicitStateUnion.id: PreferExplicitStateUnion,
        NoSessionAdvisoryLockOnPooledConnection.id: NoSessionAdvisoryLockOnPooledConnection,
        NoStateDependentNullable.id: NoStateDependentNullable,
        InlineSingleUseFixture.id: InlineSingleUseFixture,
        NoDuplicateEnumSubset.id: NoDuplicateEnumSubset,
        NoExpiredEntryPoint.id: NoExpiredEntryPoint,
        RequireEntryPointLifecycle.id: RequireEntryPointLifecycle,
        PreferPackageForModuleFamily.id: PreferPackageForModuleFamily,
        NoFormattedErrorReturn.id: NoFormattedErrorReturn,
        PreferResultOverCaughtBuiltinError.id: PreferResultOverCaughtBuiltinError,
        NoKeyedAccessorHelper.id: NoKeyedAccessorHelper,
        NoSingletonStoreCallInLoop.id: NoSingletonStoreCallInLoop,
        NoAllStringRecord.id: NoAllStringRecord,
        PreferDigestFieldType.id: PreferDigestFieldType,
        PreferEmailFieldType.id: PreferEmailFieldType,
        NoJsonSchemaExampleValues.id: NoJsonSchemaExampleValues,
        RequireExplicitFrozenSettingsModel.id: RequireExplicitFrozenSettingsModel,
        RequireNoneDefaultInOverrideSettings.id: RequireNoneDefaultInOverrideSettings,
        NoOptionalStatusEnumField.id: NoOptionalStatusEnumField,
        NoEmptyStringDefault.id: NoEmptyStringDefault,
        NoTypeCheckingOnlyModelAnnotation.id: NoTypeCheckingOnlyModelAnnotation,
        NoRepeatedIsinstanceUnwrap.id: NoRepeatedIsinstanceUnwrap,
        NoEmptyStringAbsenceDefault.id: NoEmptyStringAbsenceDefault,
        NoMethodContradictingRoute.id: NoMethodContradictingRoute,
        NoHttpExceptionNotFound.id: NoHttpExceptionNotFound,
        HttpExceptionDetailIsCode.id: HttpExceptionDetailIsCode,
        NoBlobBytesResponse.id: NoBlobBytesResponse,
        NoTransportErrorTextInLog.id: NoTransportErrorTextInLog,
        NoCredentialDeleteOnAnyErrorStatus.id: NoCredentialDeleteOnAnyErrorStatus,
        NoChainedLoggerBind.id: NoChainedLoggerBind,
        RequireRequestModelLengthBounds.id: RequireRequestModelLengthBounds,
        NoRawRedirectTargetCheck.id: NoRawRedirectTargetCheck,
        RequireOauthCallbackErrorParams.id: RequireOauthCallbackErrorParams,
        NoValidationErrorTextInLog.id: NoValidationErrorTextInLog,
        NoNestedPoolAcquisition.id: NoNestedPoolAcquisition,
        PreferZoneinfoType.id: PreferZoneinfoType,
        NoModelDumpJsonDefault.id: NoModelDumpJsonDefault,
        NoEnumValueBridge.id: NoEnumValueBridge,
        NoModelFieldsSetMerge.id: NoModelFieldsSetMerge,
        NoOptionalNominalRewrap.id: NoOptionalNominalRewrap,
        PreferUniqueCollectionType.id: PreferUniqueCollectionType,
        PreferNamedSqlParameters.id: PreferNamedSqlParameters,
        NoNonePassthroughParameter.id: NoNonePassthroughParameter,
        NoFieldByFieldModelCopy.id: NoFieldByFieldModelCopy,
        NoLiteralFlagArgument.id: NoLiteralFlagArgument,
        NoModelDumpRevalidate.id: NoModelDumpRevalidate,
        NoCallRecordingDouble.id: NoCallRecordingDouble,
        NoNullableCollaborator.id: NoNullableCollaborator,
        NoUnimplementedTestDouble.id: NoUnimplementedTestDouble,
        NoCollaboratorFactoryParameter.id: NoCollaboratorFactoryParameter,
        NoRaisingProtocolMethod.id: NoRaisingProtocolMethod,
        DuplicateModuleHelper.id: DuplicateModuleHelper,
        PreferSharedNonemptyStr.id: PreferSharedNonemptyStr,
        NoDuplicateTypeAlias.id: NoDuplicateTypeAlias,
        PreferUrlFieldType.id: PreferUrlFieldType,
        NoFixedMessagePropertyOnModel.id: NoFixedMessagePropertyOnModel,
        StoreMethodRepeatsEntity.id: StoreMethodRepeatsEntity,
        EscapeLikePatternInput.id: EscapeLikePatternInput,
        NoDictLiteralFromDict.id: NoDictLiteralFromDict,
        NoPerCallClient.id: NoPerCallClient,
        NoWideInterface.id: NoWideInterface,
        StableRetryIdempotencyKey.id: StableRetryIdempotencyKey,
        NoFalseDefaultInPatchModel.id: NoFalseDefaultInPatchModel,
        NoEmptyBeforeValidatorReturn.id: NoEmptyBeforeValidatorReturn,
        NoWallClockInEventIdentity.id: NoWallClockInEventIdentity,
        NoTaskSpawnInConstructor.id: NoTaskSpawnInConstructor,
        NoUninspectedSpeechHandleAwait.id: NoUninspectedSpeechHandleAwait,
        NoEagerAsyncioTaskFanout.id: NoEagerAsyncioTaskFanout,
        PreserveJsonMergePatchNulls.id: PreserveJsonMergePatchNulls,
        NoPerCallTypeAdapter.id: NoPerCallTypeAdapter,
        NoPydanticValidatorDecorator.id: NoPydanticValidatorDecorator,
        NoPerCallHttpClient.id: NoPerCallHttpClient,
        MergeConvergingAdjacentGuards.id: MergeConvergingAdjacentGuards,
        NoPydanticValidationOptOut.id: NoPydanticValidationOptOut,
        PreferSecretFieldType.id: PreferSecretFieldType,
        NoEnumLiteralComparison.id: NoEnumLiteralComparison,
        PreferDecimalMoney.id: PreferDecimalMoney,
        NoHttpExceptionInServices.id: NoHttpExceptionInServices,
        NoNominalRebrand.id: NoNominalRebrand,
        NoFailureConflatedWithAbsence.id: NoFailureConflatedWithAbsence,
        PreferFrozenDataclass.id: PreferFrozenDataclass,
        PreferDirectIteration.id: PreferDirectIteration,
        PreferItertoolsBatched.id: PreferItertoolsBatched,
        RequireTotalEnumMapping.id: RequireTotalEnumMapping,
        NoInjectedDependencyClose.id: NoInjectedDependencyClose,
        NoGatherFirstExceptionReraise.id: NoGatherFirstExceptionReraise,
        NoSwallowedException.id: NoSwallowedException,
        NoRetainedFeatureFlag.id: NoRetainedFeatureFlag,
        ServerProxiedFileUpload.id: ServerProxiedFileUpload,
        InlineSingleUseLocal.id: InlineSingleUseLocal,
        PreferResultOverNullableException.id: PreferResultOverNullableException,
        PreferNextOverSearchLoop.id: PreferNextOverSearchLoop,
        PreferMatchNoneCheck.id: PreferMatchNoneCheck,
        ExitStackRequiresLifecycleOwner.id: ExitStackRequiresLifecycleOwner,
        PytestTestSizeBudget.id: PytestTestSizeBudget,
        PreferNamedLiteralAlias.id: PreferNamedLiteralAlias,
        PreferNamedStateTransition.id: PreferNamedStateTransition,
        PreferExceptionPropagation.id: PreferExceptionPropagation,
        PreferRequiredPrerequisite.id: PreferRequiredPrerequisite,
        PreferSingleParametrizeContract.id: PreferSingleParametrizeContract,
        NoValueErrorForwarder.id: NoValueErrorForwarder,
        PreferDefaultdict.id: PreferDefaultdict,
        NoNonlocalStatement.id: NoNonlocalStatement,
        NoUnscopedAsyncClientFactory.id: NoUnscopedAsyncClientFactory,
        PsycopgSqlFormatFieldMismatch.id: PsycopgSqlFormatFieldMismatch,
        NoUnobservedTaskException.id: NoUnobservedTaskException,
        RequireHiddenSettingsInput.id: RequireHiddenSettingsInput,
        PreferSemanticTemporalTypes.id: PreferSemanticTemporalTypes,
        PreferExplicitValueModelConstruction.id: PreferExplicitValueModelConstruction,
        PreferOutcomeVariants.id: PreferOutcomeVariants,
        NoMagicArithmetic.id: NoMagicArithmetic,
        PreferExplicitClassContract.id: PreferExplicitClassContract,
        PreferNominalMappingKeys.id: PreferNominalMappingKeys,
        NumericLiteralSeparators.id: NumericLiteralSeparators,
        PreferCoordinatedStateOwner.id: PreferCoordinatedStateOwner,
        PreferInjectedService.id: PreferInjectedService,
        PreferConfiguredCloudScope.id: PreferConfiguredCloudScope,
        FastapiRouteDeclaresSecurity.id: FastapiRouteDeclaresSecurity,
        PreferValidatedUuidComparison.id: PreferValidatedUuidComparison,
        PreferSinglePsycopgCursor.id: PreferSinglePsycopgCursor,
        NoPsycopgExecutionInLoop.id: NoPsycopgExecutionInLoop,
        NoSharedMutableDefault.id: NoSharedMutableDefault,
        NoSysPathMutation.id: NoSysPathMutation,
        NoDynamicBuiltins.id: NoDynamicBuiltins,
        ServiceSingletonDelegatesToBulk.id: ServiceSingletonDelegatesToBulk,
        NoAsyncClientInConstructor.id: NoAsyncClientInConstructor,
        NoDiscardedTaggedOutcome.id: NoDiscardedTaggedOutcome,
        StoreInsertRequiresExplicitConflictPolicy.id: StoreInsertRequiresExplicitConflictPolicy,
        PreferApplicationModelJoins.id: PreferApplicationModelJoins,
        NoRecordingStore.id: NoRecordingStore,
        NoRedundantSqlAlias.id: NoRedundantSqlAlias,
        NoCustomControlFlowException.id: NoCustomControlFlowException,
        PreferOptionalComposite.id: PreferOptionalComposite,
        PreferOptionalFieldGroup.id: PreferOptionalFieldGroup,
        AsyncSubprocessCancellationCleanup.id: AsyncSubprocessCancellationCleanup,
        CancelOwnedTaskWithoutJoin.id: CancelOwnedTaskWithoutJoin,
        AsyncExecutorShutdown.id: AsyncExecutorShutdown,
        NanHiddenByBuiltinMin.id: NanHiddenByBuiltinMin,
        FailedProbeZeroThreshold.id: FailedProbeZeroThreshold,
        PreferRuntimeValidation.id: PreferRuntimeValidation,
        PreferTypedCli.id: PreferTypedCli,
        PreferGroupedSettings.id: PreferGroupedSettings,
        NoRedundantLocalAlias.id: NoRedundantLocalAlias,
        PytestFixtureReturnsClosedResource.id: PytestFixtureReturnsClosedResource,
        DuplicatePytestFixtureParams.id: DuplicatePytestFixtureParams,
        PreferTypedSettingsField.id: PreferTypedSettingsField,
        PreferDirectImportModule.id: PreferDirectImportModule,
        PreferPreciseObjectContract.id: PreferPreciseObjectContract,
        PreferPydanticModelAssertion.id: PreferPydanticModelAssertion,
        PreferPytestDependencyFixtures.id: PreferPytestDependencyFixtures,
        PreferBulkUpsert.id: PreferBulkUpsert,
        StoreFieldUpdateReusesUpsert.id: StoreFieldUpdateReusesUpsert,
        DeleteRouteReturnsNoContent.id: DeleteRouteReturnsNoContent,
        NoExceptionTextIn500Detail.id: NoExceptionTextIn500Detail,
        RequireExpOnJwtDecode.id: RequireExpOnJwtDecode,
        NoSlashCollectionRootUnderPrefix.id: NoSlashCollectionRootUnderPrefix,
        NoWorkVerbGetRoute.id: NoWorkVerbGetRoute,
        NoCreateVerbInPostPath.id: NoCreateVerbInPostPath,
        NoFoldedBadRequestNotFound.id: NoFoldedBadRequestNotFound,
        NoDefaultedEnvironmentSetting.id: NoDefaultedEnvironmentSetting,
        NoDuplicateFieldValidatorBody.id: NoDuplicateFieldValidatorBody,
        NoExplicitTestOracle.id: NoExplicitTestOracle,
        PreferDiscriminatedModelUnion.id: PreferDiscriminatedModelUnion,
        NoInvalidPydanticBypass.id: NoInvalidPydanticBypass,
        NoInvalidPydanticValidatorReturn.id: NoInvalidPydanticValidatorReturn,
        NoPartialTypeIs.id: NoPartialTypeIs,
        NoContradictoryTypeGuard.id: NoContradictoryTypeGuard,
        NoShallowRecordTypeGuard.id: NoShallowRecordTypeGuard,
        NoConflictingPydanticAliasValidation.id: NoConflictingPydanticAliasValidation,
        NoUnknownPydanticValidatorField.id: NoUnknownPydanticValidatorField,
        NoImpossiblePydanticFieldBounds.id: NoImpossiblePydanticFieldBounds,
        RequireInjectableRetrySleep.id: RequireInjectableRetrySleep,
        NoFixedSleepInLoop.id: NoFixedSleepInLoop,
        NoInterpreterSourceArguments.id: NoInterpreterSourceArguments,
        NoUnusedCopyResult.id: NoUnusedCopyResult,
        NoDiscardedValidationResult.id: NoDiscardedValidationResult,
        NoMutatingContainerTransform.id: NoMutatingContainerTransform,
        NoBeforeValidatorInputMutation.id: NoBeforeValidatorInputMutation,
        NoInputModelMutation.id: NoInputModelMutation,
        NoDatabaseProgrammability.id: NoDatabaseProgrammability,
        RequireExplicitContractImplementation.id: RequireExplicitContractImplementation,
        PreferRequiredConstructorParameters.id: PreferRequiredConstructorParameters,
        RequirePublicDependencyContract.id: RequirePublicDependencyContract,
        RequirePreciseFactorySignature.id: RequirePreciseFactorySignature,
        RequireExplicitServiceContract.id: RequireExplicitServiceContract,
        AsyncCleanupRegisteredSynchronously.id: AsyncCleanupRegisteredSynchronously,
        SubprocessKillWithoutReap.id: SubprocessKillWithoutReap,
        NoSwallowedAsyncioCancellation.id: NoSwallowedAsyncioCancellation,
        RequireExplicitPsycopgTransaction.id: RequireExplicitPsycopgTransaction,
        AsyncMockCallWithoutAwaitAssertion.id: AsyncMockCallWithoutAwaitAssertion,
        NoAsyncFunctionCache.id: NoAsyncFunctionCache,
        NoLoguruExcInfo.id: NoLoguruExcInfo,
        NoLoguruPrintfFormat.id: NoLoguruPrintfFormat,
        ComplexPostgresQueryRequiresArchitectureReview.id: ComplexPostgresQueryRequiresArchitectureReview,
        ExcessiveCommentary.id: ExcessiveCommentary,
        PreferWalrusAwaitedNoneGuard.id: PreferWalrusAwaitedNoneGuard,
        TimestampOrderRequiresTiebreaker.id: TimestampOrderRequiresTiebreaker,
        NoStringConcatInLoop.id: NoStringConcatInLoop,
        PreferClassRow.id: PreferClassRow,
        PreferCollectionComprehension.id: PreferCollectionComprehension,
        PreferDeclarativeBatchValidation.id: PreferDeclarativeBatchValidation,
        PreferStrEnum.id: PreferStrEnum,
        NoOffsetPagination.id: NoOffsetPagination,
        NoExcessiveCognitiveComplexity.id: NoExcessiveCognitiveComplexity,
        PreferNamedtupleOverTupleReturn.id: PreferNamedtupleOverTupleReturn,
        NoCorsWildcardWithCredentials.id: NoCorsWildcardWithCredentials,
        NamedRecordAtBoundaries.id: NamedRecordAtBoundaries,
        FastapiExplicitOpenapiContract.id: FastapiExplicitOpenapiContract,
        FastapiClassRouterContract.id: FastapiClassRouterContract,
        FakesInSharedLocation.id: FakesInSharedLocation,
        PreferConstantTimeSecretCompare.id: PreferConstantTimeSecretCompare,
        NoSecretInLog.id: NoSecretInLog,
        PreferStructOverNamedtuple.id: PreferStructOverNamedtuple,
        NoCommentCruft.id: NoCommentCruft,
        NoConftestTestModuleImport.id: NoConftestTestModuleImport,
        StoreInsertRequiresOnConflict.id: StoreInsertRequiresOnConflict,
        NoRawSourceTextTestOracle.id: NoRawSourceTextTestOracle,
        IacSourceCoupledTest.id: IacSourceCoupledTest,
        NoRawConnectionInTests.id: NoRawConnectionInTests,
        NoFixedSleepBeforeAssert.id: NoFixedSleepBeforeAssert,
        NoAnalyticalAggregationInPostgresStore.id: NoAnalyticalAggregationInPostgresStore,
        NoSelectStar.id: NoSelectStar,
        NoServiceBehaviorInSettings.id: NoServiceBehaviorInSettings,
        NoGenericSingleExportModule.id: NoGenericSingleExportModule,
        Stepdown.id: Stepdown,
        NoRepeatedStringLiteral.id: NoRepeatedStringLiteral,
        PreferMatchAssertNever.id: PreferMatchAssertNever,
        RequireKeywordOnlySwapProneParams.id: RequireKeywordOnlySwapProneParams,
        RequirePydanticForExternalJson.id: RequirePydanticForExternalJson,
        RequirePydanticForMappingShape.id: RequirePydanticForMappingShape,
        NoDualShapeModelFieldReader.id: NoDualShapeModelFieldReader,
        NoBlanketSuppression.id: NoBlanketSuppression,
        PreferModuleLevelConstant.id: PreferModuleLevelConstant,
        PreferImmutableModuleConstant.id: PreferImmutableModuleConstant,
        PreferInjectedDependencyOverMonkeypatch.id: PreferInjectedDependencyOverMonkeypatch,
        PreferMonkeypatchForProcessStateInTest.id: PreferMonkeypatchForProcessStateInTest,
        MockWithoutSpec.id: MockWithoutSpec,
        NoMockedPydanticValueObject.id: NoMockedPydanticValueObject,
        NoTestMethodGrafting.id: NoTestMethodGrafting,
        PreferAutospecForCallableMock.id: PreferAutospecForCallableMock,
        OpaqueParametrizeCaseNeedsId.id: OpaqueParametrizeCaseNeedsId,
        PytestFixtureReturnsBareTuple.id: PytestFixtureReturnsBareTuple,
        StoreGetDelegatesToBulkRead.id: StoreGetDelegatesToBulkRead,
        RepeatedKwargHeavyCallInTest.id: RepeatedKwargHeavyCallInTest,
        RepeatedTestComposition.id: RepeatedTestComposition,
        DefectXfailRequiresExplicitStrict.id: DefectXfailRequiresExplicitStrict,
        NoFirstPartyPrivateImport.id: NoFirstPartyPrivateImport,
        NoRestatedComment.id: NoRestatedComment,
        RedundantDocstring.id: RedundantDocstring,
        TrailingValueNarration.id: TrailingValueNarration,
        NoRandomUuidInSql.id: NoRandomUuidInSql,
        NoRedundantModuleAliasExports.id: NoRedundantModuleAliasExports,
        NoHiddenConstructorFallback.id: NoHiddenConstructorFallback,
        NoInjectedModuleLoader.id: NoInjectedModuleLoader,
        NoNullableDependencyFallback.id: NoNullableDependencyFallback,
        NoShallowContainerTypeGuard.id: NoShallowContainerTypeGuard,
        NoFileLevelEscapeHatchSuppression.id: NoFileLevelEscapeHatchSuppression,
        NoInvalidArgumentNameSuppression.id: NoInvalidArgumentNameSuppression,
        NoFastapiOnEvent.id: NoFastapiOnEvent,
        NoTautologicalExpect.id: NoTautologicalExpect,
        PreferLibraryFake.id: PreferLibraryFake,
        OverMockedTest.id: OverMockedTest,
        InvalidPydanticFieldDefault.id: InvalidPydanticFieldDefault,
        NoFrozenAfterValidatorFieldWrite.id: NoFrozenAfterValidatorFieldWrite,
        NoRepeatedTestBody.id: NoRepeatedTestBody,
        UnusedMockSetup.id: UnusedMockSetup,
        UnusedTestFactoryOption.id: UnusedTestFactoryOption,
        PreferPytestFixtureInjection.id: PreferPytestFixtureInjection,
        PreferFstringOverConcat.id: PreferFstringOverConcat,
        PreferOrPattern.id: PreferOrPattern,
        PreferPydanticJsonValue.id: PreferPydanticJsonValue,
        RequirePortForService.id: RequirePortForService,
        PreferNonNullableCollection.id: PreferNonNullableCollection,
        PreferMatchExceptionDispatch.id: PreferMatchExceptionDispatch,
        PreferMatchTypeDispatch.id: PreferMatchTypeDispatch,
        PreferMatchValueDispatch.id: PreferMatchValueDispatch,
        PreferWalrusRegexMatch.id: PreferWalrusRegexMatch,
        PreferWalrusComprehensionFilter.id: PreferWalrusComprehensionFilter,
        PreferWalrusStreamLoop.id: PreferWalrusStreamLoop,
        PreferSelfTypeAnnotation.id: PreferSelfTypeAnnotation,
        PreferSetIsdisjoint.id: PreferSetIsdisjoint,
        PreferNativeStringCheck.id: PreferNativeStringCheck,
        PreferSelfDocumentingConstant.id: PreferSelfDocumentingConstant,
        NoDuplicateDunderAllEntry.id: NoDuplicateDunderAllEntry,
        PreferPytestFixtureContract.id: PreferPytestFixtureContract,
        NoTestComments.id: NoTestComments,
        NoGenericJsonParser.id: NoGenericJsonParser,
        RequireConstrainedApiInteger.id: RequireConstrainedApiInteger,
        NoRedundantAttributeUnpacking.id: NoRedundantAttributeUnpacking,
        NoMutatingInputWithResult.id: NoMutatingInputWithResult,
        NoDunderAll.id: NoDunderAll,
        NoDeleteStatement.id: NoDeleteStatement,
        NoBroadKeywordCapture.id: NoBroadKeywordCapture,
        NoCopiedInheritedDocstring.id: NoCopiedInheritedDocstring,
        RedundantClassDocstring.id: RedundantClassDocstring,
        RedundantModuleDocstring.id: RedundantModuleDocstring,
        DocstringArgsRestateSignature.id: DocstringArgsRestateSignature,
        DocstringReturnsRestateSignature.id: DocstringReturnsRestateSignature,
        RestatedTestDocstring.id: RestatedTestDocstring,
        TestPhaseLabelComment.id: TestPhaseLabelComment,
        NoNestedPydanticFieldValidator.id: NoNestedPydanticFieldValidator,
        NoRedundantLiteralDescription.id: NoRedundantLiteralDescription,
        NoTypedDocSections.id: NoTypedDocSections,
        NoUnnecessaryDocstring.id: NoUnnecessaryDocstring,
        NoUnusedValueMarker.id: NoUnusedValueMarker,
        NoUnusedUnderscoredKeywordParameter.id: NoUnusedUnderscoredKeywordParameter,
        PreferNominalIdTypes.id: PreferNominalIdTypes,
        NoAnyMappingTypes.id: NoAnyMappingTypes,
        NoUniqueViolationMessageMatch.id: NoUniqueViolationMessageMatch,
        NegativeOnlyHttpStatusAssertion.id: NegativeOnlyHttpStatusAssertion,
        ProductionDerivedTestCases.id: ProductionDerivedTestCases,
        UncontrolledRandomnessInTest.id: UncontrolledRandomnessInTest,
        RepeatedStaticCallCases.id: RepeatedStaticCallCases,
        NoPositionalPsycopgRowEscape.id: NoPositionalPsycopgRowEscape,
        NoPsycopgExecutionOutsideInjectedOwner.id: NoPsycopgExecutionOutsideInjectedOwner,
        RequirePydanticOrdinalLowerBound.id: RequirePydanticOrdinalLowerBound,
        RequirePydanticForStructuredPayload.id: RequirePydanticForStructuredPayload,
        RequireNoDecodeForSplittingSettingsField.id: RequireNoDecodeForSplittingSettingsField,
        NoVagueSuppressionDescription.id: NoVagueSuppressionDescription,
        NoWholeRequestResponsePayloadInLog.id: NoWholeRequestResponsePayloadInLog,
        SharedMutablePydanticFactory.id: SharedMutablePydanticFactory,
        PreferRegexFullmatch.id: PreferRegexFullmatch,
        PreferMonotonicForElapsedTime.id: PreferMonotonicForElapsedTime,
        RedundantTestConstructorForwarder.id: RedundantTestConstructorForwarder,
        DuplicateAdjacentExceptionHandler.id: DuplicateAdjacentExceptionHandler,
        DuplicateClosedPureHelper.id: DuplicateClosedPureHelper,
    }
)


_AUTHORING_DEFAULT_REGISTRY: Mapping[str, type[Rule]] = MappingProxyType(
    {name: rule for name, rule in _AUTHORING_REGISTRY.items() if rule.enabled_by_default}
)
