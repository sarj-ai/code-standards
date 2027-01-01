from __future__ import annotations

from typing import TYPE_CHECKING, final, override

import yaml
from yaml.nodes import MappingNode, SequenceNode

from sarj_standards.libs.linting.text_rule_base import Finding, Rule, RuleMeta
from sarj_standards.libs.rules import DefaultLevel, ExpectedOutcome, Language, RuleCategory, RuleExample
from sarj_standards.libs.yaml_boundary import compose_yaml, mapping_items, scalar_text, sequence_items


if TYPE_CHECKING:
    from pathlib import Path

_CODE = "SARJ330"
_WORKFLOW = ".github/workflows/ci.yml"
_SHORT_RUNNER = "ubuntu-slim"


def _can_hang_for_hours(job: MappingNode) -> bool:
    values = {scalar_text(key): value for key, value in mapping_items(job)}
    if "timeout-minutes" in values or (runner := values.get("runs-on")) is None:
        return False
    labels = sequence_items(runner) if isinstance(runner, SequenceNode) else [runner]
    return [scalar_text(label) for label in labels] != [_SHORT_RUNNER]


@final
class WorkflowJobTimeout(Rule):
    id = "workflow-job-timeout"
    documentation = RuleMeta(
        code=_CODE,
        default_level=DefaultLevel.WARNING,
        summary="Give every GitHub Actions job that runs on a runner a timeout-minutes bound.",
        rationale="Without timeout-minutes a hung job holds its runner and concurrency group for GitHub's 360-minute default, and a deploy queued behind it waits six hours.",
        remediation="Set job-level timeout-minutes to a small multiple of the job's normal duration.",
        category=RuleCategory.CORRECTNESS,
        languages=frozenset({Language.CONFIG}),
        file_patterns=(".github/workflows/*.yml", ".github/workflows/*.yaml"),
        references=(
            "https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-syntax#jobsjob_idtimeout-minutes",
        ),
        examples={
            "unbounded-job": RuleExample(
                title="A runner job without a timeout waits for the 360-minute default",
                outcome=ExpectedOutcome.MATCH,
                files={
                    _WORKFLOW: "on: push\njobs:\n  test:\n    runs-on: ubuntu-latest\n    steps:\n      - run: make test\n"
                },
                focus_path=_WORKFLOW,
                expected_count=1,
                public=True,
            ),
            "bounded-job": RuleExample(
                title="Bounded runner jobs and reusable workflow calls pass",
                outcome=ExpectedOutcome.NO_MATCH,
                files={
                    _WORKFLOW: "on: push\njobs:\n  test:\n    runs-on: ubuntu-latest\n    timeout-minutes: 15\n    steps:\n      - run: make test\n  deploy:\n    uses: ./.github/workflows/deploy.yml\n"
                },
                focus_path=_WORKFLOW,
                expected_count=0,
                public=True,
            ),
        },
        limitations=(
            "Checks jobs that declare runs-on in .github/workflows; a reusable workflow call is bounded by the jobs it calls. Step-level timeouts do not bound a job.",
            "A job whose only runs-on label is the literal ubuntu-slim is not reported: GitHub ends it after 15 minutes. An expression, a matrix value, a runner group or a second label is still reported.",
        ),
    )

    @override
    def check(self, path: Path, source: str) -> list[Finding]:
        workflows = path.parent
        if (workflows.name, workflows.parent.name) != ("workflows", ".github") or path.suffix.lower() not in {
            ".yml",
            ".yaml",
        }:
            return []
        try:
            root = compose_yaml(source)
        except yaml.YAMLError:
            return []
        if not isinstance(root, MappingNode):
            return []
        jobs = next((value for key, value in mapping_items(root) if scalar_text(key) == "jobs"), None)
        if not isinstance(jobs, MappingNode):
            return []
        return [
            Finding(
                path,
                key.start_mark.line + 1,
                _CODE,
                f"Job {scalar_text(key)!r} has no timeout-minutes; a hung run holds its runner for 360 minutes.",
            )
            for key, job in mapping_items(jobs)
            if isinstance(job, MappingNode) and _can_hang_for_hours(job)
        ]
