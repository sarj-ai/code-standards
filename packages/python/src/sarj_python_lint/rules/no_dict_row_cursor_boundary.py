import ast
from typing import TYPE_CHECKING, final, override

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


if TYPE_CHECKING:
    from collections.abc import Iterator

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._imports import ImportIndex


_CURSORS = frozenset(
    {
        f"{module}.{name}"
        for module in (
            "psycopg",
            "psycopg.cursor",
            "psycopg.cursor_async",
            "psycopg.server_cursor",
            "psycopg.client_cursor",
        )
        for name in ("Cursor", "AsyncCursor", "ServerCursor", "AsyncServerCursor", "ClientCursor", "AsyncClientCursor")
    }
)
_DICT_ROWS = frozenset({"psycopg.rows.DictRow", "typing.Dict"})
_MESSAGE = (
    "This Psycopg cursor type hands dictionary rows across a function boundary, so readers fall back to untyped "
    "`row[...]` lookups. Give each reading query a typed row with `class_row(Model)`; type a cursor the callee only "
    "executes or forwards as `AsyncCursor[object]` (rows are covariant)."
)

_BAD = """from psycopg import AsyncCursor


async def latest(cursor: AsyncCursor[dict[str, object]]) -> dict[str, object] | None:
    await cursor.execute("SELECT id, number FROM version ORDER BY number DESC LIMIT 1")
    return await cursor.fetchone()
"""
_GOOD = """from psycopg import AsyncCursor


async def latest(cursor: AsyncCursor[Version]) -> Version | None:
    await cursor.execute("SELECT id, number FROM version ORDER BY number DESC LIMIT 1")
    return await cursor.fetchone()
"""


@final
class NoDictRowCursorBoundary(Rule):
    id = "no-dict-row-cursor-boundary"
    code = "SARJ756"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Do not pass a dictionary-row Psycopg cursor between functions.",
        rationale=(
            "A cursor typed `Cursor[dict[...]]` crossing a parameter or return annotation spreads untyped row "
            "dictionaries through the callers: every reader repeats `row['column']` lookups and `str()`/`isinstance` "
            "coercions instead of reading the fields of one parsed record."
        ),
        remediation=(
            "Fetch each query through `cursor(row_factory=class_row(Model))` (or a typed row maker) where it runs, and "
            "pass the typed records or a cursor typed with the record model. A callee that only executes statements "
            "or reads `rowcount` takes `Cursor[object]`/`AsyncCursor[object]`, which accepts any row type."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Reports parameter, return and annotated attribute types of non-test code that subscript a resolved "
                "Psycopg cursor class with `dict[...]`, `typing.Dict[...]` or `psycopg.rows.DictRow`."
            ),
            (
                "A dictionary-row cursor created and consumed inside one function is left to `prefer-class-row`; "
                "string annotations and unresolved cursor names are not inspected."
            ),
        ),
        examples={
            "dict-row-cursor-parameter": RuleExample(
                title="A dictionary-row cursor is passed to a helper",
                outcome=ExampleOutcome.MATCH,
                files={"app/version_store.py": _BAD},
                focus_path="app/version_store.py",
                expected_count=1,
                public=True,
            ),
            "typed-row-cursor-parameter": RuleExample(
                title="The cursor yields typed records",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/version_store.py": _GOOD},
                focus_path="app/version_store.py",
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
            or "psycopg" not in context.symbol_source
        ):
            return []
        imports = context.annotation_imports
        findings = [
            Diagnostic(context.path, node.lineno, node.col_offset + 1, self.code, _MESSAGE, severity=Severity.WARNING)
            for annotation in _annotations(tree)
            for node in ast.walk(annotation)
            if isinstance(node, ast.Subscript)
            and _dict_row_cursor(node, imports)
            and not context.suppressions.is_suppressed(node.lineno, self.code)
        ]
        return sorted(findings, key=lambda finding: (finding.line, finding.col))


def _annotations(tree: ast.Module) -> Iterator[ast.expr]:
    for node in ast.walk(tree):
        match node:
            case ast.FunctionDef() | ast.AsyncFunctionDef():
                arguments = node.args
                every = (
                    *arguments.posonlyargs,
                    *arguments.args,
                    *arguments.kwonlyargs,
                    arguments.vararg,
                    arguments.kwarg,
                )
                yield from (argument.annotation for argument in every if argument is not None and argument.annotation)
                if node.returns is not None:
                    yield node.returns
            case ast.AnnAssign(target=ast.Attribute()):
                yield node.annotation
            case _:
                pass


def _dict_row_cursor(node: ast.Subscript, imports: ImportIndex) -> bool:
    if imports.resolved_qualified_name(node.value) not in _CURSORS:
        return False
    row = node.slice
    if isinstance(row, ast.Subscript):
        row = row.value
    if isinstance(row, ast.Name) and row.id == "dict" and imports.builtin_is_unshadowed("dict"):
        return True
    return imports.resolved_qualified_name(row) in _DICT_ROWS
