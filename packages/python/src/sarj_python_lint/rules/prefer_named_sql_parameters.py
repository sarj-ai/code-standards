from __future__ import annotations

import ast
from pathlib import PurePosixPath
import re
from typing import TYPE_CHECKING, final, override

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
from sarj_python_lint.rules._resource_provenance import import_name_for_binding
from sarj_python_lint.rules.no_psycopg_execution_outside_injected_owner import psycopg_execution_calls


if TYPE_CHECKING:
    from collections.abc import Sequence

    from sarj_python_lint._file_context import PythonFileContext


_WIDE_PARAMETERS = 15
_PARAMETERS_POSITION = 1
_PERCENT_TOKENS = re.compile(r"%%|%s|%")
_PATH = "app/organization_variable_store.py"
_BAD = """from psycopg import AsyncCursor

async def create(cursor: AsyncCursor, variable):
    await cursor.execute(
        "INSERT INTO organization_variable (key, created_by, updated_by) VALUES (%s, %s, %s)",
        (variable.key, variable.created_by, variable.created_by),
    )
"""
_GOOD = """from psycopg import AsyncCursor

async def create(cursor: AsyncCursor, variable):
    await cursor.execute(
        "INSERT INTO organization_variable (key, created_by, updated_by) VALUES (%(key)s, %(created_by)s, %(created_by)s)",
        {"key": variable.key, "created_by": variable.created_by},
    )
"""


@final
class PreferNamedSqlParameters(Rule):
    id = "prefer-named-sql-parameters"
    code = "SARJ780"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Use named Psycopg parameters for repeated expressions or 15 or more positional values.",
        rationale=(
            "Long positional lists make readers count placeholders to connect values to their SQL uses. "
            "A meaningful name exposes that connection and can make intentional reuse explicit."
        ),
        remediation=(
            "Use %(name)s placeholders and pass a mapping whose keys describe each SQL use. "
            "Share a key only when the occurrences can share one evaluation and one PostgreSQL parameter type."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Checks import-proven Psycopg execution in production and tests. The SQL must be a string literal "
                "or a psycopg.sql.SQL literal template, optionally followed by .format(). A directly bound local "
                "or module query is supported when its assignment is unambiguous."
            ),
            (
                "The visible %s placeholders must match the width of the positional tuple or list. "
                "Unpacking and nonliteral batches are skipped. For executemany, checks apply per literal row."
            ),
            (
                "The repeat check compares syntax and skips constants and expressions containing calls, awaits, yields "
                "or assignment expressions. The width check still counts these values. One diagnostic is emitted at "
                "the first qualifying row."
            ),
        ),
        examples=(
            RuleExample(
                example_id="repeated-created-by",
                title="Positional parameters repeat the creator for two columns",
                outcome=ExampleOutcome.MATCH,
                files=(ExampleFile.python(_PATH, _BAD),),
                focus_path=PurePosixPath(_PATH),
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="named-created-by",
                title="One named parameter supplies both columns",
                outcome=ExampleOutcome.NO_MATCH,
                files=(ExampleFile.python(_PATH, _GOOD),),
                focus_path=PurePosixPath(_PATH),
                expected_count=0,
                public=True,
            ),
        ),
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.generated or context.tree is None:
            return []
        findings: list[Diagnostic] = []
        for call in psycopg_execution_calls(context, include_injected=True, include_probes=False):
            if len(call.args) <= _PARAMETERS_POSITION or not isinstance(call.func, ast.Attribute):
                continue
            query = call.args[0]
            parameters = call.args[_PARAMETERS_POSITION]
            if not isinstance(parameters, ast.Tuple | ast.List) or any(
                isinstance(element, ast.Starred) for element in parameters.elts
            ):
                continue
            text = _query_literal(query, context)
            if text is None:
                continue
            tokens = _PERCENT_TOKENS.findall(text)
            width = tokens.count("%s")
            if width == 0 or "%" in tokens or context.suppressions.is_suppressed(call.lineno, self.code):
                continue
            rows = parameters.elts if call.func.attr == "executemany" else [parameters]
            finding = _first_parameter_finding(context, rows, width, self.code)
            if finding is not None:
                findings.append(finding)
        return findings


def _first_parameter_finding(
    context: PythonFileContext, rows: Sequence[ast.expr], width: int, code: str
) -> Diagnostic | None:
    for row in rows:
        if not isinstance(row, ast.Tuple | ast.List) or context.suppressions.is_suppressed(row.lineno, code):
            continue
        if (message := _parameter_message(row, width)) is not None:
            return Diagnostic(context.path, row.lineno, row.col_offset + 1, code, message, Severity.WARNING)
    return None


def _query_literal(query: ast.expr, context: PythonFileContext) -> str | None:
    query = _bound_query(query, context)
    if isinstance(query, ast.Constant) and isinstance(query.value, str):
        return query.value
    if isinstance(query, ast.Call) and isinstance(query.func, ast.Attribute) and query.func.attr == "format":
        query = _bound_query(query.func.value, context)
    match query:
        case ast.Call(func=constructor, args=[ast.Constant(value=str() as text)], keywords=[]) if _is_sql_constructor(
            constructor, context
        ):
            return text
        case _:
            return None


def _bound_query(query: ast.expr, context: PythonFileContext) -> ast.expr:
    if not isinstance(query, ast.Name):
        return query
    provenance = context.static_resource_provenance
    if (
        not provenance.wildcard
        and not provenance.dynamic_namespace
        and query.id not in provenance.mutated
        and isinstance(binding := provenance.runtime_binding(query.id, query), ast.Name)
        and (value := provenance.assignment_value(binding, query)) is not None
    ):
        return value
    return query


def _is_sql_constructor(constructor: ast.expr, context: PythonFileContext) -> bool:
    provenance = context.static_resource_provenance
    if not isinstance(constructor, ast.Name):
        return provenance.runtime_import_name(constructor) == "psycopg.sql.SQL"
    if provenance.wildcard or provenance.dynamic_namespace or constructor.id in provenance.mutated:
        return False
    binding = provenance.runtime_binding(constructor.id, constructor)
    return (
        isinstance(binding, ast.alias)
        and import_name_for_binding(constructor, binding, context.parents.get(binding)) == "psycopg.sql.SQL"
    )


def _parameter_message(row: ast.Tuple | ast.List, width: int) -> str | None:
    if len(row.elts) != width or any(isinstance(element, ast.Starred) for element in row.elts):
        return None
    seen: set[str] = set()
    for element in row.elts:
        if isinstance(element, ast.Constant) or any(
            isinstance(node, ast.Call | ast.Await | ast.Yield | ast.YieldFrom | ast.NamedExpr)
            for node in ast.walk(element)
        ):
            continue
        structure = ast.dump(element, include_attributes=False)
        if structure in seen:
            reason = "Positional SQL parameters"
            if width >= _WIDE_PARAMETERS:
                reason = f"The {width} positional SQL parameters"
            return f"{reason} repeat `{ast.unparse(element)}`. Use named %(name)s placeholders and a mapping."
        seen.add(structure)
    if width >= _WIDE_PARAMETERS:
        return f"This query binds {width} positional SQL parameters. Use named %(name)s placeholders and a mapping."
    return None
