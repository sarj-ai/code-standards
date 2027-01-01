import re
from typing import TYPE_CHECKING, Final, final, override

import yaml
from yaml.nodes import MappingNode, Node, ScalarNode, SequenceNode

from sarj_standards.libs.linting.text_rule_base import Finding, Rule, RuleMeta
from sarj_standards.libs.linting.text_rules._workflow_steps import (
    WorkflowTargetKind,
    mapping_sequence,
    mapping_value,
    target_kind,
)
from sarj_standards.libs.rules import DefaultLevel, ExpectedOutcome, Language, RuleCategory, RuleExample
from sarj_standards.libs.yaml_boundary import compose_yaml, mapping_items, scalar_text, sequence_items


if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

_CODE = "SARJ354"
_WORKFLOW = ".github/workflows/ci.yml"
_FLOATING_LABEL: Final = re.compile(r"(?:ubuntu|windows|macos)-latest|macos-latest-x?large", re.IGNORECASE)
_MATRIX_VALUE: Final = re.compile(r"\$\{\{\s*matrix\.(?P<path>[\w-]+(?:\.[\w-]+)*)\s*\}\}")
_WHOLE_EXPRESSION: Final = re.compile(r"\$\{\{(?:(?!\$\{\{).)*\}\}", re.DOTALL)
_RESULT_LITERAL: Final = re.compile(r"(?:\{\{|&&|\|\|)\s*'(?P<text>[^']*)'\s*(?=\}\}|\|\||\))")
_JOB = "on: push\njobs:\n  test:\n    runs-on: {runner}\n    timeout-minutes: 15\n    steps:\n      - run: make test\n"


@final
class WorkflowRunnerImageVersion(Rule):
    id = "workflow-runner-image-version"
    documentation = RuleMeta(
        code=_CODE,
        default_level=DefaultLevel.WARNING,
        summary="Name the operating system version of a GitHub-hosted runner instead of a -latest label.",
        rationale=(
            "GitHub moves ubuntu-latest, windows-latest and macos-latest to the next operating system over several "
            "weeks, without a commit in the repository. During the move the same commit can run on either image. "
            "Ubuntu 26.04 replaced 24.04 this way in October and November 2026, with another default Java, sudo and "
            "Docker, and a job that passed the day before could fail."
        ),
        remediation=(
            "Write the version, such as ubuntu-24.04. To keep today's image, look up 'Image:' in the "
            "'Set up job' step of the last run and use its label from the runner-images table. Move to the next version in a pull request, where its checks run first."
        ),
        category=RuleCategory.CORRECTNESS,
        languages=frozenset({Language.CONFIG}),
        file_patterns=(".github/workflows/*.yml", ".github/workflows/*.yaml"),
        references=(
            "https://github.com/actions/runner-images#label-scheme",
            "https://github.com/actions/runner-images/issues/14748",
        ),
        examples={
            "floating-label": RuleExample(
                title="GitHub decides when this job changes its operating system",
                outcome=ExpectedOutcome.MATCH,
                files={_WORKFLOW: _JOB.format(runner="ubuntu-latest")},
                focus_path=_WORKFLOW,
                expected_count=1,
                public=True,
            ),
            "named-version": RuleExample(
                title="The operating system changes in a reviewed commit",
                outcome=ExpectedOutcome.NO_MATCH,
                files={_WORKFLOW: _JOB.format(runner="ubuntu-24.04")},
                focus_path=_WORKFLOW,
                expected_count=0,
                public=True,
            ),
        },
        limitations=(
            (
                "Reads runs-on in .github/workflows: labels, label lists, the values of matrix.key, and labels quoted "
                "alone or after && or || in an expression. Inputs, variables, functions such as case and fromJSON, "
                "labels joined from parts, a matrix key inside a longer expression and matrices built by another job "
                "are not resolved. The exclude entries of a matrix are not applied."
            ),
            (
                "An organization chooses the names of its larger runners (ubuntu-latest-8-cores), runner groups and "
                "self-hosted runners, so they are not reported. ubuntu-slim has no versioned label and is not "
                "reported either."
            ),
        ),
    )

    @override
    def check(self, path: Path, source: str) -> list[Finding]:
        if target_kind(path) is not WorkflowTargetKind.WORKFLOW or "-latest" not in source.lower():
            return []
        try:
            root = compose_yaml(source)
        except yaml.YAMLError:
            return []
        jobs = mapping_value(root, "jobs") if isinstance(root, MappingNode) else None
        if not isinstance(jobs, MappingNode):
            return []
        found = {
            (node.start_mark.line, node.start_mark.column): label
            for _, job in mapping_items(jobs)
            if isinstance(job, MappingNode)
            for node in _runner_labels(job)
            if (label := _floating_label(node)) is not None
        }
        return [
            Finding(
                path,
                line + 1,
                _CODE,
                f"GitHub moves {label} to the next operating system without a commit here; name the version, "
                "such as ubuntu-24.04.",
            )
            for (line, _), label in sorted(found.items())
        ]


def _runner_labels(job: MappingNode) -> Iterator[ScalarNode]:
    runner = mapping_value(job, "runs-on")
    if isinstance(runner, MappingNode):
        runner = None if mapping_value(runner, "group") is not None else mapping_value(runner, "labels")
    for node in _hosted_labels(runner):
        if matrix := _MATRIX_VALUE.fullmatch(scalar_text(node).strip()):
            for value in _matrix_values(job, matrix["path"]):
                yield from _hosted_labels(value)
        else:
            yield node


def _floating_label(node: ScalarNode) -> str | None:
    text = scalar_text(node).strip()
    if _WHOLE_EXPRESSION.fullmatch(text):
        candidates = [match["text"] for match in _RESULT_LITERAL.finditer(text)]
    else:
        candidates = [text]
    return next((label for label in candidates if _FLOATING_LABEL.fullmatch(label)), None)


def _matrix_values(job: MappingNode, path: str) -> Iterator[Node]:
    strategy = mapping_value(job, "strategy")
    matrix = mapping_value(strategy, "matrix") if isinstance(strategy, MappingNode) else None
    if not isinstance(matrix, MappingNode):
        return
    axis, *keys = path.split(".")
    listed = mapping_value(matrix, axis)
    values = [
        *(sequence_items(listed) if isinstance(listed, SequenceNode) else ()),
        *(mapping_value(entry, axis) for entry in mapping_sequence(mapping_value(matrix, "include"))),
    ]
    for value in values:
        found = value
        for key in keys:
            found = mapping_value(found, key) if isinstance(found, MappingNode) else None
        if found is not None:
            yield found


def _hosted_labels(node: Node | None) -> list[ScalarNode]:
    match node:
        case ScalarNode():
            return [node]
        case SequenceNode():
            labels = [item for item in sequence_items(node) if isinstance(item, ScalarNode)]
            own = any(scalar_text(label).strip().lower() == "self-hosted" for label in labels)
            return [] if own else labels
        case _:
            return []
