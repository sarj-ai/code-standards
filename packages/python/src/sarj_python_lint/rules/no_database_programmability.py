from __future__ import annotations

import ast
import re
from typing import TYPE_CHECKING, ClassVar, final, override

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
from sarj_python_lint.rules._sql import sql_string_value, strip_sql_noise


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


_PROGRAMMABILITY_KEYWORD = re.compile(r"FUNCTION|TRIGGER", re.IGNORECASE)
_DATABASE_BEHAVIOR = re.compile(
    r"(?:\A|;)\s*(?:CREATE\s+(?:OR\s+REPLACE\s+)?(?:FUNCTION|TRIGGER)|"
    r"CREATE\s+CONSTRAINT\s+TRIGGER|ALTER\s+TABLE\s+[^;]+?\s+ENABLE\s+(?:(?:ALWAYS|REPLICA)\s+)?TRIGGER)\b",
    re.IGNORECASE,
)
_BAD = 'async def install_fault(conn):\n    await conn.execute("CREATE TRIGGER fail_counter BEFORE UPDATE ON batch EXECUTE FUNCTION fail_counter()")\n'
_GOOD = 'async def install_fault(conn):\n    await conn.execute("ALTER TABLE batch ADD CONSTRAINT fail_counter CHECK (false) NOT VALID")\n'


@final
class NoDatabaseProgrammability(Rule):
    id = "no-database-programmability"
    code = "SARJ470"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Keep stored SQL functions and triggers out of embedded SQL.",
        rationale="SQL hidden in Python can bypass migration-only architecture rules. Procedural fault fixtures require extra database objects and cleanup when a declarative constraint suffices.",
        remediation="Prefer declarative constraints or explicit transactional application behavior where equivalent, including in test fixtures. Preserve transaction atomicity and database-enforced integrity; use an exact SARJ470 suppression for an approved database-owned invariant or compatibility exception.",
        category=RuleCategory.ARCHITECTURE,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Checks inline execute/executemany SQL and import-proven psycopg.sql.SQL constructors, including aliases, concatenation, f-strings, and format calls. Test fixtures are included; generated Python is excluded.",
            "Reports CREATE FUNCTION, CREATE OR REPLACE FUNCTION, CREATE TRIGGER, CREATE CONSTRAINT TRIGGER, and ALTER TABLE ENABLE TRIGGER. Existing function calls, DROP, and DISABLE remain valid.",
            "SQL comments, quoted values, and dollar-quoted bodies are masked. Standalone example strings and Python functions are not SQL execution.",
            "Runtime builders, SQL passed through named variables without SQL constructors, and dynamically generated DDL inside procedural bodies are not inferred. Non-PostgreSQL execution APIs are not distinguished.",
        ),
        examples={
            "trigger-fault": RuleExample(
                title="Procedural fault fixture",
                outcome=ExampleOutcome.MATCH,
                files={"tests/fakes/batch_fault.py": _BAD},
                focus_path="tests/fakes/batch_fault.py",
                expected_count=1,
                public=True,
            ),
            "constraint-fault": RuleExample(
                title="Declarative failure in a disposable database",
                outcome=ExampleOutcome.NO_MATCH,
                files={"tests/fakes/batch_fault.py": _GOOD},
                focus_path="tests/fakes/batch_fault.py",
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
        diagnostics: list[Diagnostic] = []
        for node in context.nodes(ast.Call):
            query = _query_expression(node)
            value = _literal_sql(query) if query is not None else None
            if (
                value is None
                or _PROGRAMMABILITY_KEYWORD.search(value) is None
                or not _is_sql_call(node.func, context)
                or _DATABASE_BEHAVIOR.search(strip_sql_noise(value)) is None
                or context.suppressions.is_suppressed(node.lineno, self.code)
            ):
                continue
            diagnostics.append(
                Diagnostic(
                    path=context.path,
                    line=node.lineno,
                    col=node.col_offset + 1,
                    code=self.code,
                    severity=Severity.ERROR,
                    message="Project architecture prefers declarative constraints or explicit transactional application behavior, including in test fixtures. Preserve atomicity and database-enforced integrity; use an exact SARJ470 suppression for an approved database-owned invariant or compatibility exception.",
                )
            )
        return sorted(diagnostics, key=lambda item: (item.line, item.col))


def _is_execution(func: ast.expr) -> bool:
    return isinstance(func, ast.Attribute) and func.attr in {"execute", "executemany"}


def _query_expression(node: ast.Call) -> ast.expr | None:
    func = node.func
    if _is_execution(func):
        if node.args:
            return node.args[0]
        return next((keyword.value for keyword in node.keywords if keyword.arg == "query"), None)
    if isinstance(func, ast.Name) or (isinstance(func, ast.Attribute) and func.attr == "SQL"):
        return node.args[0] if node.args else None
    return None


def _is_sql_call(func: ast.expr, context: PythonFileContext) -> bool:
    return (
        _is_execution(func)
        or context.imports.resolves(func, sources=frozenset({"psycopg.sql"}), symbol="SQL")
        or (
            isinstance(func, ast.Attribute)
            and func.attr == "SQL"
            and context.imports.resolves(func.value, sources=frozenset({"psycopg"}), symbol="sql")
        )
    )


def _literal_sql(node: ast.expr) -> str | None:
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "format":
        return _literal_sql(node.func.value)
    return sql_string_value(node)
