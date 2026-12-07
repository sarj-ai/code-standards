from __future__ import annotations

import ast
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Final, final, override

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
from sarj_python_lint.rules._paths import is_generated, is_test_path, is_test_support_path


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


_PATH = "app/batch_router.py"
_IMPORTS = "from app.models import ActiveBatchSettings, Batch\n\n\n"
_BAD = _IMPORTS + (
    "def updated_settings(batch: Batch, updates: dict[str, object]) -> ActiveBatchSettings:\n"
    "    return ActiveBatchSettings.model_validate(\n"
    "        {\n"
    "            **batch.settings.model_dump(),\n"
    "            **updates,\n"
    "        }\n"
    "    )\n"
)
_GOOD = _IMPORTS + (
    "def updated_settings(batch: Batch, max_concurrency: int) -> ActiveBatchSettings:\n"
    "    return batch.settings.model_copy(update={'max_concurrency': max_concurrency})\n"
)
_JSON = (
    "from app.models import JsonObject, Proof\n\n\n"
    "def projection(proof: Proof) -> JsonObject:\n"
    "    return JsonObject.model_validate(proof.model_dump(mode='json'))\n"
)
_DUMPS: Final[dict[str, str]] = {"model_validate": "model_dump", "model_validate_json": "model_dump_json"}


@final
class NoModelDumpRevalidate(Rule):
    id = "no-model-dump-revalidate"
    code = "SARJ771"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Copy or project a Pydantic model instead of re-validating its model_dump().",
        rationale=(
            "Dumping a validated model to a dict and validating the dict again throws away the types: merged keys "
            "are strings, so a renamed field fails only at runtime, and every field is parsed again although it "
            "was already valid."
        ),
        remediation=(
            "Use `source.model_copy(update=...)` when the result has the source's type, "
            "`Target.model_validate(source, from_attributes=True)` to project one model onto another, or embed "
            "the source model in the target instead of copying its fields."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Reports a `.model_validate(...)` call whose argument is a `.model_dump(...)` call, a dict display "
                "that unpacks one with `**`, or a `|` merge with one, and a `.model_validate_json(...)` call whose "
                "argument is a `.model_dump_json(...)` call. Calls are matched by method name; the receiver's type "
                "is not resolved."
            ),
            (
                "A `model_dump(mode='json')` argument is skipped, because its target is usually a JSON container "
                "rather than a domain model. A dump assigned to a variable first, or nested as one field's value, "
                "is not reported."
            ),
            "Tests and test support are skipped: a serialization round trip is what many tests assert. There is no automatic fix: whether the result keeps the source's type decides between model_copy and from_attributes.",
        ),
        examples=(
            RuleExample(
                example_id="patch-merged-through-dict",
                title="Settings are merged through model_dump() and validated again",
                outcome=ExampleOutcome.MATCH,
                files=(ExampleFile.python(_PATH, _BAD),),
                focus_path=PurePosixPath(_PATH),
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="model-copy-update",
                title="The model is copied with an update",
                outcome=ExampleOutcome.NO_MATCH,
                files=(ExampleFile.python(_PATH, _GOOD),),
                focus_path=PurePosixPath(_PATH),
                expected_count=0,
                public=True,
            ),
            RuleExample(
                example_id="json-container",
                title="A JSON-mode dump is wrapped in a JSON container",
                outcome=ExampleOutcome.NO_MATCH,
                files=(ExampleFile.python("app/proofs.py", _JSON),),
                focus_path=PurePosixPath("app/proofs.py"),
                expected_count=0,
                public=False,
            ),
        ),
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.tree is None or "model_dump" not in context.source or not _production(context.path, context.source):
            return []
        findings: list[Diagnostic] = []
        for node in context.nodes(ast.Call):
            match node.func:
                case ast.Attribute(value=receiver, attr="model_validate" | "model_validate_json" as method) if (
                    node.args
                ):
                    source = _dump_source(node.args[0], _DUMPS[method])
                case _:
                    continue
            if source is None or context.suppressions.is_suppressed(node.lineno, self.code):
                continue
            target, origin = ast.unparse(receiver), ast.unparse(source)
            findings.append(
                Diagnostic(
                    path=context.path,
                    line=node.lineno,
                    col=node.col_offset + 1,
                    code=self.code,
                    severity=Severity.WARNING,
                    message=(
                        f"`{target}.{method}` re-validates `{origin}.{_DUMPS[method]}()`; use "
                        f"`{origin}.model_copy(update=...)` for the same type, or "
                        f"`{target}.model_validate({origin}, from_attributes=True)` to project it."
                    ),
                )
            )
        return findings


def _production(path: Path, source: str) -> bool:
    return not (path.suffix == ".pyi" or is_test_path(path) or is_test_support_path(path) or is_generated(path, source))


def _dump_source(expression: ast.expr, dump: str) -> ast.expr | None:
    match expression:
        case ast.Call(func=ast.Attribute(value=source, attr=attr), keywords=keywords) if attr == dump:
            return None if any(_json_mode(keyword) for keyword in keywords) else source
        case ast.Dict(keys=keys, values=values) if dump == "model_dump":
            return _first_dump([value for key, value in zip(keys, values, strict=True) if key is None])
        case ast.BinOp(left=left, op=ast.BitOr(), right=right) if dump == "model_dump":
            return _first_dump([left, right])
        case _:
            return None


def _first_dump(candidates: list[ast.expr]) -> ast.expr | None:
    sources = (_dump_source(candidate, "model_dump") for candidate in candidates)
    return next((source for source in sources if source is not None), None)


def _json_mode(keyword: ast.keyword) -> bool:
    match keyword:
        case ast.keyword(arg="mode", value=ast.Constant(value="json")):
            return True
        case _:
            return False
