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
from sarj_python_lint.rules._imports import ImportIndex


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


_JSON = frozenset({"json"})
_ENCODERS = frozenset({"dump", "dumps"})
_REJECT = """import json

import pydantic


def _dump_tool_json(value: object, *, indent: int | None = None) -> str:
    unescaped = json.dumps(value, ensure_ascii=False, indent=indent, default=pydantic.BaseModel.model_dump)
    return unescaped.encode("utf-8", "backslashreplace").decode("utf-8")
"""
_ACCEPT = """import pydantic_core


def _dump_tool_json(value: object, *, indent: int | None = None) -> str:
    return pydantic_core.to_json(value, indent=indent).decode()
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
        default_level=Severity.WARNING,
        summary="json.dumps uses a Pydantic model_dump as its default encoder.",
        rationale=(
            "`model_dump()` defaults to Python mode, so a nested `datetime`, `UUID`, `Decimal` or enum comes back "
            "as that object and `json.dumps` raises `TypeError` on it. The encoder works only while no model "
            "carries such a field."
        ),
        remediation=(
            "Serialise with Pydantic: `pydantic_core.to_json(value)` or `TypeAdapter(T).dump_json(value)`, both of "
            "which emit UTF-8 JSON in JSON mode. If `json.dumps` must stay, pass "
            '`default=lambda model: model.model_dump(mode="json")`.'
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Only stdlib `json.dump` and `json.dumps` calls are checked. The `default` keyword must be an attribute named `model_dump`, or a one-parameter lambda that calls `model_dump()` on its parameter without `mode='json'`.",
            "The receiver is not resolved to a Pydantic model; the `model_dump` name is the evidence. There is no automatic fix because the replacement changes escaping and key order options.",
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
                example_id="pydantic-core-to-json",
                title="Pydantic serialises the value in JSON mode",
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
                    severity=Severity.WARNING,
                    message=(
                        "`model_dump()` returns Python objects, so a nested datetime, UUID or Decimal makes this "
                        "`json` call raise; serialise with `pydantic_core.to_json` or `TypeAdapter.dump_json`."
                    ),
                )
            )
        return findings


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
