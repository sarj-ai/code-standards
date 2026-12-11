from __future__ import annotations

from types import MappingProxyType
from typing import TYPE_CHECKING

from sarj_iac_lint.rules.canonical_terraform_declarations import CanonicalTerraformDeclarations
from sarj_iac_lint.rules.conditional_resource_presence import ConditionalResourcePresence
from sarj_iac_lint.rules.expression_complexity import ExpressionComplexity
from sarj_iac_lint.rules.no_boolean_enable_variable import NoBooleanEnableVariable
from sarj_iac_lint.rules.no_comment_cruft import NoCommentCruft
from sarj_iac_lint.rules.no_dead_environment_input import NoDeadEnvironmentInput
from sarj_iac_lint.rules.no_duplicate_deployment_literal import NoDuplicateDeploymentLiteral
from sarj_iac_lint.rules.no_environment_conditional import NoEnvironmentConditional
from sarj_iac_lint.rules.no_hardcoded_deployment_location import NoHardcodedDeploymentLocation
from sarj_iac_lint.rules.no_increase_over_log_metric import NoIncreaseOverLogMetric
from sarj_iac_lint.rules.no_literal_identity_in_allowlist import NoLiteralIdentityInAllowlist
from sarj_iac_lint.rules.no_literal_secret_version import NoLiteralSecretVersion
from sarj_iac_lint.rules.no_managed_service_account_key import NoManagedServiceAccountKey
from sarj_iac_lint.rules.no_mocked_terraform_test_oracle import NoMockedTerraformTestOracle
from sarj_iac_lint.rules.no_nested_conditional import NoNestedConditional
from sarj_iac_lint.rules.no_plaintext_secret_env import NoPlaintextSecretEnv
from sarj_iac_lint.rules.no_project_basic_privilege import NoProjectBasicPrivilege
from sarj_iac_lint.rules.no_project_privileged_role_for_service_account import NoProjectPrivilegedRoleForServiceAccount
from sarj_iac_lint.rules.no_project_secret_access_for_service_account import NoProjectSecretAccessForServiceAccount
from sarj_iac_lint.rules.no_redundant_variable_validation import NoRedundantVariableValidation
from sarj_iac_lint.rules.no_reserved_serverless_env_name import NoReservedServerlessEnvName
from sarj_iac_lint.rules.no_restated_comment import NoRestatedComment
from sarj_iac_lint.rules.no_terraform_comments import NoTerraformComments
from sarj_iac_lint.rules.no_terraform_data_condition import NoTerraformDataCondition
from sarj_iac_lint.rules.no_terraform_guard_blocks import NoTerraformGuardBlocks
from sarj_iac_lint.rules.no_unused_module_inputs import NoUnusedModuleInputs
from sarj_iac_lint.rules.no_unused_module_outputs import NoUnusedModuleOutputs
from sarj_iac_lint.rules.require_deletion_protection import RequireDeletionProtection
from sarj_iac_lint.rules.require_prevent_destroy import RequirePreventDestroyOnIrreplaceable
from sarj_iac_lint.rules.unstable_sorted_instance_identity import UnstableSortedInstanceIdentity


if TYPE_CHECKING:
    from collections.abc import Mapping

    from sarj_iac_lint.rule_base import Rule


REGISTRY: Mapping[str, type[Rule]] = MappingProxyType(
    {
        NoProjectPrivilegedRoleForServiceAccount.id: NoProjectPrivilegedRoleForServiceAccount,
        NoIncreaseOverLogMetric.id: NoIncreaseOverLogMetric,
        NoLiteralSecretVersion.id: NoLiteralSecretVersion,
        NoLiteralIdentityInAllowlist.id: NoLiteralIdentityInAllowlist,
        NoReservedServerlessEnvName.id: NoReservedServerlessEnvName,
        NoUnusedModuleInputs.id: NoUnusedModuleInputs,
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
        NoMockedTerraformTestOracle.id: NoMockedTerraformTestOracle,
        NoNestedConditional.id: NoNestedConditional,
        NoRedundantVariableValidation.id: NoRedundantVariableValidation,
        NoRestatedComment.id: NoRestatedComment,
        NoTerraformDataCondition.id: NoTerraformDataCondition,
        NoManagedServiceAccountKey.id: NoManagedServiceAccountKey,
        NoProjectBasicPrivilege.id: NoProjectBasicPrivilege,
        UnstableSortedInstanceIdentity.id: UnstableSortedInstanceIdentity,
    }
)
