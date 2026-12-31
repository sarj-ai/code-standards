from collections.abc import Mapping
import re
import tomllib
from typing import TYPE_CHECKING, Final, final, override

from pydantic import BaseModel, ConfigDict, Field, JsonValue

from sarj_standards.libs.json_boundary import parse_jsonc
from sarj_standards.libs.linting.text_rule_base import Finding, Rule, RuleMeta
from sarj_standards.libs.rules import DefaultLevel, ExpectedOutcome, Language, RuleCategory, RuleExample


if TYPE_CHECKING:
    from pathlib import Path


_CONFIG_NAMES: Final = frozenset({"wrangler.jsonc", "wrangler.toml"})
_EXAMPLE_PATH: Final = "wrangler.jsonc"
_DISABLED_LINE: Final = re.compile(r"""^\s*["']?logpush["']?\s*[:=]\s*+(?!true\b)""")
_ENTRYPOINT_LINE: Final = re.compile(r"""^\s*["']?main["']?\s*[:=]""")

_IMPLICIT_CONFIG = (
    "{\n"
    '  "name": "orders-api",\n'
    '  "main": "src/index.ts",\n'
    '  "compatibility_date": "2026-12-01",\n'
    '  "observability": { "enabled": true }\n'
    "}\n"
)
_EXPLICIT_CONFIG = _IMPLICIT_CONFIG.replace(
    '  "observability": { "enabled": true }\n', '  "logpush": true,\n  "observability": { "enabled": true }\n'
)


class _Worker(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")

    main: JsonValue = None
    logpush: JsonValue = None


class _WranglerConfig(_Worker):
    env: Mapping[str, _Worker] = Field(default_factory=dict)
    pages_build_output_dir: JsonValue = None


@final
class WorkerLogpushEnabled(Rule):
    id = "worker-logpush-enabled"
    documentation = RuleMeta(
        code="SARJ341",
        default_level=DefaultLevel.WARNING,
        summary="Set logpush to true for every Cloudflare Worker that runs code.",
        rationale=(
            "Cloudflare exports a Worker's request events through Logpush only when that Worker opts in, and Wrangler "
            "leaves the setting off for a new Worker when the config omits it. Workers Logs keeps events for days, so "
            "requests to a Worker that never opted in cannot be looked up later, and Logpush cannot backfill them."
        ),
        remediation=(
            "Add logpush: true at the top level of the Wrangler config, and remove any environment override that "
            "turns it off. The account also needs a Logpush job for the Workers Trace Events dataset. If that job "
            "exports the Logs or Exceptions fields, check what the Worker writes to the console first."
        ),
        category=RuleCategory.SECURITY,
        languages=frozenset({Language.CONFIG}),
        file_patterns=("**/wrangler.jsonc", "**/wrangler.toml"),
        references=(
            "https://developers.cloudflare.com/workers/observability/logs/logpush/",
            "https://developers.cloudflare.com/workers/wrangler/configuration/#inheritable-keys",
        ),
        examples={
            "implicit-logpush": RuleExample(
                title="A new Worker without logpush exports no request events",
                outcome=ExpectedOutcome.MATCH,
                files={_EXAMPLE_PATH: _IMPLICIT_CONFIG},
                focus_path=_EXAMPLE_PATH,
                expected_count=1,
                public=True,
            ),
            "explicit-logpush": RuleExample(
                title="The Worker opts in to the account's Logpush job",
                outcome=ExpectedOutcome.NO_MATCH,
                files={_EXAMPLE_PATH: _EXPLICIT_CONFIG},
                focus_path=_EXAMPLE_PATH,
                expected_count=0,
                public=True,
            ),
        },
        limitations=(
            (
                "Reads files named exactly wrangler.jsonc or wrangler.toml. wrangler.json, configs with another name "
                "passed through --config, generated configs and Workers defined in Terraform are not checked."
            ),
            (
                "Configs without main (static assets only) and Pages configs are skipped. An entrypoint passed on the "
                "command line is not seen."
            ),
            (
                "Named environments inherit the top-level value. A top-level main is checked even when every environment "
                "sets logpush, because a deploy without --env uses it."
            ),
            (
                "Reports at most once per file. It does not check that a Logpush job exists or that the deployed "
                "Worker matches its config."
            ),
        ),
    )

    @override
    def check(self, path: Path, source: str) -> list[Finding]:
        if path.name not in _CONFIG_NAMES or "main" not in source:
            return []
        config = _parse(path, source)
        if config is None or config.pages_build_output_dir is not None or not _has_unexported_worker(config):
            return []
        return [
            Finding(
                path=path,
                line=_finding_line(source),
                code=self.documentation.code,
                message=(
                    "This Worker runs code but does not set logpush to true, so its request events are not exported; "
                    "add logpush: true at the top level and remove overrides that turn it off."
                ),
            )
        ]


def _parse(path: Path, source: str) -> _WranglerConfig | None:
    try:
        return _WranglerConfig.model_validate(tomllib.loads(source) if path.suffix == ".toml" else parse_jsonc(source))
    except ValueError, RecursionError:
        return None


def _has_unexported_worker(config: _WranglerConfig) -> bool:
    environments = [config.model_copy(update=item.model_dump(exclude_unset=True)) for item in config.env.values()]
    return any(isinstance(worker.main, str) and worker.logpush is not True for worker in [config, *environments])


def _finding_line(source: str) -> int:
    lines = source.splitlines()
    for pattern in (_DISABLED_LINE, _ENTRYPOINT_LINE):
        for number, line in enumerate(lines, start=1):
            if pattern.match(line):
                return number
    return 1
