from typing import TYPE_CHECKING, Final, final, override

import yaml
from yaml.nodes import MappingNode, Node, ScalarNode, SequenceNode

from sarj_standards.libs.linting.text_rule_base import Finding, Rule, RuleMeta
from sarj_standards.libs.rules import DefaultLevel, ExpectedOutcome, Language, RuleCategory, RuleExample
from sarj_standards.libs.yaml_boundary import compose_yaml, mapping_items, scalar_text, sequence_items


if TYPE_CHECKING:
    from pathlib import Path

_CODE = "SARJ334"
_WORKFLOW = ".github/workflows/ci.yml"
_EVENTS: Final = frozenset({"pull_request", "pull_request_target"})
_JOB = "  test:\n    runs-on: ubuntu-latest\n    timeout-minutes: 15\n    steps:\n      - run: make test\n"
_GROUP = "concurrency:\n  group: ${{ github.workflow }}-${{ github.event.pull_request.number || github.run_id }}\n  cancel-in-progress: true\n"


def _value(node: MappingNode, name: str) -> Node | None:
    return next((value for key, value in mapping_items(node) if scalar_text(key) == name), None)


def _pull_request_trigger(triggers: Node | None) -> Node | None:
    match triggers:
        case ScalarNode():
            return triggers if scalar_text(triggers) in _EVENTS else None
        case SequenceNode():
            return next((name for name in sequence_items(triggers) if scalar_text(name) in _EVENTS), None)
        case MappingNode():
            return next(
                (
                    key
                    for key, event in mapping_items(triggers)
                    if scalar_text(key) in _EVENTS and _restarts_on_push(event)
                ),
                None,
            )
        case _:
            return None


def _restarts_on_push(event: Node) -> bool:
    types = _value(event, "types") if isinstance(event, MappingNode) else None
    if types is None:
        return True
    names = sequence_items(types) if isinstance(types, SequenceNode) else [types]
    return any(scalar_text(name) == "synchronize" for name in names)


def _has_ungrouped_runner_job(root: MappingNode) -> bool:
    jobs = _value(root, "jobs")
    return isinstance(jobs, MappingNode) and any(
        isinstance(job, MappingNode) and _value(job, "runs-on") is not None and _value(job, "concurrency") is None
        for _, job in mapping_items(jobs)
    )


@final
class WorkflowPullRequestConcurrency(Rule):
    id = "workflow-pull-request-concurrency"
    documentation = RuleMeta(
        code=_CODE,
        default_level=DefaultLevel.ERROR,
        summary="Give every workflow that runs on pull requests a concurrency group.",
        rationale="Without a concurrency group every push to a pull request starts a run beside the one for the previous commit, and the superseded run holds its runners until it ends although nobody reads its result.",
        remediation="Declare concurrency for the workflow with the group ${{ github.workflow }}-${{ github.event.pull_request.number || github.run_id }} and cancel-in-progress: true, so that a run is cancelled only by a newer run for the same pull request. Do not group by github.ref: for pull_request_target it is the default branch, which all pull requests share, and GitHub drops an older waiting push run in the same group even when cancel-in-progress is false. In a workflow that another workflow also calls, write a fixed name in place of github.workflow, which is the caller's name there.",
        category=RuleCategory.PERFORMANCE,
        languages=frozenset({Language.CONFIG}),
        file_patterns=(".github/workflows/*.yml", ".github/workflows/*.yaml"),
        references=("https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-syntax#concurrency",),
        examples={
            "ungrouped-pull-request-workflow": RuleExample(
                title="Each push starts another run beside the superseded one",
                outcome=ExpectedOutcome.MATCH,
                files={_WORKFLOW: f"on:\n  pull_request:\n  push:\n    branches: [main]\njobs:\n{_JOB}"},
                focus_path=_WORKFLOW,
                expected_count=1,
                public=True,
            ),
            "grouped-pull-request-workflow": RuleExample(
                title="A group per pull request replaces the superseded run",
                outcome=ExpectedOutcome.NO_MATCH,
                files={_WORKFLOW: f"on:\n  pull_request:\n  push:\n    branches: [main]\n{_GROUP}jobs:\n{_JOB}"},
                focus_path=_WORKFLOW,
                expected_count=0,
                public=True,
            ),
        },
        limitations=(
            "Checks only that the workflow, or each job that declares runs-on, has a concurrency key; the group expression and cancel-in-progress are not judged, because a run that writes must sometimes finish.",
            "Skips pull-request triggers whose types leave out synchronize, and jobs that call a reusable workflow.",
            "An empty concurrency value, an empty types list and a trigger list that holds mappings are not reported.",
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
        if not isinstance(root, MappingNode) or _value(root, "concurrency") is not None:
            return []
        trigger = _pull_request_trigger(_value(root, "on"))
        if trigger is None or not _has_ungrouped_runner_job(root):
            return []
        return [
            Finding(
                path,
                trigger.start_mark.line + 1,
                _CODE,
                f"This workflow runs on {scalar_text(trigger)} without a concurrency group, so a push leaves the run for the previous commit going; add a group per pull request.",
            )
        ]
