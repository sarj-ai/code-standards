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
from sarj_python_lint.rules._ast_names import enclosing_scope
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path
from sarj_python_lint.rules._runtime_names import RuntimeNames


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


_PLUGINS: Final = "livekit.plugins"
_MODELS: Final = frozenset({"LLM", "STT"})
_REALTIME_MODELS: Final = ("gpt-realtime", "gpt-live")
_CLIENTS: Final = frozenset(
    {
        "anthropic.AsyncAnthropic",
        "anthropic.AsyncClient",
        "groq.AsyncClient",
        "groq.AsyncGroq",
        "openai.AsyncAzureOpenAI",
        "openai.AsyncClient",
        "openai.AsyncOpenAI",
    }
)
_MESSAGE: Final = (
    "LiveKit retries a failed model request itself, and this client sends each of those up to three times, twelve "
    "requests with the defaults, while the caller waits. Pass `max_retries=0` to the client."
)
_PATH: Final = "agent/models.py"
_BODY: Final = """\
from livekit.plugins import openai
from openai import AsyncOpenAI


def build_llm(api_key: str, base_url: str) -> openai.LLM:
    client = AsyncOpenAI(api_key=api_key, base_url=base_url{option})
    return openai.LLM(model="gpt-4.1", client=client)
"""


@final
class NoRepeatedLivekitModelRetry(Rule):
    id = "no-repeated-livekit-model-retry"
    code = "SARJ871"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="A model client that retries by itself multiplies LiveKit's own retries.",
        rationale=(
            "LiveKit sends a failed model request again, three times by default. The OpenAI, Anthropic and Groq "
            "clients also retry, twice by default. With both defaults a failing model gets twelve requests instead of "
            "four, and a caller hears silence until the last one. A fallback adapter also switches models later. The "
            "LiveKit plugins turn the client's retries off, but only in the client they make themselves."
        ),
        remediation=(
            "Pass `max_retries=0` to the client you hand to the plugin. Set the number of retries with LiveKit's "
            "`APIConnectOptions`. If other code uses the same client and needs its retries, hand the plugin "
            "`client.with_options(max_retries=0)`."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Reports an OpenAI, Anthropic or Groq async client without `max_retries` that is the `client=` of a "
                "LiveKit plugin's LLM or STT, of a class in the same file that extends one and has no `__init__`, or "
                "of the `super().__init__` in such a class. The client must be built in the call or held by a name that is assigned once."
            ),
            (
                "Any given `max_retries` counts as a decision, and so do unpacked options. Clients that come from a "
                "function, a parameter or another file are not followed. Speech synthesis, realtime transcription, files that "
                "set `.max_retries` on an object, tests and generated files are not checked."
            ),
            (
                "LiveKit's own number of retries is not read. Where a project sets it to zero, the client's retries are "
                "the only ones: give `max_retries` a number there."
            ),
        ),
        examples={
            "both-retry": RuleExample(
                title="The client retries inside each of LiveKit's attempts",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _BODY.format(option="")},
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "livekit-retries": RuleExample(
                title="Only LiveKit retries",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _BODY.format(option=", max_retries=0")},
                focus_path=_PATH,
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            context.generated
            or context.tree is None
            or is_test_path(context.path)
            or is_test_support_path(context.path)
            or any(
                node.attr == "max_retries" and isinstance(node.ctx, ast.Store) for node in context.nodes(ast.Attribute)
            )
        ):
            return []
        names = RuntimeNames(context)
        handed_over = {
            client
            for call in context.nodes(ast.Call)
            if (client := _retrying_client(call, names)) is not None
            and not _is_realtime(call)
            and _builds_livekit_model(call, names)
        }
        return [
            Diagnostic(
                context.path, client.lineno, client.col_offset + 1, self.code, _MESSAGE, severity=Severity.WARNING
            )
            for client in sorted(handed_over, key=lambda client: (client.lineno, client.col_offset))
        ]


def _retrying_client(call: ast.Call, names: RuntimeNames) -> ast.Call | None:
    client = next((keyword.value for keyword in call.keywords if keyword.arg == "client"), None)
    built = names.assigned_value(client) if isinstance(client, ast.Name) else client
    if (
        isinstance(built, ast.Call)
        and all(keyword.arg not in {None, "max_retries"} for keyword in built.keywords)
        and names.imported_qualified(built.func) in _CLIENTS
    ):
        return built
    return None


def _is_realtime(call: ast.Call) -> bool:
    for keyword in call.keywords:
        match keyword:
            case ast.keyword(arg="use_realtime", value=value):
                if not (isinstance(value, ast.Constant) and value.value is False):
                    return True
            case ast.keyword(arg="model", value=ast.Constant(value=str(model))):
                if model.startswith(_REALTIME_MODELS):
                    return True
            case _:
                pass
    return False


def _builds_livekit_model(call: ast.Call, names: RuntimeNames) -> bool:
    match call.func:
        case ast.Attribute(value=ast.Call(func=ast.Name(id="super"), args=[]), attr="__init__"):
            owner = enclosing_scope(names.context.parents, call, (ast.ClassDef,))
            return isinstance(owner, ast.ClassDef) and _extends_model(owner, names)
        case ast.Name() as function if len(declared := names.declarations(function)) == 1:
            match declared[0]:
                case ast.ClassDef() as owner:
                    return _extends_model(owner, names) and not any(
                        isinstance(item, ast.FunctionDef) and item.name == "__init__" for item in owner.body
                    )
                case _:
                    return _is_model(function, names)
        case function:
            return _is_model(function, names)


def _extends_model(owner: ast.ClassDef, names: RuntimeNames) -> bool:
    return any(_is_model(base.value if isinstance(base, ast.Subscript) else base, names) for base in owner.bases)


def _is_model(node: ast.expr, names: RuntimeNames) -> bool:
    parts = (names.imported_qualified(node) or "").split(".")
    return ".".join(parts[:2]) == _PLUGINS and not _MODELS.isdisjoint(parts[2:])
