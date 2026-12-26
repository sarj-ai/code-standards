from __future__ import annotations

import ast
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
from sarj_python_lint.rules._ast_index import walk
from sarj_python_lint.rules._sql import (
    SQL_LITERALS,
    is_store_module,
    literal_node_ids,
    sql_string_value,
    strip_sql_noise,
)


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


_DYNAMIC_VALUE = r"(?:%s|%\(\w+\)s|\?\d*|:\w+|@\w+|\$\d+|:__sarj_dynamic__)"
_OFFSET_PAGINATION = re.compile(
    rf"\bOFFSET\s+{_DYNAMIC_VALUE}",
    re.IGNORECASE,
)
_MYSQL_OFFSET_PAGINATION = re.compile(rf"\bLIMIT\s+{_DYNAMIC_VALUE}\s*,", re.IGNORECASE)
_OFFSET_START = re.compile(r"\bOFFSET\b\s+", re.IGNORECASE)
_NUMERIC_OFFSET_TOKEN = re.compile(
    rf"{_DYNAMIC_VALUE}|\d+(?:\.\d+)?|(?:GREATEST|LEAST|COALESCE|ABS|CEIL|CEILING|FLOOR)\b|[-()+*/%,]",
    re.IGNORECASE,
)
_DYNAMIC_TOKEN = re.compile(_DYNAMIC_VALUE)
_OFFSET_END = re.compile(r"\s*(?:ROWS?\b|FETCH\b|FOR\b|LIMIT\b|[);]|$)", re.IGNORECASE)
_QUERY_SHAPE = re.compile(r"\bSELECT\b[\s\S]*?\bFROM\b", re.IGNORECASE)
_MORE_THAN_A_PROBE = re.compile(r"\bSELECT\b[\s\S]*\bSELECT\b|\bORDER\s+BY\b", re.IGNORECASE)
_THRESHOLD_PROBE = re.compile(r"\s*SELECT\s+(?:1|TRUE)\s+FROM\b[\s\S]*\bLIMIT\s+1\s*(?:OFFSET\b|;|$)", re.IGNORECASE)
_MIGRATION_PARTS = frozenset({"migration", "migrations"})
_QUOTED_IDENTIFIER = re.compile(r"`[^`\n]*`|\[[^\]\n]*\]")
_MYSQL_COMMENT = re.compile(r"(?m)#[^\n]*$")
_PAGE_NUMBER = re.compile(r"(?:(?:requested|target|current)_)?page|(?:.*_)?page_(?:number|num|no|index)", re.IGNORECASE)


@final
class NoOffsetPagination(Rule):
    id: str = "no-offset-pagination"
    code: str = "SARJ025"
    documentation = RuleDocumentation(
        summary="Potentially unbounded `OFFSET` pagination, or a loop that replays earlier pages, in store SQL.",
        rationale=(
            "Dynamic offsets may require scanning discarded rows and may skip or repeat results during concurrent writes. "
            "Running the page query once per earlier page to reach a requested page costs more than OFFSET."
        ),
        remediation=(
            "Use a stable, immutable, unique ordering and a cursor predicate with the same direction; include a unique "
            "tie-breaker for non-unique sort columns. Keep OFFSET with a reasoned suppression for demonstrably bounded "
            "or static data, or an intentional random-access page contract."
        ),
        category=RuleCategory.PERFORMANCE,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Only SQL string literals, f-strings, and their static concatenations in recognized store modules are analyzed.",
            "Only dynamic OFFSET values in credible SELECT queries are reported; fixed ordinal offsets are excluded.",
            "A single `SELECT 1` or `SELECT TRUE` with `LIMIT 1 OFFSET n` and no ORDER BY is excluded: it reads up to n + 1 rows to ask whether more than n exist, and returns no page.",
            "Parenthesized arithmetic and common numeric wrappers such as GREATEST, LEAST, and COALESCE preserve the dynamic driver marker. Arbitrary SQL functions and procedural values remain opaque.",
            "Generated files, migrations, docstrings, comments, quoted identifiers, and BigQuery `WITH OFFSET AS` array indexing are excluded.",
            "Page walking is reported only for `for _ in range(page)` loops that assign `fetchall()` to a name and use it only to test for rows, count them or index a row; loops that use the page number or pass, collect or yield the rows are excluded.",
            "Page walks written with `while`, a synchronous cursor, a computed page count or a query helper are not reported.",
            "ORM pagination APIs are outside this embedded-SQL rule.",
        ),
        examples={
            "offset-page-query": RuleExample(
                title="Page selected with an offset",
                outcome=ExampleOutcome.MATCH,
                files={"app/task_store.py": 'QUERY = "SELECT id FROM task ORDER BY id LIMIT :limit OFFSET :offset"\n'},
                focus_path="app/task_store.py",
                expected_count=1,
                public=True,
            ),
            "keyset-page-query": RuleExample(
                title="Page selected with a stable composite cursor",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/task_store.py": 'QUERY = "SELECT id FROM task WHERE (created_at, id) < (:cursor_created_at, :cursor_id) ORDER BY created_at DESC, id DESC LIMIT :limit"\n'
                },
                focus_path="app/task_store.py",
                expected_count=0,
                public=True,
            ),
            "row-count-threshold": RuleExample(
                title="A probe asks whether a parent already has more than a given number of rows",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/task_store.py": 'QUERY = "SELECT 1 FROM task WHERE owner_id = :owner_id LIMIT 1 OFFSET :allowed"\n'
                },
                focus_path="app/task_store.py",
                expected_count=0,
            ),
            "page-walk": RuleExample(
                title="Earlier pages replayed to reach the requested page",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/task_store.py": (
                        "async def list_page(cursor, page):\n"
                        "    last_id = None\n"
                        "    for _ in range(page):\n"
                        "        await cursor.execute(QUERY, (last_id,))\n"
                        "        rows = await cursor.fetchall()\n"
                        "        last_id = rows[-1].id\n"
                        "    return rows\n"
                    )
                },
                focus_path="app/task_store.py",
                expected_count=1,
                scenario="page-walk",
                public=True,
            ),
            "every-page-used": RuleExample(
                title="A bounded export keeps every page it reads",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/task_store.py": (
                        "async def export(cursor, max_page):\n"
                        "    rows = []\n"
                        "    for _ in range(max_page):\n"
                        "        await cursor.execute(QUERY, (rows[-1].id if rows else None,))\n"
                        "        rows.extend(await cursor.fetchall())\n"
                        "    return rows\n"
                    )
                },
                focus_path="app/task_store.py",
                expected_count=0,
                scenario="page-walk",
                public=True,
            ),
            "concatenated-dynamic-offset": RuleExample(
                title="Concatenation retains a dynamic offset",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/task_store.py": "QUERY = 'SELECT id FROM task ORDER BY id ' + f'LIMIT 10 OFFSET {offset}'\n"
                },
                focus_path="app/task_store.py",
                expected_count=1,
                scenario="concatenated-sql",
                public=True,
            ),
            "concatenated-static-offset": RuleExample(
                title="A dynamic limit does not make the offset dynamic",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/task_store.py": "QUERY = f'SELECT id FROM task LIMIT {limit} ' + 'OFFSET 2'\n"},
                focus_path="app/task_store.py",
                expected_count=0,
                scenario="concatenated-sql",
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        path = context.path
        if (
            context.tree is None
            or not is_store_module(path)
            or context.generated
            or not _MIGRATION_PARTS.isdisjoint(part.casefold() for part in path.parts)
        ):
            return []

        diags: list[Diagnostic] = []
        consumed: set[int] = set()
        docstrings = context.docstring_node_ids
        for node in context.nodes(*SQL_LITERALS):
            if id(node) in consumed or id(node) in docstrings:
                continue
            text = _sql_value(node)
            if text is None:
                continue
            consumed |= literal_node_ids(node)

            sql = _mask_dialect_noise(strip_sql_noise(text))
            if (
                _QUERY_SHAPE.search(sql) is None
                or _probes_threshold(sql)
                or (not _has_dynamic_numeric_offset(sql) and _MYSQL_OFFSET_PAGINATION.search(sql) is None)
            ):
                continue

            diags.append(
                Diagnostic(
                    path=path,
                    line=node.lineno,
                    col=node.col_offset + 1,
                    code=self.code,
                    severity=Severity.ERROR,
                    message=(
                        "Dynamic OFFSET pagination may scan skipped rows and drift under writes; use a stable unique "
                        "keyset cursor, or document why bounded/random page access requires OFFSET."
                    ),
                )
            )
        diags.extend(
            Diagnostic(
                path=path,
                line=loop.lineno,
                col=loop.col_offset + 1,
                code=self.code,
                severity=Severity.ERROR,
                message=(
                    "This loop runs the page query once for every earlier page to reach the requested one; accept a "
                    "keyset cursor, or read a page-numbered API with one OFFSET query and a reasoned suppression."
                ),
            )
            for loop in context.nodes(ast.For, ast.AsyncFor)
            if _replays_earlier_pages(loop)
        )
        diags.sort(key=lambda d: (d.line, d.col))
        return diags


def _probes_threshold(sql: str) -> bool:
    return _THRESHOLD_PROBE.match(sql) is not None and _MORE_THAN_A_PROBE.search(sql) is None


def _replays_earlier_pages(loop: ast.For | ast.AsyncFor) -> bool:
    if not (
        isinstance(loop.target, ast.Name)
        and isinstance(loop.iter, ast.Call)
        and isinstance(loop.iter.func, ast.Name)
        and loop.iter.func.id == "range"
        and loop.iter.args
        and _names_page_number(loop.iter.args[0 if len(loop.iter.args) == 1 else 1])
    ):
        return False
    nodes = [node for statement in loop.body for node in walk(statement)]
    if any(isinstance(node, ast.Name) and node.id == loop.target.id for node in nodes):
        return False
    fetched = {name for node in nodes if (name := _fetched_rows_name(node)) is not None}
    discarding_uses = {id(value) for node in nodes if (value := _tested_or_indexed(node)) is not None}
    return bool(fetched) and all(
        id(node) in discarding_uses
        for node in nodes
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load) and node.id in fetched
    )


def _fetched_rows_name(node: ast.AST) -> str | None:
    match node:
        case ast.Assign(
            targets=[ast.Name(id=name)], value=ast.Await(value=ast.Call(func=ast.Attribute(attr="fetchall")))
        ):
            return name
        case _:
            return None


def _tested_or_indexed(node: ast.AST) -> ast.expr | None:
    match node:
        case ast.Subscript(value=value, slice=ast.Constant() | ast.UnaryOp(operand=ast.Constant())):
            return value
        case ast.If(test=value) | ast.UnaryOp(op=ast.Not(), operand=value):
            return value
        case ast.Call(func=ast.Name(id="len"), args=[value]):
            return value
        case _:
            return None


def _names_page_number(node: ast.expr) -> bool:
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add | ast.Sub) and isinstance(node.right, ast.Constant):
        node = node.left
    name = node.id if isinstance(node, ast.Name) else node.attr if isinstance(node, ast.Attribute) else ""
    return _PAGE_NUMBER.fullmatch(name) is not None


def _has_dynamic_numeric_offset(sql: str) -> bool:
    if _OFFSET_PAGINATION.search(sql) is not None:
        return True
    for start in _OFFSET_START.finditer(sql):
        cursor, depth, dynamic = start.end(), 0, False
        while cursor < len(sql):
            if sql[cursor].isspace():
                cursor += 1
                continue
            token = _NUMERIC_OFFSET_TOKEN.match(sql, cursor)
            if token is None or (token.group() == ")" and depth == 0):
                break
            value = token.group()
            depth += int(value == "(") - int(value == ")")
            dynamic |= _DYNAMIC_TOKEN.fullmatch(value) is not None
            cursor = token.end()
        if dynamic and depth == 0 and _OFFSET_END.match(sql, cursor) is not None:
            return True
    return False


def _sql_value(node: ast.expr) -> str | None:
    return sql_string_value(node, interpolation_placeholder=":__sarj_dynamic__")


def _mask_dialect_noise(sql: str) -> str:
    sql = _QUOTED_IDENTIFIER.sub(lambda match: " " * len(match.group(0)), sql)
    return _MYSQL_COMMENT.sub(lambda match: " " * len(match.group(0)), sql)
