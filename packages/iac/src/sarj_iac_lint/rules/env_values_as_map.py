from dataclasses import dataclass
import re
from typing import TYPE_CHECKING, final, override

from sarj_rule_contracts import TextEdit

from sarj_iac_lint._hcl import blocks, literal_string, physical_lines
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
    from collections.abc import Iterator, Mapping, Sequence
    from pathlib import Path

    from sarj_iac_lint._hcl import Block


_CLOUD_RUN = frozenset(
    {
        "google_cloud_run_service",
        "google_cloud_run_v2_service",
        "google_cloud_run_v2_job",
        "google_cloud_run_v2_worker_pool",
    }
)
_MIN_BLOCKS = 5
_FIXABLE_BLOCK = re.compile(r'\s*env \{\s*\n\s*name\s*=\s*"([A-Za-z_]\w*)"\s*\n\s*value\s*=\s*(\S.*?)\s*\n\s*\}\s*')


@dataclass(frozen=True, slots=True)
class _RepeatedEnv:
    first: Block
    blocks: tuple[Block, ...]


def _container(settings: str) -> dict[str, str]:
    return {
        "main.tf": 'resource "google_cloud_run_v2_service" "api" {\n  template {\n    containers {\n'
        f"      image = var.image\n\n{settings}    }}\n  }}\n}}\n"
    }


def _env_blocks(settings: Mapping[str, str]) -> str:
    return "".join(
        f'      env {{\n        name  = "{name}"\n        value = {value}\n      }}\n'
        for name, value in settings.items()
    )


_SETTINGS = {
    "LOG_LEVEL": '"info"',
    "BUCKET": "var.bucket",
    "REGION": "var.region",
    "PROJECT": "var.project",
    "WORKERS": "tostring(var.workers)",
}


@final
class EnvValuesAsMap(Rule):
    id = "env-values-as-map"
    code = "SARJ265"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.WARNING,
        summary="List a Cloud Run container's plain environment values in one map.",
        rationale=(
            "Five or more env blocks that hold only a name and a value spend four lines on each setting, so a reader "
            "scrolls to learn what a container is configured with. A map shows one setting per line. The provider "
            "stores env as a set, so the plan does not change."
        ),
        remediation=(
            'Move the names and values into a map and create the blocks with one `dynamic "env"` whose content is '
            "`name = env.key` and `value = env.value`. Keep values read from Secret Manager in a map of their own."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.SAFE,
        limitations=(
            "Only Cloud Run resources in .tf files are checked. Kubernetes keeps env as a list, where sorting restarts pods.",
            f"A container is reported once, from {_MIN_BLOCKS} env blocks with a literal name and a plain value.",
            "Blocks with value_source, a computed name or a for_each of their own are not counted.",
            (
                "The fix writes the map into for_each. It leaves a container alone when a value spans lines, a comment or "
                "another block stands between the env blocks, or a name repeats or is not an identifier."
            ),
        ),
        examples={
            "five-env-blocks": RuleExample(
                title="Twenty lines for five settings",
                outcome=ExampleOutcome.MATCH,
                files=_container(_env_blocks(_SETTINGS)),
                fixed_files=_container(
                    '      dynamic "env" {\n        for_each = {\n'
                    '          LOG_LEVEL = "info"\n          BUCKET    = var.bucket\n          REGION    = var.region\n'
                    "          PROJECT   = var.project\n          WORKERS   = tostring(var.workers)\n        }\n"
                    "        content {\n          name  = env.key\n          value = env.value\n        }\n      }\n"
                ),
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "one-env-block": RuleExample(
                title="A single setting needs no map",
                outcome=ExampleOutcome.NO_MATCH,
                files=_container(_env_blocks({"LOG_LEVEL": '"info"'})),
                focus_path="main.tf",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        if path.suffix.lower() != ".tf":
            return []
        return [
            Diagnostic(
                path,
                found.first.line,
                found.first.col,
                self.code,
                f'{len(found.blocks)} env blocks hold only a name and a value; list them in one map and loop with dynamic "env"',
                severity=DefaultLevel.WARNING,
            )
            for found in _repeated_envs(source)
        ]


def _repeated_envs(source: str) -> Iterator[_RepeatedEnv]:
    if source.count("env") < _MIN_BLOCKS:
        return
    for resource in blocks(source):
        if resource.type == "resource" and resource.labels and resource.labels[0] in _CLOUD_RUN:
            yield from _repeated_in(resource)


def _repeated_in(block: Block) -> Iterator[_RepeatedEnv]:
    match tuple(filter(_is_plain_env, block.blocks)):
        case (first, *_) as found if len(found) >= _MIN_BLOCKS:
            yield _RepeatedEnv(first, found)
        case _:
            pass
    for child in block.blocks:
        yield from _repeated_in(child)


def _is_plain_env(block: Block) -> bool:
    name = block.attribute("name")
    return (
        block.type == "env"
        and not block.blocks
        and block.attribute("value") is not None
        and name is not None
        and literal_string(name.value.strip()) is not None
    )


def env_map_edits(source: str, diagnostics: Sequence[Diagnostic]) -> list[TextEdit]:
    allowed = {(diagnostic.line, diagnostic.col) for diagnostic in diagnostics}
    lines = physical_lines(source, keepends=True)
    return [
        edit
        for found in _repeated_envs(source)
        if (found.first.line, found.first.col) in allowed and (edit := _map_edit(lines, found)) is not None
    ]


def _map_edit(lines: Sequence[str], found: _RepeatedEnv) -> TextEdit | None:
    settings: dict[str, str] = {}
    end = found.first.line - 1
    for env in found.blocks:
        match = _FIXABLE_BLOCK.fullmatch("".join(lines[env.line - 1 : env.end_line]))
        value = env.attribute("value")
        if (
            match is None
            or value is None
            or match[2] != value.value.strip()
            or match[1] in settings
            or "".join(lines[end : env.line - 1]).strip()
        ):
            return None
        settings[match[1]] = match[2]
        end = env.end_line
    opening = lines[found.first.line - 1]
    indent = opening[: found.first.col - 1]
    newline = "\r\n" if opening.endswith("\r\n") else "\n"
    width = max(map(len, settings), default=0)
    body = (
        'dynamic "env" {',
        "  for_each = {",
        *(f"    {name:<{width}} = {value}" for name, value in settings.items()),
        "  }",
        "  content {",
        "    name  = env.key",
        "    value = env.value",
        "  }",
        "}",
    )
    start = sum(map(len, lines[: found.first.line - 1]))
    return TextEdit(start, sum(map(len, lines[:end])), "".join(f"{indent}{line}{newline}" for line in body))
