from __future__ import annotations

import ast
import codecs
from dataclasses import replace
import json
import os
import sys
import tokenize
from typing import TYPE_CHECKING, Unpack

import pytest
from sarj_iac_lint.rule_base import Diagnostic as IacDiagnostic
from sarj_rule_contracts import SourceCatalog
from sarj_sql_lint.rule_base import Diagnostic as SqlDiagnostic
from sarj_sql_lint.rules.prefer_text_over_varchar import PreferTextOverVarchar

from sarj_standards import api
from sarj_standards.cli.main import main
from sarj_standards.libs.adoption.manifest import (
    ExclusionOverride,
    Manifest,
    Profile,
    as_table,
    list_field,
    table_field,
)
from sarj_standards.libs.diagnostics import (
    ANALYSIS_SCHEMA,
    SCHEMA_URI,
    AnalysisReport,
    AnalyzerId,
    CacheStatus,
    Completion,
    Conclusion,
    CoverageDisposition,
    CoverageNotice,
    Diagnostic,
    ExecutionIssue,
    Fix,
    FixSafety,
    InvocationId,
    Location,
    Position,
    Region,
    RelatedLocation,
    RuleDescriptor,
    Severity,
    SourceDocument,
    TextEdit,
    ToolReport,
    TrustMode,
    diagnostic_fingerprint,
    to_github,
    to_json,
    to_sarif,
    to_text,
)
from sarj_standards.libs.json_boundary import parse_json
from sarj_standards.libs.linting import analysis as analysis_module, external as external_module, oxlint
from sarj_standards.libs.linting.analysis import analyze as analyze_paths, normalize_native, report_from_tools
from sarj_standards.libs.linting.policy import Policy
from sarj_standards.libs.rules import RuleEngine, RuleId, RuleSelection, RuleSelector
from sarj_standards.libs.schema_boundary import validate_local_schema
from tests.process_fakes import FakeProcessExecutor


if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Sequence
    from pathlib import Path

    from sarj_iac_lint.guard_contracts import GuardContracts

    from sarj_standards.libs.linting.process import ProcessRequest
    from tests.call_contracts import ExternalAnalyzeOptions, OxlintSelectionOptions


def test_source_document_preserves_byte_offsets_and_utf16_columns(tmp_path: Path) -> None:
    document = SourceDocument(tmp_path / "unicode.py", "x = '😀'\nvalue = 1\n")

    after_emoji = document.point(line=1, column=7)

    assert after_emoji == Position(line=0, character=7, byte_offset=9)


@pytest.mark.parametrize("terminator", ["", "\n", "\r", "\r\n"])
def test_ascii_coordinates_preserve_long_line_and_content_boundaries(tmp_path: Path, terminator: str) -> None:
    length = 50_000
    document = SourceDocument(tmp_path / "long.py", "x" * length + terminator)

    for column in (0, 1, length // 2, length):
        expected = Position(0, column, column)
        assert document.point(line=1, column=column + 1) == expected
        assert document.byte_point(line=1, column=column + 1) == expected
        assert document.utf16_point(line=0, character=column) == expected
        assert document.region(start_byte=column, end_byte=column) == Region(expected, expected)
    assert document.point(line=1, column=length + 2) is None
    assert document.byte_point(line=1, column=length + 2) is None
    assert document.utf16_point(line=0, character=length + 1) is None
    if terminator:
        end = Position(1, 0, length + len(terminator))
        assert document.region(start_byte=end.byte_offset, end_byte=end.byte_offset) == Region(end, end)


@pytest.mark.parametrize("prefix_length", [0, 64, 8192])
@pytest.mark.parametrize(
    "suffix",
    [
        pytest.param("é漢😀\udcff", id="mixed-widths"),
        pytest.param("\uffff\U00010000\U0010ffff\udc80\udcff", id="unicode-boundaries"),
    ],
)
def test_utf16_coordinates_preserve_mixed_widths_after_ascii_runs(
    tmp_path: Path, prefix_length: int, suffix: str
) -> None:
    content = "x" * prefix_length + suffix
    document = SourceDocument(tmp_path / "mixed.py", content + "\r\n")

    boundaries: set[int] = set()
    for index in range(prefix_length, len(content) + 1):
        prefix = content[:index]
        units = len(prefix.encode("utf-16-le", errors="surrogatepass")) // 2
        offset = len(prefix.encode("utf-8", errors="surrogateescape"))
        boundaries.add(units)
        assert document.utf16_point(line=0, character=units) == Position(0, units, offset)
    for character in range(prefix_length, max(boundaries) + 2):
        if character not in boundaries:
            assert document.utf16_point(line=0, character=character) is None
    assert document.utf16_point(line=1, character=0) == Position(
        1, 0, len(content.encode("utf-8", errors="surrogateescape")) + 2
    )


def test_report_exit_code_preserves_issue_priority_across_tools(tmp_path: Path) -> None:
    error = Diagnostic("E001", "error", Severity.ERROR, "fixture", Location("example.py"))
    warning = replace(error, severity=Severity.WARNING)
    tools = (
        ToolReport("first", Completion.COMPLETE, (warning, error)),
        ToolReport("second", Completion.COMPLETE, (warning,)),
    )
    assert AnalysisReport.from_tools(tmp_path, tools).exit_code == 1
    failure = ToolReport("last", Completion.FAILED, issues=(ExecutionIssue("last", "failed", "unavailable"),))
    report = AnalysisReport.from_tools(tmp_path, (*tools, failure))

    assert report.exit_code == 2
    assert report.diagnostics == (warning, error, warning)
    assert report.issues == failure.issues


def test_source_document_preserves_invalid_utf8_offsets_without_losing_the_report(tmp_path: Path) -> None:
    source = tmp_path / "legacy.py"
    raw = b"value = '\xff'\n"
    source.write_bytes(raw)

    document = SourceDocument.read(source)

    assert document.text.encode("utf-8", errors="surrogateescape") == raw
    point = document.point(line=1, column=12)
    assert point is not None
    assert point.byte_offset == len(raw.rstrip(b"\n"))
    assert document.byte_point(line=1, column=12) == point


def test_canonical_json_schema_is_bundled() -> None:
    raw: object = json.loads(ANALYSIS_SCHEMA.read_text(encoding="utf-8"))  # pyright: ignore[reportAny] -- inspect the stdlib decoder's untyped JSON payload before asserting the serialized contract.
    schema = as_table(raw)

    assert list(ANALYSIS_SCHEMA.parent.glob("*.schema.json")) == [ANALYSIS_SCHEMA]
    assert schema["$id"] == SCHEMA_URI
    assert table_field(schema, "properties")["schemaVersion"] == {"const": 1}
    assert "diagnostic" in table_field(schema, "$defs")
    assert "fix" in table_field(schema, "$defs")


def _assert_canonical_schema(report: AnalysisReport) -> None:
    payload = parse_json(to_json(report))
    assert validate_local_schema(payload, ANALYSIS_SCHEMA, (ANALYSIS_SCHEMA,)) == ()


@pytest.mark.parametrize("scheme", ["https", "HTTPS", "hTtPs"])
def test_help_url_scheme_casing_preserves_model_and_wire_values(tmp_path: Path, scheme: str) -> None:
    url = f"{scheme}://example.com/Path?Key=Value#Part"
    diagnostic = Diagnostic("TEST009", "example", Severity.WARNING, "fixture", Location("example.py"), help_url=url)
    descriptor = RuleDescriptor("fixture:TEST009", "TEST009", "example", help_url=url)
    report = AnalysisReport.from_tools(tmp_path, (ToolReport("fixture", Completion.COMPLETE, (diagnostic,)),))

    _assert_canonical_schema(report)
    payload = as_table(parse_json(to_json(report)))

    assert diagnostic.help_url == url
    assert descriptor.help_url == url
    descriptor_data = descriptor.as_dict()
    assert "helpUrl" in descriptor_data
    assert descriptor_data["helpUrl"] == url
    assert as_table(list_field(payload, "diagnostics")[0])["helpUrl"] == url
    assert as_table(list_field(payload, "rules")[0])["helpUrl"] == url
    assert url in to_json(report)
    assert report.tools[0].as_dict() == {
        "name": "fixture",
        "completion": "complete",
        "diagnosticCount": 1,
        "issueCount": 0,
        "analyzerId": "fixture",
        "invocationId": "fixture",
        "cache": "disabled",
    }


@pytest.mark.parametrize(
    "build",
    [
        lambda: Diagnostic("", "message", Severity.ERROR, "fixture", Location("example.py")),
        lambda: Diagnostic("E001", "message", Severity.ERROR, "", Location("example.py")),
        lambda: Diagnostic("E001", "message", Severity.ERROR, "fixture", Location("example.py"), help_url="not a uri"),
        lambda: ExecutionIssue("", "failure", "message"),
        lambda: ToolReport("", Completion.COMPLETE),
    ],
)
def test_public_models_reject_values_that_violate_their_schema(
    build: Callable[  # sarj-noqa: SARJ528 -- construction observer discards results from distinct public models and checks only validation exceptions.
        [], object
    ],
) -> None:
    with pytest.raises(ValueError, match="must"):
        build()


@pytest.mark.parametrize(
    "build",
    [
        lambda: Position(True, 0, 0),
        lambda: CoverageNotice("fixture", "reason", True),
        lambda: ExecutionIssue("fixture", "failure", "message", True),
    ],
)
def test_public_models_reject_boolean_in_integer_fields(
    build: Callable[  # sarj-noqa: SARJ528 -- construction observer discards results from distinct public models and checks only validation exceptions.
        [], object
    ],
) -> None:
    with pytest.raises(TypeError, match="must be an integer"):
        build()


@pytest.mark.parametrize("count", [True, False], ids=("true", "false"))
def test_tool_report_rejects_boolean_baselined_count(count: bool) -> None:
    with pytest.raises(TypeError, match="baselined diagnostic count must be an integer"):
        ToolReport("fixture", Completion.COMPLETE, baselined_count=count)


def test_tool_report_rejects_negative_baselined_count() -> None:
    with pytest.raises(ValueError, match="baselined diagnostic count cannot be negative"):
        ToolReport("fixture", Completion.COMPLETE, baselined_count=-1)


def test_baselined_metadata_survives_normalization_without_changing_gate_result(tmp_path: Path) -> None:
    original = ToolReport(
        "fixture",
        Completion.COMPLETE,
        analyzer_id=AnalyzerId("fixture/analyzer"),
        invocation_id=InvocationId("fixture/project"),
        version="1.2.3",
        file_count=1,
        baselined_count=2,
    )
    report = report_from_tools(tmp_path, (original,))

    assert report.tools == (original,)
    assert report.exit_code == 0
    assert report.conclusion is Conclusion.PASSED
    serialized = report.tools[0].as_dict()
    assert serialized["diagnosticCount"] == 0
    assert "baselinedDiagnosticCount" in serialized
    assert serialized["baselinedDiagnosticCount"] == 2
    assert '"baselinedDiagnosticCount": 2' in to_json(report)
    assert "2 existing finding(s) accepted by central diagnostic baseline" in to_text(report)


def test_zero_baselined_count_preserves_existing_serialization() -> None:
    assert "baselinedDiagnosticCount" not in ToolReport("fixture", Completion.COMPLETE).as_dict()


@pytest.mark.parametrize("value", [None, 0, 1, "true"])
def test_policy_failure_flag_requires_a_boolean(value: str | int | None) -> None:
    with pytest.raises(TypeError, match="policy failure must be bool"):
        ToolReport("fixture", Completion.COMPLETE, policy_failed=value)  # pyright: ignore[reportArgumentType] -- Probe malformed public-model inputs.


def test_native_policy_failure_preserves_warning_severity_in_every_report_format(tmp_path: Path) -> None:
    warning = Diagnostic(
        "native-warning",
        "new warning rejected",
        Severity.WARNING,
        "repo-standards",
        Location("tool.ts"),
        fingerprint="a" * 64,
    )
    report = report_from_tools(
        tmp_path, (ToolReport("repo-standards", Completion.COMPLETE, diagnostics=(warning,), policy_failed=True),)
    )

    assert report.completion is Completion.COMPLETE
    assert report.conclusion is Conclusion.FINDINGS
    assert report.exit_code == 1
    assert report.diagnostics == (warning,)
    assert report.issues == ()
    payload = as_table(parse_json(to_json(report)))
    assert as_table(list_field(payload, "tools")[0])["policyFailed"] is True
    assert as_table(list_field(payload, "diagnostics")[0])["severity"] == "warning"
    for output in (to_text(report), to_github(report)):
        assert "rejected findings under its configured gate" in output
        assert "tool.ts: warning native-warning new warning rejected [repo-standards]" in output
        assert "0 error(s), 1 warning(s)" in output
    sarif = as_table(parse_json(to_sarif(report)))
    run = as_table(list_field(sarif, "runs")[0])
    assert as_table(run["properties"])["policyFailedTools"] == ["repo-standards"]
    assert as_table(list_field(run, "results")[0])["level"] == "warning"

    normalized = api._with_warning_severity(report, frozenset({RuleSelector(RuleEngine.PYTHON, RuleId("unrelated"))}))  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- exercise the internal _with_warning_severity contract directly with controlled fixture data.
    visible = api._without_baselined_diagnostics(normalized, {"a" * 64: 1})  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- exercise the internal _without_baselined_diagnostics contract directly with controlled fixture data.
    assert visible.exit_code == 1
    assert visible.diagnostics == (warning,)
    assert visible.tools[0].policy_failed is True
    selection = RuleSelection.from_values(("python:no-broad-keyword-capture",))
    selected = api._filter_report_selectors(report.tools[0], selection)  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- exercise the internal _filter_report_selectors contract directly with controlled fixture data.
    excluded = Policy.from_manifest(tmp_path, Manifest("8.71.2", (), ".", ".", excluded_paths=("tool.ts",)))
    filtered = api._filter_tool_report(selected, excluded)  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- exercise the internal _filter_tool_report contract directly with controlled fixture data.
    assert filtered == report.tools[0]
    assert report_from_tools(tmp_path, (filtered,)).exit_code == 1


def test_text_names_the_warning_that_blocks_among_advisory_ones(tmp_path: Path) -> None:
    advice = tuple(
        Diagnostic("SARJ205", f"advice {index}", Severity.WARNING, "sarj-iac-lint", Location(f"a{index}.tfvars"))
        for index in range(15)
    )
    rejected = Diagnostic(
        "repository/artifacts/migration-consolidation",
        "adds 2 SQL migrations",
        Severity.WARNING,
        "repo-standards",
        Location("migrations/2.sql", position=Position(0, 0, 0)),
    )
    accepted = Diagnostic("known", "accepted before", Severity.INFO, "repo-standards", Location("old.sql"))
    report = report_from_tools(
        tmp_path,
        (
            ToolReport("sarj-iac-lint", Completion.COMPLETE, diagnostics=advice),
            ToolReport("repo-standards", Completion.COMPLETE, diagnostics=(rejected, accepted), policy_failed=True),
        ),
    )
    named = (
        "code-standards blocking: migrations/2.sql:1:1: warning repository/artifacts/migration-consolidation "
        "adds 2 SQL migrations [repo-standards]"
    )

    for output in (to_text(report), to_text(report, max_diagnostics=2), to_github(report)):
        assert [line for line in output.splitlines() if line.startswith("code-standards blocking: ")] == [named]
    assert report.exit_code == 1


def test_text_names_errors_beside_a_blocking_warning_and_repeats_no_plain_error(tmp_path: Path) -> None:
    error = Diagnostic("SARJ012", "credential", Severity.ERROR, "sarj-python-lint", Location("a.py"))
    rejected = Diagnostic("new", "rejected", Severity.WARNING, "repo-standards", Location("b.sql"))
    python = ToolReport("sarj-python-lint", Completion.COMPLETE, diagnostics=(error,))
    repository = ToolReport("repo-standards", Completion.COMPLETE, diagnostics=(rejected,), policy_failed=True)

    mixed = to_text(report_from_tools(tmp_path, (python, repository)))

    assert [line for line in mixed.splitlines() if line.startswith("code-standards blocking: ")] == [
        "code-standards blocking: a.py: error SARJ012 credential [sarj-python-lint]",
        "code-standards blocking: b.sql: warning new rejected [repo-standards]",
    ]
    assert "code-standards blocking: " not in to_text(report_from_tools(tmp_path, (python,)))


def test_policy_failure_cannot_lose_its_diagnostic_evidence() -> None:
    with pytest.raises(ValueError, match="retain diagnostic evidence"):
        ToolReport("fixture", Completion.COMPLETE, policy_failed=True)


def test_default_tool_policy_does_not_change_warning_or_serialization_behavior(tmp_path: Path) -> None:
    warning = Diagnostic("native-warning", "advisory", Severity.WARNING, "repo-standards", Location("tool.ts"))
    report = report_from_tools(tmp_path, (ToolReport("repo-standards", Completion.COMPLETE, diagnostics=(warning,)),))
    assert report.exit_code == 0
    assert "policyFailed" not in report.tools[0].as_dict()
    assert "configured gate" not in to_text(report)
    assert "policyFailedTools" not in to_sarif(report)


@pytest.mark.parametrize(
    "path",
    [
        "/absolute.py",
        "../escape.py",
        "C:\\private\\file.py",
        "C:relative.py",
        "c:/private/file.py",
        "z:relative.py",
        "//server/share/file.py",
        "\\\\server\\share\\file.py",
    ],
)
def test_location_requires_portable_repository_relative_path(path: str) -> None:
    with pytest.raises(ValueError, match="repository-relative"):
        Location(path)


@pytest.mark.parametrize("path", ["0:probe.toml", "9:relative.py", "_:relative.py", "dir/0:probe.toml"])
def test_location_retains_literal_colon_paths_without_a_windows_drive(path: str) -> None:
    location = Location(path)

    assert location.path == path
    assert location.as_dict() == {"path": path}


def _invalid_severity() -> Diagnostic:
    return Diagnostic(
        "E001",
        "message",
        "error",  # pyright: ignore[reportArgumentType] -- exercise runtime validation.
        "fixture",
        Location("example.py"),
    )


def _invalid_location() -> Diagnostic:
    return Diagnostic(
        "E001",
        "message",
        Severity.ERROR,
        "fixture",
        "example.py",  # pyright: ignore[reportArgumentType] -- exercise runtime validation.
    )


def _invalid_position() -> Location:
    return Location("example.py", position="bad")  # pyright: ignore[reportArgumentType] -- runtime boundary.


def _invalid_diagnostics() -> ToolReport:
    return ToolReport(
        "fixture",
        Completion.COMPLETE,
        diagnostics=("bad",),  # pyright: ignore[reportArgumentType] -- exercise runtime validation.
    )


@pytest.mark.parametrize("build", [_invalid_severity, _invalid_location, _invalid_position, _invalid_diagnostics])
def test_public_models_reject_invalid_nested_runtime_types(
    build: Callable[  # sarj-noqa: SARJ528 -- construction observer discards results from distinct public models and checks only validation exceptions.
        [], object
    ],
) -> None:
    with pytest.raises(TypeError, match="must be"):
        build()


@pytest.mark.parametrize(
    "case",
    [
        ("unicode.py", "😀\n", 1, 4, "splits a UTF-8 code point"),
        ("windows.py", "a\r\n", 2, 2, "splits a CRLF"),
    ],
    ids=("inside-utf8-codepoint", "inside-crlf"),
)
def test_source_document_rejects_invalid_byte_boundary(tmp_path: Path, case: tuple[str, str, int, int, str]) -> None:
    filename, text, start, end, message = case
    document = SourceDocument(tmp_path / filename, text)

    with pytest.raises(ValueError, match=message):
        document.region(start_byte=start, end_byte=end)


def test_source_document_rejects_utf16_position_inside_surrogate_pair(tmp_path: Path) -> None:
    document = SourceDocument(tmp_path / "unicode.py", "😀\n")

    assert document.utf16_point(line=0, character=1) is None
    assert document.utf16_point(line=0, character=2) == Position(0, 2, 4)


def test_source_document_only_treats_protocol_newlines_as_line_breaks(tmp_path: Path) -> None:
    document = SourceDocument(tmp_path / "control.py", "x=1\f; import logging\n")

    assert document.point(line=1, column=7) == Position(0, 6, 6)
    assert document.utf16_point(line=1, character=0) == Position(1, 0, 21)


def test_region_rejects_backwards_editor_coordinates() -> None:
    with pytest.raises(ValueError, match="coordinates run backwards"):
        Region(Position(5, 9, 0), Position(0, 0, 1))


def test_source_document_converts_python_utf8_byte_columns(tmp_path: Path) -> None:
    document = SourceDocument(tmp_path / "unicode.py", "value = '😀'; import logging\n")

    assert document.byte_point(line=1, column=17) == Position(0, 14, 16)


def test_source_document_rejects_byte_column_inside_codepoint(tmp_path: Path) -> None:
    document = SourceDocument(tmp_path / "unicode.py", "😀 = 1\n")

    assert document.byte_point(line=1, column=2) is None


def test_json_uses_utf16_positions_without_leaking_internal_byte_offsets(tmp_path: Path) -> None:
    diagnostic = Diagnostic(
        "TEST001",
        "example",
        Severity.ERROR,
        "fixture",
        Location("example.py", position=Position(2, 3, 17)),
        rule_id="example-rule",
    )
    report = AnalysisReport(
        tmp_path,
        Completion.COMPLETE,
        Conclusion.FINDINGS,
        (ToolReport("fixture", Completion.COMPLETE, diagnostics=(diagnostic,)),),
    )

    raw: object = json.loads(to_json(report))  # pyright: ignore[reportAny] -- json is an untyped boundary
    payload = as_table(raw)
    first = as_table(list_field(payload, "diagnostics")[0])
    position = table_field(table_field(first, "location"), "position")

    assert payload["schemaVersion"] == 1
    assert position == {"line": 2, "character": 3}
    assert "byte" not in json.dumps(payload)
    assert payload["exitCode"] == 1
    assert payload["root"] == "."
    assert str(tmp_path) not in to_json(report)


def test_canonical_schema_preserves_rich_diagnostics(tmp_path: Path) -> None:
    start = Position(0, 0, 0)
    end = Position(0, 5, 5)
    edit = TextEdit(Location("example.py", region=Region(start, end)), "value")
    diagnostic = Diagnostic(
        "TEST007",
        "replace the legacy name",
        Severity.ERROR,
        "fixture",
        Location("example.py", region=Region(start, end)),
        rule_id="prefer-name",
        related=(RelatedLocation("declaration", Location("other.py", position=start)),),
        fixes=(Fix("Use value", FixSafety.SAFE, (edit,)),),
        tags=("maintainability",),
        fingerprint="stable-fingerprint",
    )
    report = AnalysisReport(
        tmp_path,
        Completion.COMPLETE,
        Conclusion.FINDINGS,
        (
            ToolReport(
                "fixture",
                Completion.COMPLETE,
                diagnostics=(diagnostic,),
                analyzer_id=AnalyzerId("fixture/analyzer"),
                invocation_id=InvocationId("fixture/project"),
                version="1.2.3",
                duration_ms=7,
                file_count=2,
                cache_status=CacheStatus.MISS,
            ),
        ),
    )

    _assert_canonical_schema(report)
    payload = as_table(json.loads(to_json(report)))  # pyright: ignore[reportAny] -- inspect the stdlib decoder's untyped JSON payload before asserting the serialized contract.

    assert payload["schemaVersion"] == 1
    assert as_table(list_field(payload, "tools")[0])["invocationId"] == "fixture/project"
    assert "durationMs" not in as_table(list_field(payload, "tools")[0])
    assert report.tools[0].duration_ms == 7
    enriched = as_table(list_field(payload, "diagnostics")[0])
    assert enriched["ruleKey"] == "fixture:prefer-name"
    assert as_table(enriched["fingerprint"])["value"] == "stable-fingerprint"
    assert list_field(enriched, "fixes")
    sarif = as_table(json.loads(to_sarif(report)))  # pyright: ignore[reportAny] -- inspect the stdlib decoder's untyped JSON payload before asserting the serialized contract.
    run = as_table(list_field(sarif, "runs")[0])
    result = as_table(list_field(run, "results")[0])
    assert as_table(result["partialFingerprints"])["sarj/v1"] == "stable-fingerprint"
    assert list_field(result, "fixes")
    assert list_field(result, "relatedLocations")


@pytest.mark.parametrize("reverse", [False, True], ids=["first-namespace-colon", "second-namespace-colon"])
def test_json_rejects_distinct_rule_identities_with_the_same_key(tmp_path: Path, *, reverse: bool) -> None:
    diagnostics = (
        Diagnostic("E001", "first", Severity.ERROR, "a:b", Location("first.py"), rule_id="c"),
        Diagnostic("E002", "second", Severity.ERROR, "a", Location("second.py"), rule_id="b:c"),
    )
    if reverse:
        diagnostics = diagnostics[::-1]
    report = AnalysisReport.from_tools(tmp_path, (ToolReport("fixture", Completion.COMPLETE, diagnostics=diagnostics),))

    with pytest.raises(ValueError, match="diagnostic rule key 'a:b:c' refers to distinct source/rule identities"):
        to_json(report)


def test_json_preserves_same_rule_identity_with_different_finding_help(tmp_path: Path) -> None:
    diagnostics = (
        Diagnostic(
            "E001", "first", Severity.ERROR, "fixture", Location("first.py"), rule_id="shared", help="First guidance"
        ),
        Diagnostic(
            "E001", "second", Severity.ERROR, "fixture", Location("second.py"), rule_id="shared", help="Second guidance"
        ),
    )
    report = AnalysisReport.from_tools(tmp_path, (ToolReport("fixture", Completion.COMPLETE, diagnostics=diagnostics),))

    payload = report.as_dict()

    assert payload["rules"] == [{"key": "fixture:shared", "name": "shared", "summary": "First guidance"}]
    assert [finding.get("help") for finding in payload["diagnostics"]] == ["First guidance", "Second guidance"]
    assert [finding.get("ruleKey") for finding in payload["diagnostics"]] == ["fixture:shared", "fixture:shared"]


def test_expected_coverage_does_not_make_execution_incomplete(tmp_path: Path) -> None:
    coverage = CoverageNotice(
        "fixture",
        "excluded by repository policy",
        2,
        CoverageDisposition.EXCLUDED,
    )
    report = AnalysisReport(tmp_path, Completion.COMPLETE, Conclusion.PASSED, (), (coverage,))

    assert report.exit_code == 0
    payload = as_table(json.loads(to_json(report)))  # pyright: ignore[reportAny] -- inspect the stdlib decoder's untyped JSON payload before asserting the serialized contract.
    assert as_table(list_field(payload, "coverage")[0])["disposition"] == "excluded"


@pytest.mark.parametrize(
    ("tools", "coverage", "completion", "conclusion", "exit_code"),
    [
        ((), (CoverageNotice("sql", "input unavailable", 1),), Completion.PARTIAL, Conclusion.INCONCLUSIVE, 2),
        (
            (ToolReport("sql", Completion.FAILED, issues=(ExecutionIssue("sql", "failure", "unavailable"),)),),
            (CoverageNotice("sql", "input unavailable", 1),),
            Completion.FAILED,
            Conclusion.INCONCLUSIVE,
            2,
        ),
        (
            (),
            (CoverageNotice("sql", "excluded input", 1, CoverageDisposition.EXCLUDED),),
            Completion.COMPLETE,
            Conclusion.PASSED,
            0,
        ),
        (
            (
                ToolReport(
                    "fixture",
                    Completion.COMPLETE,
                    (Diagnostic("WARN", "advisory", Severity.WARNING, "fixture", Location("example.py")),),
                ),
            ),
            (),
            Completion.COMPLETE,
            Conclusion.FINDINGS,
            0,
        ),
    ],
    ids=("empty-with-failed-coverage", "all-tools-failed", "expected-coverage", "warning-finding"),
)
def test_report_factory_derives_existing_state_priorities(
    tmp_path: Path,
    *,
    tools: tuple[ToolReport, ...],
    coverage: tuple[CoverageNotice, ...],
    completion: Completion,
    conclusion: Conclusion,
    exit_code: int,
) -> None:
    report = AnalysisReport.from_tools(tmp_path, tools, coverage=coverage)

    assert report.completion is completion
    assert report.conclusion is conclusion
    assert report.exit_code == exit_code
    assert report.coverage == coverage
    assert report.tools == tools


def test_report_factory_preserves_order_while_linting_normalizes(tmp_path: Path) -> None:
    last = Diagnostic("Z", "last", Severity.WARNING, "fixture", Location("z.py"))
    first = Diagnostic("A", "first", Severity.WARNING, "fixture", Location("a.py"))
    tools = (ToolReport("z", Completion.COMPLETE, (last, first)), ToolReport("a", Completion.COMPLETE))
    coverage = (CoverageNotice("sql", "input unavailable", 1),)

    raw = AnalysisReport.from_tools(tmp_path, tools, coverage=coverage)
    normalized = report_from_tools(tmp_path, tools, coverage=coverage)

    assert raw.tools is tools
    assert raw.diagnostics == (last, first)
    assert tuple(raw.iter_diagnostics()) == (last, first)
    assert tuple(raw.iter_diagnostics()) == raw.diagnostics
    assert all(item.fingerprint is None for item in raw.diagnostics)
    assert [tool.name for tool in normalized.tools] == ["a", "z"]
    assert [item.code for item in normalized.diagnostics] == ["A", "Z"]
    assert all(item.fingerprint is not None for item in normalized.diagnostics)
    assert normalized.coverage == coverage
    assert normalized.exit_code == 2


@pytest.mark.parametrize("fingerprint", [None, "stable-fingerprint"])
def test_report_normalization_preserves_empty_messages(tmp_path: Path, fingerprint: str | None) -> None:
    diagnostic = Diagnostic("E001", "", Severity.ERROR, "fixture", Location("example.py"), fingerprint=fingerprint)
    tools = (ToolReport("fixture", Completion.COMPLETE, diagnostics=(diagnostic,)),)

    raw = AnalysisReport.from_tools(tmp_path, tools)
    normalized = report_from_tools(tmp_path, tools)

    assert raw.diagnostics == (diagnostic,)
    assert raw.diagnostics[0].fingerprint == fingerprint
    assert not normalized.diagnostics[0].message
    expected = (
        fingerprint if fingerprint is not None else "7838122f185dd96b10e0b2b075853cda523114e555541c2695e891c6b93483d0"
    )
    assert normalized.diagnostics[0].fingerprint == expected
    assert (raw.completion, raw.conclusion, raw.exit_code) == (Completion.COMPLETE, Conclusion.FINDINGS, 1)
    assert (normalized.completion, normalized.conclusion, normalized.exit_code) == (
        raw.completion,
        raw.conclusion,
        raw.exit_code,
    )
    _assert_canonical_schema(raw)
    _assert_canonical_schema(normalized)


def test_nonempty_diagnostic_fingerprint_preserves_its_exact_v1_identity() -> None:
    diagnostic = Diagnostic("E001", "message", Severity.ERROR, "fixture", Location("example.py"))

    assert diagnostic_fingerprint(diagnostic, anchor=diagnostic.message) == (
        "402d246a8650c0d124bf7750c518aab05feaff367048aac11c39be234d4e79f1"
    )


@pytest.mark.parametrize("anchor", [None, 17, b"anchor"])
def test_diagnostic_fingerprint_rejects_nonstring_anchors(anchor: int | bytes | None) -> None:
    diagnostic = Diagnostic("E001", "message", Severity.ERROR, "fixture", Location("example.py"))

    with pytest.raises(ValueError, match="diagnostic fingerprint anchor"):
        diagnostic_fingerprint(diagnostic, anchor=anchor)  # pyright: ignore[reportArgumentType] -- exercise the public function's existing runtime anchor validation.


def test_report_factory_rejects_invalid_inputs_before_deriving_state(tmp_path: Path) -> None:
    with pytest.raises(TypeError, match="analysis tools must be a tuple"):
        AnalysisReport.from_tools(tmp_path, [ToolReport("fixture", Completion.COMPLETE)])  # pyright: ignore[reportArgumentType] -- probe the public factory's runtime tuple invariant.
    with pytest.raises(TypeError, match="analysis coverage must be a tuple"):
        AnalysisReport.from_tools(tmp_path, (), coverage=[CoverageNotice("sql", "unavailable", 1)])  # pyright: ignore[reportArgumentType] -- probe the public factory's runtime tuple invariant.


def test_policy_is_default_all_with_path_rule_and_scoped_denylists(tmp_path: Path) -> None:
    policy = Policy.from_manifest(
        tmp_path,
        Manifest(
            version="1.2.3",
            configs=(),
            python_dest=".",
            typescript_dest=".",
            excluded_paths=("generated/**",),
            excluded_rules=("python:no-global-mutable",),
        ),
    )
    enabled = Diagnostic(
        "PY999",
        "enabled by default",
        Severity.ERROR,
        "sarj-python-lint",
        Location("src/app.py"),
        rule_id="future-rule",
    )
    disabled = Diagnostic(
        "PY100",
        "explicitly disabled",
        Severity.ERROR,
        "sarj-python-lint",
        Location("src/app.py"),
        rule_id="no-global-mutable",
    )
    generated = Diagnostic(
        "PY999",
        "generated code",
        Severity.ERROR,
        "sarj-python-lint",
        Location("generated/client.py"),
        rule_id="future-rule",
    )

    assert policy.filter_diagnostics((enabled, disabled, generated)) == (enabled,)
    assert policy.allows_path(".sarj-standards.toml")


def test_policy_scoped_rule_exclusion_does_not_leak_to_other_paths(tmp_path: Path) -> None:
    policy = Policy.from_manifest(
        tmp_path,
        Manifest(
            version="1.2.3",
            configs=(),
            python_dest=".",
            typescript_dest=".",
            exclusion_overrides=(ExclusionOverride(("tests/**",), ("ruff:S101",), "tests intentionally use assert"),),
        ),
    )
    test_finding = Diagnostic("S101", "assert", Severity.ERROR, "ruff", Location("tests/test_app.py"))
    source_finding = Diagnostic("S101", "assert", Severity.ERROR, "ruff", Location("src/app.py"))

    assert policy.filter_diagnostics((test_finding, source_finding)) == (source_finding,)


def test_policy_path_decisions_refresh_between_filter_calls(tmp_path: Path) -> None:
    root = tmp_path / "repository"
    root.mkdir()
    source = root / "source.py"
    source.write_text("value = 1\n", encoding="utf-8")
    generated = root / "generated"
    generated.mkdir()
    generated_source = generated / "source.py"
    generated_source.write_text("value = 2\n", encoding="utf-8")
    alias = root / "alias.py"
    alias.symlink_to(source)
    policy = Policy.from_manifest(
        root,
        Manifest("1.2.3", (), ".", ".", excluded_paths=("generated/**",)),
    )
    finding = Diagnostic("F401", "unused import", Severity.WARNING, "ruff", Location("alias.py"))

    assert policy.filter_diagnostics((finding, finding)) == (finding, finding)
    alias.unlink()
    alias.symlink_to(generated_source)
    assert policy.filter_diagnostics((finding, finding)) == ()
    alias.unlink()
    alias.symlink_to(tmp_path / "outside.py")
    with pytest.raises(ValueError, match="outside repository root"):
        policy.filter_diagnostics((finding,))


def test_explicitly_excluded_file_is_nonblocking_coverage(tmp_path: Path) -> None:
    source = tmp_path / "generated" / "client.py"
    source.parent.mkdir()
    source.write_text("value = 1\n", encoding="utf-8")
    adopted = Manifest(
        version="1.2.3",
        configs=("ruff", "pyright"),
        python_dest=".",
        typescript_dest=".",
        excluded_paths=("generated/**",),
    )
    (tmp_path / ".sarj-standards.toml").write_text(adopted.render(), encoding="utf-8")

    report = api.Standards(tmp_path).analyze(["generated/client.py"])

    assert report.exit_code == 0
    assert report.coverage[0].disposition is CoverageDisposition.EXCLUDED


def test_disabled_external_capabilities_are_not_executed(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    source = tmp_path / "app.py"
    source.write_text("value = 1\n", encoding="utf-8")
    adopted = Manifest(
        version="1.2.3",
        configs=("markdownlint",),
        python_dest=".",
        typescript_dest=".",
    )
    (tmp_path / ".sarj-standards.toml").write_text(adopted.render(), encoding="utf-8")
    called: list[str] = []

    def forbidden(
        _argv: Sequence[str],
        *,
        cwd: Path,  # ruff: ignore[unused-function-parameter] -- ProcessRunner fixes this keyword.
    ) -> external_module.ProcessOutput:
        called.append("external")
        return external_module.ProcessOutput(0, "[]", "")

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- observe actual default-executor dispatch; replacing the analysis path would bypass the unselected-tool boundary.
        external_module.DEFAULT_EXECUTOR, "run", FakeProcessExecutor(forbidden).run
    )
    report = api.Standards(tmp_path).analyze(["app.py"], external=True, trust=TrustMode.TRUSTED)

    assert report.exit_code == 0
    assert {item.source for item in report.coverage} == {"ruff", "basedpyright"}
    assert all(item.disposition is CoverageDisposition.NOT_REQUESTED for item in report.coverage)
    assert not called


def test_raw_scoped_oxlint_analysis_does_not_run_unselected_external_tools(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    source = tmp_path / "app.ts"
    source.write_text("export const value = 1;\n", encoding="utf-8")
    captured: list[object] = []

    def analyze_external(_files: Sequence[str], **kwargs: Unpack[ExternalAnalyzeOptions]) -> tuple[ToolReport, ...]:
        captured.append(kwargs.get("capabilities"))
        return ()

    monkeypatch.setattr(api, "analyze_external", analyze_external)  # sarj-noqa: SARJ445 -- intercepts analyzer dispatch

    api.Standards(tmp_path).analyze(
        [str(source)],
        external=True,
        trust=TrustMode.TRUSTED,
        mode=api.AnalysisMode.RAW,
        rules=["oxlint:prefer-ecmascript-private-members"],
    )

    assert captured == [frozenset({"typescript"})]


def test_skipped_python_type_check_is_reported_as_not_requested_coverage(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    source = tmp_path / "app.py"
    source.write_text("value = 1\n", encoding="utf-8")
    adopted = Manifest(version="1.2.3", configs=("ruff", "pyright"), python_dest=".", typescript_dest=".")
    (tmp_path / ".sarj-standards.toml").write_text(adopted.render(), encoding="utf-8")
    captured: list[object] = []

    def analyze_external(_files: Sequence[str], **kwargs: Unpack[ExternalAnalyzeOptions]) -> tuple[ToolReport, ...]:
        captured.append(kwargs.get("python_type_check"))
        return ()

    monkeypatch.setattr(api, "analyze_external", analyze_external)  # sarj-noqa: SARJ445 -- intercepts analyzer dispatch

    report = api.Standards(tmp_path).analyze(
        ["app.py"], external=True, trust=TrustMode.TRUSTED, python_type_check=False
    )

    assert captured == [False]
    assert [(notice.source, notice.disposition) for notice in report.coverage] == [
        ("basedpyright", CoverageDisposition.NOT_REQUESTED)
    ]


def test_skipped_typescript_is_reported_as_not_requested_coverage(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    source = tmp_path / "app.ts"
    source.write_text("export const value = 1;\n", encoding="utf-8")
    adopted = Manifest(version="1.2.3", configs=("typescript",), python_dest=".", typescript_dest=".")
    (tmp_path / ".sarj-standards.toml").write_text(adopted.render(), encoding="utf-8")
    captured: list[object] = []

    def analyze_external(_files: Sequence[str], **kwargs: Unpack[ExternalAnalyzeOptions]) -> tuple[ToolReport, ...]:
        captured.append(kwargs.get("typescript"))
        return ()

    monkeypatch.setattr(api, "analyze_external", analyze_external)  # sarj-noqa: SARJ445 -- intercepts analyzer dispatch

    report = api.Standards(tmp_path).analyze(["app.ts"], external=True, trust=TrustMode.TRUSTED, typescript=False)

    assert captured == [False]
    assert [(notice.source, notice.reason, notice.disposition) for notice in report.coverage] == [
        ("oxlint", "Oxlint is left to the repository's own CI", CoverageDisposition.NOT_REQUESTED)
    ]


def test_typescript_runs_by_default_without_a_coverage_notice(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    source = tmp_path / "app.ts"
    source.write_text("export const value = 1;\n", encoding="utf-8")
    adopted = Manifest(version="1.2.3", configs=("typescript",), python_dest=".", typescript_dest=".")
    (tmp_path / ".sarj-standards.toml").write_text(adopted.render(), encoding="utf-8")
    captured: list[object] = []

    def analyze_external(_files: Sequence[str], **kwargs: Unpack[ExternalAnalyzeOptions]) -> tuple[ToolReport, ...]:
        captured.append(kwargs.get("typescript"))
        return ()

    monkeypatch.setattr(api, "analyze_external", analyze_external)  # sarj-noqa: SARJ445 -- intercepts analyzer dispatch

    report = api.Standards(tmp_path).analyze(["app.ts"], external=True, trust=TrustMode.TRUSTED)

    assert captured == [True]
    assert all(notice.source != "oxlint" for notice in report.coverage)


@pytest.mark.parametrize("pass_on_unpruned", [False, True])
def test_standards_analysis_forwards_scoped_rules_and_suppression_policy_to_oxlint(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, *, pass_on_unpruned: bool
) -> None:
    source = tmp_path / "app.ts"
    source.write_text("export const value = 1;\n", encoding="utf-8")
    (tmp_path / "oxlint.config.mts").write_text("export default {};\n", encoding="utf-8")
    binaries = tmp_path / "node_modules" / ".bin"
    binaries.mkdir(parents=True)
    for name in ("oxlint", "tsgolint"):
        (binaries / name).touch()
    overlays: list[str] = []

    def run_oxlint(request: ProcessRequest) -> external_module.ProcessOutput:
        argv = list(request.argv)
        assert request.cwd == tmp_path
        assert argv[0] == str(binaries / "oxlint")
        assert "--type-check" not in argv
        overlays.append((request.cwd / argv[argv.index("-c") + 1]).read_text(encoding="utf-8"))
        stale = {
            "message": "There are suppressions that do not occur anymore.",
            "severity": "error",
            "filename": "oxlint-suppressions.json",
        }
        return external_module.ProcessOutput(1, json.dumps({"diagnostics": [stale], "number_of_files": 1}), "")

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- intercepts analyzer dispatch
        external_module.DEFAULT_EXECUTOR, "run", run_oxlint
    )

    report = api.Standards(tmp_path).analyze(
        [str(source)],
        external=True,
        trust=TrustMode.TRUSTED,
        mode=api.AnalysisMode.RAW,
        rules=["oxlint:prefer-ecmascript-private-members"],
        pass_on_unpruned_suppressions=pass_on_unpruned,
    )

    assert report.issues == ()
    assert not report.diagnostics
    (overlay,) = overlays
    payload = as_table(parse_json(overlay[overlay.index("createSelectedConfig(") + 21 : overlay.rindex(")")]))
    assert payload["rules"] == ["@sarj/prefer-ecmascript-private-members"]


def test_fix_rejects_overlapping_edits() -> None:
    first = TextEdit(Location("example.py", region=Region(Position(0, 0, 0), Position(0, 3, 3))), "a")
    second = TextEdit(Location("example.py", region=Region(Position(0, 2, 2), Position(0, 4, 4))), "b")

    with pytest.raises(ValueError, match="must not overlap"):
        Fix("overlap", FixSafety.SAFE, (first, second))


def test_warning_only_report_is_successful_but_retains_findings(tmp_path: Path) -> None:
    diagnostic = Diagnostic(
        "TEST002",
        "gradual rollout",
        Severity.WARNING,
        "fixture",
        Location("example.py"),
    )
    report = AnalysisReport(
        tmp_path,
        Completion.COMPLETE,
        Conclusion.FINDINGS,
        (ToolReport("fixture", Completion.COMPLETE, diagnostics=(diagnostic,)),),
    )

    assert report.ok
    assert report.exit_code == 0
    assert report.conclusion is Conclusion.FINDINGS


def test_execution_issue_is_not_fabricated_as_a_diagnostic(tmp_path: Path) -> None:
    issue = ExecutionIssue("fixture", "tool-missing", "executable not found", 127)
    report = AnalysisReport(
        tmp_path,
        Completion.FAILED,
        Conclusion.INCONCLUSIVE,
        (ToolReport("fixture", Completion.FAILED, issues=(issue,)),),
    )

    payload = report.as_dict()

    assert payload["diagnostics"] == []
    assert payload["issues"] == [issue.as_dict()]
    assert report.exit_code == 2


def test_report_rejects_completion_that_contradicts_execution_issues(tmp_path: Path) -> None:
    issue = ExecutionIssue("fixture", "crash", "boom")

    with pytest.raises(ValueError, match="completion must be failed"):
        AnalysisReport(
            tmp_path,
            Completion.COMPLETE,
            Conclusion.PASSED,
            (ToolReport("fixture", Completion.FAILED, issues=(issue,)),),
        )


def test_report_rejects_conclusion_that_hides_findings(tmp_path: Path) -> None:
    diagnostic = Diagnostic("TEST004", "found", Severity.WARNING, "fixture", Location("example.py"))

    with pytest.raises(ValueError, match="conclusion must be findings"):
        AnalysisReport(
            tmp_path,
            Completion.COMPLETE,
            Conclusion.PASSED,
            (ToolReport("fixture", Completion.COMPLETE, diagnostics=(diagnostic,)),),
        )


def test_sarif_omits_region_when_analyzer_only_knows_a_path(tmp_path: Path) -> None:
    diagnostic = Diagnostic("TEST003", "path only", Severity.INFO, "fixture", Location("README.md"))
    report = AnalysisReport(
        tmp_path,
        Completion.COMPLETE,
        Conclusion.FINDINGS,
        (ToolReport("fixture", Completion.COMPLETE, diagnostics=(diagnostic,)),),
    )

    raw: object = json.loads(to_sarif(report))  # pyright: ignore[reportAny] -- json is an untyped boundary
    payload = as_table(raw)
    run = as_table(list_field(payload, "runs")[0])
    result = as_table(list_field(run, "results")[0])
    location = as_table(list_field(result, "locations")[0])
    physical = table_field(location, "physicalLocation")

    assert "region" not in physical
    assert run["columnKind"] == "utf16CodeUnits"
    assert str(tmp_path) not in to_sarif(report)


@pytest.mark.skipif(sys.platform != "linux", reason="This byte-filename producer regression is verified on Linux")
@pytest.mark.parametrize("fingerprint", [None, "supplied-native-fingerprint"])
def test_native_sql_reports_preserve_surrogateescaped_filenames(tmp_path: Path, fingerprint: str | None) -> None:
    filename = os.fsdecode(b"probe-\xff.sql")
    path = tmp_path / filename
    source = "CREATE TABLE account (name VARCHAR(40));\n"
    path.write_text(source, encoding="utf-8")
    native = PreferTextOverVarchar().check(path, path.read_text(encoding="utf-8"))
    assert len(native) == 1
    assert native[0].code == "SARJ104"
    diagnostic = normalize_native(native[0], source="sarj-sql-lint", root=tmp_path, metadata={}, documents={})
    assert diagnostic.location.path == filename
    if fingerprint is not None:
        diagnostic = replace(diagnostic, fingerprint=fingerprint)
    tools = (ToolReport("sarj-sql-lint", Completion.COMPLETE, diagnostics=(diagnostic,)),)

    raw = AnalysisReport.from_tools(tmp_path, tools)
    report = report_from_tools(tmp_path, tools)

    assert raw.diagnostics[0].location.path == filename
    normalized = report.diagnostics[0]
    assert normalized.location.path == filename
    assert normalized.fingerprint is not None
    if fingerprint is None:
        assert len(normalized.fingerprint) == 64
    else:
        assert normalized.fingerprint == fingerprint
    _assert_canonical_schema(raw)
    _assert_canonical_schema(report)
    payload = as_table(parse_json(to_json(report)))
    serialized = as_table(list_field(payload, "diagnostics")[0])
    assert table_field(serialized, "location")["path"] == filename
    sarif = as_table(parse_json(to_sarif(report)))
    run = as_table(list_field(sarif, "runs")[0])
    result = as_table(list_field(run, "results")[0])
    location = as_table(list_field(result, "locations")[0])
    assert table_field(table_field(location, "physicalLocation"), "artifactLocation")["uri"] == "probe-%FF.sql"


@pytest.mark.parametrize("fingerprint", [None, "supplied-message-fingerprint"])
def test_normalized_json_preserves_lone_surrogate_messages(tmp_path: Path, fingerprint: str | None) -> None:
    message = "unexpected \ud800"
    diagnostic = Diagnostic("E001", message, Severity.ERROR, "fixture", Location("example.py"), fingerprint=fingerprint)
    tools = (ToolReport("fixture", Completion.COMPLETE, diagnostics=(diagnostic,)),)

    report = report_from_tools(tmp_path, tools)

    assert report.diagnostics[0].message == message
    assert report.diagnostics[0].fingerprint is not None
    if fingerprint is not None:
        assert report.diagnostics[0].fingerprint == fingerprint
    serialized = to_json(report)
    assert serialized.isascii()
    payload = as_table(parse_json(serialized))
    assert as_table(list_field(payload, "diagnostics")[0])["message"] == message
    _assert_canonical_schema(report)


def test_unicode_diagnostic_hash_and_sarif_uri_keep_their_existing_identity(tmp_path: Path) -> None:
    diagnostic = Diagnostic("E001", "message 😀", Severity.ERROR, "fixture", Location("dir/😀.py"))
    report = report_from_tools(tmp_path, (ToolReport("fixture", Completion.COMPLETE, diagnostics=(diagnostic,)),))

    assert report.diagnostics[0].fingerprint == "f3fd4221c4a572162ac34b059fda77b66e7f68b7dce660b1a0b9c32e2268f109"
    sarif = as_table(parse_json(to_sarif(report)))
    run = as_table(list_field(sarif, "runs")[0])
    result = as_table(list_field(run, "results")[0])
    location = as_table(list_field(result, "locations")[0])
    assert table_field(table_field(location, "physicalLocation"), "artifactLocation")["uri"] == "dir/%F0%9F%98%80.py"
    _assert_canonical_schema(report)


@pytest.mark.skipif(os.name != "posix", reason="POSIX filenames can contain surrogateescaped bytes")
def test_sarif_preserves_filesystem_bytes_in_related_locations_and_fixes(tmp_path: Path) -> None:
    start, end = Position(0, 0, 0), Position(0, 1, 1)
    edit = TextEdit(Location(os.fsdecode(b"edit-\xfd.sql"), region=Region(start, end)), "v")
    diagnostic = Diagnostic(
        "E001",
        "found",
        Severity.ERROR,
        "fixture",
        Location(os.fsdecode(b"probe-\xff.sql")),
        related=(RelatedLocation("related", Location(os.fsdecode(b"related-\xfe.sql"))),),
        fixes=(Fix("Use v", FixSafety.SAFE, (edit,)),),
    )
    report = AnalysisReport.from_tools(
        tmp_path, (ToolReport("fixture", Completion.COMPLETE, diagnostics=(diagnostic,)),)
    )

    sarif = as_table(parse_json(to_sarif(report)))

    run = as_table(list_field(sarif, "runs")[0])
    result = as_table(list_field(run, "results")[0])
    location = as_table(list_field(result, "locations")[0])
    assert table_field(table_field(location, "physicalLocation"), "artifactLocation")["uri"] == "probe-%FF.sql"
    related = as_table(list_field(result, "relatedLocations")[0])
    assert table_field(table_field(related, "physicalLocation"), "artifactLocation")["uri"] == "related-%FE.sql"
    fix = as_table(list_field(result, "fixes")[0])
    change = as_table(list_field(fix, "artifactChanges")[0])
    assert table_field(change, "artifactLocation")["uri"] == "edit-%FD.sql"
    _assert_canonical_schema(report)


@pytest.mark.skipif(os.name != "posix", reason="A lone high surrogate is not a POSIX byte filename")
def test_sarif_keeps_nonfilesystem_surrogate_paths_outside_its_uri_domain(tmp_path: Path) -> None:
    diagnostic = Diagnostic("E001", "found", Severity.ERROR, "fixture", Location("probe-\ud800.py"))
    report = report_from_tools(tmp_path, (ToolReport("fixture", Completion.COMPLETE, diagnostics=(diagnostic,)),))
    _assert_canonical_schema(report)

    with pytest.raises(UnicodeEncodeError):
        to_sarif(report)


def test_sarif_qualifies_rule_identity_by_analyzer(tmp_path: Path) -> None:
    diagnostics = (
        Diagnostic("E001", "first", Severity.ERROR, "tool-a", Location("a.py"), help="First rule"),
        Diagnostic("E001", "second", Severity.WARNING, "tool-b", Location("b.py"), help="Second rule"),
    )
    report = AnalysisReport(
        tmp_path,
        Completion.COMPLETE,
        Conclusion.FINDINGS,
        (ToolReport("fixture", Completion.COMPLETE, diagnostics=diagnostics),),
    )

    raw: object = json.loads(to_sarif(report))  # pyright: ignore[reportAny] -- inspect the stdlib decoder's untyped JSON payload before asserting the serialized contract.
    run = as_table(list_field(as_table(raw), "runs")[0])
    driver = table_field(table_field(run, "tool"), "driver")

    assert [as_table(rule)["id"] for rule in list_field(driver, "rules")] == ["tool-a/E001", "tool-b/E001"]
    assert [as_table(result)["ruleId"] for result in list_field(run, "results")] == ["tool-a/E001", "tool-b/E001"]


def test_sarif_percent_encodes_artifact_uri(tmp_path: Path) -> None:
    diagnostic = Diagnostic("E001", "found", Severity.ERROR, "fixture", Location("dir/a b#c%.py"))
    report = AnalysisReport(
        tmp_path,
        Completion.COMPLETE,
        Conclusion.FINDINGS,
        (ToolReport("fixture", Completion.COMPLETE, diagnostics=(diagnostic,)),),
    )

    raw: object = json.loads(to_sarif(report))  # pyright: ignore[reportAny] -- inspect the stdlib decoder's untyped JSON payload before asserting the serialized contract.
    run = as_table(list_field(as_table(raw), "runs")[0])
    result = as_table(list_field(run, "results")[0])
    location = as_table(list_field(result, "locations")[0])
    artifact = table_field(table_field(location, "physicalLocation"), "artifactLocation")

    assert artifact["uri"] == "dir/a%20b%23c%25.py"


def test_text_renderer_keeps_truthful_location_and_summary(tmp_path: Path) -> None:
    diagnostic = Diagnostic(
        "TEST005",
        "be concise",
        Severity.WARNING,
        "fixture",
        Location("README.md", position=Position(2, 4, 10)),
    )
    report = AnalysisReport(
        tmp_path,
        Completion.COMPLETE,
        Conclusion.FINDINGS,
        (ToolReport("fixture", Completion.COMPLETE, diagnostics=(diagnostic,)),),
    )

    assert to_text(report) == (
        "README.md:3:5: warning TEST005 be concise [fixture]\n"
        "code-standards: 0 error(s), 1 warning(s), 0 notice(s), 0 execution issue(s)\n"
    )


def test_bounded_text_prioritizes_errors_and_keeps_failure_evidence(tmp_path: Path) -> None:
    warnings = tuple(
        Diagnostic("WARN", f"advisory {index}", Severity.WARNING, "fixture", Location(f"a{index}.py"))
        for index in range(3)
    )
    error = Diagnostic("FAIL", "blocking finding", Severity.ERROR, "fixture", Location("z.py"))
    report = report_from_tools(
        tmp_path,
        (
            ToolReport("fixture", Completion.COMPLETE, diagnostics=(*warnings, error), baselined_count=7),
            ToolReport(
                "unavailable", Completion.FAILED, issues=(ExecutionIssue("unavailable", "failed", "retry tool"),)
            ),
        ),
    )

    bounded = to_text(report, max_diagnostics=2)

    assert "blocking finding" in bounded
    assert "advisory 0" in bounded
    assert "advisory 1" not in bounded
    assert "2 diagnostic(s) omitted" in bounded
    assert "--format json or sarif" in bounded
    assert "unavailable: failed: retry tool" in bounded
    assert "7 existing finding(s) accepted" in bounded
    assert "1 error(s), 3 warning(s)" in bounded
    assert report.exit_code == 2
    assert all(item.message in to_text(report) for item in (*warnings, error))
    assert len(list_field(as_table(parse_json(to_json(report))), "diagnostics")) == 4
    with pytest.raises(ValueError, match="non-negative"):
        to_text(report, max_diagnostics=-1)


@pytest.mark.parametrize("command", ["analyze", "check"])
def test_cli_bounds_text_but_retains_the_complete_json_report(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], command: str
) -> None:
    (tmp_path / ".sarj-standards.toml").write_text(
        Manifest(api.__version__, (), ".", ".", hook_manager="none").render(), encoding="utf-8"
    )
    paths: list[str] = []
    for index in range(60):
        source = tmp_path / f"package-{index}/package.json"
        source.parent.mkdir()
        source.write_text('{"dependencies":{"axios":"1"}}', encoding="utf-8")
        paths.append(str(source))

    text_status = main(["--root", str(tmp_path), command, *paths])
    text = capsys.readouterr().out
    json_status = main(["--root", str(tmp_path), command, "--format", "json", *paths])
    report = as_table(parse_json(capsys.readouterr().out))

    assert text_status == json_status == 1
    assert "diagnostic(s) omitted" in text
    assert sum("[sarj-library-policy]" in line for line in text.splitlines()) == 50
    assert len(list_field(report, "diagnostics")) > 50


def test_github_renderer_escapes_commands_without_inventing_a_position(tmp_path: Path) -> None:
    diagnostic = Diagnostic(
        "TEST:006",
        "unsafe % value, first\r\nsecond",
        Severity.INFO,
        "fixture,source",
        Location("docs/a,b.md"),
    )
    report = AnalysisReport(
        tmp_path,
        Completion.COMPLETE,
        Conclusion.FINDINGS,
        (ToolReport("fixture", Completion.COMPLETE, diagnostics=(diagnostic,)),),
    )

    rendered = to_github(report)

    assert rendered.startswith(
        "::notice title=fixture%2Csource/TEST%3A006::docs/a,b.md: unsafe %25 value, first%0D%0Asecond\n"
    )
    assert "file=" not in rendered
    assert "line=" not in rendered
    assert rendered.endswith("1 notice(s), 0 execution issue(s)\n")


def test_github_renderer_uses_one_based_position_for_located_findings(tmp_path: Path) -> None:
    diagnostic = Diagnostic(
        "TEST007",
        "located",
        Severity.ERROR,
        "fixture",
        Location("src/example.py", position=Position(2, 4, 10)),
    )
    report = AnalysisReport(
        tmp_path,
        Completion.COMPLETE,
        Conclusion.FINDINGS,
        (ToolReport("fixture", Completion.COMPLETE, diagnostics=(diagnostic,)),),
    )

    assert to_github(report).startswith("::error file=src/example.py,line=3,col=5,title=fixture/TEST007::located\n")


def test_github_renderer_preserves_region_endpoint(tmp_path: Path) -> None:
    diagnostic = Diagnostic(
        "TEST008",
        "range",
        Severity.ERROR,
        "fixture",
        Location("src/example.py", region=Region(Position(2, 4, 10), Position(2, 8, 14))),
    )
    report = AnalysisReport(
        tmp_path,
        Completion.COMPLETE,
        Conclusion.FINDINGS,
        (ToolReport("fixture", Completion.COMPLETE, diagnostics=(diagnostic,)),),
    )

    rendered = to_github(report)

    assert "line=3,col=5,endLine=3,endColumn=9" in rendered


def test_github_renderer_caps_annotations_and_prioritizes_errors(tmp_path: Path) -> None:
    diagnostics = (
        Diagnostic("W001", "warning", Severity.WARNING, "fixture", Location("a.py")),
        Diagnostic("W002", "another warning", Severity.WARNING, "fixture", Location("b.py")),
        Diagnostic("E001", "error", Severity.ERROR, "fixture", Location("z.py")),
    )
    report = AnalysisReport(
        tmp_path,
        Completion.COMPLETE,
        Conclusion.FINDINGS,
        (ToolReport("fixture", Completion.COMPLETE, diagnostics=diagnostics),),
    )

    rendered = to_github(report, max_annotations_per_level=1)

    assert "fixture/E001" in rendered
    assert "fixture/W001" in rendered
    assert "fixture/W002" not in rendered
    assert "1 annotation(s) omitted" in rendered


def test_github_renderer_lists_blocking_findings_with_path_and_rule_in_the_log(tmp_path: Path) -> None:
    errors = tuple(
        Diagnostic(
            "E001",
            "first\n::warning::second ##[error]third",
            Severity.ERROR,
            "fixture",
            Location("a.py", position=Position(line, 0, 0)),
        )
        for line in range(52)
    )
    advice = Diagnostic("W001", "advice", Severity.WARNING, "fixture", Location("b.py"))
    report = report_from_tools(tmp_path, (ToolReport("fixture", Completion.COMPLETE, diagnostics=(*errors, advice)),))

    lines = to_github(report).splitlines()

    blocking = [line for line in lines if line.startswith("code-standards blocking: ")]
    assert (
        blocking[0] == "code-standards blocking: a.py:1:1: error E001 first ::warning::second ## [error]third [fixture]"
    )
    assert blocking[-1] == "code-standards blocking: 2 more; use --format json for all of them"
    assert len(blocking) == 51
    assert not any("W001" in line for line in blocking)
    assert lines[-len(blocking) - 1 : -1] == blocking


def test_standards_analyze_returns_native_python_diagnostics(tmp_path: Path) -> None:
    source = tmp_path / "service.py"
    source.write_text("logger.info('request', token=token)\n", encoding="utf-8")

    report = api.Standards(tmp_path).analyze(["service.py"])

    finding = next(item for item in report.diagnostics if item.code == "SARJ012")
    assert report.completion is Completion.COMPLETE
    assert report.conclusion is Conclusion.FINDINGS
    assert finding.rule_id == "no-secret-in-log"
    assert finding.source == "sarj-python-lint"
    assert finding.location.path == "service.py"
    assert finding.location.position == Position(0, 29, 29)


def test_standards_analyze_converts_python_ast_byte_columns_to_utf16(tmp_path: Path) -> None:
    source = tmp_path / "service.py"
    source.write_text("value = '😀'; logger.info('request', token=token)\n", encoding="utf-8")

    report = api.Standards(tmp_path).analyze(["service.py"])

    finding = next(item for item in report.diagnostics if item.code == "SARJ012")
    assert finding.location.position == Position(0, 43, 45)


def test_standards_analyze_converts_python_token_columns_to_utf16(tmp_path: Path) -> None:
    text = "𝕩 = 5 * 60  # 5 minutes\n"
    source = tmp_path / "service.py"
    source.write_text(text, encoding="utf-8")

    report = api.Standards(tmp_path).analyze(["service.py"])

    finding = next(item for item in report.diagnostics if item.code == "SARJ051")
    hash_offset = text.index("#")
    assert finding.location.position == Position(0, hash_offset + 1, len(text[:hash_offset].encode()))


def test_standards_analyze_reports_invalid_input_as_execution_issue(tmp_path: Path) -> None:
    report = api.Standards(tmp_path).analyze(["missing.py"])

    assert report.completion is Completion.FAILED
    assert report.conclusion is Conclusion.INCONCLUSIVE
    assert not report.diagnostics
    assert report.issues[0].kind == "invalid-input"
    assert report.exit_code == 2


def test_standards_analyze_never_reports_selected_typescript_as_clean(tmp_path: Path) -> None:
    (tmp_path / "app.ts").write_text("export const value = 1;\n", encoding="utf-8")

    report = api.Standards(tmp_path).analyze(["app.ts"])

    assert report.completion is Completion.PARTIAL
    assert report.conclusion is Conclusion.INCONCLUSIVE
    assert not report.issues
    assert report.coverage[0].source == "oxlint"
    assert report.coverage[0].file_count == 1
    assert report.exit_code == 2


def test_standards_analyze_never_reports_unsupported_explicit_file_as_clean(tmp_path: Path) -> None:
    (tmp_path / "notes.txt").write_text("not covered\n", encoding="utf-8")

    report = api.Standards(tmp_path).analyze(["notes.txt"])

    assert report.completion is Completion.PARTIAL
    assert report.conclusion is Conclusion.INCONCLUSIVE
    assert report.coverage[0].source == "sarj-standards"
    assert report.exit_code == 2


def test_external_analysis_never_reports_unsupported_explicit_file_as_clean(tmp_path: Path) -> None:
    (tmp_path / "notes.bin").write_bytes(b"not covered\n")

    report = api.Standards(tmp_path).analyze(["notes.bin"], external=True)

    assert report.completion is Completion.PARTIAL
    assert report.conclusion is Conclusion.INCONCLUSIVE
    assert report.coverage[0].source == "sarj-standards"
    assert report.exit_code == 2


def test_external_analysis_reports_explicitly_disabled_typescript_coverage(tmp_path: Path) -> None:
    (tmp_path / ".sarj-standards.toml").write_text(
        Manifest(api.__version__, (), ".", ".", hook_manager="none").render(),
        encoding="utf-8",
    )
    (tmp_path / "app.ts").write_text("export const value = 1;\n", encoding="utf-8")

    report = api.Standards(tmp_path).analyze(["app.ts"], external=True)

    assert report.completion is Completion.COMPLETE
    assert report.conclusion is Conclusion.PASSED
    assert report.coverage[0].source == "oxlint"
    assert report.coverage[0].disposition is CoverageDisposition.NOT_REQUESTED
    assert report.coverage[0].file_count == 1


def test_public_native_analysis_rejects_paths_outside_root(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    outside = tmp_path / "outside.py"
    outside.write_text("value = 1\n", encoding="utf-8")

    report = analyze_paths([str(outside)], root=root)

    assert report.completion is Completion.FAILED
    assert report.issues[0].kind == "invalid-input"
    assert str(tmp_path) not in report.issues[0].message


def test_standards_analyze_preserves_native_findings_when_typescript_is_uncovered(tmp_path: Path) -> None:
    (tmp_path / "service.py").write_text("logger.info('request', token=token)\n", encoding="utf-8")
    (tmp_path / "app.ts").write_text("export const value = 1;\n", encoding="utf-8")

    report = api.Standards(tmp_path).analyze(["service.py", "app.ts"])

    assert report.completion is Completion.PARTIAL
    assert any(item.code == "SARJ012" for item in report.diagnostics)
    assert report.coverage[0].source == "oxlint"
    assert report.exit_code == 2


def test_policy_analysis_applies_manifest_scope_and_baseline_while_raw_does_not(tmp_path: Path) -> None:
    selected = tmp_path / "selected"
    selected.mkdir()
    (selected / "service.py").write_text("logger.info('request', token=token)\n", encoding="utf-8")
    (tmp_path / "outside.py").write_text("logger.info('request', token=token)\n", encoding="utf-8")
    baseline = tmp_path / ".sarj-python-baseline.json"
    baseline.write_text('{"selected/service.py":{"SARJ012":1}}\n', encoding="utf-8")
    (tmp_path / ".sarj-standards.toml").write_text(
        f'version = "{api.__version__}"\nprofile = "standard"\nconfigs = []\n'
        '[dest]\npython = "."\ntypescript = "."\n'
        '[hooks]\nmanager = "none"\n'
        '[verify]\npaths = ["selected"]\n'
        f'[gradual]\npython_baseline = "{baseline.name}"\n',
        encoding="utf-8",
    )

    policy = api.Standards(tmp_path).analyze()
    raw = api.Standards(tmp_path).analyze(mode=api.AnalysisMode.RAW)

    assert not [item for item in policy.diagnostics if item.code == "SARJ012"]
    assert {item.location.path for item in raw.diagnostics if item.code == "SARJ012"} == {
        "outside.py",
        "selected/service.py",
    }


@pytest.mark.parametrize("profile", ["standard", "application"], ids=("legacy-standard", "legacy-application"))
def test_policy_analysis_includes_library_policy_for_both_legacy_profiles(tmp_path: Path, profile: Profile) -> None:
    (tmp_path / ".sarj-standards.toml").write_text(
        Manifest(
            api.__version__,
            (),
            ".",
            ".",
            profile=profile,
            hook_manager="none",
        ).render(),
        encoding="utf-8",
    )
    (tmp_path / "requirements.txt").write_text("requests==2\n", encoding="utf-8")

    policy = api.Standards(tmp_path).analyze()
    raw = api.Standards(tmp_path).analyze(mode=api.AnalysisMode.RAW)

    assert [item.code for item in policy.diagnostics if item.source == "sarj-library-policy"] == ["LIB004"]
    assert [item.code for item in raw.diagnostics if item.source == "sarj-library-policy"] == ["LIB004"]


def test_analysis_normalizes_public_string_enums_and_rejects_invalid_values(tmp_path: Path) -> None:
    (tmp_path / "service.py").write_text("VALUE: int = 1\n", encoding="utf-8")
    standards = api.Standards(tmp_path)

    enum_report = standards.analyze(["service.py"], mode=api.AnalysisMode.POLICY, trust=api.TrustMode.SAFE)
    string_report = standards.analyze(["service.py"], mode="policy", trust="safe")
    invalid = standards.analyze(["service.py"], mode="unknown")

    assert to_json(enum_report) == to_json(string_report)
    assert invalid.conclusion is Conclusion.INCONCLUSIVE
    assert invalid.issues[0].kind == "invalid-input"
    assert invalid.exit_code == 2


def test_analysis_renderers_are_independent_of_explicit_input_order(tmp_path: Path) -> None:
    for name in ("a.py", "b.py"):
        (tmp_path / name).write_text("import logging\n", encoding="utf-8")

    first = api.Standards(tmp_path).analyze(["b.py", "a.py"])
    second = api.Standards(tmp_path).analyze(["a.py", "b.py"])

    assert to_json(first) == to_json(second)
    assert to_sarif(first) == to_sarif(second)
    assert to_text(first) == to_text(second)
    assert to_github(first) == to_github(second)


def test_partial_execution_retains_findings_as_an_independent_conclusion(tmp_path: Path) -> None:
    diagnostic = Diagnostic("TEST008", "found", Severity.ERROR, "complete", Location("example.py"))
    issue = ExecutionIssue("failed", "crash", "boom")

    report = report_from_tools(
        tmp_path,
        (
            ToolReport("complete", Completion.COMPLETE, diagnostics=(diagnostic,)),
            ToolReport("failed", Completion.FAILED, issues=(issue,)),
        ),
    )

    assert report.completion is Completion.PARTIAL
    assert report.conclusion is Conclusion.FINDINGS
    assert len(report.diagnostics) == 1
    assert report.diagnostics[0].code == diagnostic.code
    assert report.diagnostics[0].fingerprint is not None
    assert report.exit_code == 2


@pytest.mark.parametrize(
    "raw",
    [
        b"from unittest.mock import Mock; value = Mock()\n",
        codecs.BOM_UTF8 + b"from unittest.mock import Mock; value = Mock()\n",
        b"# coding: utf-8-sig\nfrom unittest.mock import Mock; value = Mock()\n",
        "from unittest.mock import Mock\ndef test_café():\n    naïve = Mock()\n    naïve.send()\n".encode(),
        (
            "# coding: latin-1\nfrom unittest.mock import Mock\ndef test_café():\n    naïve = Mock()\n    naïve.send()\n"
        ).encode("latin-1"),
        ("# coding: latin-1\nfrom unittest.mock import Mock\ndef test_café():\n    naïve = Mock()\n    naïve.send()\n")
        .replace("\n", "\r\n")
        .encode("latin-1"),
    ],
    ids=("ascii", "bom-first-line", "utf8-sig-cookie-without-bom", "utf8-unicode", "latin1", "latin1-crlf"),
)
def test_python_encoding_normalization_preserves_real_token_offsets(tmp_path: Path, raw: bytes) -> None:
    target = tmp_path / "test_service.py"
    target.write_bytes(raw)

    report = analyze_paths([str(target)], root=tmp_path)

    finding = next(diagnostic for diagnostic in report.diagnostics if diagnostic.code == "SARJ040")
    position = finding.location.position
    assert position is not None
    assert position.byte_offset == raw.index(b"Mock()")
    node = next(node for node in ast.walk(ast.parse(raw)) if isinstance(node, ast.Call))
    with tokenize.open(target) as stream:
        prefix = stream.read().splitlines()[node.lineno - 1].encode("utf-8")[: node.col_offset].decode("utf-8")
    assert position.line == node.lineno - 1
    assert position.character == len(prefix.encode("utf-16-le")) // 2
    assert not report.issues


@pytest.mark.parametrize(
    "raw",
    [b"# coding: unknown-codec\nvalue = 1\n", codecs.BOM_UTF8 + b"# coding: latin-1\nvalue = 1\n", b"value = '\xff'\n"],
    ids=("unknown-cookie", "bom-conflict", "bad-utf8"),
)
def test_invalid_python_encoding_is_incomplete_analysis(tmp_path: Path, raw: bytes) -> None:
    target = tmp_path / "test_service.py"
    target.write_bytes(raw)

    report = analyze_paths([str(target)], root=tmp_path)

    assert report.completion is Completion.FAILED
    assert report.conclusion is Conclusion.INCONCLUSIVE
    assert report.exit_code == 2
    assert len(report.issues) == 1
    assert report.issues[0].kind == "analyzer-failure"


def test_sql_native_binding_preserves_selected_source_catalog_identity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sarj_sql_lint import __main__ as sql_engine  # ruff: ignore[import-outside-top-level] -- observe the selected real checker boundary without importing it for unrelated tests.

    target = tmp_path / "migrations" / "001_orders.sql"
    target.parent.mkdir()
    target.write_text("CREATE TABLE orders (id BIGINT PRIMARY KEY);\n", encoding="utf-8")
    catalog = SourceCatalog()
    catalog.capture(target)
    target.write_text("SELECT 1;\n", encoding="utf-8")
    analyze_sql = sql_engine.analyze

    def observed(
        rule_ids: Sequence[str], paths: list[Path], *, sources: SourceCatalog | None = None
    ) -> list[SqlDiagnostic]:
        assert rule_ids == ["idempotent-ddl"]
        assert paths == [target]
        assert sources is catalog
        return analyze_sql(rule_ids, paths, sources=sources)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- forward the actual public SQL checker while observing the typed integration boundary.
        sql_engine, "analyze", observed
    )

    report = analysis_module._native_report(  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- preserve selected IDs, source custody and real native output across the internal binding.
        "sarj-sql-lint",
        "sarj_sql_lint",
        (str(target),),
        tmp_path,
        sources=catalog,
        rule_ids=frozenset({"idempotent-ddl"}),
    )

    assert report is not None
    assert report.completion is Completion.COMPLETE
    assert not report.issues
    assert [item.rule_id for item in report.diagnostics] == ["idempotent-ddl"]


def test_iac_native_binding_preserves_selected_source_catalog_identity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sarj_iac_lint import __main__ as iac_engine  # ruff: ignore[import-outside-top-level] -- observe the selected real checker boundary without importing it for unrelated tests.

    target = tmp_path / "main.tf"
    target.write_text('resource "aws_db_instance" "main" { deletion_protection = false }\n', encoding="utf-8")
    catalog = SourceCatalog()
    catalog.capture(target)
    target.write_text('resource "aws_db_instance" "main" { deletion_protection = true }\n', encoding="utf-8")
    analyze_iac = iac_engine.analyze

    def observed(
        rule_ids: Sequence[str],
        paths: list[Path],
        *,
        sources: SourceCatalog | None = None,
        guard_contracts: GuardContracts | None = None,
        module_summaries: bool = False,
        rule_filter: Callable[[Path, str, str], bool] | None = None,
    ) -> list[IacDiagnostic]:
        assert rule_ids == ["require-deletion-protection"]
        assert paths == [target]
        assert sources is catalog
        assert guard_contracts is None
        assert module_summaries is False
        return analyze_iac(
            rule_ids,
            paths,
            sources=sources,
            guard_contracts=guard_contracts,
            module_summaries=module_summaries,
            rule_filter=rule_filter,
        )

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- forward the actual public IaC checker while observing the typed integration boundary.
        iac_engine, "analyze", observed
    )

    report = analysis_module._native_report(  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- preserve selected IDs, source custody and real native output across the internal binding.
        "sarj-iac-lint",
        "sarj_iac_lint",
        (str(target),),
        tmp_path,
        sources=catalog,
        rule_ids=frozenset({"require-deletion-protection"}),
    )

    assert report is not None
    assert report.completion is Completion.COMPLETE
    assert not report.issues
    assert [item.rule_id for item in report.diagnostics] == ["require-deletion-protection"]


@pytest.mark.parametrize(("files", "selected"), [((), None), (("unread.sql",), frozenset[str]())])
def test_empty_native_work_does_not_load_a_binding(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    files: tuple[str, ...],
    selected: frozenset[str] | None,
) -> None:
    def unexpected(_package: str) -> None:
        pytest.fail("empty native work must not load an analyzer")

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- observe the empty-work boundary without replacing analyzer behavior.
        analysis_module, "_load_native", unexpected
    )

    assert (
        analysis_module._native_report(  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- empty paths or explicit empty selection must skip the internal loader.
            "sarj-sql-lint", "sarj_sql_lint", files, tmp_path, sources=SourceCatalog(), rule_ids=selected
        )
        is None
    )


def test_unknown_native_rule_remains_a_failed_analyzer_report(tmp_path: Path) -> None:
    target = tmp_path / "example.sql"
    target.write_text("SELECT 1;\n", encoding="utf-8")

    report = analysis_module._native_report(  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- an unknown selected ID must stay a failed report rather than silently selecting defaults.
        "sarj-sql-lint",
        "sarj_sql_lint",
        (str(target),),
        tmp_path,
        sources=SourceCatalog(),
        rule_ids=frozenset({"unknown-native-rule"}),
    )

    assert report is not None
    assert report.completion is Completion.FAILED
    assert len(report.issues) == 1
    assert report.issues[0].kind == "analyzer-failure"
    assert "unknown sarj_sql_lint rule(s): unknown-native-rule" in report.issues[0].message


def test_python_non_roundtripping_encoding_keeps_finding_without_invented_offset(tmp_path: Path) -> None:
    raw = b"# coding: utf-7\nfrom unittest.mock import Mock\n+AHY-alue = Mock()\n"
    target = tmp_path / "test_service.py"
    target.write_bytes(raw)
    assert any(isinstance(node, ast.Call) for node in ast.walk(ast.parse(raw)))

    report = analyze_paths([str(target)], root=tmp_path)

    finding = next(diagnostic for diagnostic in report.diagnostics if diagnostic.code == "SARJ040")
    assert finding.location.path == target.name
    assert finding.location.position is None
    assert not report.issues


@pytest.mark.parametrize(("typescript", "expected"), [(False, []), (True, ["oxlint"])])
def test_typescript_can_be_left_to_repository_ci_while_react_doctor_still_runs(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, *, typescript: bool, expected: list[str]
) -> None:
    source = tmp_path / "app.ts"
    source.write_text("export const value = 1;\n", encoding="utf-8")
    selected: list[str] = []
    react_doctor: list[bool] = []

    def select_commands(
        _root: Path, _paths: Iterable[str], **_kwargs: Unpack[OxlintSelectionOptions]
    ) -> oxlint.OxlintSelection:
        selected.append("oxlint")
        return oxlint.OxlintSelection((), 0)

    def select_react_doctor(
        _root: Path, *, enabled: bool, has_typescript: bool, capabilities: frozenset[str] | None
    ) -> None:
        react_doctor.append(enabled and has_typescript and capabilities is None)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- intercepts Oxlint project selection
        oxlint, "select_oxlint_commands", select_commands
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- observes React Doctor selection
        external_module, "_selected_react_doctor_projects", select_react_doctor
    )

    external_module.analyze_external(
        [str(source)], root=tmp_path, trust=TrustMode.TRUSTED, include_react_doctor=True, typescript=typescript
    )

    assert selected == expected
    assert react_doctor == [True]


@pytest.mark.parametrize(
    ("source", "diagnostic_type"), [("sarj-sql-lint", SqlDiagnostic), ("sarj-iac-lint", IacDiagnostic)]
)
def test_common_native_projection_accepts_real_codepoint_diagnostic_records(
    tmp_path: Path, source: str, diagnostic_type: type[SqlDiagnostic | IacDiagnostic]
) -> None:
    path = tmp_path / "source.txt"
    path.write_text("é\n", encoding="utf-8")
    native = diagnostic_type(path, 1, 2, "fixture", "A native finding")

    diagnostic = normalize_native(native, source=source, root=tmp_path, metadata={}, documents={})

    assert diagnostic.location == Location("source.txt", position=Position(0, 1, 2))
    assert diagnostic.code == "fixture"
    assert diagnostic.source == source


def test_python_projection_rejects_diagnostic_without_required_column_encoding(tmp_path: Path) -> None:
    path = tmp_path / "source.py"
    path.write_text("value = 1\n", encoding="utf-8")
    native = SqlDiagnostic(path, 1, 1, "fixture", "A malformed Python finding")

    with pytest.raises(TypeError, match="does not declare its column encoding"):
        normalize_native(native, source="sarj-python-lint", root=tmp_path, metadata={}, documents={})
