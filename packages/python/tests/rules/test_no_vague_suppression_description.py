from pathlib import Path

import pytest

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_vague_suppression_description import NoVagueSuppressionDescription


def _check(source: str, name: str = "app.py"):
    return NoVagueSuppressionDescription().check(Path(name), source)


@pytest.mark.parametrize(
    "comment",
    [
        "# noqa: F401 -- needed",
        "# sarj-noqa: SARJ023 — intentional",
        "# type: ignore[attr-defined] -- false positive",
        "# pyright: ignore[reportUnknownMemberType] -- to satisfy the type checker",
        "# basedpyright: ignore[reportUnknownMemberType] -- required by the linter",
        "# ruff: ignore[attr-defined] – workaround",
        "# noqa: F401 -- needed here",
        "# noqa: F401 -- necessary",
        "# noqa: F401 -- intentional workaround",
        "# noqa: F401 -- lint issue",
        "# noqa: F401 -- false-positive",
        "# noqa: F401 -- because needed!",
        "# noqa: F401 -- temporary workaround",
        "# noqa: F401 -- known issue",
        "# noqa: F401 -- expected",
        "# noqa: F401 -- by design",
        "# noqa: F401 -- safe",
        "# noqa: F401 -- " + "TO" + "DO",
        "# noqa: F401 -- upstream bug",
        "# pyright: ignore[reportAny] -- same",
        "# pyright: ignore[reportAny] -- N/A",
        "# pyright: ignore[reportAny] -- legacy",
    ],
)
def test_flags_closed_generic_reasons(comment: str) -> None:
    assert len(_check(f"value = thing  {comment}\n")) == 1


@pytest.mark.parametrize(
    "comment",
    [
        "# noqa: F401 -- imported for plugin registration",
        "# noqa: F401 -- needed for Python 3.10 compatibility",
        "# type: ignore[attr-defined] -- vendor stubs omit the runtime field",
        "# type: ignore[attr-defined] -- false positive: typeshed omits the runtime descriptor",
        "# this false positive example is ordinary prose",
    ],
)
def test_preserves_concrete_reasons(comment: str) -> None:
    assert _check(f"value = thing  {comment}\n") == []


@pytest.mark.parametrize(
    "comment",
    [
        "# noqa: F401",
        "# ruff: ignore[unused-import]",
        "# pyright: ignore[reportAny]",
        "# sarj-noqa: SARJ008",
        "# noqa: F401 --",
    ],
)
def test_requires_an_explanation_for_scoped_suppressions(comment: str) -> None:
    assert len(_check(f"value = thing {comment}\n")) == 1


def test_combined_tool_directives_can_share_a_boundary_explanation() -> None:
    source = "value = vendor.value # ruff: ignore[private-member-access] # pyright: ignore[reportPrivateUsage] -- dependency publishes this operation only as a private method\n"
    assert _check(source) == []


def test_generated_marker_cannot_waive_explanation_but_malformed_source_abstains() -> None:
    assert len(_check("# @generated\nvalue = thing  # noqa: F401 -- needed\n")) == 1
    assert _check("value = (\n# noqa: F401 -- needed\n") == []


def test_public_examples_execute() -> None:
    examples = NoVagueSuppressionDescription.public_examples().values()
    assert [len(_check(example.focus_source)) for example in examples] == [1, 0, 1, 1, 0, 1, 0, 0]


def test_reports_as_error_and_quotes_the_reason() -> None:
    finding = _check("value = thing  # noqa: F401 -- needed\n")[0]

    assert finding.severity.value == "error"
    assert '"needed"' in finding.message


def test_plain_standalone_directive_is_not_an_effective_suppression() -> None:
    assert _check("# noqa: F401 -- needed\nvalue = thing\n") == []
    assert _check("# ruff: ignore[F401] -- needed\nvalue = thing\n") == []


@pytest.mark.parametrize(
    "comment",
    [
        "# ruff: file-ignore[import-error] -- needed",
        "# ruff: noqa: F401 -- workaround",
        "# flake8: noqa -- intentional",
    ],
)
def test_file_scope_directive_may_stand_alone(comment: str) -> None:
    assert len(_check(f"{comment}\nvalue = thing\n")) == 1


@pytest.mark.parametrize(
    "comment",
    [
        "# noqa: F401 -- plugin registration # type: ignore[attr-defined] -- needed",
        "# noqa: F401 -- needed # type: ignore[attr-defined] -- vendor stubs omit the runtime field",
        "# noqa: F401 -- needed # type: ignore[attr-defined] -- workaround",
    ],
)
def test_checks_every_directive_but_reports_once_per_comment(comment: str) -> None:
    assert len(_check(f"value = thing  {comment}\n")) == 1


def test_hash_issue_reference_does_not_split_a_description() -> None:
    assert _check("value = thing  # noqa: F401 -- vendor bug #123\n") == []


def test_modern_directive_with_multiple_codes_is_supported() -> None:
    findings = _check("value = thing  # ruff: ignore[attr-defined,assignment] — tool limitation?\n")

    assert len(findings) == 1


def test_directive_text_inside_a_string_is_not_a_comment() -> None:
    assert _check('reason = "# ruff: ignore[attr-defined] -- needed"\n') == []


def test_rule_cannot_suppress_its_own_vague_description(tmp_path: Path) -> None:
    path = tmp_path / "app.py"
    path.write_text("value = thing  # sarj-noqa: SARJ419 — needed\n", encoding="utf-8")

    assert [finding.code for finding in analyze([NoVagueSuppressionDescription.id], [path])] == ["SARJ419"]


@pytest.mark.parametrize(
    "reason",
    [
        "Bare CI Python.",
        "CI runs this resolver before dependencies.",
        "CI's stdlib test-plan bootstrap runs before App setup; retire when selection can invoke an installed typed CLI.",
        "operators run this from make with bare python3.",
        "standard-library only so the hook starts fast",
        "Typer is not installed in the deploy image",
        "runs with no third-party dependencies",
        "the workflow calls it before install",
    ],
)
def test_missing_runtime_reason_for_typed_cli_is_an_error(reason: str) -> None:
    (finding,) = _check(f"arguments = sys.argv[1:]  # sarj-noqa: SARJ533 -- {reason}\n")
    assert finding.severity is Severity.ERROR
    assert "uv run --script" in finding.message
    assert finding.fixes == ()


@pytest.mark.parametrize(
    "comment",
    [
        "# sarj-noqa: SARJ533 -- typed CLI forwarding",
        "# sarj-noqa: SARJ533 -- native executable-vector forwarding",
        "# sarj-noqa: SARJ533 -- bare python3 bootstrap before uv is installed by the setup-uv step of ci.yml",
        "# sarj-noqa: SARJ528 -- Stdlib extras accept arbitrary values.",
        "# sarj-noqa: SARJ445 -- make only the unselected FK dependency unavailable during analysis.",
        "# noqa: PLR2004 -- bare python3 is the documented interpreter",
    ],
)
def test_other_reasons_and_other_codes_are_accepted(comment: str) -> None:
    assert _check(f"arguments = sys.argv[1:]  {comment}\n") == []


def test_missing_runtime_reason_checks_each_listed_code() -> None:
    (finding,) = _check("arguments = sys.argv[1:]  # sarj-noqa: SARJ521, SARJ533 -- Bare CI Python.\n")
    assert finding.severity is Severity.ERROR


def test_standalone_missing_runtime_comment_is_not_a_suppression() -> None:
    assert _check("# sarj-noqa: SARJ533 -- Bare CI Python.\narguments = sys.argv[1:]\n") == []


def test_generic_reason_stays_the_blocking_finding() -> None:
    (finding,) = _check("arguments = sys.argv[1:]  # sarj-noqa: SARJ533 -- needed\n")
    assert finding.severity is Severity.ERROR


@pytest.mark.parametrize(
    ("comment", "phrase"),
    [
        (
            "# pyright: ignore[reportArgumentType] -- show_widget forwards the existing str | None value; retain that boundary rather than introduce a conversion during this tooling upgrade.",
            "this tooling upgrade",
        ),
        (
            "# pyright: ignore[reportAttributeAccessIssue] -- keeps the existing retry access; preserve its original behavior instead of widening this tooling change.",
            "this tooling change",
        ),
        (
            "# ruff: ignore[banned-api] — preserve the existing CLI contract during Standards adoption.",
            "during Standards adoption",
        ),
        (
            "# sarj-noqa: SARJ556 -- Retain atomic profile creation during nominal-ID adoption.",
            "during nominal-ID adoption",
        ),
        (
            "# pyright: ignore[reportAssignmentType] -- preserves its existing assignment; the former cast did not validate this value.",
            "former cast did not",
        ),
        (
            "# pyright: ignore[reportAny] -- reads the existing value; the removed cast narrowed its annotation without changing this access.",
            "removed cast narrowed",
        ),
        (
            "# pyright: ignore[reportAny] -- preserve this existing response access after removing its static-only cast.",
            "after removing its static-only cast",
        ),
        (
            "# pyright: ignore[reportAny] -- retain the existing key/value copy after its static-only cast is removed.",
            "after its static-only cast is removed",
        ),
        (
            "# pyright: ignore[reportAny] -- a test deliberately supplies a fake; retain the original input after identity-cast removal.",
            "after identity-cast removal",
        ),
        (
            "# pyright: ignore[reportAny] -- keep the named local so this tooling upgrade does not alter control flow",
            "this tooling upgrade",
        ),
        (
            "# pyright: ignore[reportAny] -- keeps the existing UTF-8 value during this tooling upgrade",
            "this tooling upgrade",
        ),
        (
            "# pyright: ignore[reportAny] -- keeps the existing SHA-256 value during this tooling upgrade",
            "this tooling upgrade",
        ),
        (
            "# pyright: ignore[reportAny] -- keeps the existing ISO-8601 value during this tooling upgrade",
            "this tooling upgrade",
        ),
        (
            "# pyright: ignore[reportAny] -- keeps the existing RFC-3339 value during this tooling upgrade",
            "this tooling upgrade",
        ),
        (
            "# pyright: ignore[reportAny] -- keeps the existing PEP-484 value during this tooling upgrade",
            "this tooling upgrade",
        ),
    ],
)
def test_reason_that_refers_to_a_past_edit_is_a_warning(comment: str, phrase: str) -> None:
    (finding,) = _check(f"value = thing  {comment}\n")
    assert finding.severity is Severity.WARNING
    assert f'"{phrase}"' in finding.message
    assert len(finding.message) < 200
    assert finding.fixes == ()


@pytest.mark.parametrize(
    "reason",
    [
        "Replay committed migrations in their existing order",
        "This field spelling matches the existing JSON wire contract of the provider.",
        "Preserve the existing event-logger is_mock boolean parameter and caller compatibility.",
        "scripts/dev developer tooling locates the user cache directory",
        "pandas 2 upgrade needs the old index type",
        "remove after the pydantic 3 migration, #123",
        "this migration cannot import the live model",
        "this change event carries an untyped payload",
        "the tooling upgrade command reads its own argument vector",
        "this tooling upgrade runs only the pinned binary",
        "this tooling upgrade command reads its own argument vector",
        "during Standards adoption the target can hold any broken file",
        "delete when this tooling upgrade reaches 1.39",
        "remove after the pyright upgrade",
        "needed until the ruff migration.",
        "the rows stay unvalidated during the database migration",
        "keep the v1 validator during the pydantic migration",
        "nullable during this data migration",
        "the former cast member keeps the credit",
        "the old cast is checked by the driver",
        "the operator rewrites owner references during resource adoption",
        "the former cast is checked by the driver; the latter is not",
        "a static-only cast would hide the wrong stub",
        "the parser runs after its static-only cast and stubs omit the field",
        "the previous cast narrowed row to Account, whose stub omits id",
        "the old cast did not reach nested keys, so the row stays Any",
        "CI runs both checker versions during the pyright upgrade",
        "the store writes both ID columns during the nominal-ID migration, so callers pass either type",
        "keep the old call during this tooling upgrade, remove with #123",
        "keep the old call during this tooling upgrade, remove with SARJ-123",
        "keep the old call during this tooling upgrade, see https://example.com/issue",
    ],
)
def test_reason_that_explains_the_code_or_cites_an_issue_is_accepted(reason: str) -> None:
    assert _check(f"value = thing  # pyright: ignore[reportAny] -- {reason}\n") == []


def test_past_edit_reason_follows_directive_placement() -> None:
    reason = "keep this during this tooling upgrade"
    assert _check(f"# noqa: F401 -- {reason}\nvalue = thing\n") == []
    assert [d.severity for d in _check(f"# ruff: file-ignore[F401] -- {reason}\nvalue = thing\n")] == [Severity.WARNING]
    assert _check(f"value = thing  # {reason}\n") == []


def test_generic_and_missing_runtime_reasons_keep_blocking_beside_a_past_edit() -> None:
    generic = "value = thing  # noqa: F401 -- needed # type: ignore[assignment] -- kept in this tooling upgrade\n"
    runtime = "arguments = sys.argv[1:]  # sarj-noqa: SARJ533 -- Bare CI Python during this tooling upgrade.\n"
    assert [d.severity for source in (generic, runtime) for d in _check(source)] == [Severity.ERROR, Severity.ERROR]
