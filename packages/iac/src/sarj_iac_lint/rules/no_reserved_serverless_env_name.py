from __future__ import annotations

from dataclasses import dataclass
from itertools import chain
from types import MappingProxyType
from typing import TYPE_CHECKING, final, override

from sarj_iac_lint._hcl import literal_string, tokens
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
from sarj_iac_lint.rules._cloud_run import SERVICE_EXAMPLE_START
from sarj_iac_lint.rules._env_maps import env_loops, env_map_members
from sarj_iac_lint.rules._literal_policy import balanced_blocks, local_collections
from sarj_iac_lint.terraform import TerraformSession


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping
    from pathlib import Path

    from sarj_iac_lint._hcl import Attribute, Block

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
_EMPTY_SESSION = TerraformSession({})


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
        default_level=DefaultLevel.ERROR,
        summary="A serverless container env block must not set a name the platform reserves.",
        rationale=(
            "The platform injects names such as `PORT` and `K_SERVICE` itself, and its documentation says that they "
            'cannot be set. Cloud Run refuses them with "The following reserved env names were provided". '
            "`terraform validate` accepts the name, so the mistake first shows when the apply fails."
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
                "Names built from expressions are not resolved, except the keys of a map in the same module that a "
                '`dynamic "env"` block or `environment_variables` reads through locals, `merge`, `tomap`, conditionals '
                "or `for` expressions that copy each key and value and test neither of them except for a null or empty "
                "value; keys set to a literal `null` and objects with a computed key are skipped; a literal name in "
                'the `content` of a `dynamic "env"` block is checked.'
            ),
            (
                "`PORT` is accepted in a container without a `ports` block when the service has several containers or "
                'a `dynamic "containers"` block, because Cloud Run injects it only into the container that receives '
                "the requests."
            ),
            "The reserved list follows the provider documentation and is not configurable.",
        ),
        examples={
            "reserved-port": RuleExample(
                title="A service sets the reserved port variable",
                outcome=ExampleOutcome.MATCH,
                files={
                    "main.tf": f"{SERVICE_EXAMPLE_START}\n"
                    '      env {\n        name  = "PORT"\n        value = "8080"\n      }\n    }\n  }\n}\n'
                },
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "reserved-port-in-map": RuleExample(
                title="A map of settings contains the reserved port variable",
                outcome=ExampleOutcome.MATCH,
                files={
                    "main.tf": 'locals {\n  environment = {\n    LOG_LEVEL = "info"\n    PORT      = "8080"\n  }\n}\n\n'
                    f"{SERVICE_EXAMPLE_START}\n"
                    '      dynamic "env" {\n        for_each = local.environment\n        content {\n'
                    "          name  = env.key\n          value = env.value\n        }\n      }\n    }\n  }\n}\n"
                },
                focus_path="main.tf",
                expected_count=1,
                public=True,
                scenario="env-map",
            ),
            "application-settings-in-map": RuleExample(
                title="A map of settings contains only application names",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "main.tf": 'locals {\n  environment = {\n    LOG_LEVEL = "info"\n    APP_PORT  = "8080"\n  }\n}\n\n'
                    f"{SERVICE_EXAMPLE_START}\n"
                    '      dynamic "env" {\n        for_each = local.environment\n        content {\n'
                    "          name  = env.key\n          value = env.value\n        }\n      }\n    }\n  }\n}\n"
                },
                focus_path="main.tf",
                expected_count=0,
                public=True,
                scenario="env-map",
            ),
            "ingress-port-beside-sidecar": RuleExample(
                title="The container that receives the requests sets the reserved port variable",
                outcome=ExampleOutcome.MATCH,
                files={
                    "main.tf": f"{SERVICE_EXAMPLE_START}"
                    "      ports {\n        container_port = 8080\n      }\n\n"
                    '      env {\n        name  = "PORT"\n        value = "8080"\n      }\n    }\n\n'
                    "    containers {\n      image = var.sidecar_image\n    }\n  }\n}\n"
                },
                focus_path="main.tf",
                expected_count=1,
                public=True,
                scenario="sidecar",
            ),
            "sidecar-port": RuleExample(
                title="A sidecar listens on its own port",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "main.tf": f"{SERVICE_EXAMPLE_START}"
                    "      ports {\n        container_port = 8080\n      }\n    }\n\n"
                    "    containers {\n      image = var.sidecar_image\n\n"
                    '      env {\n        name  = "PORT"\n        value = "8081"\n      }\n    }\n  }\n}\n'
                },
                focus_path="main.tf",
                expected_count=0,
                public=True,
                scenario="sidecar",
            ),
            "application-setting": RuleExample(
                title="A service sets an application-specific name",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "main.tf": f"{SERVICE_EXAMPLE_START}\n"
                    '      env {\n        name  = "APP_PORT"\n        value = "8080"\n      }\n    }\n  }\n}\n'
                },
                focus_path="main.tf",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    def __init__(self, *, session: TerraformSession = _EMPTY_SESSION) -> None:
        self.session = session

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        if path.suffix.lower() != ".tf" or ("env" not in source):
            return []
        try:
            top = balanced_blocks(source)
        except ValueError:
            return []
        local_values = local_collections(self.session.blocks(path) or top)
        findings: list[Diagnostic] = []
        for resource in top:
            if resource.type != "resource" or not resource.labels or resource.labels[0] not in _RESERVED_BY_RESOURCE:
                continue
            kind = resource.labels[0]
            sidecar_ports = frozenset(_sidecar_ports(resource, local_values))
            findings.extend(
                Diagnostic(
                    path,
                    entry.line,
                    entry.col,
                    self.code,
                    f"Environment variable {entry.name} is reserved by the platform and makes the deploy fail; "
                    "remove it and read the value the platform provides",
                )
                for entry in chain(_env_names(resource), _map_names(resource, local_values))
                if _is_reserved(kind, entry.name) and entry not in sidecar_ports
            )
        return findings


def _is_reserved(kind: str, name: str) -> bool:
    prefix = _RESERVED_PREFIX_BY_RESOURCE.get(kind)
    return name in _RESERVED_BY_RESOURCE.get(kind, frozenset()) or (prefix is not None and name.startswith(prefix))


def _sidecar_ports(resource: Block, local_values: Mapping[str, str]) -> Iterator[_EnvName]:
    for sidecar in _sidecars(resource):
        for entry in chain(_env_names(sidecar), _map_names(sidecar, local_values)):
            if entry.name == "PORT":
                yield entry


def _sidecars(block: Block) -> Iterator[Block]:
    has_several_containers = _count_writers(block, "containers") > 1
    for child in block.blocks:
        if child.type == "containers" and has_several_containers and _count_writers(child, "ports") == 0:
            yield child
        elif child.type == "dynamic" and child.labels == ("containers",):
            yield from (content for content in child.blocks if content.child("ports") is None)
        yield from _sidecars(child)


def _count_writers(block: Block, name: str) -> int:
    return sum(child.type == name or (child.type == "dynamic" and child.labels == (name,)) for child in block.blocks)


def _env_names(block: Block) -> Iterator[_EnvName]:
    for child in block.blocks:
        if child.type == "env" or (child.type == "dynamic" and child.labels == ("env",)):
            attribute = _name_attribute(child)
            if attribute is not None and (name := literal_string(attribute.value.strip())) is not None:
                yield _EnvName(name, attribute.line, attribute.col)
        yield from _env_names(child)


def _map_names(block: Block, local_values: Mapping[str, str]) -> Iterator[_EnvName]:
    for entries in (*(loop.entries for loop in env_loops(block)), *_env_attributes(block)):
        members = env_map_members(tokens(entries.value), local_values)
        merged = {member.name: member.value for member in members}
        yield from (_EnvName(name, entries.line, entries.col) for name, value in merged.items() if value != ("null",))


def _env_attributes(block: Block) -> Iterator[Attribute]:
    attribute = block.attribute(_ENV_MAP_ATTRIBUTE)
    if attribute is not None:
        yield attribute
    for child in block.blocks:
        if child.type != "build_config":
            yield from _env_attributes(child)


def _name_attribute(env: Block) -> Attribute | None:
    if env.type == "env":
        return env.attribute("name")
    content = env.child("content")
    return content.attribute("name") if content is not None else None
