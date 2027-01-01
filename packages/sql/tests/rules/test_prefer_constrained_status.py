from itertools import pairwise, product
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from sarj_sql_lint.rule_base import DefaultLevel
from sarj_sql_lint.rules.prefer_constrained_status import PreferConstrainedStatus


if TYPE_CHECKING:
    from collections.abc import Iterator

    from sarj_sql_lint.rule_base import Diagnostic, RuleExample


_PATH = Path("supabase/migrations/001_job.sql")


def _check(source: str, path: Path = _PATH) -> list[Diagnostic]:
    return PreferConstrainedStatus().check(path, source)


@pytest.mark.parametrize(
    "example",
    tuple(PreferConstrainedStatus.public_examples().values()),
    ids=tuple(PreferConstrainedStatus.public_examples()),
)
def test_documented_examples(example: RuleExample) -> None:
    assert len(_check(example.focus_source, Path(example.focus_path))) == example.expected_count


@pytest.mark.parametrize(
    "check",
    [
        "NOT confirmed OR requested",
        "NOT (confirmed AND requested)",
        "confirmed <> requested",
        "confirmed = requested",
        "confirmed IS DISTINCT FROM requested",
        "confirmed IS NOT DISTINCT FROM requested",
        "confirmed IS DISTINCT FROM TRUE OR requested",
        "confirmed IS TRUE AND requested IS FALSE OR confirmed IS FALSE",
    ],
)
def test_flags_proven_restrictions_between_required_flags(check: str) -> None:
    source = f"CREATE TABLE job (requested BOOLEAN NOT NULL, confirmed BOOLEAN NOT NULL, CHECK ({check}));"
    [finding] = _check(source)
    assert finding.code == "SARJ129"
    assert finding.severity is DefaultLevel.WARNING
    assert "confirmed, requested" in finding.message


@pytest.mark.parametrize(
    "check",
    [
        "confirmed OR NOT confirmed OR requested",
        "confirmed AND NOT confirmed AND requested",
        "confirmed AND requested",
        "confirmed OR (requested AND NOT requested)",
        "confirmed IS NULL OR requested",
        "custom(confirmed, requested)",
        "custom(confirmed) IS DISTINCT FROM requested",
        "requested = 1 OR confirmed",
    ],
)
def test_abstains_for_independent_tautological_impossible_or_unknown_checks(check: str) -> None:
    assert _check(f"CREATE TABLE job (requested BOOLEAN NOT NULL, confirmed BOOLEAN NOT NULL, CHECK ({check}));") == []


@pytest.mark.parametrize(
    ("declaration", "check"),
    list(
        product(
            ["requested BOOLEAN", "requested BOOLEAN NULL", "requested INTEGER NOT NULL"],
            ["NOT confirmed OR requested", "confirmed IS DISTINCT FROM requested"],
        )
    ),
)
def test_unproven_boolean_domain_is_not_guessed(declaration: str, check: str) -> None:
    assert _check(f"CREATE TABLE job ({declaration}, confirmed BOOLEAN NOT NULL, CHECK ({check}));") == []


def test_explicitly_nullable_flags_are_not_treated_as_not_null() -> None:
    assert _check("CREATE TABLE t (a BOOLEAN NULL, b BOOLEAN NULL, CHECK (NOT a OR b));") == []


def test_quoted_columns_have_exact_case_and_diagnostics_have_source_offsets() -> None:
    source = '-- migrate:up\nSELECT 1;\nCREATE TABLE job (\n  "Request" BOOLEAN NOT NULL,\n  "confirm)ed" BOOLEAN NOT NULL,\n  CHECK (NOT "confirm)ed" OR "Request")\n);'
    (finding,) = _check(source)
    assert (finding.line, finding.col) == (4, 3)
    assert '"Request"' in finding.message


def test_interacting_checks_can_eliminate_dependence() -> None:
    assert _check("CREATE TABLE job (a BOOLEAN NOT NULL, b BOOLEAN NOT NULL, CHECK (NOT a OR b), CHECK (a));") == []


@pytest.mark.parametrize(
    ("checks", "expected"),
    [
        ("CHECK (NOT b OR a), CHECK (NOT c OR b)", {frozenset({"a", "b", "c"})}),
        ("CHECK (NOT b OR a), CHECK (NOT b OR a)", {frozenset({"a", "b"})}),
        ("CHECK (NOT b OR a), CHECK (NOT a OR b)", {frozenset({"a", "b"})}),
        ("CHECK (NOT b OR a), CHECK (NOT a OR b), CHECK (a)", set[frozenset[str]]()),
        ("CHECK ((NOT b OR a) AND (c OR NOT c))", {frozenset({"a", "b"})}),
        ("CHECK ((NOT b OR a) AND c)", {frozenset({"a", "b"})}),
        ("CHECK ((a AND b) OR (NOT a AND c))", {frozenset({"a", "b", "c"})}),
        ("CHECK ((a = b) AND (c = d))", {frozenset({"a", "b"}), frozenset({"c", "d"})}),
        ("CHECK ((a = b) AND (c <> d))", {frozenset({"a", "b"}), frozenset({"c", "d"})}),
        (
            "CHECK ((a = b) AND (c <> d) AND (a OR NOT a OR c))",
            {frozenset({"a", "b"}), frozenset({"c", "d"})},
        ),
        ("CHECK ((a <> b) <> c)", {frozenset({"a", "b", "c"})}),
        ("CHECK (NOT b OR a), CHECK (TRUE)", {frozenset({"a", "b"})}),
        ("CHECK (NOT b OR a), CHECK (FALSE)", set[frozenset[str]]()),
        ("CHECK (NOT b OR a), CHECK (c), CHECK (NOT c)", set[frozenset[str]]()),
        ("CHECK (NOT b OR a), CHECK (custom(a))", set[frozenset[str]]()),
        ("CHECK (NOT b OR a), CHECK (custom(c))", {frozenset({"a", "b"})}),
        ("CHECK (NOT b OR a), CHECK (custom())", set[frozenset[str]]()),
        ("CHECK (NOT b OR a), CHECK (job.a)", set[frozenset[str]]()),
    ],
)
def test_reports_only_jointly_dependent_factors(checks: str, expected: set[frozenset[str]]) -> None:
    columns = ", ".join(f"{name} BOOLEAN NOT NULL" for name in "abcd")
    findings = _check(f"CREATE TABLE job ({columns}, {checks});")
    actual = {_fields(finding) for finding in findings}
    assert actual == expected
    assert len(findings) == len(actual)


def _fields(finding: Diagnostic) -> frozenset[str]:
    return frozenset(finding.message.split("booleans ", 1)[1].split(". Review", 1)[0].split(", "))


@pytest.mark.parametrize("flags", range(2, 7))
def test_joint_state_relations_remain_bounded_to_six_fields(flags: int) -> None:
    names = "abcdef"[:flags]
    columns = ", ".join(f"{name} BOOLEAN NOT NULL" for name in names)
    checks = ", ".join(f"CHECK (NOT {right} OR {left})" for left, right in pairwise(names))
    (finding,) = _check(f"CREATE TABLE job ({columns}, {checks});")
    assert _fields(finding) == frozenset(names)


def test_excessive_connected_state_relations_abstain_without_partial_groups() -> None:
    names = "abcdefg"
    columns = ", ".join(f"{name} BOOLEAN NOT NULL" for name in names)
    checks = ", ".join(f"CHECK (NOT {right} OR {left})" for left, right in pairwise(names))
    assert _check(f"CREATE TABLE job ({columns}, {checks});") == []


def test_six_axes_keep_three_way_dependence_separate_from_a_pair_and_an_independent_flag() -> None:
    columns = ", ".join(f"{name} BOOLEAN NOT NULL" for name in "abcdef")
    findings = _check(f"CREATE TABLE job ({columns}, CHECK (((a <> b) <> c) AND (d = e) AND (f OR NOT f)));")
    assert {_fields(finding) for finding in findings} == {frozenset({"a", "b", "c"}), frozenset({"d", "e"})}


@pytest.mark.parametrize("extra", ["CHECK (a = c)", "CHECK (NOT c OR a)", "CHECK (NOT c OR b)"])
def test_sibling_nullable_flag_checks_do_not_poison_pure_required_boolean_conjuncts(extra: str) -> None:
    (finding,) = _check(
        f"CREATE TABLE job (a BOOLEAN NOT NULL, b BOOLEAN NOT NULL, c BOOLEAN, CHECK (NOT b OR a), {extra}, CHECK (c));"
    )
    assert _fields(finding) == frozenset({"a", "b"})


def test_conjuncts_mixing_nullable_or_non_boolean_columns_still_abstain() -> None:
    assert (
        _check(
            "CREATE TABLE job (a BOOLEAN NOT NULL, b BOOLEAN NOT NULL, c BOOLEAN, org_id UUID, "
            "CHECK (NOT b OR c), CHECK (b OR org_id IS NULL));"
        )
        == []
    )


def test_non_boolean_conjunct_or_sibling_check_does_not_poison_dependent_booleans() -> None:
    shared_and = (
        "CREATE TABLE provisioned_number (\n"
        "  id UUID PRIMARY KEY,\n"
        "  is_owned_by_singular_client BOOLEAN NOT NULL,\n"
        "  is_dedicated_to_client BOOLEAN NOT NULL,\n"
        "  organization_id UUID,\n"
        "  CONSTRAINT legal_state CHECK (\n"
        "    (NOT is_owned_by_singular_client OR is_dedicated_to_client)\n"
        "    AND (is_dedicated_to_client OR organization_id IS NULL)\n"
        "  )\n"
        ");"
    )
    (finding,) = _check(shared_and)
    assert _fields(finding) == frozenset({"is_owned_by_singular_client", "is_dedicated_to_client"})

    sibling = (
        "CREATE TABLE conversation (\n"
        "  secure_input BOOLEAN NOT NULL,\n"
        "  step_up_chosen BOOLEAN NOT NULL,\n"
        "  step_up_code_ttl INTEGER,\n"
        "  CHECK (NOT secure_input OR step_up_code_ttl IS NOT NULL),\n"
        "  CHECK (NOT step_up_chosen OR secure_input)\n"
        ");"
    )
    (sibling_finding,) = _check(sibling)
    assert _fields(sibling_finding) == frozenset({"secure_input", "step_up_chosen"})


def test_trivial_is_not_null_check_does_not_poison_dependent_booleans() -> None:
    (finding,) = _check(
        "CREATE TABLE job (a BOOLEAN NOT NULL, b BOOLEAN NOT NULL, CHECK (NOT b OR a), CHECK (b IS NOT NULL));"
    )
    assert _fields(finding) == frozenset({"a", "b"})


def test_non_null_or_pk_is_null_disjunct_does_not_poison_dependent_booleans() -> None:
    inline_pk = (
        "CREATE TABLE canary (\n"
        "  id UUID PRIMARY KEY,\n"
        "  cancel_requested BOOLEAN NOT NULL,\n"
        "  cleanup_confirmed BOOLEAN NOT NULL,\n"
        "  CHECK (NOT cleanup_confirmed OR cancel_requested OR id IS NULL)\n"
        ");"
    )
    (finding,) = _check(inline_pk)
    assert _fields(finding) == frozenset({"cancel_requested", "cleanup_confirmed"})

    table_pk = (
        "CREATE TABLE canary (\n"
        "  id UUID,\n"
        "  cancel_requested BOOLEAN NOT NULL,\n"
        "  cleanup_confirmed BOOLEAN NOT NULL,\n"
        "  PRIMARY KEY (id),\n"
        "  CHECK (NOT cleanup_confirmed OR cancel_requested OR id IS NOT DISTINCT FROM NULL)\n"
        ");"
    )
    (table_pk_finding,) = _check(table_pk)
    assert _fields(table_pk_finding) == frozenset({"cancel_requested", "cleanup_confirmed"})

    nullable_disjunct = (
        "CREATE TABLE canary (\n"
        "  id UUID,\n"
        "  cancel_requested BOOLEAN NOT NULL,\n"
        "  cleanup_confirmed BOOLEAN NOT NULL,\n"
        "  CHECK (NOT cleanup_confirmed OR cancel_requested OR id IS NULL)\n"
        ");"
    )
    assert _check(nullable_disjunct) == []


def test_user_defined_composite_is_null_not_folded_but_is_distinct_from_null_is() -> None:
    lifecycle_with_composite = (
        "CREATE TABLE audio_file (\n"
        "  id UUID PRIMARY KEY,\n"
        "  meta audio_meta NOT NULL,\n"
        "  is_preprocessed BOOLEAN NOT NULL DEFAULT FALSE,\n"
        "  is_transcribed BOOLEAN NOT NULL DEFAULT FALSE,\n"
        "  is_aligned BOOLEAN NOT NULL DEFAULT FALSE,\n"
        "  CHECK (NOT is_transcribed OR meta IS NOT NULL)\n"
        ");"
    )
    assert _check(lifecycle_with_composite) == []

    composite_is_null_disjunct = (
        "CREATE TABLE job (\n"
        "  meta audio_meta NOT NULL,\n"
        "  a BOOLEAN NOT NULL,\n"
        "  b BOOLEAN NOT NULL,\n"
        "  CHECK (NOT b OR a OR meta IS NULL)\n"
        ");"
    )
    assert _check(composite_is_null_disjunct) == []

    composite_distinct_disjunct = (
        "CREATE TABLE job (\n"
        "  meta audio_meta NOT NULL,\n"
        "  a BOOLEAN NOT NULL,\n"
        "  b BOOLEAN NOT NULL,\n"
        "  CHECK (NOT b OR a OR meta IS NOT DISTINCT FROM NULL)\n"
        ");"
    )
    (finding,) = _check(composite_distinct_disjunct)
    assert _fields(finding) == frozenset({"a", "b"})


@pytest.mark.parametrize(
    "type_sql",
    [
        "object",
        "list",
        "variant",
        '"integer"',
        '"text"',
        '"uuid"',
        '"varchar"(64)',
        '"pg_catalog".int4',
        'pg_catalog."int4"',
        "public.integer",
        "public.text",
        "double",
        "string",
        "blob",
        "datetime",
        "number",
        "vector",
        "geometry",
        "geography",
        "hstore",
        "tinyint",
        "binary",
        "varbinary",
        "INTEGER[]",
        "INTEGER ARRAY",
        "INTEGER ARRAY[4]",
        "VARCHAR(64)[]",
        "CHAR VARYING(64)[]",
        "CHAR VARYING[]",
        "TIMESTAMP(6) WITH TIME ZONE[]",
    ],
)
def test_non_builtin_quoted_schema_qualified_or_array_types_do_not_fold_is_null(type_sql: str) -> None:
    check_disjunct = (
        f"CREATE TABLE job (\n"
        f"  meta {type_sql} NOT NULL,\n"
        f"  a BOOLEAN NOT NULL,\n"
        f"  b BOOLEAN NOT NULL,\n"
        f"  CHECK (NOT b OR a OR meta IS NULL)\n"
        f");"
    )
    assert _check(check_disjunct) == []

    unguarded_guard = (
        f"CREATE TABLE audio_file (\n"
        f"  id UUID PRIMARY KEY,\n"
        f"  meta {type_sql} NOT NULL,\n"
        f"  is_preprocessed BOOLEAN NOT NULL DEFAULT FALSE,\n"
        f"  is_transcribed BOOLEAN NOT NULL DEFAULT FALSE,\n"
        f"  is_aligned BOOLEAN NOT NULL DEFAULT FALSE,\n"
        f"  CHECK (NOT is_transcribed OR meta IS NOT NULL)\n"
        f");"
    )
    assert _check(unguarded_guard) == []


@pytest.mark.parametrize(
    "type_sql",
    [
        "UUID PRIMARY KEY",
        "BIGINT NOT NULL",
        "TEXT NOT NULL",
        "TIMESTAMPTZ NOT NULL",
        "INTEGER NOT NULL",
        "DOUBLE PRECISION NOT NULL",
        "/* cmt */ DOUBLE /* nested /* cmt */ */ PRECISION NOT NULL",
        "-- cmt\n  CHARACTER VARYING(64) NOT NULL",
        "CHARACTER VARYING(64) NOT NULL",
        "CHAR VARYING(64) NOT NULL",
        "TIMESTAMP(6) WITH TIME ZONE NOT NULL",
        "TIME WITHOUT TIME ZONE NOT NULL",
        "NUMERIC(10, 2) NOT NULL",
        "pg_catalog.int4 NOT NULL",
        "OID NOT NULL",
        "INTERVAL YEAR TO MONTH NOT NULL",
        "INT4RANGE NOT NULL",
    ],
)
def test_builtin_postgres_scalar_types_fold_is_null(type_sql: str) -> None:
    source = (
        f"CREATE TABLE job (\n"
        f"  k {type_sql},\n"
        f"  a BOOLEAN NOT NULL,\n"
        f"  b BOOLEAN NOT NULL,\n"
        f"  CHECK (NOT b OR a OR k IS NULL)\n"
        f");"
    )
    (finding,) = _check(source)
    assert _fields(finding) == frozenset({"a", "b"})


def test_quoted_boolean_type_is_not_treated_as_builtin_boolean() -> None:
    assert _check('CREATE TABLE job (a "boolean" NOT NULL, b "boolean" NOT NULL, CHECK (NOT b OR a));') == []
    assert (
        _check('CREATE TABLE item (is_preprocessed "boolean", is_transcribed "boolean", is_aligned "boolean");') == []
    )


def test_composite_primary_key_booleans_without_explicit_not_null_are_analyzed() -> None:
    (finding,) = _check("CREATE TABLE job (a BOOLEAN, b BOOLEAN, PRIMARY KEY (a, b), CHECK (NOT b OR a));")
    assert _fields(finding) == frozenset({"a", "b"})


@pytest.mark.parametrize("check", ["a IN (b)", "a NOT IN (b)", "a IN (TRUE, b)"])
def test_in_and_not_in_restrictions_between_required_flags(check: str) -> None:
    (finding,) = _check(f"CREATE TABLE job (a BOOLEAN NOT NULL, b BOOLEAN NOT NULL, CHECK ({check}));")
    assert _fields(finding) == frozenset({"a", "b"})


@pytest.mark.parametrize("check", ["a IN (b, NULL)", "a NOT IN (b, NULL)"])
def test_in_and_not_in_with_null_abstain_under_three_valued_logic(check: str) -> None:
    assert _check(f"CREATE TABLE job (a BOOLEAN NOT NULL, b BOOLEAN NOT NULL, CHECK ({check}));") == []


def test_demorgan_negated_disjunction_and_double_negation_split_conjuncts() -> None:
    demorgan = (
        "CREATE TABLE provisioned_number (\n"
        "  id UUID PRIMARY KEY,\n"
        "  is_owned_by_singular_client BOOLEAN NOT NULL,\n"
        "  is_dedicated_to_client BOOLEAN NOT NULL,\n"
        "  organization_id UUID,\n"
        "  CONSTRAINT legal_state CHECK (\n"
        "    NOT (\n"
        "      (is_owned_by_singular_client AND NOT is_dedicated_to_client)\n"
        "      OR (NOT is_dedicated_to_client AND organization_id IS NOT NULL)\n"
        "    )\n"
        "  )\n"
        ");"
    )
    (finding,) = _check(demorgan)
    assert _fields(finding) == frozenset({"is_owned_by_singular_client", "is_dedicated_to_client"})

    double_neg = (
        "CREATE TABLE job (\n"
        "  a BOOLEAN NOT NULL,\n"
        "  b BOOLEAN NOT NULL,\n"
        "  org_id UUID,\n"
        "  CHECK (NOT (NOT ((NOT b OR a) AND (b OR org_id IS NULL))))\n"
        ");"
    )
    (double_neg_finding,) = _check(double_neg)
    assert _fields(double_neg_finding) == frozenset({"a", "b"})


def test_duplicate_columns_do_not_establish_a_state_contract() -> None:
    assert (
        _check("CREATE TABLE job (a BOOLEAN NOT NULL, a BOOLEAN NOT NULL, b BOOLEAN NOT NULL, CHECK (NOT b OR a));")
        == []
    )


def test_empty_delimited_identifiers_do_not_establish_a_postgres_contract(subtests: pytest.Subtests) -> None:
    for case, source in [
        ("empty-column", 'CREATE TABLE job ("" BOOLEAN NOT NULL, b BOOLEAN NOT NULL, CHECK (NOT b OR ""));'),
        ("empty-table", 'CREATE TABLE "" (a BOOLEAN NOT NULL, b BOOLEAN NOT NULL, CHECK (NOT b OR a));'),
        ("empty-schema", 'CREATE TABLE "".job (a BOOLEAN NOT NULL, b BOOLEAN NOT NULL, CHECK (NOT b OR a));'),
        (
            "empty-constraint",
            'CREATE TABLE job (a BOOLEAN NOT NULL, b BOOLEAN NOT NULL, CONSTRAINT "" CHECK (NOT b OR a));',
        ),
    ]:
        with subtests.test(case):
            assert _check(source) == []


def test_nonempty_quoted_space_identifiers_are_preserved() -> None:
    (finding,) = _check('CREATE TABLE " " (" " BOOLEAN NOT NULL, b BOOLEAN NOT NULL, CHECK (NOT b OR " "));')
    assert _fields(finding) == frozenset({'" "', "b"})


def test_unsupported_types_writers_and_unknown_truth_values_do_not_prove_a_state_group(
    subtests: pytest.Subtests,
) -> None:
    for source in [
        "CREATE DOMAIN flag AS BOOLEAN; CREATE TABLE job (a flag NOT NULL, b BOOLEAN NOT NULL, CHECK (NOT b OR a));",
        "CREATE TABLE job (a BOOLEAN NOT NULL, b BOOLEAN NOT NULL, CHECK (NOT b OR a::BOOLEAN));",
        "CREATE TABLE job (a BOOLEAN NOT NULL, b BOOLEAN NOT NULL, CHECK (NOT b OR a)) INHERITS (parent);",
        "CREATE TABLE job (a BOOLEAN GENERATED ALWAYS AS (TRUE) STORED NOT NULL, b BOOLEAN NOT NULL, CHECK (NOT b OR a));",
        "CREATE TABLE job (a BOOLEAN NOT NULL, b BOOLEAN NOT NULL, CHECK (NOT b OR a OR NULL));",
        "CREATE TABLE job (a BOOLEAN NOT NULL, b BOOLEAN NOT NULL, CHECK (NOT b OR a), CHECK (NULL));",
        "ALTER TABLE job ADD CONSTRAINT lifecycle CHECK (NOT b OR a);",
        "UPDATE job SET a = TRUE, b = FALSE;",
    ]:
        with subtests.test(source=source):
            assert _check(source) == []


def test_required_bool_aliases_keep_postgres_identifier_normalization() -> None:
    (finding,) = _check(
        "CREATE TABLE job (REQUESTED BOOL NOT NULL, CONFIRMED BOOL NOT NULL, CHECK (NOT CONFIRMED OR REQUESTED));"
    )
    assert _fields(finding) == frozenset({"requested", "confirmed"})


def test_repeated_checks_within_the_budget_still_have_one_owner() -> None:
    checks = ", ".join("CHECK (NOT b OR a)" for _ in range(32))
    (finding,) = _check(f"CREATE TABLE job (a BOOLEAN NOT NULL, b BOOLEAN NOT NULL, {checks});")
    assert _fields(finding) == frozenset({"a", "b"})


def test_six_field_parity_at_both_check_and_node_limits_reports_once() -> None:
    predicate = "((((a <> b) <> c) <> d) <> e) <> f"
    columns = ", ".join(f"{name} BOOLEAN NOT NULL" for name in "abcdef")
    checks = ", ".join([f"CHECK ({predicate})"] * 24 + ["CHECK (TRUE)"] * 8)
    (finding,) = _check(f"CREATE TABLE job ({columns}, {checks});")
    assert _fields(finding) == frozenset("abcdef")


def test_inline_and_named_checks_share_the_same_column_relation() -> None:
    source = "CREATE TABLE job (a BOOLEAN NOT NULL CHECK (NOT b OR a), b BOOLEAN NOT NULL, CONSTRAINT together CHECK (NOT a OR b));"
    (finding,) = _check(source)
    assert _fields(finding) == frozenset({"a", "b"})


def test_factors_are_reported_at_their_own_first_column_in_source_order() -> None:
    source = "CREATE TABLE job (z BOOLEAN NOT NULL, a BOOLEAN NOT NULL, y BOOLEAN NOT NULL, b BOOLEAN NOT NULL, CHECK ((z = y) AND (a = b)));"
    findings = _check(source)
    assert [_fields(finding) for finding in findings] == [frozenset({"z", "y"}), frozenset({"a", "b"})]
    assert [finding.col for finding in findings] == [source.index("z BOOLEAN") + 1, source.index("a BOOLEAN") + 1]


@pytest.mark.parametrize(
    "checks",
    [", ".join("CHECK (NOT b OR a)" for _ in range(33)), "CHECK (" + " OR ".join("a = b" for _ in range(130)) + ")"],
    ids=["too-many-checks", "predicate-node-budget"],
)
def test_oversized_predicates_abstain_without_partial_findings(checks: str) -> None:
    assert _check(f"CREATE TABLE job (a BOOLEAN NOT NULL, b BOOLEAN NOT NULL, {checks});") == []


def _oracle_factors(states: set[tuple[bool, ...]], names: tuple[str, ...]) -> set[frozenset[str]]:
    if not states:
        return set()
    best: tuple[tuple[int, ...], ...] = ()
    for groups in _oracle_partitions(tuple(range(len(names)))):
        if len(groups) > len(best) and _oracle_reconstruction(states, groups, len(names)) == states:
            best = groups
    return {frozenset(names[index] for index in group) for group in best if len(group) > 1}


def _oracle_partitions(indices: tuple[int, ...]) -> Iterator[tuple[tuple[int, ...], ...]]:
    if not indices:
        yield ()
        return
    first, *rest = indices
    for groups in _oracle_partitions(tuple(rest)):
        yield ((first,), *groups)
        for index, group in enumerate(groups):
            yield (*groups[:index], (first, *group), *groups[index + 1 :])


def _oracle_reconstruction(
    states: set[tuple[bool, ...]], groups: tuple[tuple[int, ...], ...], width: int
) -> set[tuple[bool, ...]]:
    projections = [{tuple(row[index] for index in group) for row in states} for group in groups]
    reconstructed: set[tuple[bool, ...]] = set()
    for pieces in product(*projections):
        values = dict(
            pair for group, piece in zip(groups, pieces, strict=True) for pair in zip(group, piece, strict=True)
        )
        reconstructed.add(tuple(values[index] for index in range(width)))
    return reconstructed


def _relation_sql(states: set[tuple[bool, ...]], names: tuple[str, ...]) -> str:
    columns = ", ".join(f"{name} BOOLEAN NOT NULL" for name in names)
    clauses = [
        "(" + " AND ".join(name if value else f"NOT {name}" for name, value in zip(names, row, strict=True)) + ")"
        for row in sorted(states)
    ]
    predicate = " OR ".join(clauses) or "FALSE"
    return f"CREATE TABLE job ({columns}, CHECK ({predicate}));"


@pytest.mark.parametrize("width", [2, 3])
def test_every_small_boolean_relation_matches_an_independent_partition_oracle(width: int) -> None:
    names = tuple("abc"[:width])
    rows = tuple(product((False, True), repeat=width))
    for mask in range(1 << len(rows)):
        states = {row for index, row in enumerate(rows) if mask & (1 << index)}
        findings = _check(_relation_sql(states, names))
        assert {_fields(finding) for finding in findings} == _oracle_factors(states, names), mask
        assert len(findings) == len({_fields(finding) for finding in findings}), mask


def test_comments_literals_routines_and_malformed_input_are_inert(subtests: pytest.Subtests) -> None:
    for source in [
        "-- CREATE TABLE t (a BOOLEAN NOT NULL, b BOOLEAN NOT NULL, CHECK (NOT a OR b));",
        "SELECT $$CREATE TABLE t (a BOOLEAN NOT NULL, b BOOLEAN NOT NULL, CHECK (NOT a OR b));$$;",
        "DO $$ BEGIN CREATE TABLE t (a BOOLEAN NOT NULL, b BOOLEAN NOT NULL, CHECK (NOT a OR b)); END $$;",
        "CREATE TABLE t (a BOOLEAN NOT NULL, b BOOLEAN NOT NULL, CHECK (NOT a OR b);",
    ]:
        with subtests.test(source=source):
            assert _check(source) == []


@pytest.mark.parametrize(
    "path", ["queries/job.sql", "postgres/tests/migrations/job.sql", "mysql/migrations/job.sql", "supabase/schema.sql"]
)
def test_scope_exclusions(path: str) -> None:
    assert _check("CREATE TABLE t (a BOOLEAN NOT NULL, b BOOLEAN NOT NULL, CHECK (NOT a OR b));", Path(path)) == []


def test_unrelated_tables_and_string_predicates_do_not_prove_flag_dependence() -> None:
    source = "CREATE TABLE a (flag BOOLEAN NOT NULL); CREATE TABLE b (other BOOLEAN NOT NULL, CHECK (flag OR other));"
    assert _check(source) == []


def test_copy_input_cannot_manufacture_a_schema_contract() -> None:
    assert (
        _check(
            "COPY docs FROM STDIN;\nCREATE TABLE t (a BOOLEAN NOT NULL, b BOOLEAN NOT NULL, CHECK (NOT a OR b));\n\\.\n"
        )
        == []
    )


@pytest.mark.parametrize(
    ("columns", "expected_cols"),
    [
        (
            "is_preprocessed BOOLEAN NOT NULL DEFAULT FALSE, is_transcribed BOOLEAN NOT NULL DEFAULT FALSE, is_aligned BOOLEAN NOT NULL DEFAULT FALSE",
            ("is_aligned", "is_preprocessed", "is_transcribed"),
        ),
        (
            "is_submitted BOOLEAN NOT NULL, is_approved BOOLEAN NOT NULL, is_archived BOOLEAN NOT NULL",
            ("is_approved", "is_archived", "is_submitted"),
        ),
        (
            "started BOOLEAN NOT NULL, completed BOOLEAN NOT NULL, failed BOOLEAN NOT NULL, cancelled BOOLEAN NOT NULL",
            ("cancelled", "completed", "failed", "started"),
        ),
    ],
)
def test_flags_three_or_more_unguarded_lifecycle_booleans(columns: str, expected_cols: tuple[str, ...]) -> None:
    findings = _check(f"CREATE TABLE pipeline_item (id UUID PRIMARY KEY, {columns});")
    assert len(findings) == 1
    assert findings[0].code == "SARJ129"
    assert findings[0].severity is DefaultLevel.WARNING
    for col in expected_cols:
        assert col in findings[0].message


@pytest.mark.parametrize(
    "columns",
    [
        "is_active BOOLEAN NOT NULL, is_public BOOLEAN NOT NULL, is_featured BOOLEAN NOT NULL, is_pinned BOOLEAN NOT NULL",
        "is_test BOOLEAN NOT NULL, is_mock BOOLEAN NOT NULL, is_verified BOOLEAN NOT NULL, is_completed BOOLEAN NOT NULL",
        "email_verified BOOLEAN NOT NULL, phone_verified BOOLEAN NOT NULL, identity_verified BOOLEAN NOT NULL",
        "is_verified BOOLEAN NOT NULL, was_verified BOOLEAN NOT NULL, has_verified BOOLEAN NOT NULL",
        "is_preprocessed BOOLEAN NOT NULL, is_transcribed BOOLEAN NOT NULL",
        "is_preprocessed BOOLEAN GENERATED ALWAYS AS (TRUE) STORED, is_transcribed BOOLEAN NOT NULL, is_aligned BOOLEAN NOT NULL",
    ],
)
def test_ignores_feature_toggles_duplicate_stages_or_fewer_than_three_lifecycle_flags(columns: str) -> None:
    assert _check(f"CREATE TABLE item (id UUID PRIMARY KEY, {columns});") == []


def test_checked_lifecycle_booleans_are_not_double_reported_as_unguarded() -> None:
    source = (
        "CREATE TABLE pipeline_item (\n"
        "  is_preprocessed BOOLEAN NOT NULL,\n"
        "  is_transcribed BOOLEAN NOT NULL,\n"
        "  is_aligned BOOLEAN NOT NULL,\n"
        "  CHECK (NOT is_transcribed OR is_preprocessed),\n"
        "  CHECK (NOT is_aligned OR is_transcribed)\n"
        ");"
    )
    findings = _check(source)
    assert len(findings) == 1
    assert findings[0].message.startswith("CHECK restricts combinations")


def test_sparse_tables_do_not_hide_guarded_or_nullable_lifecycle_groups() -> None:
    source = (
        "CREATE TABLE feature (enabled BOOLEAN NOT NULL, CHECK (enabled));\n"
        "CREATE TABLE workflow (requested BOOLEAN NOT NULL, confirmed BOOLEAN NOT NULL, "
        "CHECK (NOT confirmed OR requested));\n"
        "CREATE TABLE pipeline (is_preprocessed BOOLEAN, is_transcribed BOOLEAN, is_aligned BOOLEAN);"
    )
    guarded, unguarded = _check(source)
    assert guarded.line == 2
    assert _fields(guarded) == frozenset({"requested", "confirmed"})
    assert unguarded.line == 3
    assert "is_aligned, is_preprocessed, is_transcribed" in unguarded.message


@pytest.mark.parametrize(
    "noop_check",
    [
        "CHECK (is_preprocessed IS NOT NULL)",
        "CHECK (is_preprocessed IN (TRUE, FALSE))",
        "CHECK (is_preprocessed IS NOT NULL AND is_transcribed IS NOT NULL)",
        "CHECK (is_preprocessed IS NOT NULL OR is_transcribed IS NOT NULL)",
        "CHECK (is_preprocessed OR NOT is_preprocessed OR is_transcribed)",
        "CHECK (is_preprocessed IS NOT NULL OR id IS NOT NULL)",
        "CHECK (id IS NOT NULL OR is_preprocessed)",
        "CHECK (id IS DISTINCT FROM NULL OR is_preprocessed)",
        "CHECK (NOT is_preprocessed OR id IS NULL)",
        "CHECK (is_preprocessed IN (TRUE, FALSE) OR is_transcribed IN (TRUE, FALSE))",
        "CHECK (is_preprocessed OR NOT is_preprocessed OR transcript_text IS NOT NULL)",
        "CHECK ((is_preprocessed AND is_transcribed) OR (is_preprocessed AND NOT is_transcribed))",
        "CHECK (audio_file.is_preprocessed OR is_transcribed)",
        "CHECK (custom(is_preprocessed))",
    ],
)
def test_noop_or_tautological_checks_do_not_silence_unguarded_lifecycle_booleans(noop_check: str) -> None:
    source = (
        "CREATE TABLE audio_file (\n"
        "  id UUID PRIMARY KEY,\n"
        "  transcript_text TEXT,\n"
        "  is_preprocessed BOOLEAN NOT NULL DEFAULT FALSE,\n"
        "  is_transcribed BOOLEAN NOT NULL DEFAULT FALSE,\n"
        "  is_aligned BOOLEAN NOT NULL DEFAULT FALSE,\n"
        f"  {noop_check}\n"
        ");"
    )
    findings = _check(source)
    assert len(findings) == 1
    assert "3 unguarded lifecycle booleans" in findings[0].message


def test_single_column_check_on_nullable_lifecycle_boolean_does_not_silence_finding() -> None:
    source = (
        "CREATE TABLE audio_file (\n"
        "  id UUID PRIMARY KEY,\n"
        "  is_preprocessed BOOLEAN CHECK (is_preprocessed IS NOT NULL),\n"
        "  is_transcribed BOOLEAN,\n"
        "  is_aligned BOOLEAN\n"
        ");"
    )
    findings = _check(source)
    assert len(findings) == 1
    assert "3 unguarded lifecycle booleans" in findings[0].message


def test_real_multi_column_check_guards_lifecycle_boolean() -> None:
    source = (
        "CREATE TABLE audio_file (\n"
        "  id UUID PRIMARY KEY,\n"
        "  transcript_text TEXT,\n"
        "  is_preprocessed BOOLEAN NOT NULL DEFAULT FALSE,\n"
        "  is_transcribed BOOLEAN NOT NULL DEFAULT FALSE,\n"
        "  is_aligned BOOLEAN NOT NULL DEFAULT FALSE,\n"
        "  CHECK (NOT is_transcribed OR transcript_text IS NOT NULL)\n"
        ");"
    )
    assert _check(source) == []


def test_skips_rollback_sections_and_down_migrations() -> None:
    down_only = (
        "-- migrate:up\n"
        "DROP TABLE IF EXISTS legacy_pipeline_item;\n\n"
        "-- migrate:down\n"
        "CREATE TABLE IF NOT EXISTS legacy_pipeline_item (\n"
        "  id UUID PRIMARY KEY,\n"
        "  is_preprocessed BOOLEAN NOT NULL DEFAULT FALSE,\n"
        "  is_transcribed BOOLEAN NOT NULL DEFAULT FALSE,\n"
        "  is_aligned BOOLEAN NOT NULL DEFAULT FALSE\n"
        ");\n"
    )
    assert _check(down_only) == []

    goose_down = (
        "-- +goose Up\n"
        "DROP TABLE IF EXISTS legacy_job;\n\n"
        "-- +goose Down\n"
        "CREATE TABLE legacy_job (requested BOOLEAN NOT NULL, confirmed BOOLEAN NOT NULL, CHECK (NOT confirmed OR requested));\n"
    )
    assert _check(goose_down) == []

    assert (
        _check(
            "CREATE TABLE job (requested BOOLEAN NOT NULL, confirmed BOOLEAN NOT NULL, CHECK (NOT confirmed OR requested));",
            Path("supabase/migrations/001_job.down.sql"),
        )
        == []
    )

    up_then_down = (
        "-- migrate:up\n"
        "CREATE TABLE active_job (\n"
        "  requested BOOLEAN NOT NULL,\n"
        "  confirmed BOOLEAN NOT NULL,\n"
        "  CHECK (NOT confirmed OR requested)\n"
        ");\n\n"
        "-- migrate:down\n"
        "CREATE TABLE legacy_pipeline_item (\n"
        "  id UUID PRIMARY KEY,\n"
        "  is_preprocessed BOOLEAN NOT NULL DEFAULT FALSE,\n"
        "  is_transcribed BOOLEAN NOT NULL DEFAULT FALSE,\n"
        "  is_aligned BOOLEAN NOT NULL DEFAULT FALSE\n"
        ");\n"
    )
    (finding,) = _check(up_then_down)
    assert finding.line == 3
    assert _fields(finding) == frozenset({"confirmed", "requested"})


_FLAGS = (
    "-- migrate:up\nCREATE TABLE IF NOT EXISTS job (is_approved BOOLEAN, is_archived BOOLEAN, is_completed BOOLEAN);"
)
_DROP_FLAGS = "ALTER TABLE job DROP COLUMN is_approved, DROP COLUMN IF EXISTS is_archived, DROP is_completed;"


@pytest.mark.parametrize(
    ("later", "expected"),
    [
        ((_DROP_FLAGS,), 0),
        ((f"BEGIN; {_DROP_FLAGS} ROLLBACK;",), 1),
        ((f"-- dialect: clickhouse\n{_DROP_FLAGS}",), 1),
        ((f"-- dialect: postgres\n{_DROP_FLAGS}",), 0),
        ((f"SELECT 1;\n-- migrate:down\nSELECT 2;\n-- migrate:up\n{_DROP_FLAGS}",), 0),
        ((f"{_DROP_FLAGS}\n-- migrate:down\nSELECT 2;\n-- migrate:up\nALTER TABLE job ADD is_archived BOOLEAN;",), 1),
        ((f"COPY docs FROM STDIN;\nignored\n\\.\n{_DROP_FLAGS}",), 0),
        ((f"CREATE TEMP TABLE job (LIKE public.job); {_DROP_FLAGS}",), 1),
        ((f"SET search_path TO archived; {_DROP_FLAGS}",), 1),
        ((f"SELECT set_config('search_path', 'other', false); {_DROP_FLAGS}",), 1),
        ((_DROP_FLAGS, "ALTER TABLE app.public.job ADD is_approved BOOLEAN;"), 1),
        ((_DROP_FLAGS, 'ALTER TABLE U&"jo\\0062" ADD is_approved BOOLEAN;'), 1),
        ((_DROP_FLAGS, "SELECT 1; -- +goose Down\nALTER TABLE job ADD is_approved BOOLEAN;"), 1),
        ((_DROP_FLAGS, "SELECT 1; -- migrate:down\nALTER TABLE job ADD is_approved BOOLEAN;"), 1),
        (("SET search_path TO archived;", _DROP_FLAGS), 1),
        ((f"CREATE TABLE pg_temp.job (LIKE public.job); {_DROP_FLAGS}",), 1),
        ((_DROP_FLAGS, "SELECT $$\n-- +goose Down\n$$; ALTER TABLE job ADD is_approved BOOLEAN;"), 1),
        ((_DROP_FLAGS, "SELECT '\n-- +migrate Down\n'; ALTER TABLE job ADD is_approved BOOLEAN;"), 1),
        ((_DROP_FLAGS.replace("job", 'public."job"'),), 0),
        (
            (
                "ALTER TABLE job ADD COLUMN status TEXT, DROP COLUMN is_approved CASCADE;",
                "ALTER TABLE job DROP is_archived RESTRICT; ALTER TABLE job DROP IF EXISTS is_completed;",
            ),
            0,
        ),
        ((_DROP_FLAGS, "-- migrate:down\nALTER TABLE job ADD COLUMN is_completed BOOLEAN;"), 0),
        ((_DROP_FLAGS, "ALTER TABLE job ADD COLUMN IF NOT EXISTS is_approved BOOLEAN;"), 1),
        ((_DROP_FLAGS, "ALTER /* restore */ TABLE job ADD is_archived BOOLEAN;"), 1),
        (
            (
                (
                    "ALTER TABLE job ADD is_approved BOOLEAN, ADD is_archived BOOLEAN, ADD is_completed BOOLEAN, "
                    "DROP is_approved, DROP is_archived, DROP is_completed;"
                ),
            ),
            1,
        ),
        ((f"ALTER TABLE job ADD IF NOT EXISTS is_approved BOOLEAN; {_DROP_FLAGS}",), 0),
        (("ALTER TABLE job RENAME COLUMN is_approved TO approved;", _DROP_FLAGS), 1),
        (("ALTER TABLE job SET SCHEMA archive;", _DROP_FLAGS), 1),
        ((_DROP_FLAGS.replace("job", "other.job"),), 1),
        ((_DROP_FLAGS.replace("job", '"public.job"'),), 1),
        ((_DROP_FLAGS.replace("job", '"Job"'),), 1),
        ((_DROP_FLAGS.replace("is_approved", '"IS_APPROVED"'),), 1),
        ((_DROP_FLAGS.replace("DROP COLUMN is_approved", "DROP CONSTRAINT is_approved"),), 1),
        ((_DROP_FLAGS.replace("is_completed", "is_completed_extra"),), 1),
        ((f"DO $$ BEGIN IF false THEN {_DROP_FLAGS} END IF; END $$;",), 1),
        ((f"COPY docs FROM STDIN;\n{_DROP_FLAGS}\n\\.\n",), 1),
        ((f"-- migrate:down\n{_DROP_FLAGS}",), 1),
        ((f"-- +goose Down\n{_DROP_FLAGS}",), 1),
        ((f"-- +migrate Down\n{_DROP_FLAGS}",), 1),
    ],
)
def test_all_group_columns_must_be_dropped_in_forward_migrations(
    tmp_path: Path, later: tuple[str, ...], expected: int
) -> None:
    migrations = tmp_path / "migrations"
    migrations.mkdir()
    path = migrations / "9_job.sql"
    path.write_text(_FLAGS, encoding="utf-8")
    for index, source in enumerate(later, start=10):
        (migrations / f"{index}_job.sql").write_text(f"-- migrate:up\n{source}\n", encoding="utf-8")
    assert len(_check(path.read_text(encoding="utf-8"), path)) == expected


def test_earlier_rollback_and_unrelated_migrations_cannot_retire_flags(tmp_path: Path) -> None:
    migrations = tmp_path / "migrations"
    unrelated = migrations / "other"
    unrelated.mkdir(parents=True)
    path = migrations / "10_job.sql"
    for candidate in (migrations / "9_job.sql", migrations / "11_job.down.sql", unrelated / "12_job.sql"):
        candidate.write_text(_DROP_FLAGS, encoding="utf-8")
    assert len(_check(_FLAGS, path)) == 1


def test_surviving_aliases_still_form_a_lifecycle_group(tmp_path: Path) -> None:
    migrations = tmp_path / "migrations"
    migrations.mkdir()
    (migrations / "2_job.sql").write_text(_DROP_FLAGS, encoding="utf-8")
    source = _FLAGS.replace(");", ", approved BOOLEAN, archived BOOLEAN, completed BOOLEAN);")
    (finding,) = _check(source, migrations / "1_job.sql")
    assert "(approved, archived, completed)" in finding.message


def test_only_retired_check_groups_disappear(tmp_path: Path) -> None:
    migrations = tmp_path / "migrations"
    migrations.mkdir()
    (migrations / "2_job.sql").write_text("ALTER TABLE jobs.job DROP a, DROP b;", encoding="utf-8")
    source = (
        "-- migrate:up\nCREATE TABLE jobs.job (a BOOLEAN NOT NULL, b BOOLEAN NOT NULL, c BOOLEAN NOT NULL, d BOOLEAN NOT NULL, "
        "CHECK (NOT a OR b), CHECK (NOT c OR d));"
    )
    (finding,) = _check(source, migrations / "1_job.sql")
    assert "booleans c, d" in finding.message


@pytest.mark.parametrize(
    ("declaration", "drops", "expected"),
    [
        (f"{_FLAGS} ALTER TABLE job RENAME TO active_job; CREATE TABLE job (id INTEGER);", _DROP_FLAGS, 1),
        (
            _FLAGS.replace("job", "jobs.job"),
            "ALTER SCHEMA jobs RENAME TO archive; CREATE SCHEMA jobs; CREATE TABLE jobs.job (LIKE archive.job); "
            + _DROP_FLAGS.replace("job", "jobs.job"),
            1,
        ),
        (_FLAGS.replace("is_approved", '"Is_Approved"'), _DROP_FLAGS.replace("is_approved", '"Is_Approved"'), 0),
        (_FLAGS.replace("is_approved", '"Is_Approved"'), _DROP_FLAGS, 1),
    ],
)
def test_drop_proof_requires_the_original_relation_and_case(
    tmp_path: Path, declaration: str, drops: str, expected: int
) -> None:
    migrations = tmp_path / "migrations"
    migrations.mkdir()
    (migrations / "2_job.sql").write_text(drops, encoding="utf-8")
    assert len(_check(declaration, migrations / "1_job.sql")) == expected


@pytest.mark.parametrize("missing", [b" " * 1_000_001, b"\xff"], ids=["oversize", "invalid-utf8"])
def test_incomplete_history_cannot_retire_flags(tmp_path: Path, missing: bytes) -> None:
    migrations = tmp_path / "migrations"
    migrations.mkdir()
    (migrations / "2_job.sql").write_text(_DROP_FLAGS, encoding="utf-8")
    (migrations / "3_job.sql").write_bytes(missing)
    assert len(_check(_FLAGS, migrations / "1_job.sql")) == 1
