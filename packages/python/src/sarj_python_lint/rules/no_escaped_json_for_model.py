import ast
from collections.abc import Mapping
import re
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
from sarj_python_lint.rules._ast_index import own_scope
from sarj_python_lint.rules._ast_names import enclosing_scope, terminal_name
from sarj_python_lint.rules._imports import ImportIndex
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path
from sarj_python_lint.rules._resource_provenance import import_location
from sarj_python_lint.rules._runtime_names import RuntimeNames


if TYPE_CHECKING:
    from collections.abc import Iterator

    from sarj_python_lint._file_context import PythonFileContext


_FUNCTIONS: Final = (ast.FunctionDef, ast.AsyncFunctionDef)
_MAX_DEPTH: Final = 8
_JSON: Final = frozenset({"json"})
_ROLES: Final = frozenset({"system", "developer", "user", "assistant", "tool", "function"})
_TEXT_FIELD_OF_TYPE: Final[Mapping[str, str]] = {
    "text": "text",
    "input_text": "text",
    "tool_result": "content",
    "function_call_output": "output",
}
_TEXT_FIELD_OF_CLASS: Final[Mapping[str, str]] = {
    "FunctionCallOutput": "output",
    "HumanMessage": "content",
    "SystemMessage": "content",
    "ToolMessage": "content",
    "TextContent": "text",
}
_PROMPT_ARGUMENTS: Final = frozenset({"system_prompt", "user_prompt"})
_PROMPT_ARGUMENTS_BESIDE_MODEL: Final = frozenset({"prompt", "instructions"})
_TOOL_DECORATORS: Final = frozenset({"tool", "function_tool"})
_SENTENCE: Final = re.compile(r"(?:[^\W\d_]['’\w]*,?[ ]+){3}[^\W\d_]")
_MARKUP_OR_CODE: Final = re.compile(r"</?[a-z!]|^#!|\$\(|^data: |\b(?:SELECT|INSERT|UPDATE|DELETE)\b", re.MULTILINE)
_MESSAGE: Final = (
    "`json.dumps` writes Arabic as `\\u0633` escapes, and a model reads this text. It pays several tokens for each "
    "letter and cannot match the word with what the user wrote. Pass `ensure_ascii=False`."
)
_PATH: Final = "app/messages.py"
_BODY: Final = """\
import json


def tool_message(call_id: str, goals: list[str]) -> dict[str, str]:
    return {{"role": "tool", "tool_call_id": call_id, "content": json.dumps(goals{option})}}
"""


@final
class NoEscapedJsonForModel(Rule):
    id = "no-escaped-json-for-model"
    code = "SARJ872"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Do not give a language model JSON with escaped Arabic.",
        rationale=(
            "`json.dumps` writes every character outside ASCII as an escape, so «سفر» becomes `\\u0633\\u0641\\u0631`. A "
            "program that parses the JSON gets the word back. A language model reads the escapes as they are: a tool "
            "result in Arabic costs several times as many tokens, and the model can fail to see that a name in it is "
            "the name the user just typed. Nothing fails, and English test data looks the same either way."
        ),
        remediation=(
            "Pass `ensure_ascii=False` to `json.dumps`. If the value can hold half of a split emoji, which UTF-8 cannot "
            'encode, add `.encode("utf-8", "backslashreplace").decode("utf-8")` after the call. `model_dump_json()` and '
            "`pydantic_core.to_json()` do not escape."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Text for a model is: `content` beside a chat `role`, the text of a tool result or text part, an "
                "argument named `system_prompt` or `user_prompt`, `prompt` or `instructions` of an `Agent` or beside "
                "`model`, what a function decorated with `tool` or `function_tool` returns, and a returned f-string "
                "with a sentence of four words or more and the JSON on a line after it."
            ),
            (
                "These are recognised by name. A table row or a chat post with the same field names is reported too; "
                "pass `ensure_ascii=True` to say that the escapes are meant."
            ),
            (
                "Follows names that are assigned once in their scope, and functions of the same file or of a local "
                "module that return `json.dumps(...)` directly. Text that goes through a parameter, an attribute, "
                "`str.join` or a list that is filled later is not followed."
            ),
            (
                "Silent when `ensure_ascii` is given or options are unpacked, when the value is an ASCII literal or a "
                "direct `model_json_schema()` call, and for the `arguments` of a tool call. Tests, test support code "
                "and generated files are excluded."
            ),
        ),
        examples={
            "escaped-tool-result": RuleExample(
                title="The model gets a customer's Arabic goal names as escapes",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _BODY.format(option="")},
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "readable-tool-result": RuleExample(
                title="The model gets the names as the customer wrote them",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _BODY.format(option=", ensure_ascii=False")},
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
        ):
            return []
        file = _ModelTexts(context)
        escaped = {node for text in file.texts() for node in file.escaped(text, 0)}
        return [
            Diagnostic(context.path, node.lineno, node.col_offset + 1, self.code, _MESSAGE, severity=Severity.WARNING)
            for node in sorted(escaped, key=lambda node: (node.lineno, node.col_offset))
        ]


@final
class _ModelTexts:
    def __init__(self, context: PythonFileContext) -> None:
        self._context = context
        self._names = RuntimeNames(context)

    def texts(self) -> Iterator[ast.expr]:
        for mapping in self._context.nodes(ast.Dict):
            yield from _message_texts(_named_values(mapping))
        for call in self._context.nodes(ast.Call):
            yield from _call_texts(call)
        for statement in self._context.nodes(ast.Return):
            if statement.value is not None and (
                self._answers_tool_call(statement) or self._is_sentence(statement.value)
            ):
                yield statement.value

    def escaped(self, text: ast.expr, depth: int) -> Iterator[ast.expr]:
        if depth > _MAX_DEPTH:
            return
        match text:
            case ast.Name():
                parts = [] if (value := self._names.assigned_value(text)) is None else [value]
            case ast.JoinedStr(values=parts) | ast.BoolOp(values=parts) | ast.List(elts=parts):
                pass
            case ast.FormattedValue(value=value) | ast.Subscript(value=value):
                parts = [value]
            case ast.IfExp(body=left, orelse=right) | ast.BinOp(left=left, op=ast.Add(), right=right):
                parts = [left, right]
            case ast.Call():
                parts = []
                if _escapes(text, self._context.imports) or self._calls_escaping_function(text):
                    yield text
            case _:
                return
        for part in parts:
            yield from self.escaped(part, depth + 1)

    def _calls_escaping_function(self, call: ast.Call) -> bool:
        if not isinstance(call.func, ast.Name):
            return False
        match self._names.declarations(call.func):
            case [ast.FunctionDef() as function]:
                return _returns_escaped(function, self._context.imports)
            case [ast.alias() as binding] if (location := import_location(self._context, binding)) is not None:
                path, name = location
                module = self._context.session.local_source.read_module(path)
                return module is not None and any(
                    isinstance(statement, ast.FunctionDef)
                    and statement.name == name
                    and _returns_escaped(statement, module.runtime_imports)
                    for statement in module.tree.body
                )
            case _:
                return False

    def _answers_tool_call(self, statement: ast.Return) -> bool:
        function = enclosing_scope(self._context.parents, statement, _FUNCTIONS)
        return isinstance(function, _FUNCTIONS) and any(
            terminal_name(decorator.func if isinstance(decorator, ast.Call) else decorator) in _TOOL_DECORATORS
            for decorator in function.decorator_list
        )

    def _is_sentence(self, text: ast.expr) -> bool:
        if not isinstance(text, ast.JoinedStr):
            return False
        written = ""
        for part in text.values:
            match part:
                case ast.Constant(value=str() as literal):
                    written += literal
                case ast.FormattedValue() if any(self.escaped(part, 0)):
                    return (
                        written.endswith("\n")
                        and _SENTENCE.search(written) is not None
                        and _MARKUP_OR_CODE.search(written) is None
                    )
                case _:
                    written += "_"
        return False


def _named_values(mapping: ast.Dict) -> dict[str, ast.expr]:
    return {
        key.value: value
        for key, value in zip(mapping.keys, mapping.values, strict=True)
        if isinstance(key, ast.Constant) and isinstance(key.value, str)
    }


def _call_texts(call: ast.Call) -> Iterator[ast.expr]:
    arguments = {keyword.arg: keyword.value for keyword in call.keywords if keyword.arg is not None}
    yield from _message_texts(arguments)
    prompts = _PROMPT_ARGUMENTS
    if "model" in arguments or terminal_name(call.func) == "Agent":
        prompts |= _PROMPT_ARGUMENTS_BESIDE_MODEL
    yield from (arguments[name] for name in prompts & arguments.keys())
    field = _TEXT_FIELD_OF_CLASS.get(terminal_name(call.func) or "")
    if field is not None and field in arguments:
        yield arguments[field]


def _message_texts(fields: Mapping[str, ast.expr]) -> Iterator[ast.expr]:
    match fields:
        case {"role": ast.Constant(value=str() as role), "content": content} if role in _ROLES:
            yield content
        case {"type": ast.Constant(value=str() as kind)}:
            name = _TEXT_FIELD_OF_TYPE.get(kind)
            if name is not None and name in fields:
                yield fields[name]
        case _:
            return


def _returns_escaped(function: ast.FunctionDef, imports: ImportIndex) -> bool:
    return not function.decorator_list and any(
        isinstance(node, ast.Return) and isinstance(node.value, ast.Call) and _escapes(node.value, imports)
        for node in own_scope(function)
    )


def _escapes(call: ast.Call, imports: ImportIndex) -> bool:
    return (
        imports.resolved_symbol(call.func, sources=_JSON) == "dumps"
        and not any(keyword.arg in {None, "ensure_ascii"} for keyword in call.keywords)
        and bool(call.args)
        and not _is_ascii_value(call.args[0])
    )


def _is_ascii_value(value: ast.expr) -> bool:
    match value:
        case ast.Constant(value=constant):
            return not isinstance(constant, str) or constant.isascii()
        case ast.List(elts=parts) | ast.Tuple(elts=parts):
            return all(_is_ascii_value(part) for part in parts)
        case ast.Dict(keys=keys, values=values):
            return all(key is not None and _is_ascii_value(key) for key in keys) and all(map(_is_ascii_value, values))
        case ast.UnaryOp(operand=operand):
            return _is_ascii_value(operand)
        case ast.Call(func=ast.Attribute(attr="model_json_schema")):
            return True
        case _:
            return False
