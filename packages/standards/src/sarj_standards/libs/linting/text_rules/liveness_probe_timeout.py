from typing import TYPE_CHECKING, Final, final, override

import yaml
from yaml.nodes import MappingNode, ScalarNode, SequenceNode

from sarj_standards.libs.linting.cloudbuild import compose_documents, mapping_fields
from sarj_standards.libs.linting.text_rule_base import Finding, Rule, RuleMeta
from sarj_standards.libs.rules import DefaultLevel, ExpectedOutcome, Language, RuleCategory, RuleExample
from sarj_standards.libs.yaml_boundary import YAML_DOCUMENT_START, sequence_items


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping
    from pathlib import Path

    from yaml.nodes import Node


_CODE: Final = "SARJ373"
_PROBE: Final = "livenessProbe"
_MANIFEST: Final = "api.yaml"
_ANSWERED_BY_THE_PROGRAM: Final = ("exec", "grpc", "httpGet")


def _example(timeout: str) -> str:
    return (
        "apiVersion: apps/v1\n"
        "kind: Deployment\n"
        "metadata:\n"
        "  name: api\n"
        "spec:\n"
        "  selector:\n"
        "    matchLabels: { app: api }\n"
        "  template:\n"
        "    metadata:\n"
        "      labels: { app: api }\n"
        "    spec:\n"
        "      containers:\n"
        "        - name: api\n"
        "          image: example/api\n"
        "          livenessProbe:\n"
        "            httpGet: { path: /health/liveness, port: 8080 }\n"
        "            periodSeconds: 10\n"
        f"{timeout}"
        "            failureThreshold: 3\n"
    )


@final
class LivenessProbeTimeout(Rule):
    id = "liveness-probe-timeout"
    documentation = RuleMeta(
        code=_CODE,
        default_level=DefaultLevel.WARNING,
        summary="A liveness probe in YAML states how long it waits for an answer.",
        rationale=(
            "Kubernetes waits one second when nothing else is set. A program that is only busy, for example with a "
            "large request or on a full node, misses a few such checks in a row and is restarted. That ends the work "
            "it was doing, and the other copies get its load. Nothing in the manifest shows the one second."
        ),
        remediation=(
            "Set timeoutSeconds in livenessProbe to more than the longest pause of a healthy program, often 5. If a "
            "command has its own time limit, raise that too. Write 1 if one second is meant. A change replaces the "
            "running pods, so it can go along with the next release of the program."
        ),
        category=RuleCategory.CORRECTNESS,
        languages=frozenset({Language.CONFIG}),
        file_patterns=("**/*.yaml", "**/*.yml"),
        references=("https://kubernetes.io/docs/concepts/workloads/pods/probes/#configure-probes",),
        examples={
            "one-second-by-default": RuleExample(
                title="A busy API is restarted after three checks of one second",
                outcome=ExpectedOutcome.MATCH,
                files={_MANIFEST: _example("")},
                focus_path=_MANIFEST,
                expected_count=1,
                public=True,
            ),
            "stated-timeout": RuleExample(
                title="The API has five seconds for each answer",
                outcome=ExpectedOutcome.NO_MATCH,
                files={_MANIFEST: _example("            timeoutSeconds: 5\n")},
                focus_path=_MANIFEST,
                expected_count=0,
                public=True,
            ),
        },
        limitations=(
            (
                "Checks each object that has both an image name and a livenessProbe with httpGet, grpc or exec, in any "
                "kind of resource. Helm values, where the image is an object, and patches without an image pass."
            ),
            (
                "A tcpSocket probe passes: the system accepts the connection even while the program is busy. A missed "
                "readiness probe restarts nothing, and a startup probe runs before the program has work, so both pass."
            ),
            "Any value except null is accepted, without judging it.",
            (
                "Each file is read alone. A probe is reported even if a Kustomize overlay adds the timeout, and so is a "
                "patch that names an image if only the base has the timeout. SARJ298 checks Terraform."
            ),
            (
                "A document is skipped without a message if it is not valid YAML, which covers most Helm templates, if "
                "a mapping has a duplicate key or one that is not text, or if it is larger than 100,000 nodes or 64 "
                "levels."
            ),
        ),
    )

    @override
    def check(self, path: Path, source: str) -> list[Finding]:
        if path.suffix.lower() not in {".yaml", ".yml"} or _PROBE not in source:
            return []
        lines: list[int] = []
        first_line = 1
        for text in YAML_DOCUMENT_START.split(source):
            if _PROBE in text:
                lines.extend(first_line + line for line in _unstated_timeouts(text))
            first_line += text.count("\n")
        return [
            Finding(
                path,
                line,
                _CODE,
                "This liveness probe sets no timeoutSeconds, so it waits one second: a program that is only busy is "
                "restarted. Set more than its longest healthy pause, often 5, or write 1 if that is meant.",
            )
            for line in lines
        ]


def _unstated_timeouts(text: str) -> list[int]:
    try:
        return sorted(
            {
                probe.start_mark.line
                for document in compose_documents(text)
                for probe in _probes(document)
                if _waits_one_second(mapping_fields(probe))
            }
        )
    except yaml.YAMLError, ValueError, RecursionError:
        return []


def _probes(root: Node | None) -> Iterator[MappingNode]:
    pending = [root]
    while pending:
        match pending.pop():
            case MappingNode() as node:
                fields = mapping_fields(node)
                probe = fields.get(_PROBE)
                if isinstance(probe, MappingNode) and isinstance(fields.get("image"), ScalarNode):
                    yield probe
                pending.extend(fields.values())
            case SequenceNode() as node:
                pending.extend(sequence_items(node))
            case _:
                pass


def _waits_one_second(probe: Mapping[str, Node]) -> bool:
    return any(_is_set(probe.get(handler)) for handler in _ANSWERED_BY_THE_PROGRAM) and not any(
        _is_set(probe.get(name)) for name in ("tcpSocket", "timeoutSeconds")
    )


def _is_set(node: Node | None) -> bool:
    return node is not None and not (isinstance(node, ScalarNode) and node.tag == "tag:yaml.org,2002:null")
