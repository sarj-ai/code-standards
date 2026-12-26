from typing import TYPE_CHECKING, final, override

from sarj_iac_lint._hcl import literal_string, object_members, tokens
from sarj_iac_lint.rule_base import (
    AutofixPolicy,
    DefaultLevel,
    Diagnostic,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
)
from sarj_iac_lint.rules._literal_policy import balanced_blocks, local_collections, resolve_local_tokens


if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

    from sarj_iac_lint._hcl import Block


_JOBS = frozenset({"kubernetes_job", "kubernetes_job_v1"})
_CRON_JOBS = frozenset({"kubernetes_cron_job", "kubernetes_cron_job_v1"})


def _cron_job(deadline: str) -> str:
    return (
        'resource "kubernetes_cron_job_v1" "cleanup" {\n'
        '  metadata {\n    name = "cleanup"\n  }\n'
        '  spec {\n    schedule           = "30 2 * * *"\n    concurrency_policy = "Forbid"\n'
        f"    job_template {{\n      metadata {{}}\n      spec {{\n{deadline}        backoff_limit = 2\n"
        "        template {}\n      }\n    }\n  }\n}\n"
    )


def _manifest(deadline: str) -> str:
    return (
        'resource "kubernetes_manifest" "grant" {\n'
        '  manifest = {\n    apiVersion = "batch/v1"\n    kind       = "Job"\n'
        '    metadata   = { name = "grant", namespace = "jobs" }\n'
        f"    spec       = {{ {deadline}backoffLimit = 6, template = local.pod }}\n"
        "  }\n}\n"
    )


def _lacks_deadline(block: Block, local_values: Mapping[str, str]) -> bool:
    kind = block.labels[0]
    if kind == "kubernetes_manifest":
        return _manifest_lacks_deadline(block, local_values)
    spec = block.child("spec")
    if kind in _CRON_JOBS and spec is not None:
        template = spec.child("job_template")
        spec = template.child("spec") if template is not None else None
    if spec is None or kind not in _JOBS | _CRON_JOBS:
        return False
    deadline = spec.attribute("active_deadline_seconds")
    return deadline is None or deadline.value.strip() == "null"


def _manifest_lacks_deadline(block: Block, local_values: Mapping[str, str]) -> bool:
    if (attribute := block.attribute("manifest")) is None:
        return False
    manifest = _members(tokens(attribute.value), local_values) or {}
    if not (literal_string(" ".join(manifest.get("apiVersion", ()))) or "").startswith("batch/"):
        return False
    match literal_string(" ".join(manifest.get("kind", ()))):
        case "Job":
            path = ("spec",)
        case "CronJob":
            path = ("spec", "jobTemplate", "spec")
        case _:
            return False
    members: dict[str, tuple[str, ...]] | None = manifest
    for key in path:
        members = _members(members.get(key, ()), local_values) if members is not None else None
    if members is None:
        return False
    if "activeDeadlineSeconds" in members:
        return members["activeDeadlineSeconds"] == ("null",)
    return not any(key.startswith('"') or _contains_assignment(value) for key, value in members.items())


def _contains_assignment(value: tuple[str, ...]) -> bool:
    depth = pending = 0
    for token in value:
        match token:
            case "(" | "[" | "{":
                depth += 1
            case ")" | "]" | "}":
                depth -= 1
            case "?" if depth == 0:
                pending += 1
            case ":" if depth == 0 and pending:
                pending -= 1
            case "=" | ":" if depth == 0:
                return True
            case _:
                pass
    return False


def _members(value: tuple[str, ...], local_values: Mapping[str, str]) -> dict[str, tuple[str, ...]] | None:
    resolved = resolve_local_tokens(value, local_values)
    return object_members(resolved) if resolved is not None else None


@final
class RequireKubernetesJobDeadline(Rule):
    id = "require-kubernetes-job-deadline"
    code = "SARJ281"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.ERROR,
        summary="A Kubernetes Job or CronJob sets the time after which its run is stopped.",
        rationale=(
            "Kubernetes sets no time limit on a Job of its own. A run whose pod cannot be scheduled, or whose command "
            "waits for something that never comes, stays active and is not reported as failed, because "
            "`backoffLimit` counts failures and nothing has failed. In a CronJob with `concurrencyPolicy: Forbid` every later run is "
            "then skipped, so a nightly cleanup or backup stops without an error."
        ),
        remediation=(
            "Set `active_deadline_seconds` in the Job's own `spec` (`job_template.spec` of a CronJob, "
            "`activeDeadlineSeconds` in a manifest), well above the longest normal run. When the time is over, "
            "Kubernetes ends the pods and marks the Job failed with the reason `DeadlineExceeded`. A Job that exists "
            "already accepts the new value in place."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "The value is not judged, and a variable or other expression counts as a deadline.",
            (
                "A deadline in the pod's own `spec` does not count: it starts only once a node has accepted the pod, "
                "and each retry gets a new one."
            ),
            (
                "In a `kubernetes_manifest`, `apiVersion` (`batch/...`) and `kind` must be literal strings, and the "
                "manifest and the objects down to the Job's `spec` object literals or locals of the same file. "
                "Anything else, such as a `merge()` call or a `yamldecode()` manifest, is accepted unread."
            ),
            "A computed Job spec key may supply the deadline. Only a known omission or literal null is reported.",
            "A resource without a Job `spec`, or with one from a `dynamic` block, is accepted.",
            "Helm charts, YAML files and Terraform JSON files are not read.",
        ),
        examples={
            "cron-job-without-deadline": RuleExample(
                title="A nightly CronJob can hang and block every later run",
                outcome=ExampleOutcome.MATCH,
                files={"main.tf": _cron_job("")},
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "cron-job-with-deadline": RuleExample(
                title="Each run ends after half an hour at the latest",
                outcome=ExampleOutcome.NO_MATCH,
                files={"main.tf": _cron_job("        active_deadline_seconds = 1800\n")},
                focus_path="main.tf",
                expected_count=0,
                public=True,
            ),
            "job-manifest-without-deadline": RuleExample(
                title="A Job in a manifest has no deadline",
                outcome=ExampleOutcome.MATCH,
                files={"main.tf": _manifest("")},
                scenario="manifest",
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "job-manifest-with-deadline": RuleExample(
                title="The manifest sets activeDeadlineSeconds",
                outcome=ExampleOutcome.NO_MATCH,
                files={"main.tf": _manifest("activeDeadlineSeconds = 300, ")},
                scenario="manifest",
                focus_path="main.tf",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        if path.suffix.lower() != ".tf" or "kubernetes_" not in source:
            return []
        try:
            top = balanced_blocks(source)
        except ValueError:
            return []
        local_values = local_collections(top)
        return [
            Diagnostic(
                path,
                block.line,
                block.col,
                self.code,
                f"{'.'.join(block.labels)} has no deadline, so a run that hangs never fails; set "
                "active_deadline_seconds (activeDeadlineSeconds in a manifest) in the Job's spec, well above its "
                "longest normal run",
            )
            for block in top
            if block.type == "resource" and block.labels[:1] and _lacks_deadline(block, local_values)
        ]
