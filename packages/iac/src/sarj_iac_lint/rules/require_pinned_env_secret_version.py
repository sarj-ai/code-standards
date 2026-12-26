from typing import TYPE_CHECKING, Final, final, override

from sarj_iac_lint._hcl import blocks, literal_string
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


if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from sarj_iac_lint._hcl import Block


_REFERENCE = "secret_key_ref"
_SERVICES: Final = frozenset({"google_cloud_run_v2_service", "google_cloud_run_v2_worker_pool"})


def _example(version: str) -> str:
    return (
        'resource "google_cloud_run_v2_service" "api" {\n'
        '  name     = "api"\n'
        "  location = var.region\n\n"
        "  template {\n"
        "    containers {\n"
        "      image = var.image\n\n"
        "      env {\n"
        '        name = "API_KEY"\n'
        "        value_source {\n"
        "          secret_key_ref {\n"
        "            secret  = google_secret_manager_secret.api_key.secret_id\n"
        f"            version = {version}\n"
        "          }\n        }\n      }\n    }\n  }\n}\n"
    )


@final
class RequirePinnedEnvSecretVersion(Rule):
    id = "require-pinned-env-secret-version"
    code = "SARJ280"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.WARNING,
        summary='Name the version of a secret that a Cloud Run service reads into its environment, not "latest".',
        rationale=(
            "Cloud Run reads a secret for an environment variable once, when an instance starts. With latest, a new secret "
            "version reaches only the instances that start after it, so one revision runs with two values, a wrong value "
            "breaks scaling out without any deploy, and going back to the previous revision does not bring the old value "
            "back. Google recommends a fixed version for environment variables."
        ),
        remediation=(
            "Set version to the version's number, or read it from the resource or data source of the secret version. A new "
            "secret version then goes out as a new revision, and the previous revision still starts with the old value as long as that version stays enabled: a secret version that Terraform replaces needs deletion_policy ABANDON for that. If the program "
            "can read the secret from a file each time, a mounted volume may stay on latest."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Reports a literal latest in secret_key_ref of google_cloud_run_v2_service and google_cloud_run_v2_worker_pool.",
            "Jobs are left out by choice: the same advice holds, but no instance outlives its execution. Secret volumes are not reported, because Cloud Run reads them again.",
            'Only a plain "latest" is reported: a variable, a local, a for_each value, a conditional or a missing version that ends up as latest is not.',
            "Anyone who rotates the secret must now also change the version here. Check how it is rotated before the change.",
        ),
        examples={
            "latest": RuleExample(
                title="Instances of one revision can hold different values",
                outcome=ExampleOutcome.MATCH,
                files={"main.tf": _example('"latest"')},
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "fixed-version": RuleExample(
                title="A new value goes out as a new revision",
                outcome=ExampleOutcome.NO_MATCH,
                files={"main.tf": _example("google_secret_manager_secret_version.api_key.version")},
                focus_path="main.tf",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        if path.suffix.lower() != ".tf" or _REFERENCE not in source or "latest" not in source:
            return []
        return [
            Diagnostic(
                path,
                version.line,
                version.col,
                self.code,
                f'{".".join(service.labels)} reads a secret into its environment with version = "latest", so a new secret '
                "version reaches only instances that start later; name the version, and change it to roll out a new value",
                severity=DefaultLevel.WARNING,
            )
            for service in blocks(source)
            if service.type == "resource" and service.labels[:1] and service.labels[0] in _SERVICES
            for reference in _references(service)
            if (version := reference.attribute("version")) and literal_string(version.value) == "latest"
        ]


def _references(block: Block) -> Iterator[Block]:
    for child in block.blocks:
        if child.type == _REFERENCE:
            yield child
        else:
            yield from _references(child)
