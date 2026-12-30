from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Diagnostic
from sarj_python_lint.rules.no_numbered_row_columns import NoNumberedRowColumns


_JOB = "Job(name=row[0], attempts=row[1], failures=row[2])"


def _check(source: str, path: str = "app/job_store.py") -> list[Diagnostic]:
    return NoNumberedRowColumns().check(Path(path), source)


def _function(*lines: str) -> str:
    return "\n".join(("async def load(cursor, client, limit):", *(f"    {line}" for line in lines), ""))


def test_documented_examples() -> None:
    verify_native_rule(NoNumberedRowColumns, analyze)


def test_reports_names_given_by_column_number(subtests: pytest.Subtests) -> None:
    sources = {
        "one-row": ("row = await cursor.fetchone()", f"return {_JOB}"),
        "sync-cursor": ("row = cursor.fetchone()", f"return {_JOB}"),
        "dictionary": (
            "row = client.query(QUERY).first_row",
            'return Job.model_validate({"name": row[0], "attempts": row[1], "failures": row[2]})',
        ),
        "converted-values": (
            "row = await cursor.fetchone()",
            "return Job(name=str(row[0]), attempts=int(row[1]) if row[1] else None, failures=row[2] or 0)",
        ),
        "with-other-values": (
            "row = await cursor.fetchone()",
            "return Job(id=limit, name=row[0], attempts=row[1], failures=row[2])",
        ),
        "comprehension": ("rows = await cursor.fetchall()", f"return [{_JOB} for row in rows]"),
        "rows-in-place": (f"return [{_JOB} for row in client.query(QUERY).result_rows]",),
        "loop": ("for row in await cursor.fetchmany(limit):", f"    yield {_JOB}"),
        "slice": ("rows = client.query(QUERY).result_rows[:limit]", f"return tuple({_JOB} for row in rows)"),
        "list-of-rows": ("rows = list(await cursor.fetchall())", "row = rows[0]", f"return {_JOB}"),
        "only-row": ("[row] = await cursor.fetchall()", f"return {_JOB}"),
        "walrus": ("if (row := await cursor.fetchone()) is None:", "    return None", f"return {_JOB}"),
        "annotated": ("row: tuple[str, int, int] | None = await cursor.fetchone()", f"return {_JOB}"),
        "declared-first": ("row = None", "if limit:", "    row = await cursor.fetchone()", f"return {_JOB}"),
        "rebound-to-a-slice": (
            "rows = await cursor.fetchall()",
            "rows = rows[:limit]",
            f"return [{_JOB} for row in rows]",
        ),
    }
    for name, lines in sources.items():
        with subtests.test(name):
            assert [item.code for item in _check(_function(*lines))] == ["SARJ835"]


def test_points_at_the_call_and_counts_its_columns() -> None:
    source = _function("row = await cursor.fetchone()", f"return Page(job={_JOB}, limit=limit)")

    [finding] = _check(source)

    assert (finding.line, finding.col) == (3, 21)
    assert finding.message.startswith("3 values")


def test_advice_fits_the_driver_that_returned_the_row(subtests: pytest.Subtests) -> None:
    sources = {
        "cursor-row": ("class_row(Model)", ("row = await cursor.fetchone()", f"return {_JOB}")),
        "cursor-rows": ("class_row(Model)", (f"return [{_JOB} for row in await cursor.fetchall()]",)),
        "result-row": ("named_results()", ("row = client.query(QUERY).first_row", f"return {_JOB}")),
        "result-rows": ("named_results()", (f"return [{_JOB} for row in client.query(QUERY).result_rows[:limit]]",)),
    }
    for name, (advice, lines) in sources.items():
        with subtests.test(name):
            [finding] = _check(_function(*lines))
            assert [text for text in ("class_row(Model)", "named_results()") if text in finding.message] == [advice]


def test_stays_silent_on_near_misses(subtests: pytest.Subtests) -> None:
    fetched = "row = await cursor.fetchone()"
    sources = {
        "two-columns": (fetched, "return Job(name=row[0], attempts=row[1])"),
        "one-column-three-times": (fetched, "return Job(name=row[0], title=row[0], label=row[0])"),
        "one-value-from-three-columns": (fetched, "return Job(total=row[0] + row[1] + row[2], page=1, pages=1)"),
        "column-names": (fetched, 'return Job(name=row["name"], attempts=row["attempts"], failures=row["failures"])'),
        "positional": (fetched, "return Job(row[0], row[1], row[2])"),
        "unpacked-row": (fetched, "return Job(*row)"),
        "unpacked-names": (
            "name, attempts, failures = await cursor.fetchone()",
            "return Job(name=name, attempts=attempts, failures=failures)",
        ),
        "sort-key": (
            "rows = await cursor.fetchall()",
            "return sorted(rows, key=lambda row: (row[1] or row[0], row[2], row[0]))",
        ),
        "json-array-in-a-column": (
            fetched,
            "parts = row[0]",
            "return Job(name=parts[0], attempts=parts[1], failures=parts[2])",
        ),
        "column-kept-under-the-same-name": (fetched, "row = row[0]", f"return {_JOB}"),
        "different-rows": (
            fetched,
            "other = await cursor.fetchone()",
            "return Job(name=row[0], attempts=row[1], failures=other[2])",
        ),
        "several-rows": (
            "rows = await cursor.fetchall()",
            "return Podium(first=rows[0], second=rows[1], third=rows[2])",
        ),
        "not-fetched": ("row = limit.split(',')", f"return {_JOB}"),
        "sometimes-not-fetched": (
            "row = (limit, 0, 0)",
            "if limit:",
            "    row = await cursor.fetchone()",
            f"return {_JOB}",
        ),
        "shadowed-by-a-parameter": (fetched, f"return (lambda row: {_JOB})(limit)"),
    }
    for name, lines in sources.items():
        with subtests.test(name):
            assert _check(_function(*lines)) == []


def test_a_row_sliced_again_and_again_is_followed_once_per_name() -> None:
    slices = ["row = row[:limit]"] * 200

    assert len(_check(_function("row = await cursor.fetchone()", *slices, f"return {_JOB}"))) == 1


def test_a_row_passed_as_a_parameter_stays_silent() -> None:
    assert _check(f"def job(row):\n    return {_JOB}\n") == []


@pytest.mark.parametrize("path", ["tests/test_job_store.py", "app/migrations/fill_jobs.py"])
def test_tests_and_migrations_stay_silent(path: str) -> None:
    assert _check(_function("row = await cursor.fetchone()", f"return {_JOB}"), path) == []


def test_suppression_applies() -> None:
    reason = "  # sarj-noqa: SARJ835 -- this driver has no named rows"

    assert _check(_function("row = await cursor.fetchone()", f"return {_JOB}{reason}")) == []
