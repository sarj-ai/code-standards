from __future__ import annotations

import ast
from typing import TYPE_CHECKING

from sarj_python_lint.rule_base import Diagnostic, DiagnosticSeverity, Severity


if TYPE_CHECKING:
    from collections.abc import Iterable

    from sarj_python_lint._file_context import PythonFileContext


def site_diagnostics(
    context: PythonFileContext,
    code: str,
    message: str,
    sites: Iterable[ast.expr | ast.stmt],
    *,
    severity: DiagnosticSeverity,
) -> list[Diagnostic]:
    ordered = sorted({(site.lineno, site.col_offset): site for site in sites}.items())
    return [
        Diagnostic(
            path=context.path,
            line=line,
            col=column + 1,
            code=code,
            message=message,
            severity=severity,
        )
        for (line, column), _site in ordered
        if not context.suppressions.is_suppressed(line, code)
    ]


def warning_diagnostics(
    context: PythonFileContext, code: str, message: str, sites: Iterable[ast.expr | ast.stmt]
) -> list[Diagnostic]:
    return site_diagnostics(context, code, message, sites, severity=Severity.WARNING)


def error_diagnostics(
    context: PythonFileContext, code: str, message: str, sites: Iterable[ast.expr | ast.stmt]
) -> list[Diagnostic]:
    return site_diagnostics(context, code, message, sites, severity=Severity.ERROR)


def is_pydantic_model(node: ast.ClassDef, context: PythonFileContext, *, seen: frozenset[str] = frozenset()) -> bool:
    for written in node.bases:
        base = written.value if isinstance(written, ast.Subscript) else written
        qualified = context.imports.resolved_qualified_name(base)
        if (
            qualified is not None
            and qualified.startswith("pydantic.")
            and qualified.endswith(("BaseModel", "RootModel"))
        ):
            return True
        if isinstance(base, ast.Name) and base.id not in seen:
            local = next((item for item in context.nodes(ast.ClassDef) if item.name == base.id), None)
            if local is not None and is_pydantic_model(local, context, seen=seen | {base.id}):
                return True
    return False
