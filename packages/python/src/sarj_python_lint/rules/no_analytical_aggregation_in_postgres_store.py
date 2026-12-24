from __future__ import annotations

import ast
from dataclasses import dataclass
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
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules._sql import sql_string_value
from sarj_python_lint.rules._transactional_sql import (
    fills_template,
    forwarded_postgres_queries,
    pattern_match_signal,
    query_signal,
    transactional_queries,
    unparsed_signal,
)


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence

    from sqlglot import exp

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._transactional_sql import TransactionalQuery


_TIME_BUCKET = re.compile(r"\b(?:DATE_TRUNC|TIME_BUCKET)\s*\(", re.IGNORECASE)
_GROUP_BY = re.compile(r"\bGROUP\s+BY\b", re.IGNORECASE)
_COMMON_AGGREGATE = re.compile(
    r"\b(?:COUNT|SUM|AVG|MIN|MAX|ARRAY_AGG|STRING_AGG|JSONB?_AGG|BOOL_AND|BOOL_OR|EVERY)\s*\(",
    re.IGNORECASE,
)
_LOCKING_READ = re.compile(r"\b(?:FOR\s+(?:NO\s+KEY\s+)?UPDATE|FOR\s+SHARE|SKIP\s+LOCKED)\b", re.IGNORECASE)
_PLACEHOLDER = re.compile(r"%%|%(?:\([^)]+\))?[sbt]")
_GROUP_KEYS_LIMIT = 2
_GROUP_AGGREGATES_LIMIT = 2
_SINGLE_GROUP_AGGREGATES_LIMIT = 3
_STRONG_ANALYTICAL: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("STDDEV", re.compile(r"\bSTDDEV(?:_POP|_SAMP)?\s*\(", re.IGNORECASE)),
    ("VARIANCE", re.compile(r"\b(?:VARIANCE|VAR_POP|VAR_SAMP)\s*\(", re.IGNORECASE)),
    ("CORR", re.compile(r"\bCORR\s*\(", re.IGNORECASE)),
    ("COVAR", re.compile(r"\bCOVAR_(?:POP|SAMP)\s*\(", re.IGNORECASE)),
    ("REGR", re.compile(r"\bREGR_[A-Z_]+\s*\(", re.IGNORECASE)),
    ("PERCENTILE", re.compile(r"\bPERCENTILE_(?:CONT|DISC)\s*\(", re.IGNORECASE)),
)


def analytical_signal(sql: str) -> str | None:
    if _LOCKING_READ.search(sql) is not None:
        return None
    for label, pattern in _STRONG_ANALYTICAL:
        if pattern.search(sql):
            return label
    if _TIME_BUCKET.search(sql) and _GROUP_BY.search(sql) and _COMMON_AGGREGATE.search(sql):
        return "time-bucketed GROUP BY"
    return _grouped_reporting_signal(sql)


def _grouped_reporting_signal(sql: str) -> str | None:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- paired with lazy parser import
    from sqlglot.errors import SqlglotError  # ruff: ignore[import-outside-top-level] -- paired with lazy parser import

    from sarj_python_lint.rules._postgres import parse_postgres  # ruff: ignore[import-outside-top-level] -- unsupported private SQL must not enter dependency logs.

    if _GROUP_BY.search(sql) is None or _COMMON_AGGREGATE.search(sql) is None:
        return None
    try:
        statements = parse_postgres(
            _PLACEHOLDER.sub(lambda match: ("%" if match.group() == "%%" else "?").ljust(len(match.group())), sql)
        )
    except SqlglotError, RecursionError:
        return None
    for statement in statements:
        if not isinstance(statement, exp.Query):
            continue
        for select in statement.find_all(exp.Select):
            if _is_reporting_select(select):
                return "grouped reporting shape"
    return None


def _is_reporting_select(select: object) -> bool:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- shared with lazy parser path

    if not isinstance(select, exp.Select):
        return False
    if _is_identity_bounded(select):
        return False
    group = select.args.get("group")
    group_count = len(group.expressions) if isinstance(group, exp.Group) else 0
    aggregate_count = sum(1 for aggregate in select.find_all(exp.AggFunc) if aggregate.parent_select is select)
    return bool(
        (group_count >= _GROUP_KEYS_LIMIT and aggregate_count >= _GROUP_AGGREGATES_LIMIT)
        or aggregate_count >= _SINGLE_GROUP_AGGREGATES_LIMIT
    )


def _is_identity_bounded(select: object) -> bool:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- shared with lazy parser path

    if not isinstance(select, exp.Select):
        return False
    where = select.args.get("where")
    if not isinstance(where, exp.Where):
        return False
    equality = _expression_arg(where, "this")
    if not isinstance(equality, exp.EQ):
        return False
    left = _expression_arg(equality, "this")
    right = _expression_arg(equality, "expression")
    return (isinstance(left, exp.Column) and left.name.casefold() == "id" and not isinstance(right, exp.Column)) or (
        isinstance(right, exp.Column) and right.name.casefold() == "id" and not isinstance(left, exp.Column)
    )


def _expression_arg(node: exp.Expr, key: str) -> exp.Expr | None:
    return next((child for child in node.iter_expressions() if child.arg_key == key), None)


@final
class NoAnalyticalAggregationInPostgresStore(Rule):
    id: str = "no-analytical-aggregation-in-postgres-store"
    code: str = "SARJ020"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Keep DISTINCT, GROUP BY, SQL aggregates and pattern-matching searches in analytical databases.",
        rationale=(
            "Project architecture reserves deduplication, grouping, and aggregate queries for ClickHouse "
            "or another analytical database, so reporting work does not compete with transactional reads. "
            "This is a datastore policy; SQL syntax alone cannot establish a query's execution cost."
        ),
        remediation=(
            "Move reporting and aggregation to ClickHouse or another analytical database with an explicit "
            "freshness contract. Use an indexed EXISTS or direct row lookup for operational existence checks. "
            "Preserve atomicity for transactional invariants; use an exact, explained SARJ020 exception when "
            "a reviewed invariant must remain in the transactional database."
        ),
        category=RuleCategory.ARCHITECTURE,
        autofix=AutofixPolicy.NONE,
        aliases=("no-aggregation-in-store-query", "no-analytical-queries-in-transactional-db"),
        limitations=(
            "Statically recoverable SQL in non-test, non-generated Python modules with native PostgreSQL, MySQL, or SQLite imports is analyzed, regardless of filename. The historical SARJ020 identifier is retained.",
            "Keyword fields of an import-proven psycopg.sql.SQL template's .format() are filled with SQL() string-constant fragments, directly or through an unambiguous, unmutated binding. Templates may also be literals or reached through one unambiguous, unmutated binding to a string constant or SQL() of a string constant. The filled template is analyzed at the use site, including writes whose RETURNING fields contain the SELECT. A fragment or template that is reported on its own stays unfilled at the use site.",
            "Composed Psycopg SQL that does not parse until its fields are filled, such as a CTE list or a WHERE clause spliced into a t-string, is checked by its tokens: SELECT DISTINCT, GROUP BY, a deduplicating set operation, or an unquoted, unqualified built-in aggregate call. A template or fragment already reported where it is filled is not reported again. Strings outside SQL() and t-strings abstain.",
            "A same-class method can forward an import-proven SQL() template with a literal or uniquely bound string to an unmutated helper parameter. Named-field composition is analyzed at each proven caller, with native PostgreSQL execution evidence required in mixed-backend modules.",
            "Every parsed SELECT DISTINCT (including DISTINCT ON), deduplicating UNION/INTERSECT/EXCEPT, GROUP BY, and built-in SQL aggregate is reported, including temporary-table AS queries, CTEs, nested writes, windowed aggregates, identity-bounded queries, and LIMIT queries. ALL set operations remain valid. This deliberately replaces the former reporting-size thresholds.",
            "A single imported backend owns module SQL. Resolvable first-party query contracts and re-exports retain their native analytical-provider evidence. Mixed backend modules require a direct query sink on a source-proven native connection or annotated parameter; unresolved receivers and separately bound queries abstain.",
            "Known ClickHouse, BigQuery, DuckDB, Snowflake, Trino, Athena, and Databricks drivers are analytical owners. Comments, scalar SQL values, identifiers, Python docstrings, and IS DISTINCT FROM do not trigger the policy.",
            "SQLite multi-argument MIN/MAX and MySQL ANY_VALUE retain their scalar semantics; PostgreSQL ANY_VALUE remains an aggregate.",
            "PostgreSQL pg_catalog aggregates and lowercase quoted built-ins retain native identity. Unknown schemas and distinct quoted uppercase PostgreSQL function names abstain. Executing EXPLAIN ANALYZE is analyzed; plan-only EXPLAIN and unsupported PostgreSQL EXPLAIN options abstain.",
            "PostgreSQL LIKE, ILIKE, SIMILAR TO and regex match operators (~, ~*, and their NOT forms) are reported in recovered queries and in string arguments to import-proven psycopg.sql.SQL constructors, which is how search filters are usually composed. A prefix-anchored constant pattern is not exempt. Bitwise NOT (unary ~) and regex functions such as regexp_match are not reported.",
            "Other dynamic SQL grammar, ORM expression trees, unknown wrappers, user-defined aggregates, and malformed SQL are not inferred. No automatic datastore migration is safe.",
        ),
        examples={
            "postgres-reporting-rollup": RuleExample(
                title="PostgreSQL computes a time-series reporting rollup",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/event_store.py": "import psycopg\n\n"
                    "QUERY = \"SELECT DATE_TRUNC('day', occurred_at), COUNT(*), AVG(latency_ms) "
                    'FROM event GROUP BY 1"\n'
                },
                focus_path="app/event_store.py",
                expected_count=1,
                public=True,
            ),
            "temporary-table-distinct": RuleExample(
                scenario="temporary-table",
                title="A temporary PostgreSQL table still performs deduplication",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/event_store.py": "import psycopg\n\n"
                    'QUERY = "CREATE TEMP TABLE report ON COMMIT DROP AS WITH rows AS '
                    '(SELECT DISTINCT team_id FROM event) SELECT team_id FROM rows"\n'
                },
                focus_path="app/event_store.py",
                expected_count=1,
                public=True,
            ),
            "temporary-table-operational-read": RuleExample(
                scenario="temporary-table",
                title="A temporary PostgreSQL table can materialize an operational row lookup",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/event_store.py": "import psycopg\n\n"
                    'QUERY = "CREATE TEMP TABLE report ON COMMIT DROP AS WITH rows AS '
                    '(SELECT team_id FROM event WHERE id = %s) SELECT team_id FROM rows"\n'
                },
                focus_path="app/event_store.py",
                expected_count=0,
                public=True,
            ),
            "postgres-ilike-search": RuleExample(
                scenario="pattern-matching",
                title="A PostgreSQL store composes a substring search filter",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/document_store.py": "from psycopg.sql import SQL\n\n"
                    "def title_filter(conditions: list[SQL]) -> None:\n"
                    '    conditions.append(SQL("d.title ILIKE %s"))\n'
                },
                focus_path="app/document_store.py",
                expected_count=1,
                public=True,
            ),
            "postgres-exact-filter": RuleExample(
                scenario="pattern-matching",
                title="A PostgreSQL store filters on an exact indexed value",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/document_store.py": "from psycopg.sql import SQL\n\n"
                    "def title_filter(conditions: list[SQL]) -> None:\n"
                    '    conditions.append(SQL("d.title = %s"))\n'
                },
                focus_path="app/document_store.py",
                expected_count=0,
                public=True,
            ),
            "operational-existence-lookup": RuleExample(
                title="PostgreSQL performs an operational existence lookup",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/account_store.py": 'import psycopg\n\nQUERY = "SELECT EXISTS(SELECT 1 FROM ledger WHERE account_id = %s)"\n'
                },
                focus_path="app/account_store.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        path = context.path
        if context.tree is None or is_test_path(path) or context.generated:
            return []
        findings: dict[tuple[int, int], str] = {}
        operational: list[TransactionalQuery] = []
        reported: list[str] = []
        unparsed: dict[TransactionalQuery, str] = {}
        for candidate in transactional_queries(context):
            if (signal := query_signal(candidate.sql, dialect=candidate.dialect)) is not None:
                findings[candidate.node.lineno, candidate.node.col_offset] = _aggregate_message(signal)
                reported.append(candidate.sql)
                continue
            operational.append(candidate)
            if (signal := unparsed_signal(candidate)) is not None:
                unparsed[candidate] = signal
            if candidate.dialect == "postgres" and (operator := pattern_match_signal(candidate.sql)) is not None:
                findings[candidate.node.lineno, candidate.node.col_offset] = _pattern_message(operator)
        for forwarded in forwarded_postgres_queries(operational, context):
            if (signal := query_signal(forwarded.sql)) is not None:
                findings.setdefault((forwarded.node.lineno, forwarded.node.col_offset), _aggregate_message(signal))
                reported.append(forwarded.sql)
        findings.update(_unfilled_findings(unparsed, reported))
        for fragment in _psycopg_sql_fragments(context):
            if (operator := pattern_match_signal(fragment.value)) is not None:
                findings.setdefault((fragment.node.lineno, fragment.node.col_offset), _pattern_message(operator))
        return [
            Diagnostic(path=path, line=line, col=col + 1, code=self.code, severity=Severity.ERROR, message=message)
            for (line, col), message in sorted(findings.items())
        ]


def _unfilled_findings(
    unparsed: Mapping[TransactionalQuery, str], reported: Sequence[str]
) -> dict[tuple[int, int], str]:
    return {
        (query.node.lineno, query.node.col_offset): _aggregate_message(signal)
        for query, signal in unparsed.items()
        if not any(fills_template(query.sql, sql) for sql in reported)
    }


_TEMPLATE_SQL = re.compile(r"\b(?:SELECT|WHERE|AND|OR|I?LIKE|SIMILAR\s+TO)\b")


@dataclass(frozen=True, slots=True)
class _Fragment:
    node: ast.expr
    value: str


def _psycopg_sql_fragments(context: PythonFileContext) -> Iterator[_Fragment]:
    if "psycopg" not in context.symbol_source:
        return
    for template in context.nodes(ast.TemplateStr):
        if (value := sql_string_value(template)) is not None and _TEMPLATE_SQL.search(value) is not None:
            yield _Fragment(template, value)
    for call in context.nodes(ast.Call):
        if not call.args or not (
            context.imports.resolves(call.func, sources=frozenset({"psycopg.sql"}), symbol="SQL")
            or (
                isinstance(call.func, ast.Attribute)
                and call.func.attr == "SQL"
                and context.imports.resolves(call.func.value, sources=frozenset({"psycopg"}), symbol="sql")
            )
        ):
            continue
        if (value := sql_string_value(call.args[0])) is not None:
            yield _Fragment(call.args[0], value)


def _aggregate_message(signal: str) -> str:
    return (
        f"{signal} belongs in ClickHouse or another analytical database under project policy. "
        "Use EXISTS or direct row lookups for operational reads. Preserve atomicity; "
        "a transactional invariant requires an exact, explained SARJ020 exception."
    )


def _pattern_message(operator: str) -> str:
    return (
        f"{operator} pattern matching is a search, and PostgreSQL cannot serve a leading-wildcard pattern from a "
        "B-tree index. Serve the search from ClickHouse behind a list-reader contract that pages PostgreSQL rows "
        "by the matching ids, or filter on an exact indexed value. A table with no ClickHouse mirror, or a search "
        "that must see the caller's own just-committed write, needs an exact, explained SARJ020 exception."
    )
