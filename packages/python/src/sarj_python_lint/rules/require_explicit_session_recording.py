import ast
from typing import TYPE_CHECKING, Final, final, override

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
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path
from sarj_python_lint.rules._runtime_names import RuntimeNames


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


_SDK: Final = "livekit.agents"
_SESSIONS: Final = frozenset(
    {
        "livekit.agents.AgentSession",
        "livekit.agents.voice.AgentSession",
        "livekit.agents.voice.agent_session.AgentSession",
    }
)
_UPLOADS: Final = ("audio", "transcript", "traces", "logs")
_OMITTED: Final = (
    "This starts a call without `record=`, so a LiveKit Cloud project setting decides whether its audio and transcript "
    "are uploaded. Pass `record=False`, or a dictionary that sets audio, transcript, traces and logs."
)
_PARTIAL: Final = (
    "LiveKit turns on every recording option this dictionary leaves out: {missing}. Set each of them to True or False."
)
_PATH: Final = "app/agent.py"
_EXAMPLE: Final = """\
from livekit.agents import Agent, AgentSession, JobContext


async def entrypoint(ctx: JobContext) -> None:
    session = AgentSession()
    await session.start(agent=Agent(instructions="Help the caller."), room=ctx.room{record})
"""


@final
class RequireExplicitSessionRecording(Rule):
    id = "require-explicit-session-recording"
    code = "SARJ870"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Say in AgentSession.start(record=...) what LiveKit may upload from a call.",
        rationale=(
            "Without `record=`, `AgentSession.start()` takes the recording setting of the LiveKit Cloud project. "
            "Someone who turns on a switch in a dashboard then uploads the audio and transcript of every call, with no "
            "change in the code. A dictionary is no safer when it is incomplete: LiveKit turns on each option it leaves "
            'out, so `record={"audio": False}` still uploads the transcript.'
        ),
        remediation=(
            "Pass `record=False` to upload nothing. To upload a part, set `audio`, `transcript`, `traces` and `logs` "
            "to True or False in the dictionary."
        ),
        category=RuleCategory.SECURITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Reports `.start()` calls that pass `room=`, in files that import `livekit.agents`. The object must be "
                "an `AgentSession` by its assignment or annotation in the file, or the call must pass `agent=` too."
            ),
            (
                "A `record` value that is a name, a call or a dictionary with `**` counts as decided. So does a call "
                "with `**options`. A session without a room is not checked. Tests and test support code are excluded."
            ),
            (
                "A self-hosted LiveKit server uploads nothing unless `LIVEKIT_OBSERVABILITY_URL` is set. The rule cannot "
                "see which server the code connects to."
            ),
        ),
        examples={
            "project-setting-decides": RuleExample(
                title="A project setting decides whether the call is uploaded",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _EXAMPLE.format(record="")},
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "code-decides": RuleExample(
                title="The code says that nothing is uploaded",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _EXAMPLE.format(record=", record=False")},
                focus_path=_PATH,
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        path = context.path
        if (
            context.generated
            or context.tree is None
            or is_test_path(path)
            or is_test_support_path(path)
            or not _imports_sdk(context)
        ):
            return []
        names = RuntimeNames(context)
        return [
            Diagnostic(path, call.lineno, call.col_offset + 1, self.code, message, severity=Severity.WARNING)
            for call in context.nodes(ast.Call)
            if (message := _undecided(call)) is not None and _starts_session(call, names)
        ]


def _imports_sdk(context: PythonFileContext) -> bool:
    return any(
        name == _SDK or name.startswith(f"{_SDK}.")
        for node in context.nodes(ast.Import, ast.ImportFrom)
        for name in _imported_names(node)
    )


def _imported_names(node: ast.Import | ast.ImportFrom) -> list[str]:
    match node:
        case ast.Import(names=names):
            return [alias.name for alias in names]
        case ast.ImportFrom(module=str(module), names=names, level=0):
            return [f"{module}.{alias.name}" for alias in names]
        case _:
            return []


def _undecided(call: ast.Call) -> str | None:
    options = {keyword.arg: keyword.value for keyword in call.keywords}
    if None in options or "room" not in options:
        return None
    match options.get("record"):
        case ast.Dict(keys=keys) if None not in keys:
            written = {key.value for key in keys if isinstance(key, ast.Constant)}
            missing = [f"`{name}`" for name in _UPLOADS if name not in written]
            return _PARTIAL.format(missing=", ".join(missing)) if missing and len(written) == len(keys) else None
        case None:
            return _OMITTED
        case _:
            return None


def _starts_session(call: ast.Call, names: RuntimeNames) -> bool:
    match call.func:
        case ast.Attribute(value=receiver, attr="start"):
            return any(keyword.arg == "agent" for keyword in call.keywords) or _is_session(receiver, names)
        case _:
            return False


def _is_session(receiver: ast.expr, names: RuntimeNames) -> bool:
    if not isinstance(receiver, ast.Name):
        return _is_session_class(receiver.func, names) if isinstance(receiver, ast.Call) else False
    declarations = names.declarations(receiver)
    if len(declarations) != 1:
        return False
    match declarations[0]:
        case ast.arg(annotation=ast.expr() as annotation):
            return _is_session_class(annotation, names)
        case ast.Name() as target:
            match names.context.parents.get(target):
                case ast.AnnAssign(annotation=annotation):
                    return _is_session_class(annotation, names)
                case ast.Assign(value=ast.Call(func=function)):
                    return _is_session_class(function, names)
                case _:
                    return False
        case _:
            return False


def _is_session_class(node: ast.expr, names: RuntimeNames) -> bool:
    origin = node.value if isinstance(node, ast.Subscript) else node
    return names.imported_qualified(origin) in _SESSIONS
