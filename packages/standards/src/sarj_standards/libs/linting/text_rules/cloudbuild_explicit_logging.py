from typing import TYPE_CHECKING, Final, final, override

import yaml
from yaml.nodes import MappingNode, Node, ScalarNode, SequenceNode

from sarj_standards.libs.json_boundary import parse_unique_json
from sarj_standards.libs.linting.cloudbuild import CloudBuildParseError, compose_documents, mapping_fields, scalar_text
from sarj_standards.libs.linting.text_rule_base import Finding, Rule, RuleMeta
from sarj_standards.libs.rules import DefaultLevel, ExpectedOutcome, Language, RuleCategory, RuleExample
from sarj_standards.libs.yaml_boundary import sequence_items


if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

_CODE = "SARJ337"
_CLOUDBUILD = "cloudbuild.yaml"
_PINNED = "gcr.io/cloud-builders/docker@sha256:0000000000000000000000000000000000000000000000000000000000000000"
_BUCKET_MODES: Final = frozenset({"LOGGING_UNSPECIFIED", "LEGACY", "GCS_ONLY"})
_CLOUDBUILD_SUFFIXES: Final = frozenset({".yaml", ".yml", ".json"})

_UNSPECIFIED_BUILD = f"steps:\n  - name: {_PINNED}\n    args: [build, .]\n"
_EXPLICIT_BUILD = _UNSPECIFIED_BUILD + "options:\n  logging: CLOUD_LOGGING_ONLY\n"


@final
class CloudBuildExplicitLogging(Rule):
    id = "cloudbuild-explicit-logging"
    documentation = RuleMeta(
        code=_CODE,
        default_level=DefaultLevel.WARNING,
        summary="Avoid the Google-owned default Cloud Storage bucket for Cloud Build logs.",
        rationale=(
            "By default Cloud Build writes logs to Cloud Logging and a Google-owned Cloud Storage bucket. "
            "Builds that use a user-managed service account cannot write logs to that bucket."
        ),
        remediation=(
            "Set options.logging to CLOUD_LOGGING_ONLY. If Cloud Storage logs are needed, set logsBucket "
            "or choose REGIONAL_USER_OWNED_BUCKET for options.defaultLogsBucketBehavior."
        ),
        category=RuleCategory.CORRECTNESS,
        languages=frozenset({Language.CONFIG}),
        file_patterns=(
            "**/*cloudbuild*.yaml",
            "**/*cloudbuild*.yml",
            "**/*cloudbuild*.json",
            "**/cloudbuild/**/*.yaml",
            "**/cloudbuild/**/*.yml",
            "**/cloudbuild/**/*.json",
        ),
        references=(
            "https://docs.cloud.google.com/build/docs/api/reference/rest/v1/projects.builds#loggingmode",
            "https://docs.cloud.google.com/build/docs/securing-builds/configure-user-specified-service-accounts",
            "https://cloud.google.com/build/docs/securing-builds/store-manage-build-logs",
        ),
        examples={
            "implicit-default-logging": RuleExample(
                title="A Cloud Build config without options.logging or a custom bucket falls back to the legacy bucket",
                outcome=ExpectedOutcome.MATCH,
                files={_CLOUDBUILD: _UNSPECIFIED_BUILD},
                focus_path=_CLOUDBUILD,
                expected_count=1,
                public=True,
            ),
            "explicit-cloud-logging": RuleExample(
                title="Setting options.logging: CLOUD_LOGGING_ONLY avoids the legacy default GCS bucket",
                outcome=ExpectedOutcome.NO_MATCH,
                files={_CLOUDBUILD: _EXPLICIT_BUILD},
                focus_path=_CLOUDBUILD,
                expected_count=0,
                public=True,
            ),
        },
        limitations=(
            (
                "Checks YAML and JSON Cloud Build configurations whose filename contains cloudbuild or that live "
                "under a cloudbuild directory, and whose top-level steps list contains mapping steps with name."
            ),
            (
                "Checks missing or null logging and the named modes LOGGING_UNSPECIFIED, LEGACY and GCS_ONLY. "
                "Leaves parser errors and validation of other modes and bucket names to separate checks."
            ),
            (
                "Does not validate trigger-side overrides, IAM permissions on a configured logsBucket, or whether "
                "substitutions inside logsBucket resolve to an existing bucket."
            ),
        ),
    )

    @override
    def check(self, path: Path, source: str) -> list[Finding]:
        if not _is_cloudbuild_path(path):
            return []
        try:
            if path.suffix.lower() == ".json":
                parse_unique_json(source)
            documents = compose_documents(source)
        except yaml.YAMLError, ValueError, RecursionError:
            return []
        return [finding for document in documents if (finding := _check_document(path, document)) is not None]


def _is_cloudbuild_path(path: Path) -> bool:
    return path.suffix.lower() in _CLOUDBUILD_SUFFIXES and (
        "cloudbuild" in path.stem.lower() or any(part.lower() == "cloudbuild" for part in path.parts[:-1])
    )


def _check_document(path: Path, document: Node | None) -> Finding | None:
    if not isinstance(document, MappingNode):
        return None
    try:
        fields = mapping_fields(document)
        if not _has_build_steps(fields):
            return None
        options_node = fields.get("options")
        options_fields = mapping_fields(options_node) if isinstance(options_node, MappingNode) else {}
    except CloudBuildParseError:
        return None
    logging = options_fields.get("logging")
    if not _uses_storage(logging) or _has_explicit_bucket(fields, options_fields):
        return None
    location = logging or options_node or document
    return Finding(
        path,
        location.start_mark.line + 1,
        _CODE,
        "Cloud Build defaults to a Google-owned logs bucket that user-managed service accounts cannot use. "
        "Set options.logging to CLOUD_LOGGING_ONLY or specify logsBucket or "
        "options.defaultLogsBucketBehavior: REGIONAL_USER_OWNED_BUCKET.",
    )


def _has_build_steps(fields: Mapping[str, Node]) -> bool:
    steps = fields.get("steps")
    if not isinstance(steps, SequenceNode):
        return False
    entries = sequence_items(steps)
    return bool(entries) and all(isinstance(step, MappingNode) and "name" in mapping_fields(step) for step in entries)


def _uses_storage(logging: Node | None) -> bool:
    if logging is None or (isinstance(logging, ScalarNode) and logging.tag == "tag:yaml.org,2002:null"):
        return True
    return scalar_text(logging) in _BUCKET_MODES


def _has_explicit_bucket(fields: Mapping[str, Node], options_fields: Mapping[str, Node]) -> bool:
    logs_bucket = _nonempty_scalar(fields.get("logsBucket")) or _nonempty_scalar(fields.get("logs_bucket"))
    if logs_bucket is not None:
        return True
    behavior = _nonempty_scalar(options_fields.get("defaultLogsBucketBehavior")) or _nonempty_scalar(
        options_fields.get("default_logs_bucket_behavior")
    )
    return behavior == "REGIONAL_USER_OWNED_BUCKET"


def _nonempty_scalar(node: Node | None) -> str | None:
    text = scalar_text(node)
    if text is None or not text.strip():
        return None
    return text
