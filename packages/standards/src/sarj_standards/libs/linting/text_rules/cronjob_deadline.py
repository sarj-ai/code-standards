import re
from types import MappingProxyType
from typing import TYPE_CHECKING, Final, final, override

import yaml
from yaml.nodes import MappingNode, ScalarNode, SequenceNode

from sarj_standards.libs.linting.cloudbuild import compose_documents, mapping_fields
from sarj_standards.libs.linting.text_rule_base import Finding, Rule, RuleMeta
from sarj_standards.libs.rules import DefaultLevel, ExpectedOutcome, Language, RuleCategory, RuleExample
from sarj_standards.libs.yaml_boundary import scalar_text, sequence_items


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping
    from pathlib import Path

    from yaml.nodes import Node


_CODE: Final = "SARJ352"
_MANIFEST: Final = "backup.yaml"
_DOCUMENT_START: Final = re.compile(r"^---(?:[ \t]+|$)", re.MULTILINE)
_REQUIRED_WORDS: Final = ("CronJob", "jobTemplate", "restartPolicy")
_HUNG_RUN: Final = MappingProxyType(
    {
        "Forbid": "a run that hangs blocks every later run without an error",
        "Replace": "a run that hangs is replaced by the next one and never reported as failed",
    }
)
_HUNG_RUN_DEFAULT: Final = "runs that hang pile up and are never reported as failed"


def _example(deadline: str) -> str:
    return (
        "apiVersion: batch/v1\n"
        "kind: CronJob\n"
        "metadata:\n"
        "  name: backup\n"
        "spec:\n"
        '  schedule: "0 2 * * *"\n'
        "  concurrencyPolicy: Forbid\n"
        "  jobTemplate:\n"
        "    spec:\n"
        f"{deadline}"
        "      template:\n"
        "        spec:\n"
        "          restartPolicy: Never\n"
        "          containers:\n"
        "            - name: dump\n"
        "              image: example/backup\n"
    )


@final
class CronjobDeadline(Rule):
    id = "cronjob-deadline"
    documentation = RuleMeta(
        code=_CODE,
        default_level=DefaultLevel.WARNING,
        summary="A Kubernetes CronJob in YAML sets the time after which a run is stopped.",
        rationale=(
            "Kubernetes sets no time limit on a run of its own. A run that hangs is still active, so it is not "
            "reported as failed. With concurrencyPolicy Forbid every later run is then skipped, and a nightly backup "
            "stops without an error. With Allow, the default, the hung runs pile up."
        ),
        remediation=(
            "Set activeDeadlineSeconds in spec.jobTemplate.spec, well above the longest normal run. When the time is "
            "over, Kubernetes ends the pods and marks the run failed with the reason DeadlineExceeded."
        ),
        category=RuleCategory.CORRECTNESS,
        languages=frozenset({Language.CONFIG}),
        file_patterns=("**/*.yaml", "**/*.yml"),
        references=(
            "https://kubernetes.io/docs/concepts/workloads/controllers/job/#job-termination-and-cleanup",
            "https://kubernetes.io/docs/concepts/workloads/controllers/cron-jobs/#concurrency-policy",
        ),
        examples={
            "no-deadline": RuleExample(
                title="A nightly backup can hang and block every later run",
                outcome=ExpectedOutcome.MATCH,
                files={_MANIFEST: _example("")},
                focus_path=_MANIFEST,
                expected_count=1,
                public=True,
            ),
            "deadline": RuleExample(
                title="Each run ends after an hour at the latest",
                outcome=ExpectedOutcome.NO_MATCH,
                files={_MANIFEST: _example("      activeDeadlineSeconds: 3600\n")},
                focus_path=_MANIFEST,
                expected_count=0,
                public=True,
            ),
        },
        limitations=(
            (
                "Checks complete batch CronJobs, also inside a List: schedule, and in the pod's spec restartPolicy and "
                "a container with an image. Partial objects such as Kustomize patches, and CronJobs with "
                "suspend: true, pass."
            ),
            (
                "Each file is read alone. A CronJob is reported even if a Kustomize overlay or an admission policy "
                "adds the deadline."
            ),
            (
                "A document that is not valid YAML is skipped without a message. That covers most Helm templates. "
                "JSON manifests and Jobs are not checked, and SARJ281 checks Terraform."
            ),
            (
                "A document with more than 100,000 YAML nodes or 64 levels is skipped. CronJobList and OpenShift "
                "Template objects are not read."
            ),
            (
                "The value is not judged. A deadline in the pod's own spec passes because it ends a hung command, but "
                "it is weaker: it starts only once a node has accepted the pod, and each retry gets a new one."
            ),
            "A time limit inside the container, such as the timeout command, is not recognized.",
        ),
    )

    @override
    def check(self, path: Path, source: str) -> list[Finding]:
        if path.suffix.lower() not in {".yaml", ".yml"}:
            return []
        findings: list[Finding] = []
        first_line = 1
        for text in _DOCUMENT_START.split(source):
            findings.extend(_document_findings(path, text, first_line))
            first_line += text.count("\n")
        return findings


def _document_findings(path: Path, text: str, first_line: int) -> list[Finding]:
    if any(word not in text for word in _REQUIRED_WORDS):
        return []
    try:
        return [
            finding for document in compose_documents(text) for finding in _object_findings(path, document, first_line)
        ]
    except yaml.YAMLError, ValueError, RecursionError:
        return []


def _object_findings(path: Path, node: Node | None, first_line: int) -> Iterator[Finding]:
    fields = _fields(node)
    kind = scalar_text(fields.get("kind"))
    if kind == "List":
        for item in _items(fields.get("items")):
            yield from _object_findings(path, item, first_line)
    if kind != "CronJob" or not scalar_text(fields.get("apiVersion")).startswith("batch/"):
        return
    spec = _fields(fields.get("spec"))
    if "schedule" not in spec or scalar_text(spec.get("suspend")).lower() == "true":
        return
    job = _fields(spec.get("jobTemplate")).get("spec")
    job_fields = _fields(job)
    pod = _fields(_fields(job_fields.get("template")).get("spec"))
    has_image = any(scalar_text(_fields(item).get("image")) for item in _items(pod.get("containers")))
    if job is None or not has_image or "restartPolicy" not in pod or _has_deadline(job_fields) or _has_deadline(pod):
        return
    hung_run = _HUNG_RUN.get(scalar_text(spec.get("concurrencyPolicy")), _HUNG_RUN_DEFAULT)
    yield Finding(
        path,
        first_line + job.start_mark.line,
        _CODE,
        f"This CronJob has no deadline, so {hung_run}. Set activeDeadlineSeconds in spec.jobTemplate.spec, "
        "well above the longest normal run.",
    )


def _has_deadline(spec: Mapping[str, Node]) -> bool:
    deadline = spec.get("activeDeadlineSeconds")
    return deadline is not None and not (isinstance(deadline, ScalarNode) and deadline.tag == "tag:yaml.org,2002:null")


def _fields(node: Node | None) -> dict[str, Node]:
    return mapping_fields(node) if isinstance(node, MappingNode) else {}


def _items(node: Node | None) -> list[Node]:
    return sequence_items(node) if isinstance(node, SequenceNode) else []
