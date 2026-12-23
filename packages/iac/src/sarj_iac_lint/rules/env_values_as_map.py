from dataclasses import dataclass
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
    from collections.abc import Iterator, Mapping
    from pathlib import Path

    from sarj_iac_lint._hcl import Block


_SETTING_BLOCKS: Final[Mapping[str, str]] = {
    "google_cloud_run_service": "env",
    "google_cloud_run_v2_service": "env",
    "google_cloud_run_v2_job": "env",
    "google_cloud_run_v2_worker_pool": "env",
    "google_sql_database_instance": "database_flags",
}
_MIN_BLOCKS = 5


@dataclass(frozen=True, slots=True)
class _RepeatedSetting:
    first: Block
    blocks: tuple[Block, ...]


def _container(settings: str) -> dict[str, str]:
    return {
        "main.tf": 'resource "google_cloud_run_v2_service" "api" {\n  template {\n    containers {\n'
        f"      image = var.image\n\n{settings}    }}\n  }}\n}}\n"
    }


def _database(flags: Mapping[str, str]) -> dict[str, str]:
    settings = "".join(
        f'    database_flags {{\n      name  = "{name}"\n      value = "{value}"\n    }}\n'
        for name, value in flags.items()
    )
    return {
        "main.tf": 'resource "google_sql_database_instance" "main" {\n  settings {\n    tier = var.tier\n\n'
        f"{settings}  }}\n}}\n"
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
_FLAGS = {
    "log_connections": "on",
    "log_disconnections": "on",
    "log_lock_waits": "on",
    "log_statement": "ddl",
    "log_temp_files": "0",
}


@final
class EnvValuesAsMap(Rule):
    id = "env-values-as-map"
    code = "SARJ265"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.WARNING,
        summary="List a Cloud Run container's plain environment values, or a Cloud SQL instance's flags, in one map.",
        rationale=(
            "Five or more env or database_flags blocks that hold only a name and a value spend four lines on each "
            "setting, so a reader scrolls to learn what is configured. A map shows one setting per line. "
            "Both are sets, database_flags from google provider 5 on and env from 6 on, so the plan does not change."
        ),
        remediation=(
            'Move the names and values into a map and create the blocks with one `dynamic "env"` whose content is '
            "`name = env.key` and `value = env.value`. Do the same for database_flags. "
            "Keep values read from Secret Manager in a map of their own."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Only Cloud Run and Cloud SQL resources in .tf files are checked. Kubernetes keeps env as a list, where sorting restarts pods.",
            f"A container or instance is reported once, from {_MIN_BLOCKS} blocks with a literal name and a plain value.",
            "Blocks with value_source, a computed name or a for_each of their own are not counted.",
            (
                "In google provider 5 the v2 service and job keep env as a list. There a map reorders the blocks once, which "
                "plans an update and a new revision."
            ),
            "In google provider 4 database_flags is a list, so a map can plan an update of the database.",
        ),
        examples={
            "five-env-blocks": RuleExample(
                title="Twenty lines for five settings",
                outcome=ExampleOutcome.MATCH,
                files=_container(_env_blocks(_SETTINGS)),
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "five-database-flags": RuleExample(
                title="Twenty lines for five database flags",
                outcome=ExampleOutcome.MATCH,
                files=_database(_FLAGS),
                focus_path="main.tf",
                expected_count=1,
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
                f"{len(found.blocks)} {found.first.type} blocks hold only a name and a value; "
                f'list them in one map and loop with dynamic "{found.first.type}"',
                severity=DefaultLevel.WARNING,
            )
            for found in _repeated_settings(source)
        ]


def _repeated_settings(source: str) -> Iterator[_RepeatedSetting]:
    if max(source.count("env"), source.count("database_flags")) < _MIN_BLOCKS:
        return
    for resource in blocks(source):
        if resource.type == "resource" and resource.labels:
            setting = _SETTING_BLOCKS.get(resource.labels[0])
            if setting is not None:
                yield from _repeated_in(resource, setting)


def _repeated_in(block: Block, setting: str) -> Iterator[_RepeatedSetting]:
    match tuple(child for child in block.blocks if _is_plain(child, setting)):
        case (first, *_) as found if len(found) >= _MIN_BLOCKS:
            yield _RepeatedSetting(first, found)
        case _:
            pass
    for child in block.blocks:
        yield from _repeated_in(child, setting)


def _is_plain(block: Block, setting: str) -> bool:
    name = block.attribute("name")
    return (
        block.type == setting
        and not block.blocks
        and block.attribute("value") is not None
        and name is not None
        and literal_string(name.value.strip()) is not None
    )
