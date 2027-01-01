import ast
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
from sarj_python_lint.rules._imports import ImportIndex
from sarj_python_lint.rules._paths import is_test_path


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence

    from sarj_python_lint._file_context import PythonFileContext


_JSON: Final = frozenset({"json", "json.decoder"})
_PYDANTIC: Final = frozenset({"pydantic", "pydantic_core"})
_DECODE_ERROR: Final = "UnicodeDecodeError"
_COVERS_DECODE_ERROR: Final = frozenset({_DECODE_ERROR, "UnicodeError", "ValueError", "Exception", "BaseException"})
_REJECT = """from json import JSONDecodeError

import httpx


def error_code(response: httpx.Response) -> str | None:
    try:
        body = response.json()
    except JSONDecodeError:
        return None
    return body.get("code")
"""
_ACCEPT = """from json import JSONDecodeError

import httpx


def error_code(response: httpx.Response) -> str | None:
    try:
        body = response.json()
    except (JSONDecodeError, UnicodeDecodeError):
        return None
    return body.get("code")
"""
_REJECT_FILE = """from pathlib import Path

from pydantic import BaseModel, ValidationError


class Settings(BaseModel):
    region: str = "default"


def load(path: Path) -> Settings:
    try:
        return Settings.model_validate_json(path.read_text(encoding="utf-8"))
    except (OSError, ValidationError):
        return Settings()
"""
_ACCEPT_FILE = """from pathlib import Path

from pydantic import BaseModel, ValidationError


class Settings(BaseModel):
    region: str = "default"


def load(path: Path) -> Settings:
    try:
        return Settings.model_validate_json(path.read_bytes())
    except (OSError, ValidationError):
        return Settings()
"""


@final
class NoPartialJsonGuard(Rule):
    id = "no-partial-json-guard"
    code = "SARJ882"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="A try that reads JSON from bytes catches a syntax error but not bytes that are not UTF-8.",
        rationale=(
            "Reading JSON from a response or a file decodes the bytes first. Bytes that are not UTF-8 raise "
            "`UnicodeDecodeError`, which is a `ValueError` but not a `JSONDecodeError` or a Pydantic "
            "`ValidationError`. A proxy's error page in a legacy encoding then escapes the guard that was written "
            "for exactly such a page."
        ),
        remediation=(
            "Catch `UnicodeDecodeError` too. With Pydantic, pass `read_bytes()` to `model_validate_json` instead: "
            "it reports such bytes as a `ValidationError`."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Reads checked: `.json()` without arguments in a module that imports httpx, no requests module, and defines no `json` method; `json.loads` of a direct `read_text()`, `read_bytes()` or `await request.body()`; and Pydantic's JSON validation of a direct UTF-8 `read_text()`.",
            "The receiver of `.json()` is not resolved, so another client's response in a module that also imports httpx is reported.",
            "Text or bytes that reach the parser through a variable, `json.load`, `contextlib.suppress`, and tests are not checked.",
            "A guard is accepted when an enclosing `try` in the same function catches `UnicodeDecodeError`, when it ends by raising the same error again, or when it names a variable or constant that holds the exception types.",
            "`read_bytes()` is not advised for `utf-8-sig`, because Pydantic rejects a byte order mark.",
        ),
        examples={
            "error-page-escapes": RuleExample(
                title="An error page that is not UTF-8 escapes",
                outcome=ExampleOutcome.MATCH,
                files={"app/client.py": _REJECT},
                focus_path="app/client.py",
                expected_count=1,
                public=True,
            ),
            "error-page-is-handled": RuleExample(
                title="Both failures give the same answer",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/client.py": _ACCEPT},
                focus_path="app/client.py",
                expected_count=0,
                public=True,
            ),
            "settings-text-escapes": RuleExample(
                title="The file is decoded before Pydantic sees it",
                outcome=ExampleOutcome.MATCH,
                files={"app/settings.py": _REJECT_FILE},
                focus_path="app/settings.py",
                expected_count=1,
                public=False,
            ),
            "settings-bytes-are-validated": RuleExample(
                title="Pydantic decodes the file itself",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/settings.py": _ACCEPT_FILE},
                focus_path="app/settings.py",
                expected_count=0,
                public=False,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.tree is None or is_test_path(context.path):
            return []
        imports = ImportIndex.from_tree(context.tree, module_scope_only=True)
        response_json_decodes = _reads_httpx_responses(context)
        findings: list[Diagnostic] = []
        for call in context.nodes(ast.Call):
            expected = _parser_errors(call, imports, response_json_decodes=response_json_decodes)
            if (
                not expected
                or not _escapes(call, expected, imports, context.parents)
                or context.suppressions.is_suppressed(call.lineno, self.code)
            ):
                continue
            remedy = (
                "pass `read_bytes()` so Pydantic reports it as a `ValidationError`"
                if "ValidationError" in expected
                else f"catch `{_DECODE_ERROR}` too"
            )
            findings.append(
                Diagnostic(
                    path=context.path,
                    line=call.lineno,
                    col=call.col_offset + 1,
                    code=self.code,
                    severity=Severity.WARNING,
                    message=f"Bytes that are not UTF-8 raise `{_DECODE_ERROR}` here, which this guard does not catch; {remedy}.",
                )
            )
        return findings


def _reads_httpx_responses(context: PythonFileContext) -> bool:
    modules: set[str] = set()
    for node in context.nodes(ast.Import, ast.ImportFrom):
        match node:
            case ast.Import(names=names):
                modules.update(alias.name for alias in names)
            case ast.ImportFrom(module=str(module), names=names, level=0):
                modules.update(f"{module}.{alias.name}" for alias in names)
            case _:
                continue
    return (
        any(module.partition(".")[0] == "httpx" for module in modules)
        and not any(
            "requests" in module.split(".") and module.partition(".")[0] not in {"fastapi", "starlette"}
            for module in modules
        )
        and not any(node.name == "json" for node in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef))
    )


def _parser_errors(call: ast.Call, imports: ImportIndex, *, response_json_decodes: bool) -> frozenset[str]:
    match call:
        case ast.Call(func=ast.Attribute(attr="json"), args=[], keywords=[]) if response_json_decodes:
            return frozenset({"JSONDecodeError"})
        case ast.Call(func=function, args=[source, *_]) if imports.resolves(
            function, sources=_JSON, symbol="loads"
        ) and (_is_utf8_text(source) or _is_raw_bytes(source)):
            return frozenset({"JSONDecodeError"})
        case ast.Call(func=ast.Attribute(attr="model_validate_json" | "validate_json"), args=[source, *_]) if (
            _is_utf8_text(source) and not _drops_byte_order_mark(source)
        ):
            return frozenset({"ValidationError"})
        case _:
            return frozenset()


def _is_utf8_text(source: ast.expr) -> bool:
    match source:
        case ast.Call(func=ast.Attribute(attr="read_text"), args=[], keywords=[]):
            return True
        case (
            ast.Call(
                func=ast.Attribute(attr="read_text"),
                args=[],
                keywords=[ast.keyword(arg="encoding", value=ast.Constant(value=str(encoding)))],
            )
            | ast.Call(
                func=ast.Attribute(attr="read_text"),
                args=[ast.Constant(value=str(encoding))],
                keywords=[],
            )
        ):
            return encoding.lower().replace("_", "-") in {"utf-8", "utf8", "utf-8-sig"}
        case _:
            return False


def _drops_byte_order_mark(source: ast.expr) -> bool:
    return "sig" in ast.unparse(source).lower().rpartition("read_text")[2]


def _is_raw_bytes(source: ast.expr) -> bool:
    match source:
        case (
            ast.Call(func=ast.Attribute(attr="read_bytes"), args=[], keywords=[])
            | ast.Await(value=ast.Call(func=ast.Attribute(attr="body"), args=[], keywords=[]))
        ):
            return True
        case _:
            return False


def _escapes(
    call: ast.Call, expected: frozenset[str], imports: ImportIndex, parents: Mapping[ast.AST, ast.AST]
) -> bool:
    guarded = False
    for handlers in _guards(call, parents):
        caught = [item for handler in handlers for item in _caught(handler)]
        if any(_may_cover_decode_error(item) for item in caught):
            return False
        guarded = guarded or any(
            not _only_reraises(handler) and any(_is_parser_error(item, expected, imports) for item in _caught(handler))
            for handler in handlers
        )
    return guarded


def _guards(call: ast.Call, parents: Mapping[ast.AST, ast.AST]) -> Iterator[Sequence[ast.ExceptHandler]]:
    node: ast.AST = call
    while (parent := parents.get(node)) is not None and not isinstance(
        parent, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda | ast.ClassDef
    ):
        if isinstance(parent, ast.Try | ast.TryStar) and node in parent.body:
            yield parent.handlers
        node = parent


def _caught(handler: ast.ExceptHandler) -> Sequence[ast.expr | None]:
    match handler.type:
        case ast.Tuple(elts=elements):
            return elements
        case caught:
            return [caught]


def _may_cover_decode_error(item: ast.expr | None) -> bool:
    match item:
        case ast.Name(id=name) | ast.Attribute(attr=name):
            return name in _COVERS_DECODE_ERROR or name.isupper() or name[0].islower()
        case _:
            return True


def _is_parser_error(item: ast.expr | None, expected: frozenset[str], imports: ImportIndex) -> bool:
    return item is not None and (
        ("JSONDecodeError" in expected and imports.resolves(item, sources=_JSON, symbol="JSONDecodeError"))
        or ("ValidationError" in expected and imports.resolves(item, sources=_PYDANTIC, symbol="ValidationError"))
    )


def _only_reraises(handler: ast.ExceptHandler) -> bool:
    match handler.body:
        case [*_, ast.Raise(exc=None)]:
            return True
        case _:
            return False
