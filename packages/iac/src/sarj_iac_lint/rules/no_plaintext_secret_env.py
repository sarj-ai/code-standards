from __future__ import annotations

from itertools import accumulate, chain
import re
from typing import TYPE_CHECKING, Final, final, override

from sarj_iac_lint._hcl import (
    call_arguments,
    conditional_branches,
    literal_string,
    object_members,
    strip_outer_parentheses,
    template_expressions,
    tokens,
)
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
from sarj_iac_lint.rules._literal_policy import balanced_blocks, local_collections


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence
    from pathlib import Path

    from sarj_iac_lint._hcl import Attribute, Block
    from sarj_iac_lint.terraform import TerraformSession


_NON_SECRET_LITERAL = re.compile(r"true|false", re.IGNORECASE)
_SECRET_NAME_REFERENCE = re.compile(r"google_secret_manager_secret\.\w+\.(?:secret_id|name|id)\b")
_SECRET_NAME = re.compile(r"^(?:[A-Z0-9]+_)*(?:SECRET|TOKEN|PASSWORD|API_KEY|PRIVATE_KEY)$")
_MAX_METADATA_DEPTH = 32
_COMPUTE_INSTANCES = frozenset({"google_compute_instance", "google_compute_instance_template"})


_SCENARIOS: Final[Mapping[str, str]] = {
    "metadata-does-not-exempt-secret": "metadata-composition",
    "plain-api-key-in-map": "env-map",
    "public-metadata-composition": "metadata-composition",
    "secret-references-in-map": "env-map",
    "plain-vm-metadata-password": "vm-metadata",
    "vm-metadata-secret-id": "vm-metadata",
}


@final
class NoPlaintextSecretEnv(Rule):
    id = "no-plaintext-secret-env"
    code = "SARJ214"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.ERROR,
        summary=(
            "A secret-named container environment variable or VM metadata key should come from a secret reference, "
            "not a plain value."
        ),
        rationale=(
            "A plain `value` copies the secret into Terraform state, the plan output and the service revision, where "
            "anyone who can read them sees it, and rotating it needs a redeploy."
        ),
        remediation=(
            "Store the secret in Secret Manager and reference it with `value_source { secret_key_ref { ... } }` or "
            "`value_from { secret_key_ref { ... } }`; for VM metadata, pass the secret id and read the secret at boot."
        ),
        category=RuleCategory.SECURITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            'Only `env` blocks inside Terraform resources, `dynamic "env"` blocks that copy the keys and values of a map in the same module (through locals, `merge`, `tomap`, conditionals and `for` expressions that copy each key and value, whose condition, if any, tests neither of them except for a null or empty value; a map built by any other `for` expression or with computed keys is not followed, and a plain value that a later `merge` argument overrides is still reported), and literal `metadata` objects (directly or as `merge` arguments) of compute instances and instance templates in .tf files are checked; metadata keys match the environment name pattern after upper-casing and replacing `-` with `_`; a metadata value that is a bare variable is reported only when that variable is declared `sensitive`, because such variables usually carry a secret id.',
            (
                "Other literal names are reported only when the value directly consumes a same-module variable declared "
                "`sensitive = true` (bare reference, template interpolation, `urlencode`/`format` argument or conditional "
                "branch); secrets reached through locals, module outputs or other functions are not recognized."
            ),
            "Empty literal values are not reported.",
            "Public Secret Manager names, homogeneous metadata branches, metadata-only templates and format calls are allowed; a metadata reference does not exempt other dynamic values in the same expression.",
        ),
        examples={
            example_id: RuleExample(
                title=title,
                outcome=outcome,
                files={"main.tf": source},
                focus_path="main.tf",
                expected_count=count,
                public=True,
                scenario=_SCENARIOS.get(example_id, "primary"),
            )
            for example_id, title, outcome, source, count in (
                (
                    "plain-api-key",
                    "An API key is injected as a plain value",
                    ExampleOutcome.MATCH,
                    (
                        'resource "google_cloud_run_v2_service" "api" {\n  template {\n    containers {\n'
                        '      env {\n        name  = "API_KEY"\n        value = var.api_key\n      }\n    }\n  }\n}\n'
                    ),
                    1,
                ),
                (
                    "plain-api-key-in-map",
                    "An API key is injected from a map of plain values",
                    ExampleOutcome.MATCH,
                    (
                        'locals {\n  environment = {\n    LOG_LEVEL = "info"\n    API_KEY   = var.api_key\n  }\n}\n'
                        'resource "google_cloud_run_v2_service" "api" {\n  template {\n    containers {\n'
                        '      dynamic "env" {\n        for_each = local.environment\n        content {\n'
                        "          name  = env.key\n          value = env.value\n        }\n      }\n    }\n  }\n}\n"
                    ),
                    1,
                ),
                (
                    "secret-references-in-map",
                    "A map names the secrets that the container reads",
                    ExampleOutcome.NO_MATCH,
                    (
                        "locals {\n  secret_environment = {\n    API_KEY = google_secret_manager_secret.api_key.secret_id\n  }\n}\n"
                        'resource "google_cloud_run_v2_service" "api" {\n  template {\n    containers {\n'
                        '      dynamic "env" {\n        for_each = local.secret_environment\n        content {\n'
                        "          name = env.key\n          value_source {\n            secret_key_ref {\n"
                        '              secret  = env.value\n              version = "latest"\n            }\n'
                        "          }\n        }\n      }\n    }\n  }\n}\n"
                    ),
                    0,
                ),
                (
                    "secret-reference",
                    "An API key is read from Secret Manager",
                    ExampleOutcome.NO_MATCH,
                    (
                        'resource "google_cloud_run_v2_service" "api" {\n  template {\n    containers {\n'
                        '      env {\n        name = "API_KEY"\n        value_source {\n          secret_key_ref {\n'
                        "            secret  = google_secret_manager_secret.api_key.secret_id\n"
                        '            version = "latest"\n          }\n        }\n      }\n    }\n  }\n}\n'
                    ),
                    0,
                ),
                (
                    "metadata-does-not-exempt-secret",
                    "A public secret name does not hide a secret value",
                    ExampleOutcome.MATCH,
                    (
                        'resource "google_cloud_run_v2_service" "api" {\n  template {\n    containers {\n'
                        '      env {\n        name = "API_KEY"\n'
                        '        value = format("%s/%s", google_secret_manager_secret.api.name, var.api_key)\n'
                        "      }\n    }\n  }\n}\n"
                    ),
                    1,
                ),
                (
                    "plain-vm-metadata-password",
                    "A VM metadata key carries a password",
                    ExampleOutcome.MATCH,
                    (
                        'variable "grafana_admin_password" {\n  sensitive = true\n}\n'
                        'resource "google_compute_instance" "vm" {\n  metadata = {\n'
                        '    enable-oslogin         = "TRUE"\n'
                        "    grafana-admin-password = var.grafana_admin_password\n  }\n}\n"
                    ),
                    1,
                ),
                (
                    "vm-metadata-secret-id",
                    "A VM metadata key names the secret to read at boot",
                    ExampleOutcome.NO_MATCH,
                    (
                        'resource "google_compute_instance" "vm" {\n  metadata = {\n'
                        "    grafana-admin-password-secret-id = google_secret_manager_secret.grafana.secret_id\n"
                        "  }\n}\n"
                    ),
                    0,
                ),
                (
                    "public-metadata-composition",
                    "A composed secret name contains only public metadata",
                    ExampleOutcome.NO_MATCH,
                    (
                        'resource "google_cloud_run_v2_service" "api" {\n  template {\n    containers {\n'
                        '      env {\n        name = "API_KEY"\n'
                        '        value = format("projects/%s", google_secret_manager_secret.api.name)\n'
                        "      }\n    }\n  }\n}\n"
                    ),
                    0,
                ),
            )
        },
    )
    description = documentation.summary

    def __init__(
        self,
        *,
        session: TerraformSession | None = None,  # sarj-noqa: SARJ468 -- Registry requires no-argument factories.
    ) -> None:
        self.session = session

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        if path.suffix.lower() != ".tf" or ("env" not in source and "metadata" not in source):
            return []
        try:
            top = balanced_blocks(source)
        except ValueError:
            return []
        module = self.session.blocks(path) if self.session is not None else top
        sensitive_names = frozenset(
            block.labels[0]
            for block in module
            if block.type == "variable"
            and len(block.labels) == 1
            and (sensitive := block.attribute("sensitive")) is not None
            and sensitive.value.strip() == "true"
        )
        findings: list[Diagnostic] = []
        for env in chain.from_iterable(_env_blocks(resource) for resource in top if resource.type == "resource"):
            name_attribute = env.attribute("name")
            value_attribute = env.attribute("value")
            if name_attribute is None or value_attribute is None:
                continue
            name = literal_string(name_attribute.value.strip())
            if name is None or not _is_plaintext_secret(name, value_attribute.value, sensitive_names):
                continue
            findings.append(
                Diagnostic(
                    path,
                    value_attribute.line,
                    value_attribute.col,
                    self.code,
                    f"Environment variable {name} receives a plain value; reference a Secret Manager secret "
                    "with value_source or value_from instead",
                    severity=DefaultLevel.ERROR,
                )
            )
        findings.extend(self._env_map_findings(path, top, local_collections(module), sensitive_names))
        findings.extend(self._metadata_findings(path, top, sensitive_names))
        return findings

    def _env_map_findings(
        self,
        path: Path,
        top: tuple[Block, ...],
        local_values: Mapping[str, str],
        sensitive_names: frozenset[str],
    ) -> list[Diagnostic]:
        return [
            Diagnostic(
                path,
                loop.line,
                loop.col,
                self.code,
                f"Environment variable {name} receives a plain value from this map; reference a Secret Manager secret "
                "with value_source or value_from instead",
                severity=DefaultLevel.ERROR,
            )
            for resource in top
            if resource.type == "resource"
            for loop in _env_maps(resource)
            for name in dict.fromkeys(_plaintext_members(tokens(loop.value), local_values, sensitive_names, set()))
        ]

    def _metadata_findings(
        self, path: Path, top: tuple[Block, ...], sensitive_names: frozenset[str]
    ) -> list[Diagnostic]:
        return [
            Diagnostic(
                path,
                metadata.line,
                metadata.col,
                self.code,
                f"Instance metadata key {key} receives a plain value; store it in Secret Manager and pass "
                "the secret id instead",
                severity=DefaultLevel.ERROR,
            )
            for resource in top
            if resource.type == "resource"
            and resource.labels[:1]
            and resource.labels[0] in _COMPUTE_INSTANCES
            and (metadata := resource.attribute("metadata")) is not None
            for key, value in _metadata_members(tokens(metadata.value)).items()
            if _is_metadata_secret(key, "\n".join(value), sensitive_names)
        ]


def _metadata_members(parts: tuple[str, ...]) -> dict[str, tuple[str, ...]]:
    parts = strip_outer_parentheses(parts)
    if parts[:1] == ("merge",) and (arguments := call_arguments(parts)) is not None:
        return {
            key: value
            for argument in arguments
            for key, value in (object_members(strip_outer_parentheses(argument)) or {}).items()
        }
    return object_members(parts) or {}


def _env_blocks(block: Block) -> Iterator[Block]:
    for child in block.blocks:
        if child.type == "env":
            yield child
        yield from _env_blocks(child)


def _env_maps(block: Block) -> Iterator[Attribute]:
    for child in block.blocks:
        if child.type == "dynamic" and child.labels == ("env",):
            iterator = child.attribute("iterator")
            item = iterator.value.strip() if iterator is not None else "env"
            content = child.child("content")
            loop = child.attribute("for_each")
            name = content.attribute("name") if content is not None else None
            value = content.attribute("value") if content is not None else None
            if (
                loop is not None
                and name is not None
                and value is not None
                and (name.value.strip(), value.value.strip()) == (f"{item}.key", f"{item}.value")
            ):
                yield loop
        yield from _env_maps(child)


def _plaintext_members(
    parts: tuple[str, ...], local_values: Mapping[str, str], sensitive_names: frozenset[str], visited: set[str]
) -> Iterator[str]:
    parts = strip_outer_parentheses(parts)
    if len(parts) == 1 and parts[0].startswith("local."):
        name = parts[0].removeprefix("local.")
        if name in visited:
            return
        visited.add(name)
        sources = (tokens(local_values.get(name, "")),)
    elif parts[:1] in {("merge",), ("tomap",)} and (arguments := call_arguments(parts)) is not None:
        sources = arguments
    elif (copied := _copied_map(parts)) is not None:
        sources = (copied,)
    elif branches := conditional_branches(parts):
        sources = branches
    else:
        for name, value in (object_members(parts) or {}).items():
            if _is_plaintext_secret(name, "\n".join(value), sensitive_names):
                yield name
        return
    for source in sources:
        yield from _plaintext_members(source, local_values, sensitive_names, visited)


def _copied_map(parts: tuple[str, ...]) -> tuple[str, ...] | None:
    match parts:
        case ("{", "for", key, ",", value, "in", *rest, "}") if _is_one_group(parts):
            colon = _top_level_colon(rest)
            return tuple(rest[:colon]) if _copies_entry(rest[colon + 1 :], key, value) else None
        case _:
            return None


def _is_one_group(parts: tuple[str, ...]) -> bool:
    depths = accumulate((part in {"(", "[", "{"}) - (part in {")", "]", "}"}) for part in parts)
    return next((index for index, depth in enumerate(depths) if depth == 0), None) == len(parts) - 1


def _top_level_colon(parts: Sequence[str]) -> int:
    depth = 0
    conditionals = 0
    for index, part in enumerate(parts):
        depth += (part in {"(", "[", "{"}) - (part in {")", "]", "}"})
        if depth > 0 or part not in {"?", ":"}:
            continue
        if part == ":" and conditionals == 0:
            return index
        conditionals += 1 if part == "?" else -1
    return len(parts)


def _copies_entry(result: Sequence[str], key: str, value: str) -> bool:
    match result:
        case (name, "=", ">", "tostring", "(", item, ")", *condition):
            pass
        case (name, "=", ">", item, *condition):
            pass
        case _:
            return False
    if (name, item) != (key, value):
        return False
    beyond_empty_values = re.sub(rf'\b{re.escape(value)} != (?:null|"")(?= |$)', "", " ".join(condition))
    return not condition or (
        condition[0] == "if" and re.search(rf"\b(?:{re.escape(key)}|{re.escape(value)})\b", beyond_empty_values) is None
    )


def _is_plaintext_secret(name: str, value: str, sensitive_names: frozenset[str]) -> bool:
    if _SECRET_NAME.fullmatch(name):
        return not _is_inert_value(value)
    return _consumes_sensitive_variable(value, sensitive_names)


def _is_metadata_secret(key: str, value: str, sensitive_names: frozenset[str]) -> bool:
    if _consumes_sensitive_variable(value, sensitive_names):
        return True
    parts = strip_outer_parentheses(tokens(value))
    if len(parts) == 1 and parts[0].startswith("var."):
        return False
    return _is_plaintext_secret(key.upper().replace("-", "_"), value, sensitive_names)


def _consumes_sensitive_variable(raw: str, names: frozenset[str], depth: int = 0) -> bool:
    if depth >= _MAX_METADATA_DEPTH:
        return False
    parts = strip_outer_parentheses(tokens(raw))
    if len(parts) == 1 and parts[0].startswith("var."):
        name = parts[0].removeprefix("var.")
        if "." not in name and name in names:
            return True
    if branches := conditional_branches(parts):
        return any(_consumes_sensitive_variable("\n".join(branch), names, depth + 1) for branch in branches)
    if parts[:1] in {("urlencode",), ("format",)} and (arguments := call_arguments(parts)) is not None:
        return any(_consumes_sensitive_variable("\n".join(argument), names, depth + 1) for argument in arguments)
    if len(parts) == 1 and parts[0].startswith('"'):
        return any(_consumes_sensitive_variable(item, names, depth + 1) for item in template_expressions(parts[0]))
    return False


def _is_inert_value(raw: str, depth: int = 0) -> bool:
    if depth >= _MAX_METADATA_DEPTH:
        return False
    parts = strip_outer_parentheses(tokens(raw))
    expression = "\n".join(parts)
    if expression in {"true", "false", "null"}:
        return True
    value = literal_string(expression)
    if value is not None and (not value or _NON_SECRET_LITERAL.fullmatch(value)):
        return True
    if len(parts) == 1 and _SECRET_NAME_REFERENCE.fullmatch(parts[0]):
        return True
    if branches := conditional_branches(parts):
        return all(_is_inert_value("\n".join(branch), depth + 1) for branch in branches)
    if parts[:1] == ("format",) and (arguments := call_arguments(parts)) is not None:
        return (
            len(arguments) > 1
            and literal_string("\n".join(arguments[0])) is not None
            and all(_is_inert_value("\n".join(argument), depth + 1) for argument in arguments[1:])
        )
    if len(parts) == 1 and parts[0].startswith('"') and "%{" not in parts[0]:
        expressions = template_expressions(parts[0])
        return bool(expressions) and all(_is_inert_value(item, depth + 1) for item in expressions)
    return False
