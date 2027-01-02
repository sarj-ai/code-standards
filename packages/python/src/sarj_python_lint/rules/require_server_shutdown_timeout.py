from typing import TYPE_CHECKING, ClassVar, Final, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._ast_names import is_none
from sarj_python_lint.rules._uvicorn_server import UvicornInvocation, public_uvicorn_invocations


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


_OPTION: Final = "timeout_graceful_shutdown"


@final
class RequireServerShutdownTimeout(Rule):
    id = "require-server-shutdown-timeout"
    code = "SARJ864"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="A Uvicorn server without timeout_graceful_shutdown waits forever for open requests.",
        rationale=(
            "On SIGTERM, Uvicorn waits for open requests and only then runs the lifespan cleanup. The wait has no "
            "limit by default, so one streaming response or stuck request keeps the process up until the platform "
            "kills it. The cleanup then never runs: pools stay open, and buffered logs and events are lost."
        ),
        remediation=(
            "Pass timeout_graceful_shutdown in seconds. Choose a value longer than the requests the service has "
            "to finish, shorter than the platform's time between SIGTERM and SIGKILL, and leaving enough of that "
            "window for lifespan cleanup; Uvicorn does not wait for a cancelled request before running cleanup."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Checks uvicorn.run, uvicorn.Config, calls through a parameter or class attribute whose default is uvicorn.run, and single-assigned local dict-literal **config unpackings.",
            "A server on a loopback address, which is the default host, and one with an unconditional literal reload=True are treated as local tools.",
            "Calls that unpack positional *args or non-literal **kwargs are not reported, and the chosen number is not compared with the platform's limit.",
            "Uvicorn started from a shell command or a Dockerfile, and other servers, are not checked. Neither are tests.",
        ),
        examples={
            "unbounded-shutdown": RuleExample(
                title="One open stream blocks the cleanup",
                outcome=ExampleOutcome.MATCH,
                files={"app/main.py": 'import uvicorn\n\nuvicorn.run("app.web:app", host="0.0.0.0", port=8080)\n'},
                focus_path="app/main.py",
                expected_count=1,
                public=True,
            ),
            "bounded-shutdown": RuleExample(
                title="Open requests get five seconds",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/main.py": (
                        "import uvicorn\n\n"
                        'uvicorn.run("app.web:app", host="0.0.0.0", port=8080, timeout_graceful_shutdown=5)\n'
                    )
                },
                focus_path="app/main.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        return [
            Diagnostic(
                path=context.path,
                line=invocation.call.lineno,
                col=invocation.call.col_offset + 1,
                code=self.code,
                message=(
                    "Uvicorn waits forever for open requests at shutdown, so the lifespan cleanup may never run; "
                    "pass timeout_graceful_shutdown."
                ),
                severity=Severity.WARNING,
            )
            for invocation in public_uvicorn_invocations(context)
            if _waits_without_limit(invocation)
            and not context.suppressions.is_suppressed(invocation.call.lineno, self.code)
        ]


def _waits_without_limit(invocation: UvicornInvocation) -> bool:
    values = invocation.options.get(_OPTION)
    return not values or all(is_none(value) for value in values)
