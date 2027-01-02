from __future__ import annotations

from types import MappingProxyType
from typing import TYPE_CHECKING

from sarj_standards.libs.linting.text_rules.agent_instruction_budget import AgentInstructionBudget
from sarj_standards.libs.linting.text_rules.baseline_gate_regeneration_command import BaselineGateRegenerationCommand
from sarj_standards.libs.linting.text_rules.build_image_digest import BuildImageDigest
from sarj_standards.libs.linting.text_rules.cloudbuild_contract import CloudBuildContract
from sarj_standards.libs.linting.text_rules.cloudbuild_explicit_logging import CloudBuildExplicitLogging
from sarj_standards.libs.linting.text_rules.compose_port_address import ComposePortAddress
from sarj_standards.libs.linting.text_rules.container_health_start_interval import ContainerHealthStartInterval
from sarj_standards.libs.linting.text_rules.credential_in_arguments import CredentialInArguments
from sarj_standards.libs.linting.text_rules.cronjob_deadline import CronjobDeadline
from sarj_standards.libs.linting.text_rules.curl_without_fail import CurlWithoutFail
from sarj_standards.libs.linting.text_rules.docker_uv_sync_cache import DockerUvSyncCache
from sarj_standards.libs.linting.text_rules.docker_uvicorn_keep_alive_timeout import DockerUvicornKeepAliveTimeout
from sarj_standards.libs.linting.text_rules.docker_uvicorn_shutdown_timeout import DockerUvicornShutdownTimeout
from sarj_standards.libs.linting.text_rules.gcloud_secret_out_file import GcloudSecretOutFile
from sarj_standards.libs.linting.text_rules.gh_list_filter_without_limit import GhListFilterWithoutLimit
from sarj_standards.libs.linting.text_rules.install_signature_check_disabled import InstallSignatureCheckDisabled
from sarj_standards.libs.linting.text_rules.kotlin_swallowed_cancellation import KotlinSwallowedCancellation
from sarj_standards.libs.linting.text_rules.liveness_probe_timeout import LivenessProbeTimeout
from sarj_standards.libs.linting.text_rules.no_bare_python_script_launch import NoBarePythonScriptLaunch
from sarj_standards.libs.linting.text_rules.no_collapsed_secrets_baseline import NoCollapsedSecretsBaseline
from sarj_standards.libs.linting.text_rules.no_pull_request_voice_in_docs import NoPullRequestVoiceInDocs
from sarj_standards.libs.linting.text_rules.no_shell_comments import NoShellComments
from sarj_standards.libs.linting.text_rules.no_tsconfig_strictness_relaxation import NoTsconfigStrictnessRelaxation
from sarj_standards.libs.linting.text_rules.openapi_generic_schema_name import OpenapiGenericSchemaName
from sarj_standards.libs.linting.text_rules.openapi_operation_id_carries_url import OpenapiOperationIdCarriesUrl
from sarj_standards.libs.linting.text_rules.openapi_private_schema_name import OpenapiPrivateSchemaName
from sarj_standards.libs.linting.text_rules.openapi_schema_module_path import OpenapiSchemaModulePath
from sarj_standards.libs.linting.text_rules.pipefail_grep_quiet import PipefailGrepQuiet
from sarj_standards.libs.linting.text_rules.poll_read_ends_wait import PollReadEndsWait
from sarj_standards.libs.linting.text_rules.pytest_strict_mode import PytestStrictMode
from sarj_standards.libs.linting.text_rules.repeated_instruction_text import RepeatedInstructionText
from sarj_standards.libs.linting.text_rules.require_download_checksum import RequireDownloadChecksum
from sarj_standards.libs.linting.text_rules.require_download_retry import RequireDownloadRetry
from sarj_standards.libs.linting.text_rules.shell_wait_without_limit import ShellWaitWithoutLimit
from sarj_standards.libs.linting.text_rules.slack_event_text_in_mrkdwn import SlackEventTextInMrkdwn
from sarj_standards.libs.linting.text_rules.subshell_masked_pipeline_failure import SubshellMaskedPipelineFailure
from sarj_standards.libs.linting.text_rules.uncollected_test_file import UncollectedTestFile
from sarj_standards.libs.linting.text_rules.workflow_artifact_missing_files import WorkflowArtifactMissingFiles
from sarj_standards.libs.linting.text_rules.workflow_artifact_retention import WorkflowArtifactRetention
from sarj_standards.libs.linting.text_rules.workflow_duplicate_pull_request_push import (
    WorkflowDuplicatePullRequestPush,
)
from sarj_standards.libs.linting.text_rules.workflow_job_outlives_cancel import WorkflowJobOutlivesCancel
from sarj_standards.libs.linting.text_rules.workflow_job_timeout import WorkflowJobTimeout
from sarj_standards.libs.linting.text_rules.workflow_job_wide_secret import WorkflowJobWideSecret
from sarj_standards.libs.linting.text_rules.workflow_pull_request_concurrency import WorkflowPullRequestConcurrency
from sarj_standards.libs.linting.text_rules.workflow_runner_image_version import WorkflowRunnerImageVersion
from sarj_standards.libs.linting.text_rules.workflow_setup_node_cache import WorkflowSetupNodeCache
from sarj_standards.libs.linting.text_rules.workflow_setup_python_cache import WorkflowSetupPythonCache
from sarj_standards.libs.linting.text_rules.workflow_setup_terraform_wrapper import WorkflowSetupTerraformWrapper
from sarj_standards.libs.linting.text_rules.workflow_stale_pull_request_base import WorkflowStalePullRequestBase
from sarj_standards.libs.linting.text_rules.workflow_terraform_plugin_cache import WorkflowTerraformPluginCache
from sarj_standards.libs.linting.text_rules.workflow_token_opens_pull_request import WorkflowTokenOpensPullRequest
from sarj_standards.libs.linting.text_rules.workflow_tool_version_matches_mise import WorkflowToolVersionMatchesMise
from sarj_standards.libs.linting.text_rules.wrangler_opennext_html_handling import WranglerOpennextHtmlHandling


if TYPE_CHECKING:
    from collections.abc import Mapping

    from sarj_standards.libs.linting.text_rule_base import Rule

REGISTRY: Mapping[str, type[Rule]] = MappingProxyType(
    {
        WorkflowTokenOpensPullRequest.id: WorkflowTokenOpensPullRequest,
        CredentialInArguments.id: CredentialInArguments,
        WranglerOpennextHtmlHandling.id: WranglerOpennextHtmlHandling,
        PollReadEndsWait.id: PollReadEndsWait,
        GcloudSecretOutFile.id: GcloudSecretOutFile,
        PipefailGrepQuiet.id: PipefailGrepQuiet,
        PytestStrictMode.id: PytestStrictMode,
        DockerUvSyncCache.id: DockerUvSyncCache,
        DockerUvicornKeepAliveTimeout.id: DockerUvicornKeepAliveTimeout,
        DockerUvicornShutdownTimeout.id: DockerUvicornShutdownTimeout,
        ComposePortAddress.id: ComposePortAddress,
        CronjobDeadline.id: CronjobDeadline,
        WorkflowArtifactMissingFiles.id: WorkflowArtifactMissingFiles,
        WorkflowArtifactRetention.id: WorkflowArtifactRetention,
        WorkflowDuplicatePullRequestPush.id: WorkflowDuplicatePullRequestPush,
        WorkflowPullRequestConcurrency.id: WorkflowPullRequestConcurrency,
        WorkflowJobOutlivesCancel.id: WorkflowJobOutlivesCancel,
        ContainerHealthStartInterval.id: ContainerHealthStartInterval,
        WorkflowRunnerImageVersion.id: WorkflowRunnerImageVersion,
        WorkflowSetupNodeCache.id: WorkflowSetupNodeCache,
        WorkflowSetupPythonCache.id: WorkflowSetupPythonCache,
        WorkflowSetupTerraformWrapper.id: WorkflowSetupTerraformWrapper,
        WorkflowStalePullRequestBase.id: WorkflowStalePullRequestBase,
        WorkflowTerraformPluginCache.id: WorkflowTerraformPluginCache,
        SubshellMaskedPipelineFailure.id: SubshellMaskedPipelineFailure,
        AgentInstructionBudget.id: AgentInstructionBudget,
        NoShellComments.id: NoShellComments,
        SlackEventTextInMrkdwn.id: SlackEventTextInMrkdwn,
        CloudBuildContract.id: CloudBuildContract,
        CloudBuildExplicitLogging.id: CloudBuildExplicitLogging,
        NoBarePythonScriptLaunch.id: NoBarePythonScriptLaunch,
        NoCollapsedSecretsBaseline.id: NoCollapsedSecretsBaseline,
        OpenapiGenericSchemaName.id: OpenapiGenericSchemaName,
        OpenapiSchemaModulePath.id: OpenapiSchemaModulePath,
        OpenapiPrivateSchemaName.id: OpenapiPrivateSchemaName,
        UncollectedTestFile.id: UncollectedTestFile,
        BaselineGateRegenerationCommand.id: BaselineGateRegenerationCommand,
        RepeatedInstructionText.id: RepeatedInstructionText,
        WorkflowToolVersionMatchesMise.id: WorkflowToolVersionMatchesMise,
        CurlWithoutFail.id: CurlWithoutFail,
        ShellWaitWithoutLimit.id: ShellWaitWithoutLimit,
        GhListFilterWithoutLimit.id: GhListFilterWithoutLimit,
        InstallSignatureCheckDisabled.id: InstallSignatureCheckDisabled,
        KotlinSwallowedCancellation.id: KotlinSwallowedCancellation,
        LivenessProbeTimeout.id: LivenessProbeTimeout,
        RequireDownloadChecksum.id: RequireDownloadChecksum,
        RequireDownloadRetry.id: RequireDownloadRetry,
        OpenapiOperationIdCarriesUrl.id: OpenapiOperationIdCarriesUrl,
        WorkflowJobTimeout.id: WorkflowJobTimeout,
        WorkflowJobWideSecret.id: WorkflowJobWideSecret,
        BuildImageDigest.id: BuildImageDigest,
        NoTsconfigStrictnessRelaxation.id: NoTsconfigStrictnessRelaxation,
        NoPullRequestVoiceInDocs.id: NoPullRequestVoiceInDocs,
    }
)
