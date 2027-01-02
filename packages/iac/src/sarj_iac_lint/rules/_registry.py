from types import MappingProxyType
from typing import TYPE_CHECKING

from sarj_iac_lint.rules.canonical_terraform_declarations import CanonicalTerraformDeclarations
from sarj_iac_lint.rules.conditional_resource_presence import ConditionalResourcePresence
from sarj_iac_lint.rules.env_values_as_map import EnvValuesAsMap
from sarj_iac_lint.rules.expression_complexity import ExpressionComplexity
from sarj_iac_lint.rules.no_authoritative_iam import NoAuthoritativeIam
from sarj_iac_lint.rules.no_boolean_enable_variable import NoBooleanEnableVariable
from sarj_iac_lint.rules.no_cloud_armor_capture_group import NoCloudArmorCaptureGroup
from sarj_iac_lint.rules.no_comment_cruft import NoCommentCruft
from sarj_iac_lint.rules.no_constant_count import NoConstantCount
from sarj_iac_lint.rules.no_container_run_as_non_root_override import NoContainerRunAsNonRootOverride
from sarj_iac_lint.rules.no_coupled_bool_payload_variables import NoCoupledBoolPayloadVariables
from sarj_iac_lint.rules.no_dead_environment_input import NoDeadEnvironmentInput
from sarj_iac_lint.rules.no_delayed_module_reads import NoDelayedModuleReads
from sarj_iac_lint.rules.no_deprecated_kubernetes_resource_name import NoDeprecatedKubernetesResourceName
from sarj_iac_lint.rules.no_duplicate_deployment_literal import NoDuplicateDeploymentLiteral
from sarj_iac_lint.rules.no_environment_conditional import NoEnvironmentConditional
from sarj_iac_lint.rules.no_escaped_json import NoEscapedJson
from sarj_iac_lint.rules.no_hardcoded_deployment_location import NoHardcodedDeploymentLocation
from sarj_iac_lint.rules.no_ignored_cloud_run_revision import NoIgnoredCloudRunRevision
from sarj_iac_lint.rules.no_ignored_declared_attribute import NoIgnoredDeclaredAttribute
from sarj_iac_lint.rules.no_ignored_rendered_file import NoIgnoredRenderedFile
from sarj_iac_lint.rules.no_increase_over_log_metric import NoIncreaseOverLogMetric
from sarj_iac_lint.rules.no_literal_identity_in_allowlist import NoLiteralIdentityInAllowlist
from sarj_iac_lint.rules.no_literal_key_option_bag import NoLiteralKeyOptionBag
from sarj_iac_lint.rules.no_literal_secret_version import NoLiteralSecretVersion
from sarj_iac_lint.rules.no_managed_service_account_key import NoManagedServiceAccountKey
from sarj_iac_lint.rules.no_missing_data_without_duration import NoMissingDataWithoutDuration
from sarj_iac_lint.rules.no_mocked_terraform_test_oracle import NoMockedTerraformTestOracle
from sarj_iac_lint.rules.no_namespace_wide_external_egress import NoNamespaceWideExternalEgress
from sarj_iac_lint.rules.no_nested_conditional import NoNestedConditional
from sarj_iac_lint.rules.no_nullable_boolean_variable import NoNullableBooleanVariable
from sarj_iac_lint.rules.no_plaintext_secret_env import NoPlaintextSecretEnv
from sarj_iac_lint.rules.no_project_basic_privilege import NoProjectBasicPrivilege
from sarj_iac_lint.rules.no_project_privileged_role_for_service_account import NoProjectPrivilegedRoleForServiceAccount
from sarj_iac_lint.rules.no_project_secret_access_for_service_account import NoProjectSecretAccessForServiceAccount
from sarj_iac_lint.rules.no_redundant_collection_conversion import NoRedundantCollectionConversion
from sarj_iac_lint.rules.no_redundant_variable_validation import NoRedundantVariableValidation
from sarj_iac_lint.rules.no_replace_on_file import NoReplaceOnFile
from sarj_iac_lint.rules.no_reserved_serverless_env_name import NoReservedServerlessEnvName
from sarj_iac_lint.rules.no_restated_comment import NoRestatedComment
from sarj_iac_lint.rules.no_retest_on_long_promql_lookback import NoRetestOnLongPromqlLookback
from sarj_iac_lint.rules.no_secret_value_data_source import NoSecretValueDataSource
from sarj_iac_lint.rules.no_silent_prefix_removal import NoSilentPrefixRemoval
from sarj_iac_lint.rules.no_string_absence_sentinel import NoStringAbsenceSentinel
from sarj_iac_lint.rules.no_template_file_data_source import NoTemplateFileDataSource
from sarj_iac_lint.rules.no_terraform_comments import NoTerraformComments
from sarj_iac_lint.rules.no_terraform_data_condition import NoTerraformDataCondition
from sarj_iac_lint.rules.no_terraform_guard_blocks import NoTerraformGuardBlocks
from sarj_iac_lint.rules.no_timeout_on_serverless_backend import NoTimeoutOnServerlessBackend
from sarj_iac_lint.rules.no_unreachable_environment_default import NoUnreachableEnvironmentDefault
from sarj_iac_lint.rules.no_unrestricted_global_internal_load_balancer import NoUnrestrictedGlobalInternalLoadBalancer
from sarj_iac_lint.rules.no_unused_module_default import NoUnusedModuleDefault
from sarj_iac_lint.rules.no_unused_module_inputs import NoUnusedModuleInputs
from sarj_iac_lint.rules.no_unused_module_outputs import NoUnusedModuleOutputs
from sarj_iac_lint.rules.no_validation_of_new_log_metric import NoValidationOfNewLogMetric
from sarj_iac_lint.rules.no_zero_dashboard_position import NoZeroDashboardPosition
from sarj_iac_lint.rules.optional_resource_reference import OptionalResourceReference
from sarj_iac_lint.rules.prefer_ephemeral_google_token import PreferEphemeralGoogleToken
from sarj_iac_lint.rules.prefer_terraform_data import PreferTerraformData
from sarj_iac_lint.rules.prefer_write_only_kubernetes_secret import PreferWriteOnlyKubernetesSecret
from sarj_iac_lint.rules.prefer_write_only_secret import PreferWriteOnlySecret
from sarj_iac_lint.rules.prefer_write_only_sql_password import PreferWriteOnlySqlPassword
from sarj_iac_lint.rules.redundant_depends_on import RedundantDependsOn
from sarj_iac_lint.rules.require_artifact_registry_cleanup_mode import RequireArtifactRegistryCleanupMode
from sarj_iac_lint.rules.require_bounded_terraform_version import RequireBoundedTerraformVersion
from sarj_iac_lint.rules.require_closed_string_enum_validation import RequireClosedStringEnumValidation
from sarj_iac_lint.rules.require_cloud_run_job_retries import RequireCloudRunJobRetries
from sarj_iac_lint.rules.require_cloud_run_service_settings import RequireCloudRunServiceSettings
from sarj_iac_lint.rules.require_cloud_sql_encrypted_connections import RequireCloudSqlEncryptedConnections
from sarj_iac_lint.rules.require_computed_pod_template_annotations import RequireComputedPodTemplateAnnotations
from sarj_iac_lint.rules.require_config_checksum import RequireConfigChecksum
from sarj_iac_lint.rules.require_deletion_protection import RequireDeletionProtection
from sarj_iac_lint.rules.require_explicit_service_account_token_mount import RequireExplicitServiceAccountTokenMount
from sarj_iac_lint.rules.require_helm_chart_version import RequireHelmChartVersion
from sarj_iac_lint.rules.require_https_proxy_tls_policy import RequireHttpsProxyTlsPolicy
from sarj_iac_lint.rules.require_kubernetes_image_digest import RequireKubernetesImageDigest
from sarj_iac_lint.rules.require_kubernetes_job_deadline import RequireKubernetesJobDeadline
from sarj_iac_lint.rules.require_kubernetes_object_reference import RequireKubernetesObjectReference
from sarj_iac_lint.rules.require_liveness_probe_timeout import RequireLivenessProbeTimeout
from sarj_iac_lint.rules.require_load_balancing_scheme import RequireLoadBalancingScheme
from sarj_iac_lint.rules.require_log_metric_reference import RequireLogMetricReference
from sarj_iac_lint.rules.require_namespace_pod_security_level import RequireNamespacePodSecurityLevel
from sarj_iac_lint.rules.require_namespace_reference import RequireNamespaceReference
from sarj_iac_lint.rules.require_pinned_env_secret_version import RequirePinnedEnvSecretVersion
from sarj_iac_lint.rules.require_precise_variable_type import RequirePreciseVariableType
from sarj_iac_lint.rules.require_prevent_destroy import RequirePreventDestroyOnIrreplaceable
from sarj_iac_lint.rules.require_pubsub_subscription_expiration_policy import RequirePubsubSubscriptionExpirationPolicy
from sarj_iac_lint.rules.require_scheduler_retry_count import RequireSchedulerRetryCount
from sarj_iac_lint.rules.require_uniform_bucket_level_access import RequireUniformBucketLevelAccess
from sarj_iac_lint.rules.require_uptime_check_create_first import RequireUptimeCheckCreateFirst
from sarj_iac_lint.rules.service_account_member import ServiceAccountMember
from sarj_iac_lint.rules.shared_pod_labels import SharedPodLabels
from sarj_iac_lint.rules.single_promql_condition import SinglePromqlCondition
from sarj_iac_lint.rules.unstable_sorted_instance_identity import UnstableSortedInstanceIdentity
from sarj_iac_lint.rules.workload_identity_display_name_length import WorkloadIdentityDisplayNameLength


if TYPE_CHECKING:
    from collections.abc import Mapping

    from sarj_iac_lint.rule_base import Rule


REGISTRY: Mapping[str, type[Rule]] = MappingProxyType(
    {
        NoRedundantCollectionConversion.id: NoRedundantCollectionConversion,
        NoZeroDashboardPosition.id: NoZeroDashboardPosition,
        NoNamespaceWideExternalEgress.id: NoNamespaceWideExternalEgress,
        RequireConfigChecksum.id: RequireConfigChecksum,
        RequireCloudRunJobRetries.id: RequireCloudRunJobRetries,
        RequireLivenessProbeTimeout.id: RequireLivenessProbeTimeout,
        RequireSchedulerRetryCount.id: RequireSchedulerRetryCount,
        RequireArtifactRegistryCleanupMode.id: RequireArtifactRegistryCleanupMode,
        RequirePubsubSubscriptionExpirationPolicy.id: RequirePubsubSubscriptionExpirationPolicy,
        RequireUniformBucketLevelAccess.id: RequireUniformBucketLevelAccess,
        NoTimeoutOnServerlessBackend.id: NoTimeoutOnServerlessBackend,
        NoReplaceOnFile.id: NoReplaceOnFile,
        RequireKubernetesImageDigest.id: RequireKubernetesImageDigest,
        NoUnrestrictedGlobalInternalLoadBalancer.id: NoUnrestrictedGlobalInternalLoadBalancer,
        RequireNamespaceReference.id: RequireNamespaceReference,
        NoNullableBooleanVariable.id: NoNullableBooleanVariable,
        NoCoupledBoolPayloadVariables.id: NoCoupledBoolPayloadVariables,
        RequireClosedStringEnumValidation.id: RequireClosedStringEnumValidation,
        NoConstantCount.id: NoConstantCount,
        PreferEphemeralGoogleToken.id: PreferEphemeralGoogleToken,
        PreferTerraformData.id: PreferTerraformData,
        RequireBoundedTerraformVersion.id: RequireBoundedTerraformVersion,
        NoAuthoritativeIam.id: NoAuthoritativeIam,
        NoIgnoredCloudRunRevision.id: NoIgnoredCloudRunRevision,
        NoIgnoredDeclaredAttribute.id: NoIgnoredDeclaredAttribute,
        NoLiteralKeyOptionBag.id: NoLiteralKeyOptionBag,
        PreferWriteOnlyKubernetesSecret.id: PreferWriteOnlyKubernetesSecret,
        PreferWriteOnlySecret.id: PreferWriteOnlySecret,
        PreferWriteOnlySqlPassword.id: PreferWriteOnlySqlPassword,
        RequirePreciseVariableType.id: RequirePreciseVariableType,
        NoStringAbsenceSentinel.id: NoStringAbsenceSentinel,
        NoTemplateFileDataSource.id: NoTemplateFileDataSource,
        NoProjectPrivilegedRoleForServiceAccount.id: NoProjectPrivilegedRoleForServiceAccount,
        NoContainerRunAsNonRootOverride.id: NoContainerRunAsNonRootOverride,
        RequireComputedPodTemplateAnnotations.id: RequireComputedPodTemplateAnnotations,
        RequireHelmChartVersion.id: RequireHelmChartVersion,
        RequireHttpsProxyTlsPolicy.id: RequireHttpsProxyTlsPolicy,
        RequireCloudSqlEncryptedConnections.id: RequireCloudSqlEncryptedConnections,
        NoIncreaseOverLogMetric.id: NoIncreaseOverLogMetric,
        NoRetestOnLongPromqlLookback.id: NoRetestOnLongPromqlLookback,
        NoLiteralSecretVersion.id: NoLiteralSecretVersion,
        NoLiteralIdentityInAllowlist.id: NoLiteralIdentityInAllowlist,
        NoReservedServerlessEnvName.id: NoReservedServerlessEnvName,
        NoUnusedModuleInputs.id: NoUnusedModuleInputs,
        NoDelayedModuleReads.id: NoDelayedModuleReads,
        NoUnusedModuleDefault.id: NoUnusedModuleDefault,
        CanonicalTerraformDeclarations.id: CanonicalTerraformDeclarations,
        NoUnusedModuleOutputs.id: NoUnusedModuleOutputs,
        NoTerraformGuardBlocks.id: NoTerraformGuardBlocks,
        ConditionalResourcePresence.id: ConditionalResourcePresence,
        NoHardcodedDeploymentLocation.id: NoHardcodedDeploymentLocation,
        NoBooleanEnableVariable.id: NoBooleanEnableVariable,
        NoDuplicateDeploymentLiteral.id: NoDuplicateDeploymentLiteral,
        ExpressionComplexity.id: ExpressionComplexity,
        NoTerraformComments.id: NoTerraformComments,
        NoPlaintextSecretEnv.id: NoPlaintextSecretEnv,
        NoProjectSecretAccessForServiceAccount.id: NoProjectSecretAccessForServiceAccount,
        RequireDeletionProtection.id: RequireDeletionProtection,
        RequirePreventDestroyOnIrreplaceable.id: RequirePreventDestroyOnIrreplaceable,
        NoCommentCruft.id: NoCommentCruft,
        NoEnvironmentConditional.id: NoEnvironmentConditional,
        NoDeadEnvironmentInput.id: NoDeadEnvironmentInput,
        NoUnreachableEnvironmentDefault.id: NoUnreachableEnvironmentDefault,
        NoMockedTerraformTestOracle.id: NoMockedTerraformTestOracle,
        NoNestedConditional.id: NoNestedConditional,
        NoRedundantVariableValidation.id: NoRedundantVariableValidation,
        NoRestatedComment.id: NoRestatedComment,
        NoTerraformDataCondition.id: NoTerraformDataCondition,
        NoManagedServiceAccountKey.id: NoManagedServiceAccountKey,
        NoProjectBasicPrivilege.id: NoProjectBasicPrivilege,
        SinglePromqlCondition.id: SinglePromqlCondition,
        NoMissingDataWithoutDuration.id: NoMissingDataWithoutDuration,
        OptionalResourceReference.id: OptionalResourceReference,
        ServiceAccountMember.id: ServiceAccountMember,
        EnvValuesAsMap.id: EnvValuesAsMap,
        SharedPodLabels.id: SharedPodLabels,
        UnstableSortedInstanceIdentity.id: UnstableSortedInstanceIdentity,
        RedundantDependsOn.id: RedundantDependsOn,
        RequireKubernetesObjectReference.id: RequireKubernetesObjectReference,
        RequireLoadBalancingScheme.id: RequireLoadBalancingScheme,
        RequireLogMetricReference.id: RequireLogMetricReference,
        RequireCloudRunServiceSettings.id: RequireCloudRunServiceSettings,
        NoEscapedJson.id: NoEscapedJson,
        NoSilentPrefixRemoval.id: NoSilentPrefixRemoval,
        NoDeprecatedKubernetesResourceName.id: NoDeprecatedKubernetesResourceName,
        RequireUptimeCheckCreateFirst.id: RequireUptimeCheckCreateFirst,
        NoSecretValueDataSource.id: NoSecretValueDataSource,
        NoValidationOfNewLogMetric.id: NoValidationOfNewLogMetric,
        RequirePinnedEnvSecretVersion.id: RequirePinnedEnvSecretVersion,
        NoIgnoredRenderedFile.id: NoIgnoredRenderedFile,
        NoCloudArmorCaptureGroup.id: NoCloudArmorCaptureGroup,
        WorkloadIdentityDisplayNameLength.id: WorkloadIdentityDisplayNameLength,
        RequireNamespacePodSecurityLevel.id: RequireNamespacePodSecurityLevel,
        RequireKubernetesJobDeadline.id: RequireKubernetesJobDeadline,
        RequireExplicitServiceAccountTokenMount.id: RequireExplicitServiceAccountTokenMount,
    }
)
