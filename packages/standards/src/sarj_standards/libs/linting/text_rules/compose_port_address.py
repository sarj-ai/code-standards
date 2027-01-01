import re
from typing import TYPE_CHECKING, final, override

import yaml
from yaml.nodes import MappingNode, SequenceNode

from sarj_standards.libs.linting.cloudbuild import compose_documents, mapping_fields
from sarj_standards.libs.linting.text_rule_base import Finding, Rule, RuleMeta
from sarj_standards.libs.rules import DefaultLevel, ExpectedOutcome, Language, RuleCategory, RuleExample
from sarj_standards.libs.yaml_boundary import mapping_items, scalar_text, sequence_items


if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from yaml.nodes import Node

_CODE = "SARJ339"
_COMPOSE = "compose.yaml"
_MAX_PORT = 65_535
_PORT_PAIR = re.compile(r"([0-9]{1,5}):([0-9]{1,5})(?:/(?:tcp|udp|sctp))?", re.ASCII | re.IGNORECASE)
_PORT = re.compile(r"[0-9]{1,5}")


@final
class ComposePortAddress(Rule):
    id = "compose-port-address"
    documentation = RuleMeta(
        code=_CODE,
        default_level=DefaultLevel.WARNING,
        summary="Specify the host address when publishing a fixed Docker Compose port.",
        rationale=(
            "Without an address, Docker can publish the port on all host interfaces. "
            "A service intended for local use can then accept connections from other machines."
        ),
        remediation=(
            'For local access use "127.0.0.1:8080:80" or set host_ip to 127.0.0.1 in long syntax. '
            "For remote access choose the intended host address. Remove ports if only other services need access."
        ),
        category=RuleCategory.SECURITY,
        languages=frozenset({Language.CONFIG}),
        file_patterns=(
            "**/compose[._-]*yml",
            "**/compose[._-]*yaml",
            "**/docker-compose[._-]*yml",
            "**/docker-compose[._-]*yaml",
            "**/*.compose.yaml",
            "**/*.compose.yml",
        ),
        references=(
            "https://docs.docker.com/engine/network/port-publishing/",
            "https://github.com/compose-spec/compose-spec/blob/main/spec.md#ports",
        ),
        examples={
            "implicit-address": RuleExample(
                title="Publishing a port without a host address uses the Docker network default",
                outcome=ExpectedOutcome.MATCH,
                files={_COMPOSE: 'services:\n  web:\n    image: example/web\n    ports: ["8080:80"]\n'},
                focus_path=_COMPOSE,
                expected_count=1,
                public=True,
            ),
            "local-address": RuleExample(
                title="Choose loopback for a local service",
                outcome=ExpectedOutcome.NO_MATCH,
                files={_COMPOSE: 'services:\n  web:\n    image: example/web\n    ports: ["127.0.0.1:8080:80"]\n'},
                focus_path=_COMPOSE,
                expected_count=0,
                public=True,
            ),
        },
        limitations=(
            (
                "Checks literal host and container port pairs in services.*.ports in compose and docker-compose YAML "
                "files, including names that continue with a dot, hyphen or underscore, and *.compose.yaml or "
                "*.compose.yml. Skips ranges and dynamic ports."
            ),
            (
                "Checks directly named services. Skips host_ip resets inside overrides or merged port mappings "
                "because the address can be inherited."
            ),
            (
                "Checks the address choice in one file. Explicit wildcards pass. Does not resolve overrides across "
                "files, network defaults, Swarm routing, environment values or actual reachability."
            ),
        ),
    )

    @override
    def check(self, path: Path, source: str) -> list[Finding]:
        if path.suffix not in {".yaml", ".yml"} or not any(map(path.full_match, self.documentation.file_patterns)):
            return []
        try:
            return [
                finding
                for document in compose_documents(source)
                if isinstance(document, MappingNode)
                for finding in _implicit_ports(path, document)
            ]
        except yaml.YAMLError, ValueError, RecursionError:
            return []


def _implicit_ports(path: Path, document: MappingNode) -> Iterator[Finding]:
    services = mapping_fields(document).get("services")
    if not isinstance(services, MappingNode) or services.tag == "!reset":
        return
    for name, service in mapping_items(services):
        if not isinstance(service, MappingNode) or service.tag == "!reset" or scalar_text(name) == "<<":
            continue
        fields = mapping_fields(service)
        network = fields.get("network_mode")
        if network is not None and network.tag != "!reset" and scalar_text(network) == "host":
            continue
        ports = fields.get("ports")
        if not isinstance(ports, SequenceNode) or ports.tag == "!reset":
            continue
        overridden = any(node.tag == "!override" for node in (document, services, service, ports))
        for entry in sequence_items(ports):
            if port := _implicit_port(entry, overridden=overridden):
                yield Finding(
                    path,
                    max(service.start_mark.line, ports.start_mark.line, entry.start_mark.line) + 1,
                    _CODE,
                    f"Compose port {port} can bind to all interfaces. Set an explicit host address "
                    "(host_ip in long syntax), such as 127.0.0.1 for local access.",
                )


def _implicit_port(entry: Node, *, overridden: bool) -> str | None:
    if entry.tag == "!reset":
        return None
    if isinstance(entry, MappingNode):
        fields = mapping_fields(entry)
        address = fields.get("host_ip")
        if address is not None and (
            address.tag != "!reset"
            or overridden
            or entry.tag == "!override"
            or any(scalar_text(key) == "<<" for key, _ in mapping_items(entry))
        ):
            return None
        published = _port_text(fields.get("published"))
        target = _port_text(fields.get("target"))
        if not (_PORT.fullmatch(published) and _PORT.fullmatch(target)):
            return None
    else:
        match = _PORT_PAIR.fullmatch(scalar_text(entry))
        if match is None:
            return None
        published, target = match.groups()
    if 0 < int(published) <= _MAX_PORT and 0 < int(target) <= _MAX_PORT:
        return published
    return None


def _port_text(node: Node | None) -> str:
    return "" if node is None or node.tag == "!reset" else scalar_text(node)
