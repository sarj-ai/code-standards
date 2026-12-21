from __future__ import annotations

import ast
from collections.abc import Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass
import itertools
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
from sarj_python_lint.rules._composed_keyset import ScalarCursorPredicate, composed_scalar_seeks
from sarj_python_lint.rules._sql import is_store_module, sql_string_value, strip_sql_noise
from sarj_python_lint.rules._store_writes import own_nodes


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


_QUERY_SHAPE = re.compile(r"\bSELECT\b[\s\S]*?\bFROM\b", re.IGNORECASE)
_SELECT = re.compile(r"\bSELECT\b", re.IGNORECASE)
_FROM = re.compile(r"\bFROM\b", re.IGNORECASE)
_ORDER_BY = re.compile(r"\bORDER\s+BY\b", re.IGNORECASE)
_GROUPED_OR_DISTINCT = re.compile(r"\b(?:GROUP\s+BY|SELECT\s+DISTINCT)\b", re.IGNORECASE)
_WITH_TIES = re.compile(r"^\s*FETCH\b[\s\S]*?\bWITH\s+TIES\b", re.IGNORECASE)
_UNSTABLE_ITEM = re.compile(
    r"(?:random|rand|newid|uuid|now|clock_timestamp)\s*\([^)]*\)|[-+]?\d+(?:\.\d+)?|null",
    re.IGNORECASE,
)
_CLAUSE_BOUNDARY = re.compile(
    r"\b(?:LIMIT|OFFSET|FETCH|FOR|UNION|INTERSECT|EXCEPT|RETURNING|WINDOW|QUALIFY|"
    r"GROUP\s+BY|HAVING|ORDER\s+BY)\b",
    re.IGNORECASE,
)
_TIMESTAMP_ITEM = re.compile(
    r"(?:(?:[A-Za-z_][A-Za-z0-9_$]*\s*\.\s*)*)(?P<column>[A-Za-z_][A-Za-z0-9_$]*_at)"
    r"(?:\s+(?:ASC|DESC))?(?:\s+NULLS\s+(?:FIRST|LAST))?\s*\Z",
    re.IGNORECASE,
)
_ORDER_MODIFIERS = re.compile(r"\s+(?:ASC|DESC)(?:\s+NULLS\s+(?:FIRST|LAST))?\s*\Z", re.IGNORECASE)
_PROJECTION_ALIAS = re.compile(r"\s+AS\s+[A-Za-z_][A-Za-z0-9_$]*\s*\Z", re.IGNORECASE)
_SCALAR_CURSOR = re.compile(
    r"\s*(?:[A-Za-z_][A-Za-z0-9_$]*\s*\.\s*)*(?P<column>[A-Za-z_][A-Za-z0-9_$]*_at)\s*(?:<=|>=|<|>)\s*"
    r"%(?:\([A-Za-z_][A-Za-z0-9_]*\))?s(?:\s*::\s*timestamp(?:tz)?)?\s*",
    re.IGNORECASE,
)
_SCALAR_CURSOR_HINT = re.compile(r"_at\s*(?:<=|>=|<|>)\s*%", re.IGNORECASE)
_APPENDED_SCALAR_CURSOR = re.compile(r"\s*AND\s+" + _SCALAR_CURSOR.pattern, re.IGNORECASE)
_TRAILING_PLACEHOLDER = re.compile(r"\s*\{(?:[A-Za-z_][A-Za-z0-9_]*\})?\s*\Z")
_ROW_COMPARISON = re.compile(
    r"\(\s*(?:[A-Za-z_][A-Za-z0-9_$]*\s*\.\s*)*(?P<column>[A-Za-z_][A-Za-z0-9_$]*_at)\s*,[^()]*\)\s*(?:<=|>=|<|>)",
    re.IGNORECASE,
)


@final
class TimestampOrderRequiresTiebreaker(Rule):
    id = "timestamp-order-requires-tiebreaker"
    code = "SARJ407"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary=(
            "Bounded store SQL whose final result-order key looks like a `*_at` timestamp should include a "
            "deterministic secondary key."
        ),
        rationale=(
            "Timestamp columns are not necessarily unique, so bounded reads can choose different rows at a page or "
            "top-N boundary. Keyset pagination also needs the same secondary key in its cursor predicate."
        ),
        remediation=(
            "Add a deterministic unique key after the timestamp. For keyset pagination, include the key in both the "
            "ORDER BY tuple and cursor predicate, such as `(created_at, id) < (%s, %s)`."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        aliases=("created-at-order-requires-tiebreaker",),
        limitations=(
            "Only fully reconstructable SQL string literals in recognized production store modules are analyzed.",
            (
                "The rule reports an exact, optionally qualified unquoted `*_at` column only when it is the final "
                "same-depth `ORDER BY` item before LIMIT, OFFSET, or FETCH, or when only a volatile/constant pseudo-key "
                "follows. Uniqueness is not schema-proven."
            ),
            (
                "Dynamic string construction, formatted strings, quoted identifiers, expressions containing "
                "a timestamp column, and non-SELECT fragments are excluded."
            ),
            (
                "A standalone scalar `*_at` cursor predicate fragment such as `created_at <= %s` is reported when the same "
                "function has a static ORDER BY that follows that timestamp with a stable key, assigns a row's "
                "timestamp attribute to a cursor-named variable or keyword, and has no row comparison on it."
            ),
            (
                "For an appended Psycopg WHERE fragment, the rule requires a bounded query at the execution site, "
                "a scalar seek bound from the page token, and a returned token encoded from that query's rows."
            ),
            "The intended stable key cannot be inferred safely, so the rule does not offer an autofix.",
            "Grouped, DISTINCT, WITH TIES, unbounded, window-only, aggregate-only, and docstring SQL are excluded.",
            (
                "A scalar query that projects only the exact timestamp ordering expression is excluded because "
                "equal-timestamp rows produce the same observable value."
            ),
        ),
        examples={
            "created-at-is-the-only-order-key": RuleExample(
                title="A store query orders only by a timestamp",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/task_store.py": "QUERY = (\n"
                    '    "SELECT id, created_at FROM task "\n'
                    '    "WHERE created_at < %s "\n'
                    '    "ORDER BY created_at DESC LIMIT 50"\n'
                    ")\n"
                },
                focus_path="app/task_store.py",
                expected_count=1,
                public=True,
            ),
            "timestamp-only-keyset-cursor": RuleExample(
                title="A keyset cursor compares only the timestamp of a tie-broken order",
                scenario="keyset-cursor",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/task_store.py": "from psycopg.sql import SQL\n"
                    "\n"
                    "\n"
                    "async def list_tasks(cur, after, limit):\n"
                    '    where = SQL("created_at <= %s")\n'
                    "    await cur.execute(\n"
                    '        SQL("SELECT id, created_at FROM task WHERE {w} ORDER BY created_at DESC, id DESC LIMIT %s")'
                    ".format(w=where),\n"
                    "        [after, limit + 1],\n"
                    "    )\n"
                    "    rows = await cur.fetchall()\n"
                    "    next_cursor = rows[limit].created_at if len(rows) > limit else None\n"
                    "    return rows[:limit], next_cursor\n"
                },
                focus_path="app/task_store.py",
                expected_count=1,
                public=True,
            ),
            "keyset-cursor-compares-the-ordering-tuple": RuleExample(
                title="A keyset cursor compares the whole ordering tuple",
                scenario="keyset-cursor",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/task_store.py": "from psycopg.sql import SQL\n"
                    "\n"
                    "\n"
                    "async def list_tasks(cur, after, limit):\n"
                    '    where = SQL("(created_at, id) <= (%s, %s)")\n'
                    "    await cur.execute(\n"
                    '        SQL("SELECT id, created_at FROM task WHERE {w} ORDER BY created_at DESC, id DESC LIMIT %s")'
                    ".format(w=where),\n"
                    "        [*after, limit + 1],\n"
                    "    )\n"
                    "    rows = await cur.fetchall()\n"
                    "    next_cursor = (rows[limit].created_at, rows[limit].id) if len(rows) > limit else None\n"
                    "    return rows[:limit], next_cursor\n"
                },
                focus_path="app/task_store.py",
                expected_count=0,
                public=True,
            ),
            "created-at-is-followed-by-id": RuleExample(
                title="A stable key breaks equal-timestamp ties",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/task_store.py": "QUERY = (\n"
                    '    "SELECT id, created_at FROM task "\n'
                    '    "WHERE (created_at, id) < (%s, %s) "\n'
                    '    "ORDER BY created_at DESC, id DESC LIMIT 50"\n'
                    ")\n"
                },
                focus_path="app/task_store.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        path = context.path
        if not is_store_module(path) or context.generated:
            return []
        tree = context.tree
        if tree is None:
            return []

        diagnostics: list[Diagnostic] = []
        consumed: set[int] = set()
        docstrings = _docstring_nodes(tree)
        for node in context.nodes(ast.Constant, ast.BinOp, ast.JoinedStr):
            if id(node) in consumed or id(node) in docstrings:
                continue
            if isinstance(node, (ast.BinOp, ast.JoinedStr)):
                consumed.update(id(child) for child in walk(node))
            if not _is_fully_static_string(node):
                continue
            text = sql_string_value(node)
            if text is None:
                continue
            sql = strip_sql_noise(text)
            if _QUERY_SHAPE.search(sql) is None or (timestamp := _timestamp_ending_order_clause(sql)) is None:
                continue
            diagnostics.append(
                Diagnostic(
                    path=path,
                    line=node.lineno,
                    col=node.col_offset + 1,
                    code=self.code,
                    severity=Severity.ERROR,
                    message=(
                        f"Bounded query leaves `{timestamp}` as its final deterministic ordering item; add a unique "
                        "secondary key. For keyset pagination, include it in both ORDER BY and the cursor predicate."
                    ),
                )
            )
        diagnostics.extend(self._scalar_cursor_diagnostics(context, docstrings))
        diagnostics.sort(key=lambda diagnostic: (diagnostic.line, diagnostic.col))
        return diagnostics

    def _scalar_cursor_diagnostics(self, context: PythonFileContext, docstrings: Collection[int]) -> list[Diagnostic]:
        candidates = tuple(_cursor_predicates(context, docstrings))
        predicates = {id(candidate.node): candidate for candidate in candidates if not candidate.appended}
        lines = {predicate.node.lineno for predicate in predicates.values()}
        unpaired = [
            predicate
            for function in (context.nodes(ast.FunctionDef, ast.AsyncFunctionDef) if lines else [])
            if any(function.lineno <= line <= (function.end_lineno or line) for line in lines)
            for predicate in _unpaired_cursor_predicates(function, predicates, docstrings)
        ]
        appended = composed_scalar_seeks((candidate for candidate in candidates if candidate.appended), context)
        return [
            Diagnostic(
                path=context.path,
                line=predicate.node.lineno,
                col=predicate.node.col_offset + 1,
                code=self.code,
                severity=Severity.ERROR,
                message=(
                    f"Keyset cursor compares only `{predicate.column}` while the page is ordered by "
                    f"`{predicate.column}` and a secondary key, so rows sharing a timestamp repeat or are skipped; "
                    "compare the whole ordering tuple and carry the secondary key in the cursor."
                ),
            )
            for predicate in (*unpaired, *appended)
        ]


def _is_fully_static_string(node: ast.expr) -> bool:
    match node:
        case ast.Constant():
            return isinstance(node.value, str)
        case ast.JoinedStr():
            return all(isinstance(value, ast.Constant) and isinstance(value.value, str) for value in node.values)
        case _:
            pass
    return (
        isinstance(node, ast.BinOp)
        and isinstance(node.op, ast.Add)
        and _is_fully_static_string(node.left)
        and _is_fully_static_string(node.right)
    )


@dataclass(frozen=True, slots=True)
class _OrderClauseItems:
    end: int
    boundary: str
    item_starts: tuple[int, ...]


def _timestamp_ending_order_clause(sql: str) -> str | None:
    if _GROUPED_OR_DISTINCT.search(sql) is not None:
        return None
    depths = _depths(sql)
    for order in _ORDER_BY.finditer(sql):
        clause_depth = depths[order.start()]
        clause = _order_clause_items(sql, depths, order.end(), clause_depth)
        if clause.boundary not in {"LIMIT", "OFFSET", "FETCH"} or (
            clause.boundary == "FETCH" and _WITH_TIES.match(sql[clause.end :]) is not None
        ):
            continue
        items = _clause_items(sql, clause)
        if (timestamp := _unstable_timestamp_item(sql, depths, order.start(), clause_depth, items)) is not None:
            return timestamp
    return None


def _clause_items(sql: str, clause: _OrderClauseItems) -> list[str]:
    item_ends = [start - 1 for start in clause.item_starts[1:]] + [clause.end]
    return [sql[start:end].strip() for start, end in zip(clause.item_starts, item_ends, strict=True)]


def _cursor_predicates(context: PythonFileContext, docstrings: Collection[int]) -> Iterator[ScalarCursorPredicate]:
    for node in context.nodes(ast.Constant):
        if not isinstance(value := node.value, str) or id(node) in docstrings or not _SCALAR_CURSOR_HINT.search(value):
            continue
        sql = strip_sql_noise(value)
        if (match := _SCALAR_CURSOR.fullmatch(sql)) is not None:
            yield ScalarCursorPredicate(node, match.group("column").casefold(), appended=False)
        elif (match := _APPENDED_SCALAR_CURSOR.fullmatch(sql)) is not None:
            yield ScalarCursorPredicate(node, match.group("column").casefold(), appended=True)


def _unpaired_cursor_predicates(
    function: ast.FunctionDef | ast.AsyncFunctionDef,
    predicates: Mapping[int, ScalarCursorPredicate],
    docstrings: Collection[int],
) -> list[ScalarCursorPredicate]:
    nodes = list(own_nodes(function))
    owned = [predicate for node in nodes if (predicate := predicates.get(id(node))) is not None]
    if not owned:
        return []
    sql = [
        strip_sql_noise(value)
        for node in nodes
        if isinstance(node, ast.Constant) and isinstance(value := node.value, str) and id(node) not in docstrings
    ]
    tie_broken = {column for text in sql for column in _tie_broken_timestamps(text)}
    row_compared = {match.group("column").casefold() for text in sql for match in _ROW_COMPARISON.finditer(text)}
    emitted = _cursor_columns(nodes)
    return [
        predicate
        for predicate in owned
        if predicate.column in tie_broken and predicate.column in emitted and predicate.column not in row_compared
    ]


def _cursor_columns(nodes: Sequence[ast.AST]) -> set[str]:
    return {
        attribute.attr.casefold()
        for value in _cursor_values(nodes)
        for attribute in walk(value)
        if isinstance(attribute, ast.Attribute)
    }


def _tie_broken_timestamps(sql: str) -> set[str]:
    depths = _depths(sql)
    found: set[str] = set()
    for order in _ORDER_BY.finditer(sql):
        items = _clause_items(sql, _order_clause_items(sql, depths, order.end(), depths[order.start()]))
        found.update(
            timestamp.group("column").casefold()
            for item, later in itertools.pairwise(items)
            if (timestamp := _TIMESTAMP_ITEM.fullmatch(item)) is not None
            and _UNSTABLE_ITEM.fullmatch(_ORDER_MODIFIERS.sub("", _TRAILING_PLACEHOLDER.sub("", later)).strip()) is None
        )
    return found


def _cursor_values(nodes: Sequence[ast.AST]) -> Iterator[ast.expr]:
    for node in nodes:
        match node:
            case ast.Assign(targets=targets, value=value) if any(
                isinstance(target, ast.Name) and "cursor" in target.id.casefold() for target in targets
            ):
                yield value
            case ast.AnnAssign(target=ast.Name(id=name), value=ast.expr() as value) if "cursor" in name.casefold():
                yield value
            case ast.keyword(arg=str() as name, value=value) if "cursor" in name.casefold():
                yield value
            case _:
                pass


def _docstring_nodes(tree: ast.AST) -> set[int]:
    owners = (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
    found: set[int] = set()
    for owner in walk(tree):
        if not isinstance(owner, owners) or not owner.body:
            continue
        first = owner.body[0]
        if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
            found.add(id(first.value))
    return found


def _depths(sql: str) -> list[int]:
    depths: list[int] = []
    depth = 0
    for character in sql:
        depths.append(depth)
        if character == "(":
            depth += 1
        elif character == ")" and depth:
            depth -= 1
    return depths


def _order_clause_items(sql: str, depths: Sequence[int], item_start: int, clause_depth: int) -> _OrderClauseItems:
    clause_end = len(sql)
    boundary = ""
    item_starts = [item_start]
    index = item_start
    while index < len(sql):
        if depths[index] < clause_depth or sql[index] == ";" or (sql[index] == ")" and depths[index] == clause_depth):
            clause_end = index
            break
        if depths[index] == clause_depth:
            if sql[index] == ",":
                item_starts.append(index + 1)
            elif (boundary_match := _CLAUSE_BOUNDARY.match(sql, index)) is not None:
                clause_end = index
                boundary = boundary_match.group(0).upper()
                break
        index += 1
    return _OrderClauseItems(end=clause_end, boundary=boundary, item_starts=tuple(item_starts))


def _unstable_timestamp_item(
    sql: str, depths: Sequence[int], order_start: int, clause_depth: int, items: Sequence[str]
) -> str | None:
    for item_index, item in enumerate(items):
        timestamp = _TIMESTAMP_ITEM.fullmatch(item)
        if timestamp is not None and (
            item_index == len(items) - 1
            or all(_UNSTABLE_ITEM.fullmatch(later) is not None for later in items[item_index + 1 :])
        ):
            if _selects_only_ordering_value(sql, depths, order_start, clause_depth, item):
                continue
            return timestamp.group("column")
    return None


def _selects_only_ordering_value(
    sql: str,
    depths: Sequence[int],
    order_start: int,
    clause_depth: int,
    order_item: str,
) -> bool:
    select_starts = [
        match.end() for match in _SELECT.finditer(sql, 0, order_start) if depths[match.start()] == clause_depth
    ]
    if not select_starts:
        return False
    select_end = select_starts[-1]
    from_match = next(
        (match for match in _FROM.finditer(sql, select_end, order_start) if depths[match.start()] == clause_depth),
        None,
    )
    if from_match is None:
        return False
    projection = sql[select_end : from_match.start()].strip()
    if any(
        depths[index] == clause_depth and character == ","
        for index, character in enumerate(sql[select_end : from_match.start()], select_end)
    ):
        return False
    projection = _PROJECTION_ALIAS.sub("", projection).strip()
    ordered = _ORDER_MODIFIERS.sub("", order_item).strip()
    return _normalize_column_reference(projection) == _normalize_column_reference(ordered)


def _normalize_column_reference(expression: str) -> str:
    return re.sub(r"\s*\.\s*", ".", expression).casefold()
