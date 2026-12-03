from __future__ import annotations

from dataclasses import dataclass
from pathlib import PurePosixPath
from types import MappingProxyType
from typing import TYPE_CHECKING, final, override

from sarj_iac_lint._hcl import literal_string, tokens
from sarj_iac_lint.rule_base import (
    AutofixPolicy,
    DefaultLevel,
    Diagnostic,
    ExampleFile,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
)
from sarj_iac_lint.rules._literal_policy import balanced_blocks, object_key_indices


if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from sarj_iac_lint._hcl import Attribute, Block

_ITERATOR_KEYS = frozenset({"env.key", "each.key"})
_SERVICE_NAMES = frozenset({"PORT", "K_SERVICE", "K_REVISION", "K_CONFIGURATION"})
_JOB_NAMES = frozenset(
    {
        "CLOUD_RUN_JOB",
        "CLOUD_RUN_EXECUTION",
        "CLOUD_RUN_TASK_INDEX",
        "CLOUD_RUN_TASK_ATTEMPT",
        "CLOUD_RUN_TASK_COUNT",
    }
)
_FUNCTION_NAMES = frozenset(
    {"PORT", "K_SERVICE", "K_REVISION", "K_CONFIGURATION", "FUNCTION_TARGET", "FUNCTION_SIGNATURE_TYPE"}
)
_RESERVED_BY_RESOURCE = MappingProxyType(
    {
        "google_cloud_run_service": _SERVICE_NAMES,
        "google_cloud_run_v2_service": _SERVICE_NAMES,
        "google_cloud_run_v2_job": _JOB_NAMES,
        "google_cloudfunctions_function": _FUNCTION_NAMES,
        "google_cloudfunctions2_function": _FUNCTION_NAMES,
    }
)
_RESERVED_PREFIX_BY_RESOURCE = MappingProxyType(
    {
        "google_cloud_run_service": "X_GOOGLE_",
        "google_cloud_run_v2_service": "X_GOOGLE_",
        "google_cloudfunctions_function": "X_GOOGLE_",
        "google_cloudfunctions2_function": "X_GOOGLE_",
    }
)
_ENV_MAP_ATTRIBUTE = "environment_variables"


@dataclass(frozen=True, slots=True)
class _EnvName:
    name: str
    line: int
    col: int


@final
class NoReservedServerlessEnvName(Rule):
    id = "no-reserved-serverless-env-name"
    code = "SARJ228"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.WARNING,
        summary="A serverless container env block must not set a name the platform reserves.",
        rationale=(
            "The platform injects names such as `PORT` and `K_SERVICE` itself and rejects a revision that sets them, "
            "so the whole deploy fails at apply time instead of at review."
        ),
        remediation=(
            "Remove the variable and read the value the platform provides. If the application needs a differently "
            "named setting, give it its own name."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Only literal names in `env` blocks and `environment_variables` maps of Cloud Run and Cloud Functions "
                "resources in .tf files are checked."
            ),
            (
                "Names built from expressions, locals or iteration values are not resolved; a literal name in the "
                '`content` of a `dynamic "env"` block is checked.'
            ),
            "The reserved list follows the provider documentation and is not configurable.",
        ),
        examples=(
            RuleExample(
                example_id="reserved-port",
                title="A service sets the reserved port variable",
                outcome=ExampleOutcome.MATCH,
                files=(
                    ExampleFile.iac(
                        "main.tf",
                        'resource "google_cloud_run_v2_service" "api" {\n  template {\n    containers {\n'
                        '      env {\n        name  = "PORT"\n        value = "8080"\n      }\n    }\n  }\n}\n',
                    ),
                ),
                focus_path=PurePosixPath("main.tf"),
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="application-setting",
                title="A service sets an application-specific name",
                outcome=ExampleOutcome.NO_MATCH,
                files=(
                    ExampleFile.iac(
                        "main.tf",
                        'resource "google_cloud_run_v2_service" "api" {\n  template {\n    containers {\n'
                        '      env {\n        name  = "APP_PORT"\n        value = "8080"\n      }\n    }\n  }\n}\n',
                    ),
                ),
                focus_path=PurePosixPath("main.tf"),
                expected_count=0,
                public=True,
            ),
        ),
    )
    description = documentation.summary

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        if path.suffix.lower() != ".tf" or ("env" not in source):
            return []
        try:
            top = balanced_blocks(source)
        except ValueError:
            return []
        findings: list[Diagnostic] = []
        for resource in top:
            if resource.type != "resource" or not resource.labels or resource.labels[0] not in _RESERVED_BY_RESOURCE:
                continue
            kind = resource.labels[0]
            findings.extend(
                Diagnostic(
                    path,
                    entry.line,
                    entry.col,
                    self.code,
                    f"Environment variable {entry.name} is reserved by the platform and makes the deploy fail; "
                    "remove it and read the value the platform provides",
                    severity=DefaultLevel.WARNING,
                )
                for entry in _env_names(resource)
                if _is_reserved(kind, entry.name)
            )
        return findings


def _is_reserved(kind: str, name: str) -> bool:
    prefix = _RESERVED_PREFIX_BY_RESOURCE.get(kind)
    return name in _RESERVED_BY_RESOURCE.get(kind, frozenset()) or (prefix is not None and name.startswith(prefix))


def _env_names(block: Block) -> Iterator[_EnvName]:
    for child in block.blocks:
        if child.type == "env" or (child.type == "dynamic" and child.labels == ("env",)):
            attribute = _name_attribute(child)
            if attribute is not None and (name := literal_string(attribute.value.strip())) is not None:
                yield _EnvName(name, attribute.line, attribute.col)
            elif attribute is not None and attribute.value.strip() in _ITERATOR_KEYS:
                each = child.attribute("for_each")
                if each is not None:
                    yield from _map_keys(each.value, each.line, each.col)
        yield from _env_names(child)
    attribute = block.attribute(_ENV_MAP_ATTRIBUTE)
    if attribute is not None:
        yield from _map_keys(attribute.value, attribute.line, attribute.col)


def _name_attribute(env: Block) -> Attribute | None:
    if env.type == "env":
        return env.attribute("name")
    content = env.child("content")
    return content.attribute("name") if content is not None else None


def _map_keys(value: str, line: int, col: int) -> Iterator[_EnvName]:
    parts = tokens(value)
    for index in object_key_indices(parts):
        part = parts[index]
        key = literal_string(part) if part.startswith('"') else part
        if key is not None:
            yield _EnvName(key, line, col)
