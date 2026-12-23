import ast
from dataclasses import replace
from pathlib import Path

import pytest

from sarj_python_lint._fixes import apply_fixes
from sarj_python_lint.autofix import fix_source
from sarj_python_lint.rule_base import AutofixPolicy
from sarj_python_lint.rules.prefer_named_sql_parameters import PreferNamedSqlParameters


_PATH = Path("app/item_store.py")
_HEADER = (
    "from psycopg import Cursor\nfrom psycopg.sql import SQL\n\ndef write(cursor: Cursor, item, now, Kind, Json):\n"
)


def _bound_sql(source: str) -> str:
    calls = [node for node in ast.walk(ast.parse(source)) if isinstance(node, ast.Call)]
    (call,) = (node for node in calls if isinstance(node.func, ast.Attribute) and node.func.attr == "execute")
    query, parameters = call.args
    (template,) = (
        node.value
        for node in ast.walk(query)
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and "%" in node.value
    )
    match parameters:
        case ast.Dict(keys=keys, values=values):
            return template % {
                ast.literal_eval(key): ast.unparse(value) for key, value in zip(keys, values, strict=True) if key
            }
        case ast.Tuple(elts=values) | ast.List(elts=values):
            return template % tuple(map(ast.unparse, values))
        case _:
            pytest.fail("the parameters are not a literal")


def _suggested(statement: str) -> str:
    source = f"{_HEADER}    {statement}\n"
    (finding,) = PreferNamedSqlParameters().check(_PATH, source)
    (fix,) = finding.fixes
    assert fix.safety is AutofixPolicy.SUGGESTION
    fixed = apply_fixes(source, [replace(fix, safety=AutofixPolicy.SAFE)])
    assert PreferNamedSqlParameters().check(_PATH, fixed) == []
    assert _bound_sql(fixed) == _bound_sql(source)
    return fixed.removeprefix(_HEADER).strip()


@pytest.mark.parametrize(
    ("before", "after"),
    [
        pytest.param(
            'cursor.execute("UPDATE t SET a = %s WHERE b = %s AND a <> %s", (item.label, now, item.label))',
            'cursor.execute("UPDATE t SET a = %(label)s WHERE b = %(now)s AND a <> %(label)s", '
            '{"label": item.label, "now": now})',
            id="repeated-value",
        ),
        pytest.param(
            'cursor.execute(SQL("SELECT {f}, \'%%s\' WHERE a = %s OR b = %s").format(f=SQL("x")), [now, now])',
            'cursor.execute(SQL("SELECT {f}, \'%%s\' WHERE a = %(now)s OR b = %(now)s").format(f=SQL("x")), '
            '{"now": now})',
            id="composed-template",
        ),
        pytest.param(
            'cursor.execute("SELECT 1 WHERE a = %s AND b = %s AND c = %s AND a = %s", '
            "(item.org_id, item.other.org_id, item.id, item.org_id), prepare=False)",
            'cursor.execute("SELECT 1 WHERE a = %(org_id)s AND b = %(other_org_id)s AND c = %(item_id)s '
            'AND a = %(org_id)s", '
            '{"org_id": item.org_id, "other_org_id": item.other.org_id, "item_id": item.id}, prepare=False)',
            id="clash-names-the-owner",
        ),
        pytest.param(
            'cursor.execute("SELECT 1 WHERE a = %s AND a <> %s AND b = %s AND c > %s AND d = %s", '
            "(now, now, Kind.OPEN, item.age.total_seconds(), item.kind.value))",
            'cursor.execute("SELECT 1 WHERE a = %(now)s AND a <> %(now)s AND b = %(open_kind)s '
            'AND c > %(age_seconds)s AND d = %(kind)s", '
            '{"now": now, "open_kind": Kind.OPEN, "age_seconds": item.age.total_seconds(), "kind": item.kind.value})',
            id="derived-names",
        ),
        pytest.param(
            'cursor.execute("INSERT INTO t (a, b, made_at) VALUES (%s, COALESCE(%s, 0), %s)", (now, now, 7))',
            'cursor.execute("INSERT INTO t (a, b, made_at) VALUES (%(now)s, COALESCE(%(now)s, 0), %(made_at)s)", '
            '{"now": now, "made_at": 7})',
            id="inserted-column",
        ),
        pytest.param(
            'cursor.execute("SELECT 1 WHERE a = ANY(%s) AND b = %s AND c = %s AND b <> %s", '
            "([str(row) for row in item.rows], now, item.label if now else None, now))",
            'cursor.execute("SELECT 1 WHERE a = ANY(%(rows)s) AND b = %(now)s AND c = %(label)s AND b <> %(now)s", '
            '{"rows": [str(row) for row in item.rows], "now": now, "label": item.label if now else None})',
            id="collection-and-optional",
        ),
    ],
)
def test_names_the_parameters_and_keeps_every_value_in_place(before: str, after: str) -> None:
    assert _suggested(before) == after


def test_keeps_the_layout_of_a_multiline_call() -> None:
    assert (
        _suggested("""cursor.execute(
        \"\"\"
        SELECT 1 WHERE (%s::uuid IS NULL OR a = %s)
          -- both uses accept a uuid
          AND b = %s
        \"\"\",
        (
            item.org_id,
            item.org_id,
            "é",
        ),
    )""")
        == """cursor.execute(
        \"\"\"
        SELECT 1 WHERE (%(org_id)s::uuid IS NULL OR a = %(org_id)s)
          -- both uses accept a uuid
          AND b = %(b)s
        \"\"\",
        {
            "org_id": item.org_id,
            "b": "é",
        },
    )"""
    )


def test_names_a_wide_query_without_a_repeated_value() -> None:
    columns = [f"c{index}" for index in range(15)]
    placeholders = " AND ".join(f"{column} = %s" for column in columns)
    fixed = _suggested(f'cursor.execute("SELECT 1 WHERE {placeholders}", ({", ".join(map(str, range(15)))}))')

    assert "c14 = %(c14)s" in fixed
    assert '"c14": 14}' in fixed


def test_offers_no_fix_when_a_name_or_type_is_unproven(subtests: pytest.Subtests) -> None:
    statements = {
        "two-casts": 'cursor.execute("SELECT %s::uuid, %s::text", (now, now))',
        "cast-call": 'cursor.execute("SELECT CAST(%s AS uuid), %s::text", (now, now))',
        "cast-column": 'cursor.execute("SELECT 1 WHERE a = %s::uuid AND a::text = %s", (now, now))',
        "json-text": "cursor.execute(\"SELECT 1 WHERE a->>'b' = %s AND c = %s::int\", (now, now))",
        "array-and-scalar": 'cursor.execute("SELECT 1 WHERE a = %s AND b = ANY(%s)", (now, now))',
        "unnamed-constant": 'cursor.execute("SELECT %s, %s, %s", (now, now, 1))',
        "unnamed-expression": 'cursor.execute("SELECT %s, %s, %s", (now, now, item[0]))',
        "comment-on-the-values": 'cursor.execute("SELECT %s, %s, %s", (now, now, item.now))  # sarj-lint: other',
        "unresolved-clash": 'cursor.execute("SELECT %s, %s, %s", (now, now, str(now)))',
        "escaped-placeholder": 'cursor.execute("SELECT %s, \\x25s", (now, now))',
        "batch": 'cursor.executemany("SELECT %s, %s", [(now, now)])',
        "bound-query": 'query = "SELECT %s, %s"\n    cursor.execute(query, (now, now))',
        "fragment": 'cursor.execute(SQL("SELECT %s, {f}").format(f=SQL("%s")), (now, now))',
        "assignment": 'cursor.execute("SELECT %s, %s, %s", (now, now, (last := 1)))',
    }
    for name, statement in statements.items():
        with subtests.test(name):
            (finding,) = PreferNamedSqlParameters().check(_PATH, f"{_HEADER}    {statement}\n")
            assert finding.fixes == ()


def test_shares_no_value_whose_casts_differ_or_cannot_be_read(subtests: pytest.Subtests) -> None:
    pairs = (
        ("CAST(%s AS numeric(10,2))", "%s::text"),
        ("CAST((%s) AS numeric)", "%s::text"),
        ("CAST(%s AS character varying)", "%s::uuid"),
        ("CAST(%s AS interval day)", "%s::text"),
        ("(%s)::numeric", "%s::text"),
        ("%s/*x*/::numeric", "%s::text"),
        ("%s -- x\\n::numeric", "%s::text"),
        ("CAST(/*x*/ %s AS numeric)", "%s::text"),
        ("%s::timestamp(3) with time zone", "%s::timestamp"),
        ("%s::timestamp with time zone", "%s::timestamp"),
        ("%s::character varying", "%s::character"),
        ("%s::int[3]", "%s::int"),
        ("%s::int[]", "%s::int"),
        ("%s::int ARRAY", "%s::int"),
        ('%s::\\"Kind\\"', "%s::kind"),
        ("%s::app.kind", "%s::kind"),
        ("%s::varchar", "%s::text"),
        ("%s::national character varying", "%s::national character"),
        ("%s::timestamp/*x*/with time zone", "%s::timestamp"),
        ("%s::int/*x*/[]", "%s::int"),
        ("%s::int -- x\\n[]", "%s::int"),
        ("%s::kind", "%s::kind"),
    )
    for first, second in pairs:
        with subtests.test(first):
            source = f'{_HEADER}    cursor.execute("SELECT {first}, {second}", (now, now))\n'
            (finding,) = PreferNamedSqlParameters().check(_PATH, source)
            assert finding.fixes == ()


def test_shares_no_value_beside_a_formatted_fragment(subtests: pytest.Subtests) -> None:
    for text in (
        "%s{c}, %s::text",
        "%s::int{c}, %s::int",
        "%s {c}, %s",
        "{c}%s AS uuid), %s::text",
        "CAST(%s AS {c}), %s",
    ):
        with subtests.test(text):
            source = f'{_HEADER}    cursor.execute(SQL("SELECT {text}").format(c=item.cast), (now, now))\n'
            (finding,) = PreferNamedSqlParameters().check(_PATH, source)
            assert finding.fixes == ()


def test_leaves_a_python_comment_that_mentions_a_placeholder() -> None:
    source = f'{_HEADER}    cursor.execute(\n        "SELECT %s, %s "  # both %s\n        "FROM t",\n        (now, now),\n    )\n'
    (finding,) = PreferNamedSqlParameters().check(_PATH, source)
    assert finding.fixes == ()


def test_shares_a_value_whose_casts_name_one_type() -> None:
    fixed = _suggested('cursor.execute("SELECT %s::INT, CAST(%s AS integer), %s :: int4::text", (now, now, now))')
    assert fixed == (
        'cursor.execute("SELECT %(now)s::INT, CAST(%(now)s AS integer), %(now)s :: int4::text", {"now": now})'
    )


def test_a_bulk_fix_leaves_the_suggestion_alone() -> None:
    source = f'{_HEADER}    cursor.execute("SELECT %s, %s", (now, now))\n'
    assert fix_source(_PATH, source, rule_ids=(PreferNamedSqlParameters.id,)) == source
