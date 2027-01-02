from typing import TYPE_CHECKING, Final, final, override

from sarj_standards.libs.linting.text_rule_base import Finding, Rule, RuleMeta
from sarj_standards.libs.linting.text_rules._docker_uvicorn import (
    UvicornInvocation,
    final_stage_uvicorn_invocations,
    last_flag_value,
)
from sarj_standards.libs.rules import DefaultLevel, ExpectedOutcome, Language, RuleCategory, RuleExample


if TYPE_CHECKING:
    from pathlib import Path

_CODE: Final = "SARJ358"
_DOCKERFILE: Final = "Dockerfile"
_BASE: Final = "FROM python:3.14-slim@sha256:" + "a" * 64 + "\n"
_SHUTDOWN_ENV: Final = "UVICORN_TIMEOUT_GRACEFUL_SHUTDOWN"
_SHUTDOWN_FLAG: Final = "--timeout-graceful-shutdown"
_MESSAGE: Final = (
    "Uvicorn waits forever for open requests on SIGTERM, so lifespan cleanup may never run before SIGKILL; "
    "pass --timeout-graceful-shutdown."
)


@final
class DockerUvicornShutdownTimeout(Rule):
    id = "docker-uvicorn-shutdown-timeout"
    documentation = RuleMeta(
        code=_CODE,
        default_level=DefaultLevel.WARNING,
        summary="A containerized Uvicorn server without --timeout-graceful-shutdown waits forever for open requests.",
        rationale=(
            "On SIGTERM, Uvicorn waits for open requests before running lifespan cleanup. Without "
            "--timeout-graceful-shutdown (or UVICORN_TIMEOUT_GRACEFUL_SHUTDOWN), the wait is unbounded, so a "
            "streaming response or slow request keeps the container alive until the orchestrator sends SIGKILL "
            "and skips lifespan teardown."
        ),
        remediation=(
            "Pass --timeout-graceful-shutdown <seconds> (or set ENV UVICORN_TIMEOUT_GRACEFUL_SHUTDOWN) in the "
            "final stage. Choose a limit shorter than the platform's SIGTERM-to-SIGKILL grace period with room "
            "for lifespan cleanup, and longer than the requests the service needs to finish — Uvicorn does not "
            "wait for a cancelled request to unwind before running lifespan shutdown."
        ),
        category=RuleCategory.CORRECTNESS,
        languages=frozenset({Language.CONFIG}),
        file_patterns=("**/Dockerfile*", "**/*.Dockerfile", "**/*.dockerfile"),
        references=(
            "https://www.uvicorn.org/settings/#timeouts",
            "https://docs.docker.com/reference/dockerfile/#cmd",
        ),
        examples={
            "unbounded-container-shutdown": RuleExample(
                title="A container CMD without --timeout-graceful-shutdown waits until SIGKILL",
                outcome=ExpectedOutcome.MATCH,
                files={
                    _DOCKERFILE: (
                        _BASE + 'CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8080", '
                        '"--timeout-keep-alive", "65"]\n'
                    )
                },
                focus_path=_DOCKERFILE,
                expected_count=1,
                public=True,
            ),
            "bounded-container-shutdown": RuleExample(
                title="A bounded graceful shutdown leaves room for lifespan cleanup",
                outcome=ExpectedOutcome.NO_MATCH,
                files={
                    _DOCKERFILE: (
                        _BASE + 'CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8080", '
                        '"--timeout-graceful-shutdown", "8", "--timeout-keep-alive", "65"]\n'
                    )
                },
                focus_path=_DOCKERFILE,
                expected_count=0,
                public=True,
            ),
        },
        limitations=(
            "Checks the final stage's effective ENTRYPOINT and CMD in Dockerfiles when launching uvicorn or python -m uvicorn.",
            "Skips commands with --timeout-graceful-shutdown, ENV UVICORN_TIMEOUT_GRACEFUL_SHUTDOWN (including inherited build stages and inline env wrappers), --reload (or UVICORN_RELOAD), explicit loopback --host (or UVICORN_HOST) values, or unflagged shell argument variables.",
            "Does not inspect entrypoint shell scripts, Kubernetes/Cloud Run overrides, or Dockerfiles using a custom # escape directive.",
        ),
    )

    @override
    def check(self, path: Path, source: str) -> list[Finding]:
        findings: list[Finding] = []
        reported_lines: set[int] = set()
        for invocation in final_stage_uvicorn_invocations(path, source):
            if invocation.line in reported_lines or _has_shutdown_timeout(invocation):
                continue
            reported_lines.add(invocation.line)
            findings.append(Finding(path, invocation.line, _CODE, _MESSAGE))
        return findings


def _has_shutdown_timeout(invocation: UvicornInvocation) -> bool:
    if (cli_value := last_flag_value(invocation.args, _SHUTDOWN_FLAG)) is not None:
        return bool(cli_value.strip())
    return bool(invocation.env.get(_SHUTDOWN_ENV, "").strip())
