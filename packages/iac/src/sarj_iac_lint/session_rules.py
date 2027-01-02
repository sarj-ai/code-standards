from types import MappingProxyType
from typing import Final

from sarj_iac_lint.rules.conditional_resource_presence import ConditionalResourcePresence
from sarj_iac_lint.rules.no_coupled_bool_payload_variables import NoCoupledBoolPayloadVariables
from sarj_iac_lint.rules.no_environment_conditional import NoEnvironmentConditional
from sarj_iac_lint.rules.no_hardcoded_deployment_location import NoHardcodedDeploymentLocation
from sarj_iac_lint.rules.no_literal_key_option_bag import NoLiteralKeyOptionBag
from sarj_iac_lint.rules.no_namespace_wide_external_egress import NoNamespaceWideExternalEgress
from sarj_iac_lint.rules.no_nullable_boolean_variable import NoNullableBooleanVariable
from sarj_iac_lint.rules.no_plaintext_secret_env import NoPlaintextSecretEnv
from sarj_iac_lint.rules.no_reserved_serverless_env_name import NoReservedServerlessEnvName
from sarj_iac_lint.rules.no_string_absence_sentinel import NoStringAbsenceSentinel
from sarj_iac_lint.rules.no_template_file_data_source import NoTemplateFileDataSource
from sarj_iac_lint.rules.no_timeout_on_serverless_backend import NoTimeoutOnServerlessBackend
from sarj_iac_lint.rules.no_zero_dashboard_position import NoZeroDashboardPosition
from sarj_iac_lint.rules.optional_resource_reference import OptionalResourceReference
from sarj_iac_lint.rules.prefer_write_only_secret import PreferWriteOnlySecret
from sarj_iac_lint.rules.prefer_write_only_sql_password import PreferWriteOnlySqlPassword
from sarj_iac_lint.rules.require_artifact_registry_cleanup_mode import RequireArtifactRegistryCleanupMode
from sarj_iac_lint.rules.require_bounded_terraform_version import RequireBoundedTerraformVersion
from sarj_iac_lint.rules.require_closed_string_enum_validation import RequireClosedStringEnumValidation
from sarj_iac_lint.rules.require_cloud_run_job_retries import RequireCloudRunJobRetries
from sarj_iac_lint.rules.require_cloud_sql_encrypted_connections import RequireCloudSqlEncryptedConnections
from sarj_iac_lint.rules.require_config_checksum import RequireConfigChecksum
from sarj_iac_lint.rules.require_kubernetes_image_digest import RequireKubernetesImageDigest
from sarj_iac_lint.rules.require_kubernetes_object_reference import RequireKubernetesObjectReference
from sarj_iac_lint.rules.require_liveness_probe_timeout import RequireLivenessProbeTimeout
from sarj_iac_lint.rules.require_log_metric_reference import RequireLogMetricReference
from sarj_iac_lint.rules.require_namespace_reference import RequireNamespaceReference
from sarj_iac_lint.rules.require_precise_variable_type import RequirePreciseVariableType
from sarj_iac_lint.rules.require_pubsub_subscription_expiration_policy import RequirePubsubSubscriptionExpirationPolicy
from sarj_iac_lint.rules.require_scheduler_retry_count import RequireSchedulerRetryCount
from sarj_iac_lint.rules.require_uniform_bucket_level_access import RequireUniformBucketLevelAccess
from sarj_iac_lint.rules.require_uptime_check_create_first import RequireUptimeCheckCreateFirst
from sarj_iac_lint.rules.shared_pod_labels import SharedPodLabels
from sarj_iac_lint.rules.unstable_sorted_instance_identity import UnstableSortedInstanceIdentity


SESSION_RULES: Final = MappingProxyType(
    {
        ConditionalResourcePresence.id: ConditionalResourcePresence,
        NoCoupledBoolPayloadVariables.id: NoCoupledBoolPayloadVariables,
        NoEnvironmentConditional.id: NoEnvironmentConditional,
        NoHardcodedDeploymentLocation.id: NoHardcodedDeploymentLocation,
        NoLiteralKeyOptionBag.id: NoLiteralKeyOptionBag,
        NoNamespaceWideExternalEgress.id: NoNamespaceWideExternalEgress,
        NoNullableBooleanVariable.id: NoNullableBooleanVariable,
        NoPlaintextSecretEnv.id: NoPlaintextSecretEnv,
        NoReservedServerlessEnvName.id: NoReservedServerlessEnvName,
        NoStringAbsenceSentinel.id: NoStringAbsenceSentinel,
        NoTemplateFileDataSource.id: NoTemplateFileDataSource,
        NoTimeoutOnServerlessBackend.id: NoTimeoutOnServerlessBackend,
        NoZeroDashboardPosition.id: NoZeroDashboardPosition,
        PreferWriteOnlySecret.id: PreferWriteOnlySecret,
        PreferWriteOnlySqlPassword.id: PreferWriteOnlySqlPassword,
        RequireArtifactRegistryCleanupMode.id: RequireArtifactRegistryCleanupMode,
        RequireCloudRunJobRetries.id: RequireCloudRunJobRetries,
        RequireCloudSqlEncryptedConnections.id: RequireCloudSqlEncryptedConnections,
        RequireConfigChecksum.id: RequireConfigChecksum,
        RequireBoundedTerraformVersion.id: RequireBoundedTerraformVersion,
        OptionalResourceReference.id: OptionalResourceReference,
        RequireKubernetesImageDigest.id: RequireKubernetesImageDigest,
        RequireKubernetesObjectReference.id: RequireKubernetesObjectReference,
        RequireLogMetricReference.id: RequireLogMetricReference,
        RequirePubsubSubscriptionExpirationPolicy.id: RequirePubsubSubscriptionExpirationPolicy,
        RequireLivenessProbeTimeout.id: RequireLivenessProbeTimeout,
        RequireSchedulerRetryCount.id: RequireSchedulerRetryCount,
        RequireUniformBucketLevelAccess.id: RequireUniformBucketLevelAccess,
        RequireUptimeCheckCreateFirst.id: RequireUptimeCheckCreateFirst,
        RequireNamespaceReference.id: RequireNamespaceReference,
        RequireClosedStringEnumValidation.id: RequireClosedStringEnumValidation,
        RequirePreciseVariableType.id: RequirePreciseVariableType,
        SharedPodLabels.id: SharedPodLabels,
        UnstableSortedInstanceIdentity.id: UnstableSortedInstanceIdentity,
    }
)
