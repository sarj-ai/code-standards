from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import PurePosixPath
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
from sarj_python_lint.rules._ast_names import terminal_name
from sarj_python_lint.rules._model_scope import field_statements, parse_annotation, pydantic_models
from sarj_python_lint.rules._paths import is_test_path


if TYPE_CHECKING:
    from collections.abc import Iterator

    from sarj_python_lint._file_context import PythonFileContext


_TYPING: Final = frozenset({"typing", "typing_extensions"})
_PYDANTIC_DATACLASS: Final = frozenset({"pydantic.dataclasses.dataclass", "pydantic.dataclasses.dataclasses.dataclass"})
_REBUILD_CALLS: Final = frozenset({"model_rebuild", "update_forward_refs"})
_MESSAGE = (
    "{owner} annotates `{field}` with {names}, imported only under `TYPE_CHECKING`. Pydantic and FastAPI evaluate "
    "annotations at runtime, so the name is undefined when the model or route is built; import it at runtime."
)
_BAD = (
    "from typing import TYPE_CHECKING\n"
    "from pydantic import BaseModel\n"
    "if TYPE_CHECKING:\n"
    "    from decimal import Decimal\n"
    "class Invoice(BaseModel):\n"
    "    total: Decimal\n"
)
_GOOD = "from decimal import Decimal\nfrom pydantic import BaseModel\nclass Invoice(BaseModel):\n    total: Decimal\n"


@dataclass(frozen=True, slots=True)
class _Position:
    owner: str
    field: str
    annotation: ast.expr
    statement: ast.stmt


@final
class NoTypeCheckingOnlyModelAnnotation(Rule):
    id = "no-type-checking-only-model-annotation"
    code = "SARJ680"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Annotations of Pydantic models and FastAPI routes must not use names imported only under TYPE_CHECKING.",
        rationale=(
            "Pydantic resolves field annotations when a model is built and FastAPI resolves route annotations when a "
            "route is registered. A name imported only under `TYPE_CHECKING` does not exist then, so the model stays "
            "unusable or the import fails, and type checkers and linters that move imports under `TYPE_CHECKING` "
            "hide the problem until the code runs."
        ),
        remediation=(
            "Import the name at runtime, outside the `TYPE_CHECKING` block, for every annotation that a model field "
            "or a route parameter or return type uses."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Names are those imported inside a module-level `if TYPE_CHECKING:` body and not also bound at module "
                "level outside it. Checked scopes are annotated public fields of same-file Pydantic models and "
                "settings (including through same-file bases), Pydantic dataclasses and FastAPI route functions; "
                "a quoted name counts only in a file with `from __future__ import annotations`, because an explicit quoted forward reference is a deliberate deferral that another module may complete."
            ),
            (
                "Standard-library dataclasses are not inspected because their annotations are not evaluated when the "
                "class is created. A route whose decorator passes `response_model` (even None) is not checked for its return annotation, because FastAPI then ignores it. A file with a `model_rebuild` or `update_forward_refs` call abstains for its models, since the name may be "
                "supplied at that call."
            ),
            "Tests and generated files are excluded.",
        ),
        examples=(
            RuleExample(
                example_id="type-checking-only-field-type",
                title="A model field uses a name imported only for type checking",
                outcome=ExampleOutcome.MATCH,
                files=(ExampleFile.python("app/models.py", _BAD),),
                focus_path=PurePosixPath("app/models.py"),
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="runtime-field-type",
                title="The field type is imported at runtime",
                outcome=ExampleOutcome.NO_MATCH,
                files=(ExampleFile.python("app/models.py", _GOOD),),
                focus_path=PurePosixPath("app/models.py"),
                expected_count=0,
                public=True,
            ),
        ),
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            context.tree is None
            or context.generated
            or is_test_path(context.path)
            or "TYPE_CHECKING" not in context.symbol_source
        ):
            return []
        lazy = _checking_only_names(context)
        if not lazy:
            return []
        deferred = _has_future_annotations(context)
        findings: list[Diagnostic] = []
        for position in _annotated_positions(context):
            statement = position.statement
            used = sorted(_used_names(position.annotation, deferred=deferred) & lazy)
            if not used or context.suppressions.is_suppressed(statement.lineno, self.code):
                continue
            names = ", ".join(f"`{name}`" for name in used)
            findings.append(
                Diagnostic(
                    context.path,
                    statement.lineno,
                    statement.col_offset + 1,
                    self.code,
                    _MESSAGE.format(owner=position.owner, field=position.field, names=names),
                    severity=Severity.WARNING,
                )
            )
        return findings


def _checking_only_names(context: PythonFileContext) -> frozenset[str]:
    tree = context.tree
    if tree is None:
        return frozenset()
    lazy: set[str] = set()
    runtime: set[str] = set()
    pending: list[ast.stmt] = list(tree.body)
    while pending:
        statement = pending.pop()
        if isinstance(statement, ast.If) and context.module_imports.resolves(
            statement.test, sources=_TYPING, symbol="TYPE_CHECKING"
        ):
            lazy.update(_import_names(statement.body))
            pending.extend(statement.orelse)
            continue
        runtime.update(_bound_names(statement))
        if isinstance(statement, ast.If | ast.Try | ast.With):
            pending.extend(_nested_blocks(statement))
    return frozenset(lazy - runtime)


def _nested_blocks(statement: ast.If | ast.Try | ast.With) -> Iterator[ast.stmt]:
    yield from statement.body
    match statement:
        case ast.If(orelse=orelse):
            yield from orelse
        case ast.Try(handlers=handlers, orelse=orelse, finalbody=finalbody):
            for handler in handlers:
                yield from handler.body
            yield from orelse
            yield from finalbody
        case _:
            return


def _import_names(statements: list[ast.stmt]) -> Iterator[str]:
    for statement in statements:
        if isinstance(statement, ast.Import | ast.ImportFrom):
            for alias in statement.names:
                if alias.name != "*":
                    yield alias.asname or alias.name.partition(".")[0]


def _bound_names(statement: ast.stmt) -> Iterator[str]:
    match statement:
        case ast.Import(names=names) | ast.ImportFrom(names=names):
            for alias in names:
                yield alias.asname or alias.name.partition(".")[0]
        case ast.ClassDef(name=name) | ast.FunctionDef(name=name) | ast.AsyncFunctionDef(name=name):
            yield name
        case ast.Assign(targets=targets):
            for target in targets:
                yield from (node.id for node in ast.walk(target) if isinstance(node, ast.Name))
        case ast.AnnAssign(target=ast.Name(id=name)):
            yield name
        case _:
            return


def _annotated_positions(context: PythonFileContext) -> Iterator[_Position]:
    models = pydantic_models(context)
    if not _rebuilds_models(context):
        for model in models.values():
            for field in field_statements(model.node):
                yield _Position(f"Model `{model.node.name}`", ast.unparse(field.target), field.annotation, field)
    for node in context.nodes(ast.ClassDef):
        if node.name not in models and _is_pydantic_dataclass(context, node):
            for field in field_statements(node):
                yield _Position(f"Dataclass `{node.name}`", ast.unparse(field.target), field.annotation, field)
    for function in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef):
        if context.fastapi.routes(function):
            yield from _route_annotations(function, evaluates_return=_fastapi_reads_return_annotation(function))


def _rebuilds_models(context: PythonFileContext) -> bool:
    return any(terminal_name(call.func) in _REBUILD_CALLS for call in context.nodes(ast.Call))


def _fastapi_reads_return_annotation(function: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    return not any(
        isinstance(decorator, ast.Call)
        and any(keyword.arg in {"response_model", None} for keyword in decorator.keywords)
        for decorator in function.decorator_list
    )


def _route_annotations(
    function: ast.FunctionDef | ast.AsyncFunctionDef, *, evaluates_return: bool
) -> Iterator[_Position]:
    owner = f"Route `{function.name}`"
    for argument in (*function.args.posonlyargs, *function.args.args, *function.args.kwonlyargs):
        if argument.annotation is not None:
            yield _Position(owner, argument.arg, argument.annotation, function)
    if function.returns is not None and evaluates_return:
        yield _Position(owner, "return", function.returns, function)


def _is_pydantic_dataclass(context: PythonFileContext, node: ast.ClassDef) -> bool:
    return any(
        context.module_imports.resolved_qualified_name(decorator.func if isinstance(decorator, ast.Call) else decorator)
        in _PYDANTIC_DATACLASS
        for decorator in node.decorator_list
    )


def _has_future_annotations(context: PythonFileContext) -> bool:
    return any(
        isinstance(node, ast.ImportFrom)
        and node.module == "__future__"
        and any(a.name == "annotations" for a in node.names)
        for node in (context.tree.body if context.tree is not None else [])
    )


def _used_names(annotation: ast.expr, *, deferred: bool) -> frozenset[str]:
    names: set[str] = set()
    pending: list[ast.AST] = [annotation]
    while pending:
        node = pending.pop()
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            parsed = parse_annotation(node)
            if deferred and parsed is not None and parsed is not node:
                pending.append(parsed)
            continue
        if isinstance(node, ast.Name):
            names.add(node.id)
        pending.extend(ast.iter_child_nodes(node))
    return frozenset(names)
