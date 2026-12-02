from __future__ import annotations

from types import MappingProxyType
from typing import TYPE_CHECKING

from sarj_standards.libs.linting.text_rules.agent_instruction_budget import AgentInstructionBudget
from sarj_standards.libs.linting.text_rules.cloudbuild_contract import CloudBuildContract
from sarj_standards.libs.linting.text_rules.concise_shell_prose import ConciseShellProse
from sarj_standards.libs.linting.text_rules.slack_event_text_in_mrkdwn import SlackEventTextInMrkdwn
from sarj_standards.libs.linting.text_rules.subshell_masked_pipeline_failure import SubshellMaskedPipelineFailure


if TYPE_CHECKING:
    from collections.abc import Mapping

    from sarj_standards.libs.linting.text_rule_base import Rule

REGISTRY: Mapping[str, type[Rule]] = MappingProxyType(
    {
        SubshellMaskedPipelineFailure.id: SubshellMaskedPipelineFailure,
        AgentInstructionBudget.id: AgentInstructionBudget,
        ConciseShellProse.id: ConciseShellProse,
        SlackEventTextInMrkdwn.id: SlackEventTextInMrkdwn,
        CloudBuildContract.id: CloudBuildContract,
    }
)
