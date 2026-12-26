from pathlib import Path
from typing import Final, final, override

from sarj_iac_lint._hcl import comma_parts, literal_string, tokens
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
from sarj_iac_lint.terraform import terraform_blocks


_ADDRESS_PARTS: Final = 2
_RESOURCES: Final = frozenset({"google_cloud_run_v2_service", "google_cloud_run_v2_worker_pool"})
_REVISION_PATH: Final = ("template", "0", "revision")
_MESSAGE: Final = (
    "lifecycle.ignore_changes includes template[0].revision; Terraform will resend the stored revision name when "
    "another template field changes and Cloud Run will reject the update with 409 AlreadyExists. Remove "
    "template[0].revision from ignore_changes and let Cloud Run name revisions"
)


@final
class NoIgnoredCloudRunRevision(Rule):
    id = "no-ignored-cloud-run-revision"
    code = "SARJ286"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.WARNING,
        summary="Do not ignore template[0].revision on Cloud Run v2 resources.",
        rationale=(
            "When template[0].revision is listed in lifecycle.ignore_changes, Terraform keeps the revision name read "
            "from state and sends it back on later updates. Whenever another field in template changes, Cloud Run "
            "rejects the update with 409 AlreadyExists because revision names are immutable."
        ),
        remediation=(
            "Remove template[0].revision from lifecycle.ignore_changes and leave template.revision unset so Cloud Run "
            "generates a fresh revision name on each template update. Keep ignoring deploy-owned fields such as "
            "template[0].containers[0].image, traffic, client, and client_version where an external deployment "
            "pipeline updates them. Review the plan before applying: after an external deploy, Terraform can plan a "
            "revision update unless the delivery workflow reconciles or skips revision-only diffs."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Checks top-level google_cloud_run_v2_service and google_cloud_run_v2_worker_pool resources in .tf and .tf.json files; override files are read separately.",
            'Reports template[0].revision, template.0.revision, and template[0]["revision"] inside lifecycle.ignore_changes lists.',
            "Does not report ignore_changes = all, whole template or template[0] entries, or Cloud Run v1 google_cloud_run_service resources.",
            "Does not inspect live state, provider versions, or external deployment scripts that reconcile revision diffs.",
        ),
        examples={
            "ignored-revision": RuleExample(
                title="Ignoring template[0].revision reuses the previous revision name on template changes",
                outcome=ExampleOutcome.MATCH,
                files={
                    "main.tf": 'resource "google_cloud_run_v2_service" "api" {\n'
                    '  name     = "api"\n'
                    "  location = var.region\n\n"
                    "  template {\n"
                    "    containers {\n"
                    "      image = var.image\n"
                    "    }\n"
                    "  }\n\n"
                    "  lifecycle {\n"
                    "    ignore_changes = [\n"
                    "      template[0].containers[0].image,\n"
                    "      template[0].revision,\n"
                    "      traffic,\n"
                    "    ]\n"
                    "  }\n"
                    "}\n"
                },
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "generated-revision": RuleExample(
                title="Let Cloud Run name revisions while ignoring deploy-owned image and traffic fields",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "main.tf": 'resource "google_cloud_run_v2_service" "api" {\n'
                    '  name     = "api"\n'
                    "  location = var.region\n\n"
                    "  template {\n"
                    "    containers {\n"
                    "      image = var.image\n"
                    "    }\n"
                    "  }\n\n"
                    "  lifecycle {\n"
                    "    ignore_changes = [\n"
                    "      template[0].containers[0].image,\n"
                    "      traffic,\n"
                    "    ]\n"
                    "  }\n"
                    "}\n"
                },
                focus_path="main.tf",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        try:
            top = terraform_blocks(path, source)
        except ValueError:
            return []
        is_json = path.name.endswith(".tf.json")
        return [
            Diagnostic(path, ignored.line, ignored.col, self.code, _MESSAGE, severity=DefaultLevel.WARNING)
            for block in top
            if block.type == "resource" and len(block.labels) == _ADDRESS_PARTS and block.labels[0] in _RESOURCES
            for lifecycle in block.blocks
            if lifecycle.type == "lifecycle"
            and (ignored := lifecycle.attribute("ignore_changes")) is not None
            and _ignores_template_revision(ignored.value, is_json=is_json)
        ]


def _ignores_template_revision(value: str, *, is_json: bool) -> bool:
    if (parts := _safe_tokens(value)) is None or parts[:1] != ("[",) or parts[-1:] != ("]",):
        return False
    for item in comma_parts(parts[1:-1]):
        if is_json:
            if (
                len(item) != 1
                or (raw := literal_string(item[0])) is None
                or (entry_tokens := _safe_tokens(raw)) is None
            ):
                continue
        else:
            entry_tokens = item
        if _traversal_path(entry_tokens) == _REVISION_PATH:
            return True
    return False


def _safe_tokens(value: str) -> tuple[str, ...] | None:
    try:
        return tokens(value)
    except ValueError:
        return None


def _traversal_path(entry: tuple[str, ...]) -> tuple[str, ...] | None:
    if not entry or (segments := _leading_segments(entry[0])) is None:
        return None
    index = 1
    while index < len(entry):
        match entry[index]:
            case ".":
                if index + 1 >= len(entry) or (more := _dotted_segments(entry[index + 1])) is None:
                    return None
                segments.extend(more)
                index += 2
            case "[":
                if (segment := _bracket_segment(entry, index)) is None:
                    return None
                segments.append(segment)
                index += 3
            case _:
                return None
    return tuple(segments)


def _bracket_segment(entry: tuple[str, ...], index: int) -> str | None:
    if index + 2 >= len(entry) or entry[index + 2] != "]":
        return None
    key = entry[index + 1]
    if key.isascii() and key.isdigit():
        return key
    if (decoded := literal_string(key)) is not None and not (decoded.isascii() and decoded.isdigit()):
        return decoded
    return None


def _leading_segments(symbol: str) -> list[str] | None:
    if (parts := _dotted_segments(symbol)) is None or not _is_identifier(parts[0]):
        return None
    return parts


def _dotted_segments(symbol: str) -> list[str] | None:
    parts = symbol.split(".")
    if not parts or any(not part for part in parts):
        return None
    for part in parts:
        if _is_identifier(part) or (part.isascii() and part.isdigit()):
            continue
        return None
    return parts


def _is_identifier(part: str) -> bool:
    return (part[0].isalpha() or part[0] == "_") and all(ch.isalnum() or ch in "_-" for ch in part)
