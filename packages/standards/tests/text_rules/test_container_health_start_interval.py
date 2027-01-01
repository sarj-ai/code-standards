from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_examples

from sarj_standards.libs.linting.text_rules.container_health_start_interval import ContainerHealthStartInterval
from sarj_standards.libs.repository.rule_examples import selected
from sarj_standards.libs.rules import RuleSelector


_WORKFLOW = Path(".github/workflows/test.yml")
_COMPOSE = Path("docker-compose.yml")


@pytest.fixture
def rule() -> ContainerHealthStartInterval:
    return ContainerHealthStartInterval()


def _workflow(options: str) -> str:
    return (
        "on: push\njobs:\n  test:\n    runs-on: ubuntu-24.04\n    services:\n      db:\n        image: postgres:18\n"
        f"        options: >-\n          {options}\n    steps: [{{run: make test}}]\n"
    )


def _compose(healthcheck: str, *, service: str = "", condition: str = "service_healthy") -> str:
    return (
        f"services:\n  db:\n    image: postgres:18\n{service}    healthcheck: {healthcheck}\n"
        f"  api:\n    image: example/api\n    depends_on:\n      db:\n        condition: {condition}\n"
    )


def test_documented_examples() -> None:
    rule = selected(RuleSelector.parse("text:container-health-start-interval"))
    verify_examples(rule.spec.examples, rule.analyze)


@pytest.mark.parametrize(
    ("timing", "message"),
    [
        ("--health-interval 10s", "after 10 seconds"),
        ("--health-interval=6s", "after 6 seconds"),
        ("--health-interval 1m30s", "after 90 seconds"),
        ("", "after 30 seconds"),
        ("--health-interval 0s", "after 30 seconds"),
        ("--health-interval 10s --health-start-interval 1s", "ignores the start interval"),
        ("--health-interval 10s --health-start-period=0s --health-start-interval=1s", "ignores the start interval"),
    ],
)
def test_reports_a_workflow_service_with_a_late_first_check(
    rule: ContainerHealthStartInterval, timing: str, message: str
) -> None:
    [finding] = rule.check(_WORKFLOW, _workflow(f'--health-cmd "pg_isready -U test" {timing}'))

    assert (finding.line, finding.code) == (8, "SARJ357")
    assert message in finding.message


@pytest.mark.parametrize(
    "options",
    [
        '--health-cmd "pg_isready" --health-interval 10s --health-start-period 30s --health-start-interval 1s',
        '--health-cmd="pg_isready" --health-interval=10s --health-start-period=30s --health-start-interval=1s',
        '--health-cmd "pg_isready" --health-interval -10s',
        '--health-cmd "pg_isready" --health-interval 10s --health-start-period 300s --health-start-interval 10s',
        '--health-cmd "pg_isready" --health-interval 5s',
        '--health-cmd "pg_isready" --health-interval 10s --health-start-period 30s',
        '--health-cmd "pg_isready" --health-interval 500ms',
        "--health-interval 10s",
        '--health-cmd "echo --health-interval 10s" --health-interval 2s',
        '--health-cmd "pg_isready" --health-interval ${{ inputs.interval }}',
        '--health-cmd "pg_isready" --health-interval soon',
        '--health-cmd "pg_isready --health-interval 10s',
        "--cpus 2",
    ],
)
def test_accepts_workflow_services_that_start_fast_or_cannot_be_judged(
    rule: ContainerHealthStartInterval, options: str
) -> None:
    assert rule.check(_WORKFLOW, _workflow(options)) == []


@pytest.mark.parametrize(
    ("healthcheck", "message"),
    [
        ("{test: [CMD, pg_isready], interval: 5s}", "after 5 seconds"),
        ("{test: [CMD, pg_isready], interval: 1s, start_period: 60s}", "every 5 seconds during its start period"),
        ("{test: [CMD, pg_isready], interval: 10s, start_period: 60s}", "every 5 seconds during its start period"),
        ("{test: [CMD, pg_isready], interval: 10s, start_interval: 1s}", "ignores the start interval"),
        (
            "{test: [CMD, pg_isready], interval: 10s, start_period: 0s, start_interval: 1s}",
            "ignores the start interval",
        ),
        ("{test: [CMD, pg_isready]}", "after 30 seconds"),
    ],
)
def test_reports_an_awaited_compose_service(rule: ContainerHealthStartInterval, healthcheck: str, message: str) -> None:
    [finding] = rule.check(_COMPOSE, _compose(healthcheck))

    assert (finding.line, finding.code) == (4, "SARJ357")
    assert message in finding.message


@pytest.mark.parametrize(
    "source",
    [
        _compose("{test: [CMD, pg_isready], interval: 5s, start_period: 60s, start_interval: 1s}"),
        _compose("{test: [CMD, pg_isready], interval: 2s}"),
        _compose("{test: [CMD, pg_isready], interval: 5s}", condition="service_started"),
        _compose("{test: [CMD, pg_isready], interval: 5s}", service="    extends: {service: base}\n"),
        _compose("{interval: 5s}"),
        _compose("{test: [CMD, pg_isready], disable: True}"),
        _compose("{test: [NONE], interval: 5s}"),
        _compose("{test: NONE, interval: 5s}"),
        _compose("{test: [], interval: 5s}"),
        _compose("{test: '', interval: 5s}"),
        _compose("{test: [CMD, pg_isready], interval: -5s}"),
        "services:\n  db:\n    healthcheck: {test: [CMD, pg_isready], interval: 5s}\n  api:\n    depends_on: [db]\n",
        _compose("{test: [CMD, pg_isready], interval: '${INTERVAL:-5s}'}"),
        "x-health: &health {start_period: 60s, start_interval: 1s}\n"
        + _compose("{<<: *health, test: [CMD, pg_isready], interval: 5s}"),
        "services: {db: {healthcheck: {test: [CMD, pg_isready], interval: 5s, start_period: 60s}}}\n",
        "services: [service_healthy\n",
    ],
)
def test_accepts_compose_services_that_start_fast_or_cannot_be_judged(
    rule: ContainerHealthStartInterval, source: str
) -> None:
    assert rule.check(_COMPOSE, source) == []


def test_reports_a_start_slower_than_the_interval_without_a_known_waiter(rule: ContainerHealthStartInterval) -> None:
    source = "services:\n  db:\n    healthcheck: {test: [CMD, pg_isready], interval: 1s, start_period: 60s}\n"

    assert [finding.line for finding in rule.check(_COMPOSE, source)] == [3]


@pytest.mark.parametrize("path", ["compose.yml", "compose.yaml", "sub/compose.override.yaml", "app.compose.yml"])
def test_reads_compose_filename_variants(rule: ContainerHealthStartInterval, path: str) -> None:
    assert [
        finding.code for finding in rule.check(Path(path), _compose("{test: [CMD, pg_isready], interval: 5s}"))
    ] == ["SARJ357"]


@pytest.mark.parametrize("path", ["ci.yml", "chart/values.yaml", ".github/actions/db/action.yml", "compose.notyml"])
def test_reads_only_workflows_and_compose_files(rule: ContainerHealthStartInterval, path: str) -> None:
    assert rule.check(Path(path), _workflow('--health-cmd "pg_isready" --health-interval 10s')) == []
    assert rule.check(Path(path), _compose("{test: [CMD, pg_isready], interval: 5s}")) == []


@pytest.mark.parametrize(
    "runner",
    [
        "blacksmith-2vcpu-ubuntu-2404",
        "[self-hosted, blacksmith-2vcpu-ubuntu-2404]",
        "{labels: blacksmith-2vcpu-ubuntu-2404}",
        "${{ matrix.os }}\n    strategy: {matrix: {os: [ubuntu-24.04, blacksmith-2vcpu-ubuntu-2404]}}",
    ],
)
def test_skips_a_runner_with_its_own_health_schedule(rule: ContainerHealthStartInterval, runner: str) -> None:
    source = _workflow('--health-cmd "pg_isready" --health-interval 10s')

    assert rule.check(_WORKFLOW, source) != []
    assert rule.check(_WORKFLOW, source.replace("ubuntu-24.04", runner, 1)) == []


def test_reports_services_shared_through_an_anchor_once(rule: ContainerHealthStartInterval) -> None:
    source = (
        "jobs:\n  a:\n    services: &services\n      db:\n        image: postgres:18\n"
        "        options: --health-cmd pg_isready --health-interval 10s\n  b:\n    services: *services\n"
    )

    assert [finding.line for finding in rule.check(_WORKFLOW, source)] == [6]
