from __future__ import annotations

import ast
from dataclasses import replace
import re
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
from sarj_python_lint.rules._named_parameters_fix import can_share, named_parameters_fix
from sarj_python_lint.rules._resource_provenance import import_name_for_binding
from sarj_python_lint.rules.no_psycopg_execution_outside_injected_owner import psycopg_execution_calls
from sarj_python_lint.sql_literals import format_sql_template


if TYPE_CHECKING:
    from collections.abc import Sequence

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rule_base import Fix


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
        default_level=Severity.ERROR,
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
        autofix=AutofixPolicy.SUGGESTION,
        limitations=(
            (
                "Checks import-proven Psycopg execution in production and tests. The SQL must be a string literal "
                "or a psycopg.sql.SQL literal template, optionally followed by .format(), or a psycopg.sql.Composed "
                "of a literal list or tuple of such SQL fragments. A directly bound local "
                "or module query, or SQL argument, is supported when its assignment is unambiguous. When every "
                ".format() argument is such a literal SQL fragment, its placeholders count at each field that uses "
                "it; otherwise only the template's placeholders count."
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
            (
                "A suggestion, never applied by a bulk fix, rewrites one execute call whose SQL literal is written "
                "in the call. It gives a repeated value one name, and skips one whose uses have different casts or a cast it cannot read. "
                "PostgreSQL gives a named parameter one type, so the author confirms that every use accepts it."
            ),
        ),
        examples={
            "repeated-created-by": RuleExample(
                title="Positional parameters repeat the creator for two columns",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _BAD},
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "named-created-by": RuleExample(
                title="One named parameter supplies both columns",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _GOOD},
                focus_path=_PATH,
                expected_count=0,
                public=True,
            ),
        },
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
                findings.append(replace(finding, fixes=_fixes(call, parameters, width, context)))
        return findings


def _first_parameter_finding(
    context: PythonFileContext, rows: Sequence[ast.expr], width: int, code: str
) -> Diagnostic | None:
    for row in rows:
        if not isinstance(row, ast.Tuple | ast.List) or context.suppressions.is_suppressed(row.lineno, code):
            continue
        if (message := _parameter_message(row, width)) is not None:
            return Diagnostic(context.path, row.lineno, row.col_offset + 1, code, message, Severity.ERROR)
    return None


def _fixes(call: ast.Call, parameters: ast.Tuple | ast.List, width: int, context: PythonFileContext) -> tuple[Fix, ...]:
    if isinstance(call.func, ast.Attribute) and call.func.attr == "executemany":
        return ()
    template = _inline_template(call.args[0], context)
    if template is None or _PERCENT_TOKENS.findall(str(template.value)).count("%s") != width:
        return ()
    return named_parameters_fix(template, parameters, context)


def _inline_template(query: ast.expr, context: PythonFileContext) -> ast.Constant | None:
    match query:
        case ast.Constant(value=str()):
            return query
        case ast.Call(func=ast.Attribute(value=ast.Call() as template, attr="format")):
            return _inline_template(template, context)
        case ast.Call(func=constructor, args=[ast.Constant(value=str()) as text], keywords=[]) if _is_psycopg_sql(
            constructor, context, "psycopg.sql.SQL"
        ):
            return text
        case _:
            return None


def _query_literal(query: ast.expr, context: PythonFileContext) -> str | None:
    query = _bound_query(query, context)
    if isinstance(query, ast.Constant) and isinstance(query.value, str):
        return query.value
    if (sequence := _composed_sequence_text(query, context)) is not None:
        return sequence
    if not (isinstance(query, ast.Call) and isinstance(query.func, ast.Attribute) and query.func.attr == "format"):
        return _sql_text(query, context)
    if (template := _sql_text(query.func.value, context)) is None:
        return None
    composed = _composed_text(template, query, context)
    return template if composed is None else composed


def _composed_text(template: str, call: ast.Call, context: PythonFileContext) -> str | None:
    arguments = [text for argument in call.args if (text := _sql_text(argument, context)) is not None]
    keywords = {
        keyword.arg: text
        for keyword in call.keywords
        if keyword.arg is not None and (text := _sql_text(keyword.value, context)) is not None
    }
    if len(arguments) != len(call.args) or len(keywords) != len(call.keywords):
        return None
    return format_sql_template(template, arguments, keywords)


def _composed_sequence_text(query: ast.expr, context: PythonFileContext) -> str | None:
    match query:
        case ast.Call(func=constructor, args=[ast.List(elts=elements) | ast.Tuple(elts=elements)], keywords=[]) if (
            _is_psycopg_sql(constructor, context, "psycopg.sql.Composed")
        ):
            texts: list[str] = []
            for element in elements:
                if (text := _sql_text(element, context)) is None:
                    return None
                texts.append(text)
            return "".join(texts)
        case _:
            return None


def _sql_text(expression: ast.expr, context: PythonFileContext) -> str | None:
    match _bound_query(expression, context):
        case ast.Call(func=constructor, args=[argument], keywords=[]) if _is_psycopg_sql(
            constructor, context, "psycopg.sql.SQL"
        ):
            match _bound_query(argument, context):
                case ast.Constant(value=str() as text):
                    return text
                case _:
                    return None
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


def _is_psycopg_sql(constructor: ast.expr, context: PythonFileContext, qualified_name: str) -> bool:
    provenance = context.static_resource_provenance
    if not isinstance(constructor, ast.Name):
        return provenance.runtime_import_name(constructor) == qualified_name
    if provenance.wildcard or provenance.dynamic_namespace or constructor.id in provenance.mutated:
        return False
    binding = provenance.runtime_binding(constructor.id, constructor)
    return (
        isinstance(binding, ast.alias)
        and import_name_for_binding(constructor, binding, context.parents.get(binding)) == qualified_name
    )


def _parameter_message(row: ast.Tuple | ast.List, width: int) -> str | None:
    if len(row.elts) != width or any(isinstance(element, ast.Starred) for element in row.elts):
        return None
    seen: set[str] = set()
    for element in row.elts:
        if not can_share(element):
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
