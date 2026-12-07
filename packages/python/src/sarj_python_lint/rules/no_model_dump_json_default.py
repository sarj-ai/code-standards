from __future__ import annotations

import ast
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, ClassVar, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleFile,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._ast_names import root_name
from sarj_python_lint.rules._imports import ImportIndex, ambiguous_import_names


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rule_base import DiagnosticSeverity


_JSON = frozenset({"json"})
_ENCODERS = frozenset({"dump", "dumps"})
_REJECT = """import json

import pydantic


def _dump_tool_json(value: object, *, indent: int | None = None) -> str:
    unescaped = json.dumps(value, ensure_ascii=False, indent=indent, default=pydantic.BaseModel.model_dump)
    return unescaped.encode("utf-8", "backslashreplace").decode("utf-8")
"""
_ACCEPT = """import json

import pydantic


def _dump_tool_model(model: pydantic.BaseModel) -> object:
    dumped = pydantic.BaseModel.model_dump(model)
    try:
        json.dumps(dumped)
    except TypeError:
        return pydantic.BaseModel.model_dump(model, mode="json")
    return dumped


def _dump_tool_json(value: object, *, indent: int | None = None) -> str:
    unescaped = json.dumps(value, ensure_ascii=False, indent=indent, default=_dump_tool_model)
    return unescaped.encode("utf-8", "backslashreplace").decode("utf-8")
"""
_LAMBDA = """from json import dumps


def encode(value: object) -> str:
    return dumps(value, default=lambda model: model.model_dump())
"""
_JSON_MODE = """from json import dumps


def encode(value: object) -> str:
    return dumps(value, default=lambda model: model.model_dump(mode="json"))
"""


@final
class NoModelDumpJsonDefault(Rule):
    id = "no-model-dump-json-default"
    code = "SARJ762"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="json.dumps uses a Pydantic model_dump as its default encoder.",
        rationale=(
            "`model_dump()` defaults to Python mode, so a nested `datetime`, `UUID`, `Decimal` or enum comes back "
            "as that object and `json.dumps` raises `TypeError` on it. The encoder works only while no model "
            "carries such a field."
        ),
        remediation=(
            'Use `mode="json"` in the model callback to keep the stdlib encoder and its options. If JSON mode changes '
            "existing output, retry only model dumps the stdlib encoder cannot serialize. Use `pydantic_core.to_json(value)` "
            "or `TypeAdapter(T).dump_json(value)` when Pydantic's output format and input handling fit the caller."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Only stdlib `json.dump` and `json.dumps` calls are checked. The `default` keyword must be an attribute named `model_dump`, or a one-parameter lambda that calls `model_dump()` on its parameter without `mode='json'`.",
            "Errors require an import-resolved `pydantic.BaseModel.model_dump` callback. A visibly JSON-safe literal payload, another receiver or a lambda remains advisory.",
            "Payload types and model field serializers are not inferred. There is no automatic fix because JSON mode may change the serialized representation of model fields.",
        ),
        examples=(
            RuleExample(
                example_id="unbound-model-dump-default",
                title="json.dumps encodes models with BaseModel.model_dump",
                outcome=ExampleOutcome.MATCH,
                files=(ExampleFile.python("app/tools.py", _REJECT),),
                focus_path=PurePosixPath("app/tools.py"),
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="json-mode-model-dump-default",
                title="The stdlib encoder retries unsupported model dumps in JSON mode",
                outcome=ExampleOutcome.NO_MATCH,
                files=(ExampleFile.python("app/tools.py", _ACCEPT),),
                focus_path=PurePosixPath("app/tools.py"),
                expected_count=0,
                public=True,
            ),
            RuleExample(
                example_id="lambda-model-dump-default",
                title="A lambda default calls model_dump in Python mode",
                outcome=ExampleOutcome.MATCH,
                files=(ExampleFile.python("app/encode.py", _LAMBDA),),
                focus_path=PurePosixPath("app/encode.py"),
                expected_count=1,
                public=False,
            ),
            RuleExample(
                example_id="lambda-json-mode-default",
                title="A lambda default dumps in JSON mode",
                outcome=ExampleOutcome.NO_MATCH,
                files=(ExampleFile.python("app/encode.py", _JSON_MODE),),
                focus_path=PurePosixPath("app/encode.py"),
                expected_count=0,
                public=False,
            ),
        ),
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.tree is None or "model_dump" not in context.source:
            return []
        imports = ImportIndex.from_tree(context.tree)
        ambiguous = ambiguous_import_names(context)
        findings: list[Diagnostic] = []
        for call in context.nodes(ast.Call):
            if imports.resolved_symbol(call.func, sources=_JSON) not in _ENCODERS:
                continue
            default = next((keyword.value for keyword in call.keywords if keyword.arg == "default"), None)
            if (
                default is None
                or not _python_mode_dump(default)
                or context.suppressions.is_suppressed(default.lineno, self.code)
            ):
                continue
            findings.append(
                Diagnostic(
                    path=context.path,
                    line=default.lineno,
                    col=default.col_offset + 1,
                    code=self.code,
                    severity=_severity(call, default, imports, ambiguous),
                    message=(
                        "`model_dump()` returns Python objects, so a nested datetime, UUID or Decimal makes this "
                        "`json` call raise; serialise with `pydantic_core.to_json` or `TypeAdapter.dump_json`."
                    ),
                )
            )
        return findings


def _severity(call: ast.Call, default: ast.expr, imports: ImportIndex, ambiguous: frozenset[str]) -> DiagnosticSeverity:
    match default:
        case ast.Attribute(value=receiver) if (
            imports.resolved_qualified_name(receiver) == "pydantic.BaseModel"
            and ambiguous.isdisjoint(("*", root_name(call.func), root_name(receiver)))
            and not _json_literal(_payload(call))
        ):
            return Severity.ERROR
        case _:
            return Severity.WARNING


def _payload(call: ast.Call) -> ast.expr | None:
    if call.args:
        return call.args[0]
    return next((keyword.value for keyword in call.keywords if keyword.arg == "obj"), None)


def _json_literal(node: ast.expr | None) -> bool:
    match node:
        case ast.Constant(value=None | bool() | int() | float() | str()):
            return True
        case ast.List(elts=elements) | ast.Tuple(elts=elements):
            return all(_json_literal(element) for element in elements)
        case ast.Dict(keys=keys, values=values):
            return all(isinstance(key, ast.Constant) and _json_literal(key) for key in keys) and all(
                _json_literal(value) for value in values
            )
        case _:
            return False


def _python_mode_dump(default: ast.expr) -> bool:
    match default:
        case ast.Attribute(attr="model_dump"):
            return True
        case ast.Lambda(
            args=ast.arguments(posonlyargs=[], args=[ast.arg(arg=parameter)], vararg=None, kwonlyargs=[], kwarg=None),
            body=ast.Call(func=ast.Attribute(value=ast.Name(id=receiver), attr="model_dump"), keywords=keywords),
        ):
            return receiver == parameter and not any(keyword.arg == "mode" for keyword in keywords)
        case _:
            return False
