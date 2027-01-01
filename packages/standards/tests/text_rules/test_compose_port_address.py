from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_examples

from sarj_standards.libs.linting.text_rules.compose_port_address import ComposePortAddress
from sarj_standards.libs.repository.rule_examples import selected
from sarj_standards.libs.rules import DefaultLevel, RuleSelector


@pytest.fixture
def rule() -> ComposePortAddress:
    return ComposePortAddress()


def test_documented_examples() -> None:
    rule = selected(RuleSelector.parse("text:compose-port-address"))
    assert rule.spec.default_level is DefaultLevel.WARNING
    verify_examples(rule.spec.examples, rule.analyze)


@pytest.mark.parametrize(
    "name",
    [
        "compose.yml",
        "docker-compose.test.yaml",
        "dev.compose.yml",
        "deploy/dev.compose.yaml",
        "compose-mysql.yml",
        "compose_databases.yaml",
        "docs/docker-compose-mysql.yml",
        "docker-compose_updated.yaml",
    ],
)
def test_published_ports(rule: ComposePortAddress, name: str) -> None:
    source = """services:
  web:
    image: example/web
    ports:
      - "8080:80/tcp"
      - "[::1]:8081:80"
      - target: 53
        published: "8053"
        protocol: udp
      - 5353:53/UDP
"""
    findings = rule.check(Path(name), source)
    assert [finding.line for finding in findings] == [5, 7, 10]
    assert all(finding.code == "SARJ339" and "host_ip" in finding.message for finding in findings)


@pytest.mark.parametrize("override", ["", "!override"])
def test_merge_and_override(rule: ComposePortAddress, override: str) -> None:
    source = f"""x-local: &local
  host_ip: 127.0.0.1
  published: "8080"
  target: 80
services:
  web:
    image: example/web
    ports: {override}
      - <<: *local
      - target: 80
        published: "8081"
      - <<: *local
        host_ip: !reset 127.0.0.1
        published: "8082"
"""
    assert [finding.line for finding in rule.check(Path("compose.yaml"), source)] == [10]


def test_reset_and_yaml_service_names(rule: ComposePortAddress) -> None:
    source = """services:
  on:
    image: example/web
    network_mode: !reset host
    ports: ["8080:80"]
  web:
    image: example/web
    ports:
      - target: 80
        published: "8081"
        host_ip: !reset 127.0.0.1
"""
    assert [finding.line for finding in rule.check(Path("compose.yaml"), source)] == [5, 9]


@pytest.mark.parametrize(
    "ports",
    [
        '["0.0.0.0:8000:80", "192.0.2.1:8001:80"]',
        '[{target: 80, published: "8080", host_ip: "::1"}]',
        '["${BIND:-127.0.0.1}:8080:80", "${PORT}:80", "8000-8001:80-81", 80]',
        '[{target: 80}, {target: 80, published: "${PORT}"}]',
        '!reset ["8080:80"]',
    ],
)
def test_other_port_forms(rule: ComposePortAddress, ports: str) -> None:
    source = f"services:\n  web:\n    image: example/web\n    ports: {ports}\n"
    assert not rule.check(Path("docker-compose.yml"), source)


def test_unrelated_or_invalid_input(rule: ComposePortAddress, subtests: pytest.Subtests) -> None:
    for filename, source in (
        ("process-compose.yaml", 'services: {web: {ports: ["8080:80"]}}'),
        ("process-compose.yml", 'services: {web: {ports: ["8080:80"]}}'),
        ("composer-dev.yaml", 'services: {web: {ports: ["8080:80"]}}'),
        ("docker-compose-yml", 'services: {web: {ports: ["8080:80"]}}'),
        ("compose.yaml", 'x-example: {ports: ["8080:80"]}\nservices: {web: {expose: ["80"]}}'),
        ("compose.yaml", 'services: {web: {network_mode: host, ports: ["8080:80"]}}'),
        ("compose.yaml", "services: ["),
        ("compose.yaml", r'services: "\U00110000"'),
        ("compose.yaml", "services: &loop [*loop]"),
        ("compose.yaml", 'services: {web: {ports: ["8080:80"], ports: []}}'),
    ):
        with subtests.test(filename=filename, source=source):
            assert not rule.check(Path(filename), source)
