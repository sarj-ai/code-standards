from typing import TYPE_CHECKING, final, override

from sarj_iac_lint._hcl import literal_token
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
from sarj_iac_lint.rules._cloud_run import ignored_settings
from sarj_iac_lint.terraform import TerraformSession, is_terraform_override, terraform_blocks


if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from sarj_iac_lint._hcl import Block


_PROBE = "liveness_probe"
_TIMEOUT = "timeout_seconds"
_ANSWERED_BY_THE_PROGRAM = frozenset({"exec", "grpc", "http_get"})
_RESOURCES = ("kubernetes_", "google_cloud_run_")
_ADDRESS_PARTS = 2
_EMPTY_SESSION = TerraformSession({})


def _example(timeout: str) -> str:
    return (
        'resource "kubernetes_deployment_v1" "api" {\n'
        "  metadata {\n"
        '    name = "api"\n'
        "  }\n"
        "  spec {\n"
        "    template {\n"
        "      spec {\n"
        "        automount_service_account_token = false\n"
        "        container {\n"
        '          name  = "api"\n'
        "          image = var.image\n"
        "          liveness_probe {\n"
        "            http_get {\n"
        '              path = "/health/liveness"\n'
        "              port = 8080\n"
        "            }\n"
        "            period_seconds    = 10\n"
        f"{timeout}"
        "            failure_threshold = 3\n"
        "          }\n"
        "        }\n"
        "      }\n"
        "    }\n"
        "  }\n"
        "}\n"
    )


@final
class RequireLivenessProbeTimeout(Rule):
    id = "require-liveness-probe-timeout"
    code = "SARJ298"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.WARNING,
        summary="State how long a liveness probe waits for an answer.",
        rationale=(
            "Kubernetes and Cloud Run wait one second when nothing else is set. A program that is only busy, for "
            "example with a large request or on a full node, misses a few such checks in a row and is restarted. That "
            "ends the work it was doing, and the other copies get its load. Nothing in the configuration shows the "
            "one second."
        ),
        remediation=(
            "Set timeout_seconds in liveness_probe to more than the longest pause of a healthy program, often 5. Keep "
            "it shorter than period_seconds on Cloud Run. If a command has its own time limit, raise that too. Write 1 "
            "if one second is meant. A change replaces the running pods, so it can go along with the next release of "
            "the program."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Checks liveness_probe blocks with http_get, grpc or exec in kubernetes_* and google_cloud_run_* resources.",
            (
                "A tcp_socket probe passes: the system accepts the connection even while the program is busy. A missed "
                "readiness probe restarts nothing, and a startup probe runs before the program has work, so both pass."
            ),
            "Any value except literal null is accepted, without judging it.",
            (
                "Skips modules with overrides and probes that lifecycle.ignore_changes covers. Helm charts, YAML files "
                "and kubernetes_manifest are not read; SARJ373 reads YAML."
            ),
        ),
        examples={
            "one-second-by-default": RuleExample(
                title="A busy API is restarted after three checks of one second",
                outcome=ExampleOutcome.MATCH,
                files={"main.tf": _example("")},
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "stated-timeout": RuleExample(
                title="The API has five seconds for each answer",
                outcome=ExampleOutcome.NO_MATCH,
                files={"main.tf": _example("            timeout_seconds   = 5\n")},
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
        if _PROBE not in source or is_terraform_override(path) or self.session.has_overrides(path):
            return []
        try:
            top = self.session.file_blocks(path) or terraform_blocks(path, source)
        except ValueError:
            return []
        return [
            Diagnostic(
                path,
                probe.line,
                probe.col,
                self.code,
                (
                    f"A liveness probe of {'.'.join(block.labels)} sets no timeout_seconds, so it waits one second: a "
                    "program that is only busy is restarted. Set more than its longest healthy pause, often 5, or "
                    "write 1 if that is meant."
                ),
                severity=DefaultLevel.WARNING,
            )
            for block in top
            if block.type == "resource"
            and len(block.labels) == _ADDRESS_PARTS
            and block.labels[0].startswith(_RESOURCES)
            for setting, probe in _liveness_probes(block)
            if _waits_one_second(probe) and not _is_ignored(setting, block)
        ]


def _liveness_probes(block: Block, parents: tuple[str, ...] = ()) -> Iterator[tuple[tuple[str, ...], Block]]:
    for child in block.blocks:
        match child.type, child.labels:
            case "liveness_probe", _:
                yield (*parents, _PROBE, _TIMEOUT), child
            case "dynamic", ("liveness_probe",):
                yield from (((*parents, _PROBE, _TIMEOUT), body) for body in child.blocks if body.type == "content")
            case "dynamic", (name,):
                for body in child.blocks:
                    yield from _liveness_probes(body, (*parents, name))
            case name, _:
                yield from _liveness_probes(child, (*parents, name))


def _is_ignored(setting: tuple[str, ...], resource: Block) -> bool:
    return any(ignored == ("all",) or ignored == setting[: len(ignored)] for ignored in ignored_settings(resource))


def _waits_one_second(probe: Block) -> bool:
    handlers = {name for child in probe.blocks for name in (child.type, *child.labels)}
    timeout = probe.attribute(_TIMEOUT)
    return (
        not _ANSWERED_BY_THE_PROGRAM.isdisjoint(handlers)
        and "tcp_socket" not in handlers
        and (timeout is None or literal_token(timeout.value) == "null")
    )
