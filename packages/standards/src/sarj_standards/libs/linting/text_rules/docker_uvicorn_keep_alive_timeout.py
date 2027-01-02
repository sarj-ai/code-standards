from typing import TYPE_CHECKING, Final, final, override

from sarj_standards.libs.linting.text_rule_base import Finding, Rule, RuleMeta
from sarj_standards.libs.linting.text_rules._docker_uvicorn import (
    UvicornInvocation,
    final_stage_uvicorn_invocations,
    has_shell_var,
    is_numeric_literal,
    last_flag_value,
)
from sarj_standards.libs.rules import DefaultLevel, ExpectedOutcome, Language, RuleCategory, RuleExample


if TYPE_CHECKING:
    from pathlib import Path

_CODE: Final = "SARJ364"
_DOCKERFILE: Final = "Dockerfile"
_BASE: Final = "FROM python:3.14-slim@sha256:" + "a" * 64 + "\n"
_KEEP_ALIVE_ENV: Final = "UVICORN_TIMEOUT_KEEP_ALIVE"
_KEEP_ALIVE_FLAG: Final = "--timeout-keep-alive"
_UVICORN_DEFAULT_SECONDS: Final = 5
_MESSAGE: Final = (
    "Uvicorn's 5-second default keep-alive timeout races upstream proxy pools and causes intermittent 502s; "
    "pass --timeout-keep-alive above the proxy's idle timeout."
)


@final
class DockerUvicornKeepAliveTimeout(Rule):
    id = "docker-uvicorn-keep-alive-timeout"
    documentation = RuleMeta(
        code=_CODE,
        default_level=DefaultLevel.WARNING,
        summary="A containerized Uvicorn server without --timeout-keep-alive closes idle connections after 5 seconds.",
        rationale=(
            "Uvicorn's default --timeout-keep-alive is 5 seconds, shorter than the idle connection pools of "
            "reverse proxies and load balancers (typically 60 seconds or more). When Uvicorn closes an idle "
            "TCP socket right as the proxy reuses it for a new request, the client receives a 502 Bad Gateway "
            "with no application log."
        ),
        remediation=(
            "Pass --timeout-keep-alive <seconds> (or set ENV UVICORN_TIMEOUT_KEEP_ALIVE) in the final stage "
            "with a value above the upstream proxy or load balancer's idle keep-alive timeout (for example "
            "65 seconds behind a 60-second proxy) so the proxy closes idle connections first."
        ),
        category=RuleCategory.CORRECTNESS,
        languages=frozenset({Language.CONFIG}),
        file_patterns=("**/Dockerfile*", "**/*.Dockerfile", "**/*.dockerfile"),
        references=(
            "https://www.uvicorn.org/settings/#timeouts",
            "https://docs.docker.com/reference/dockerfile/#cmd",
        ),
        examples={
            "default-container-keep-alive": RuleExample(
                title="Default five-second keep-alive races upstream proxy pools",
                outcome=ExpectedOutcome.MATCH,
                files={
                    _DOCKERFILE: (
                        _BASE + 'CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8080", '
                        '"--timeout-graceful-shutdown", "8"]\n'
                    )
                },
                focus_path=_DOCKERFILE,
                expected_count=1,
                public=True,
            ),
            "configured-container-keep-alive": RuleExample(
                title="Keep-alive outlives upstream proxy idle reuse",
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
            "Reports when --timeout-keep-alive and UVICORN_TIMEOUT_KEEP_ALIVE are omitted, empty, malformed, or statically set to 5 seconds or less.",
            "Skips commands with --reload (or UVICORN_RELOAD), explicit loopback --host (or UVICORN_HOST) values, unflagged shell argument variables, or dynamic shell-variable timeout values, and does not compare configured values against the upstream proxy's limit.",
            "Does not inspect entrypoint shell scripts, Kubernetes/Cloud Run overrides, or Dockerfiles using a custom # escape directive.",
        ),
    )

    @override
    def check(self, path: Path, source: str) -> list[Finding]:
        findings: list[Finding] = []
        reported_lines: set[int] = set()
        for invocation in final_stage_uvicorn_invocations(path, source):
            if invocation.line in reported_lines or _has_safe_keep_alive_timeout(invocation):
                continue
            reported_lines.add(invocation.line)
            findings.append(Finding(path, invocation.line, _CODE, _MESSAGE))
        return findings


def _has_safe_keep_alive_timeout(invocation: UvicornInvocation) -> bool:
    if (cli_value := last_flag_value(invocation.args, _KEEP_ALIVE_FLAG)) is not None:
        return _is_above_default(cli_value, allow_shell_var=invocation.shell_expanded)
    return _is_above_default(invocation.env.get(_KEEP_ALIVE_ENV, ""), allow_shell_var=True)


def _is_above_default(raw: str, *, allow_shell_var: bool) -> bool:
    stripped = raw.strip()
    if not stripped:
        return False
    if is_numeric_literal(stripped):
        return float(stripped) > _UVICORN_DEFAULT_SECONDS
    return allow_shell_var and has_shell_var(stripped)
