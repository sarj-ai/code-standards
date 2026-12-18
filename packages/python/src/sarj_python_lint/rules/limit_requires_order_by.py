from __future__ import annotations

import ast
import re
from typing import TYPE_CHECKING, Final, final, override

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
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules._query_shape import (
    SELECT_SHAPE,
    QueryShape,
    block_bounds,
    clean_sql,
    has_order_by_in_block,
)
from sarj_python_lint.rules._sql import sql_string_value


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


_LIMIT: Final = re.compile(r"\bLIMIT\s+(?!0\b)(?:\d+|%s|%\([A-Za-z_]\w*\)s|\$\d+|:[A-Za-z_]\w*|\?)", re.IGNORECASE)
_SELECT: Final = re.compile(r"\bSELECT\b", re.IGNORECASE)
_MAX_SQL_CHARS: Final = 50_000
_STATEMENT_START: Final = re.compile(r"\A\s*(?:SELECT\b|WITH\b|\()", re.IGNORECASE)
_EXISTS_OPEN: Final = re.compile(r"\bEXISTS\s*\(\s*\Z", re.IGNORECASE)
_COUNT_CAP_OPEN: Final = re.compile(r"\bCARDINALITY\s*\(\s*ARRAY\s*\(\s*\Z", re.IGNORECASE)


@final
class LimitRequiresOrderBy(Rule):
    id = "limit-requires-order-by"
    code = "SARJ801"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="A SELECT with LIMIT should have an ORDER BY unless its WHERE pins a unique key.",
        rationale=(
            "Without ORDER BY the database may return any rows, and which ones can change between runs, replicas "
            "and plan changes. A LIMIT then picks an arbitrary slice, which makes pages, previews and 'latest' "
            "lookups irreproducible."
        ),
        remediation=(
            "Add an ORDER BY that ends in a unique key. Keep a LIMIT without ORDER BY only when any row is "
            "acceptable (a work-claiming queue) and say so in an exact suppression."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Only fully static SQL string literals in non-test, non-generated modules are analyzed; formatted and "
                "dynamically built SQL abstains. A value reached through a name or a call is not followed. The "
                "string must start like a query (`SELECT`, `WITH` or `(`), so `INSERT ... SELECT` and text that only "
                "contains SQL, such as source code held in a string, are not read."
            ),
            (
                "An existence probe (`SELECT 1 ... LIMIT 1`, a block that is the direct argument of `EXISTS (...)`) and a count cap "
                "(`CARDINALITY(ARRAY(SELECT ... LIMIT n))`) are skipped, because the row identity does not matter."
            ),
            (
                "A block without a JOIN whose top-level WHERE is a conjunction containing an equality, ANY or IN filter on "
                "`id` or `uuid`, and a single-row aggregate, are skipped. Uniqueness is not schema-proven."
            ),
            "`LIMIT 0` is ignored. The ORDER BY must sit in the same parenthesized block as the LIMIT.",
        ),
        examples={
            "limit-without-order": RuleExample(
                title="A LIMIT picks an arbitrary row",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/task_store.py": 'LATEST = "SELECT id, title FROM task WHERE owner = %s LIMIT 10"\n',
                },
                focus_path="app/task_store.py",
                expected_count=1,
                public=True,
            ),
            "limit-with-order": RuleExample(
                title="The LIMIT follows a deterministic order",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/task_store.py": (
                        'LATEST = "SELECT id, title FROM task WHERE owner = %s ORDER BY id LIMIT 10"\n'
                    ),
                },
                focus_path="app/task_store.py",
                expected_count=0,
                public=True,
            ),
            "existence-probe": RuleExample(
                title="An existence probe does not need an order",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/task_store.py": 'HAS_OPEN = "SELECT 1 FROM task WHERE owner = %s LIMIT 1"\n',
                },
                focus_path="app/task_store.py",
                expected_count=0,
                public=False,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if is_test_path(context.path) or context.generated or context.tree is None:
            return []
        diagnostics: list[Diagnostic] = []
        consumed: set[int] = set()
        docstrings = context.docstring_node_ids
        for node in context.nodes(ast.Constant, ast.BinOp, ast.JoinedStr):
            if id(node) in consumed or id(node) in docstrings:
                continue
            if isinstance(node, ast.BinOp | ast.JoinedStr):
                consumed.update(id(child) for child in walk(node))
            if not _is_static(node):
                continue
            text = sql_string_value(node)
            if text is None or len(text) > _MAX_SQL_CHARS or not _limit_without_order(text):
                continue
            diagnostics.append(
                Diagnostic(
                    path=context.path,
                    line=node.lineno,
                    col=node.col_offset + 1,
                    code=self.code,
                    severity=Severity.WARNING,
                    message=(
                        "SELECT with LIMIT has no ORDER BY, so the rows returned are arbitrary; order by a "
                        "deterministic key, or suppress when any row is acceptable."
                    ),
                )
            )
        diagnostics.sort(key=lambda diagnostic: (diagnostic.line, diagnostic.col))
        return diagnostics


def _limit_without_order(text: str) -> bool:
    sql = clean_sql(text, keep_quoted_identifiers=True)
    if _STATEMENT_START.match(sql) is None or SELECT_SHAPE.search(sql) is None:
        return False
    shape = QueryShape.of(sql)
    for limit in _LIMIT.finditer(sql):
        if has_order_by_in_block(sql, shape.depths, limit.start()):
            continue
        span = block_bounds(shape.depths, limit.start())
        start = span.start
        block = sql[span.start : span.end]
        if _SELECT.search(block) is None:
            continue
        block_shape = QueryShape.of(block)
        if block_shape.is_existence_probe() or _EXISTS_OPEN.search(sql[:start]) is not None:
            continue
        if _COUNT_CAP_OPEN.search(sql[:start]) is not None:
            continue
        if block_shape.pins_unique_key() or block_shape.is_single_row():
            continue
        return True
    return False


def _is_static(node: ast.expr) -> bool:
    try:
        return _is_fully_static_string(node)
    except RecursionError:
        return False


def _is_fully_static_string(node: ast.expr) -> bool:
    match node:
        case ast.Constant():
            return isinstance(node.value, str)
        case ast.JoinedStr():
            return all(isinstance(value, ast.Constant) and isinstance(value.value, str) for value in node.values)
        case ast.BinOp():
            return (
                isinstance(node.op, ast.Add)
                and _is_fully_static_string(node.left)
                and _is_fully_static_string(node.right)
            )
        case _:
            return False
