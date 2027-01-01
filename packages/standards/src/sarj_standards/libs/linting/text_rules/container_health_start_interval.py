from dataclasses import dataclass
import math
import re
import shlex
from typing import TYPE_CHECKING, Final, final, override

import yaml
from yaml.nodes import MappingNode, Node, ScalarNode, SequenceNode

from sarj_standards.libs.linting.cloudbuild import compose_documents
from sarj_standards.libs.linting.text_rule_base import Finding, Rule, RuleMeta
from sarj_standards.libs.linting.text_rules._workflow_steps import WorkflowTargetKind, mapping_value, target_kind
from sarj_standards.libs.rules import DefaultLevel, ExpectedOutcome, Language, RuleCategory, RuleExample
from sarj_standards.libs.yaml_boundary import mapping_items, scalar_text, sequence_items


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping
    from pathlib import Path

_CODE = "SARJ357"
_WORKFLOW = ".github/workflows/ci.yml"
_COMPOSE_FILES = (
    "**/compose[._-]*yml",
    "**/compose[._-]*yaml",
    "**/docker-compose[._-]*yml",
    "**/docker-compose[._-]*yaml",
    "**/*.compose.yaml",
    "**/*.compose.yml",
)
_DURATION: Final = re.compile(r"(?:[0-9]+(?:\.[0-9]+)?(?:ms|us|ns|h|m|s))+", re.ASCII)
_DURATION_PART: Final = re.compile(r"(?P<amount>[0-9.]+)(?P<unit>ms|us|ns|h|m|s)", re.ASCII)
_UNIT_SECONDS: Final[Mapping[str, float]] = {"h": 3600.0, "m": 60.0, "s": 1.0, "ms": 1e-3, "us": 1e-6, "ns": 1e-9}
_DEFAULT_INTERVAL = 30.0
_SLOW_FIRST_CHECK = 5.0
_SERVICE = (
    "on: push\njobs:\n  test:\n    runs-on: ubuntu-24.04\n    timeout-minutes: 15\n    services:\n"
    "      postgres:\n        image: postgres:18\n        options: >-\n"
    '          --health-cmd "pg_isready -h 127.0.0.1"\n          --health-interval 10s\n{start}'
    "    steps:\n      - run: make test\n"
)


@dataclass(frozen=True, slots=True, kw_only=True)
class _HealthCheck:
    line: int
    interval: float
    start_period: float
    start_interval: float
    awaited: bool


@final
class ContainerHealthStartInterval(Rule):
    id = "container-health-start-interval"
    documentation = RuleMeta(
        code=_CODE,
        default_level=DefaultLevel.WARNING,
        summary="Check a starting container every second when a job or another service waits for its health.",
        rationale=(
            "Docker waits one full interval before the first health check. With an interval of 10 seconds, a database "
            "that is ready after one second holds up the job for ten. During a start period Docker uses the start "
            "interval instead, which is 5 seconds unless it is set, even when the interval is 1 second. Without a "
            "start period Docker ignores the start interval."
        ),
        remediation=(
            "Set both: --health-start-period 30s --health-start-interval 1s in the options of a workflow service, or "
            "start_period and start_interval in a Compose healthcheck. Keep the normal interval. Choose a start "
            "period longer than the service needs to start. Check Postgres over TCP (pg_isready -h 127.0.0.1), because "
            "its image first runs a temporary server that answers only on the Unix socket. "
            "Docker Engine 25 or newer is required."
        ),
        category=RuleCategory.PERFORMANCE,
        languages=frozenset({Language.CONFIG}),
        file_patterns=(".github/workflows/*.yml", ".github/workflows/*.yaml", *_COMPOSE_FILES),
        references=(
            "https://docs.docker.com/reference/dockerfile/#healthcheck",
            "https://github.com/moby/moby/blob/master/daemon/health.go",
            "https://docs.docker.com/reference/compose-file/services/#healthcheck",
        ),
        examples={
            "slow-first-check": RuleExample(
                title="The job waits ten seconds for a database that is ready after one",
                outcome=ExpectedOutcome.MATCH,
                files={_WORKFLOW: _SERVICE.format(start="")},
                focus_path=_WORKFLOW,
                expected_count=1,
                public=True,
            ),
            "fast-first-check": RuleExample(
                title="Docker checks every second while the database starts",
                outcome=ExpectedOutcome.NO_MATCH,
                files={
                    _WORKFLOW: _SERVICE.format(
                        start="          --health-start-period 30s\n          --health-start-interval 1s\n"
                    )
                },
                focus_path=_WORKFLOW,
                expected_count=0,
                public=True,
            ),
        },
        limitations=(
            (
                "In workflows, reports jobs.*.services whose options set --health-cmd and give no start period, when "
                "the first check comes after more than 5 seconds. The GitHub runner asks Docker for the status after "
                "about 2, 6 and 14 seconds, so a shorter wait often saves nothing. Jobs that can run on Blacksmith "
                "are skipped, because that runner does not wait for Docker's schedule."
            ),
            (
                "In Compose files, reports a first check after 5 seconds or more if another service in the file "
                "awaits the container with condition: service_healthy. A wait by docker compose up --wait or by a "
                "script is not seen, so other services are reported only when their interval is shorter than the 5 "
                "seconds that Docker uses during their start period."
            ),
            (
                "A start interval that is set together with a start period is accepted at any length. Options with "
                "expressions, interpolated durations, merged healthchecks, services that extend another and health "
                "checks defined in the image are skipped. Overrides in other files are not resolved."
            ),
        ),
    )

    @override
    def check(self, path: Path, source: str) -> list[Finding]:
        if target_kind(path) is WorkflowTargetKind.WORKFLOW:
            needle, health_checks = "--health-cmd", _workflow_health_checks
        elif path.suffix in {".yaml", ".yml"} and any(map(path.full_match, _COMPOSE_FILES)):
            needle, health_checks = "healthcheck", _compose_health_checks
        else:
            return []
        if needle not in source:
            return []
        try:
            documents = compose_documents(source)
        except yaml.YAMLError, ValueError, RecursionError:
            return []
        found = {
            finding.line: finding
            for document in documents
            if isinstance(document, MappingNode)
            for health_check in health_checks(document)
            if (finding := _late_first_check(path, health_check)) is not None
        }
        return list(found.values())


def _late_first_check(path: Path, check: _HealthCheck) -> Finding | None:
    first_check = check.interval or _DEFAULT_INTERVAL
    if check.start_period:
        if check.start_interval or not (check.awaited or first_check < _SLOW_FIRST_CHECK):
            return None
        message = (
            "Docker checks this container only every 5 seconds during its start period; "
            "set the start interval to 1s so that whatever waits for it continues sooner."
        )
    elif first_check < _SLOW_FIRST_CHECK or not check.awaited:
        return None
    elif check.start_interval:
        message = (
            f"Docker ignores the start interval without a start period, so the first check comes after "
            f"{first_check:g} seconds; set a start period too."
        )
    else:
        message = (
            f"Docker first checks this container after {first_check:g} seconds; "
            "set a start period and a start interval of 1s so that whatever waits for it continues sooner."
        )
    return Finding(path, check.line, _CODE, message)


def _workflow_health_checks(root: MappingNode) -> Iterator[_HealthCheck]:
    for job in _mappings(mapping_value(root, "jobs")).values():
        if _runs_on_blacksmith(job):
            continue
        for service in _mappings(mapping_value(job, "services")).values():
            for key, value in mapping_items(service):
                if scalar_text(key) == "options":
                    yield from _runner_health_check(key, _docker_options(_text(value)))


def _runner_health_check(key: Node, options: Mapping[str, str]) -> Iterator[_HealthCheck]:
    if "health-cmd" not in options:
        return
    for check in _health_check(key, options, prefix="health-", separator="-", awaited=True):
        if not check.start_period and (check.interval or _DEFAULT_INTERVAL) > _SLOW_FIRST_CHECK:
            yield check


def _runs_on_blacksmith(job: MappingNode) -> bool:
    runs_on_texts = list(_scalar_texts(mapping_value(job, "runs-on")))
    if any("blacksmith-" in text for text in runs_on_texts):
        return True
    return any("${{" in text for text in runs_on_texts) and any(
        "blacksmith-" in text for text in _scalar_texts(mapping_value(job, "strategy"))
    )


def _scalar_texts(root: Node | None) -> Iterator[str]:
    pending: list[Node | None] = [root]
    while pending:
        match pending.pop():
            case MappingNode() as node:
                pending.extend(value for _, value in mapping_items(node))
            case SequenceNode() as node:
                pending.extend(sequence_items(node))
            case ScalarNode() as node:
                yield scalar_text(node)
            case _:
                pass


def _docker_options(text: str) -> dict[str, str]:
    if "${{" in text:
        return {}
    try:
        words = shlex.split(text)
    except ValueError:
        return {}
    options: dict[str, str] = {}
    for index, word in enumerate(words):
        if word.startswith("--health-"):
            name, separator, value = word.removeprefix("--").partition("=")
            options[name] = value if separator else "".join(words[index + 1 : index + 2])
    return options


def _compose_health_checks(root: MappingNode) -> Iterator[_HealthCheck]:
    services = _mappings(mapping_value(root, "services"))
    awaited = {name for service in services.values() for name in _awaited_services(service)}
    for name, service in services.items():
        check = mapping_value(service, "healthcheck")
        if not isinstance(check, MappingNode) or mapping_value(service, "extends") is not None:
            continue
        settings = {scalar_text(field): _text(setting) for field, setting in mapping_items(check)}
        if "test" in settings and "<<" not in settings and not _disabled(check):
            [key] = [key for key, value in mapping_items(service) if value is check]
            yield from _health_check(key, settings, prefix="", separator="_", awaited=name in awaited)


def _disabled(check: MappingNode) -> bool:
    test = mapping_value(check, "test")
    first = next(iter(sequence_items(test)), None) if isinstance(test, SequenceNode) else test
    first_text = _text(first)
    return not first_text or first_text == "NONE" or _text(mapping_value(check, "disable")).lower() == "true"


def _awaited_services(service: MappingNode) -> list[str]:
    return [
        name
        for name, dependency in _mappings(mapping_value(service, "depends_on")).items()
        if _text(mapping_value(dependency, "condition")) == "service_healthy"
    ]


def _health_check(
    key: Node, settings: Mapping[str, str], *, prefix: str, separator: str, awaited: bool
) -> Iterator[_HealthCheck]:
    interval = _seconds(settings.get(f"{prefix}interval", "0"))
    start_period = _seconds(settings.get(f"{prefix}start{separator}period", "0"))
    start_interval = _seconds(settings.get(f"{prefix}start{separator}interval", "0"))
    if interval is not None and start_period is not None and start_interval is not None:
        yield _HealthCheck(
            line=key.start_mark.line + 1,
            interval=interval,
            start_period=start_period,
            start_interval=start_interval,
            awaited=awaited,
        )


def _seconds(text: str) -> float | None:
    if text == "0":
        return 0.0
    if not _DURATION.fullmatch(text):
        return None
    total = sum(float(part["amount"]) * _UNIT_SECONDS[part["unit"]] for part in _DURATION_PART.finditer(text))
    return total if math.isfinite(total) else None


def _mappings(node: Node | None) -> dict[str, MappingNode]:
    if not isinstance(node, MappingNode):
        return {}
    return {scalar_text(key): value for key, value in mapping_items(node) if isinstance(value, MappingNode)}


def _text(node: Node | None) -> str:
    return scalar_text(node).strip() if isinstance(node, ScalarNode) else ""
