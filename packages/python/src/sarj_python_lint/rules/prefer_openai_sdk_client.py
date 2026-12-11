from __future__ import annotations

import ast
from functools import lru_cache
import tomllib
from types import MappingProxyType
from typing import TYPE_CHECKING, Final, final, override

from packaging.requirements import InvalidRequirement, Requirement

from sarj_python_lint.json_boundary import is_object_mapping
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
from sarj_python_lint.rules._ast_index import import_statements, object_list
from sarj_python_lint.rules._first_party import distribution_root
from sarj_python_lint.rules._httpx_clients import stable_binding
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


_URL_INDEX: Final = MappingProxyType({"post": 0, "put": 0, "request": 1, "stream": 1})
_ENDPOINTS = ("audio/speech", "chat/completions", "audio/transcriptions", "embeddings")
_CLIENT_MODULES = frozenset({"httpx", "aiohttp"})
_PLACEHOLDER = "{}"
_PYPROJECT = '[project]\nname = "speech"\ndependencies = ["httpx", "openai>=2"]\n'
_BAD = (
    "import httpx\n\n"
    "async def speak(client: httpx.AsyncClient, base_url: str, api_key: str, text: str) -> bytes:\n"
    "    response = await client.post(\n"
    "        f'{base_url}/audio/speech',\n"
    "        headers={'Authorization': f'Bearer {api_key}'},\n"
    "        json={'model': 'tts-1', 'input': text, 'voice': 'alloy'},\n"
    "    )\n"
    "    response.raise_for_status()\n"
    "    return response.content\n"
)
_GOOD = (
    "from openai import AsyncOpenAI\n\n"
    "async def speak(client: AsyncOpenAI, text: str) -> bytes:\n"
    "    response = await client.audio.speech.create(model='tts-1', input=text, voice='alloy')\n"
    "    return response.content\n"
)


@final
class PreferOpenaiSdkClient(Rule):
    id = "prefer-openai-sdk-client"
    code = "SARJ596"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Use the OpenAI SDK client instead of a hand-written OpenAI-shaped HTTP request.",
        rationale="A hand-written request to an OpenAI-compatible endpoint re-implements authentication, retries, timeouts and error mapping that the `openai` client the package already depends on provides, and each copy drifts on its own.",
        remediation="Build an `AsyncOpenAI` or `OpenAI` client with the provider's `base_url` and `max_retries`, pass provider-specific fields through `extra_body`, and call the typed endpoint.",
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Reports `.post`, `.put`, `.request` or `.stream` calls in non-test, non-generated modules that import httpx or aiohttp; the receiver type is not resolved.",
            "The URL (positional, second positional for `.request` and `.stream`, or `url=`) must be a string literal, f-string, `+` concatenation or a local bound once to one, whose static text without its query ends with `/audio/speech`, `/chat/completions`, `/audio/transcriptions` or `/embeddings`, or is that path alone.",
            "`headers=` must be a dict display, or a local bound once to one, with an `Authorization` key whose static value starts with `Bearer`.",
            "The nearest pyproject.toml must list `openai` in `[project].dependencies`; optional and transitive dependencies do not count.",
        ),
        examples={
            "hand-written-speech-request": RuleExample(
                title="Do not hand-write an OpenAI-shaped request",
                outcome=ExampleOutcome.MATCH,
                files={"pyproject.toml": _PYPROJECT, "speech/tts.py": _BAD},
                focus_path="speech/tts.py",
                expected_count=1,
                public=True,
            ),
            "sdk-client": RuleExample(
                title="Call the endpoint through the OpenAI client",
                outcome=ExampleOutcome.NO_MATCH,
                files={"pyproject.toml": _PYPROJECT, "speech/tts.py": _GOOD},
                focus_path="speech/tts.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        tree = context.tree
        if (
            tree is None
            or context.generated
            or is_test_path(context.path)
            or is_test_support_path(context.path)
            or not any(_imports_client(statement) for statement in import_statements(tree))
        ):
            return []
        calls = [
            call
            for call in context.nodes(ast.Call)
            if _openai_shaped(context, call) and not context.suppressions.is_suppressed(call.lineno, self.code)
        ]
        if not calls or not _depends_on_openai(context):
            return []
        return [
            Diagnostic(
                path=context.path,
                line=call.lineno,
                col=call.col_offset + 1,
                code=self.code,
                severity=Severity.WARNING,
                message="hand-written OpenAI-shaped request; the package already depends on `openai`, so use an `AsyncOpenAI`/`OpenAI` client (base_url, max_retries, extra_body)",
            )
            for call in calls
        ]


def _imports_client(statement: ast.Import | ast.ImportFrom) -> bool:
    match statement:
        case ast.Import(names=names):
            return any(alias.name.partition(".")[0] in _CLIENT_MODULES for alias in names)
        case ast.ImportFrom(module=str(module), level=0):
            return module.partition(".")[0] in _CLIENT_MODULES
        case _:
            return False


def _openai_shaped(context: PythonFileContext, call: ast.Call) -> bool:
    match call.func:
        case ast.Attribute(attr=method) if method in _URL_INDEX:
            index = _URL_INDEX[method]
        case _:
            return False
    keywords = {item.arg: item.value for item in call.keywords if item.arg is not None}
    url = keywords.get("url") or (call.args[index] if len(call.args) > index else None)
    path = _text(context, url).partition("?")[0] if url is not None else ""
    if not any(path == endpoint or path.endswith(f"/{endpoint}") for endpoint in _ENDPOINTS):
        return False
    match _resolved(context, keywords.get("headers")):
        case ast.Dict(keys=keys, values=values):
            return any(_bearer(context, key, value) for key, value in zip(keys, values, strict=True))
        case _:
            return False


def _bearer(context: PythonFileContext, key: ast.expr | None, value: ast.expr) -> bool:
    match key:
        case ast.Constant(value=str(name)):
            return name.casefold() == "authorization" and _text(context, value).startswith("Bearer")
        case _:
            return False


def _text(context: PythonFileContext, expression: ast.expr, *, follow: bool = True) -> str:
    match expression:
        case ast.Constant(value=str(value)):
            return value
        case ast.JoinedStr(values=parts):
            return "".join(_text(context, part, follow=False) for part in parts)
        case ast.BinOp(left=left, op=ast.Add(), right=right):
            return _text(context, left, follow=False) + _text(context, right, follow=False)
        case ast.Name() if follow and (value := _resolved(context, expression)) is not None:
            return _text(context, value, follow=False)
        case _:
            return _PLACEHOLDER


def _resolved(context: PythonFileContext, expression: ast.expr | None) -> ast.expr | None:
    match expression:
        case ast.Name(id=name):
            match stable_binding(context, name, expression):
                case ast.Name() as binding:
                    return context.resource_provenance.assignment_value(binding, expression)
                case _:
                    return None
        case _:
            return expression


def _depends_on_openai(context: PythonFileContext) -> bool:
    if (root := distribution_root(context.path, facts=context.session.first_party)) is None:
        return False
    try:
        source = (root / "pyproject.toml").read_text(encoding="utf-8")
    except OSError:
        return False
    return _declares_openai(source)


@lru_cache(maxsize=256)
def _declares_openai(source: str) -> bool:
    try:
        document = _toml(source)
    except tomllib.TOMLDecodeError:
        return False
    project = document.get("project") if is_object_mapping(document) else None
    dependencies = project.get("dependencies") if is_object_mapping(project) else None
    return object_list(dependencies) and any(_openai(raw) for raw in dependencies)


def _toml(source: str) -> object:
    return tomllib.loads(source)


def _openai(raw: object) -> bool:
    match raw:
        case str():
            try:
                return Requirement(raw).name.casefold() == "openai"
            except InvalidRequirement:
                return False
        case _:
            return False
