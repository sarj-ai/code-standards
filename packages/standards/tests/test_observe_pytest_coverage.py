from __future__ import annotations

from contextlib import closing
import sqlite3
import subprocess
from typing import TYPE_CHECKING

import pytest

from sarj_standards.cli.main import main


if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture
def coverage_fixture(tmp_path: Path) -> Path:
    (tmp_path / "service.py").write_text("def deliver():\n    return 42\n", encoding="utf-8")
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_delivery.py").write_text("from service import deliver\n", encoding="utf-8")
    data = tmp_path / ".coverage #1"
    with closing(sqlite3.connect(data)) as db, db:
        db.executescript("""
            CREATE TABLE coverage_schema (version integer);
            INSERT INTO coverage_schema VALUES (7);
            CREATE TABLE meta (key text, value text);
            INSERT INTO meta VALUES ('has_arcs', '1');
            CREATE TABLE file (id integer primary key, path text COLLATE NOCASE);
            INSERT INTO file VALUES (1, 'service.py'), (2, 'other.py'), (3, 'encoded.py'), (4, 'encoded_cr.py');
            INSERT INTO file VALUES (5, 'encoded.pyw'), (6, 'streamed.py'), (7, 'setup_only.py'), (8, 'documented.py');
            CREATE TABLE context (id integer primary key, context text);
            INSERT INTO context VALUES
                (1, 'tests/test_delivery.py::test_original[normal]|run'),
                (2, 'tests/test_delivery.py::test_witness[normal]|run'),
                (3, 'tests/test_delivery.py::test_witness[other]|run'),
                (4, 'tests/test_delivery.py::test_branch[normal]|run'),
                (5, 'tests/test_delivery.py::test_fixture_only[normal]|setup'),
                (6, 'tests/test_delivery.py::test_other_phase[normal]|setup'),
                (7, 'tests/test_delivery.py::test_other_phase[normal]|run'),
                (8, 'tests/test_delivery.py::test_other_param[unique]|run'),
                (9, ''),
                (10, 'tests/test_delivery.py::test_original[normal]|setup'),
                (11, 'tests/test_delivery.py::test_witness[normal]|setup'),
                (12, 'tests/test_delivery.py::test_delivery.test_first[equal::a-b]|run'),
                (13, 'tests/test_delivery.py::test_second[equal::a-b]|run'),
                (15, 'tests/test_other.py::test_elsewhere|run'),
                (16, 'documented.py::documented.__test__.first|run'),
                (17, 'documented.py::documented.__test__.second|run');
            CREATE TABLE arc (file_id integer, context_id integer, fromno integer, tono integer,
                FOREIGN KEY (file_id) REFERENCES file (id), FOREIGN KEY (context_id) REFERENCES context (id));
            CREATE UNIQUE INDEX file_path_key ON file (path);
            CREATE UNIQUE INDEX context_label_key ON context (context);
            CREATE UNIQUE INDEX arc_endpoints_key ON arc (file_id, context_id, fromno, tono);
            INSERT INTO arc VALUES
                (1, 1, -1, 2), (1, 2, -1, 2), (1, 2, 2, -1), (1, 3, -1, 2),
                (1, 4, 2, 1), (1, 5, -1, 2), (1, 6, 2, -1), (1, 7, -1, 2),
                (1, 8, -1, 2), (1, 9, 1, -1), (1, 10, 0, 2), (1, 11, 0, 2), (1, 12, 2, 1), (1, 13, 2, 1),
                (2, 15, -1, 2), (3, 1, -2, 3), (3, 2, -2, 3), (4, 1, -5, 6), (4, 2, -5, 6),
                (5, 1, -2, 3), (5, 2, -2, 3), (6, 1, -9, 10), (6, 2, -9, 10),
                (7, 10, -1, 2), (7, 11, -1, 2), (8, 16, -1, 2), (8, 17, -1, 2);
            """)
    return data


def _observe(
    data: Path, *options: str, test_path: str | None = "tests/test_delivery.py", source: str = "service.py"
) -> int:
    return main(
        [
            "--root",
            str(data.parent),
            "observe",
            "--test-value",
            "--pytest-coverage",
            str(data),
            "--coverage-source",
            source,
            "--pytest-root",
            ".",
            *options,
            *([test_path] if test_path is not None else []),
        ]
    )


def test_observe_reports_contained_arcs_for_matching_cases(
    coverage_fixture: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(coverage_fixture.parent)
    before = coverage_fixture.read_bytes()
    assert _observe(coverage_fixture) == 0
    report = capsys.readouterr().out
    assert report.count("pytest-coverage-overlap") == 2
    assert "'test_original[normal]' has all 2 recorded phase-tagged arcs" in report
    assert "also covered by 'test_witness[normal]'" in report
    assert (
        "'test_delivery.test_first[equal::a-b]' and 'test_second[equal::a-b]' share all 1 recorded phase-tagged arcs"
        in report
    )
    assert coverage_fixture.read_bytes() == before


def test_observe_keeps_the_static_report_for_fixture_only_source_coverage(
    coverage_fixture: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(coverage_fixture.parent)
    source = coverage_fixture.with_name("setup_only.py")
    source.write_text("def ready():\n    return True\n", encoding="utf-8")
    assert _observe(coverage_fixture, source=source.name) == 0
    assert "pytest-coverage-overlap" not in capsys.readouterr().out


def test_observe_includes_doctests_in_an_explicit_python_module(
    coverage_fixture: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(coverage_fixture.parent)
    coverage_fixture.with_name("documented.py").write_text("def deliver():\n    return 42\n", encoding="utf-8")
    assert _observe(coverage_fixture, test_path="documented.py", source="documented.py") == 0
    report = capsys.readouterr().out
    assert report.count("pytest-coverage-overlap") == 1
    assert "'documented.__test__.first' and 'documented.__test__.second'" in report


def test_observe_keeps_internal_symlink_node_paths_from_a_selected_directory(
    coverage_fixture: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = coverage_fixture.parent
    monkeypatch.chdir(root)
    collected = root / "tests/test_delivery.py"
    target = collected.rename(collected.with_name("delivery_cases.py"))
    collected.symlink_to(target.name)
    assert _observe(coverage_fixture, test_path="tests") == 0
    report = capsys.readouterr().out
    assert report.count("pytest-coverage-overlap") == 2
    assert "tests/test_delivery.py" in report


@pytest.mark.parametrize(
    ("name", "contents"),
    [
        ("encoded.py", b"# coding: unicode_escape\ndef deliver():\\u000a    return 42\n"),
        ("encoded.pyw", b"# coding: utf-8\ndef deliver():\n    return 42\n"),
        ("encoded_cr.py", b"\r# coding: unicode_escape\r# pad\\u000a# extra\rdef deliver():\r    return 42\r"),
        (
            "encoded_cr.py",
            b"\r# coding: unicode_escape\r# pad\\u000a# extra\rdef deliver():\r    return 42\rREADY = True\r# tail \\",
        ),
    ],
)
def test_observe_counts_decoded_python_source_lines(
    coverage_fixture: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    name: str,
    contents: bytes,
) -> None:
    monkeypatch.chdir(coverage_fixture.parent)
    source = coverage_fixture.with_name(name)
    source.write_bytes(contents)
    assert _observe(coverage_fixture, source=source.name) == 0
    assert "'test_original[normal]' and 'test_witness[normal]' share all 1 recorded phase-tagged arcs" in (
        capsys.readouterr().out
    )


@pytest.mark.parametrize(
    "contents",
    [
        b"# coding: invalid-encoding\n",
        b"# coding: base64_codec\n",
        b"\xef\xbb\xbf# coding: punycode\n",
        b"\r# coding: invalid-encoding\rdef deliver():\r    return 42\r",
    ],
)
def test_observe_reports_an_invalid_source_encoding(
    coverage_fixture: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], contents: bytes
) -> None:
    monkeypatch.chdir(coverage_fixture.parent)
    coverage_fixture.with_name("service.py").write_bytes(contents)
    assert _observe(coverage_fixture) == 2
    assert "cannot parse selected Python coverage source" in capsys.readouterr().err


@pytest.mark.parametrize("chunk_size", [8192, 16_384])
def test_observe_checks_arcs_against_the_exact_text_from_an_alternate_loader(
    coverage_fixture: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], chunk_size: int
) -> None:
    monkeypatch.chdir(coverage_fixture.parent)
    source = coverage_fixture.with_name("streamed.py")
    prefix = ('# coding: punycode\n"""\r\x80\n\r\x80\n\r\x80\n' + " " * (chunk_size - 33)).encode("punycode")
    source.write_bytes(prefix + '"""\ndef deliver():\n    return 42\n'.encode("punycode"))
    with source.open(encoding="punycode") as stream:
        compiled_text = stream.read(chunk_size) + stream.read()
    lines = compiled_text.splitlines(keepends=True)
    assert lines[9].strip() == "return 42"
    snapshot = source.with_suffix(".txt")
    snapshot.write_text("".join(lines[:9]), encoding="utf-8")
    assert _observe(coverage_fixture, "--coverage-source-text", snapshot.name, source=source.name) == 2
    assert "outside the selected source's lines" in capsys.readouterr().err
    snapshot.write_text(compiled_text, encoding="utf-8")
    assert _observe(coverage_fixture, "--coverage-source-text", snapshot.name, source=source.name) == 0
    assert "'test_original[normal]' and 'test_witness[normal]' share all 1 recorded phase-tagged arcs" in (
        capsys.readouterr().out
    )


def test_observe_rejects_a_non_utf8_source_snapshot(coverage_fixture: Path, capsys: pytest.CaptureFixture[str]) -> None:
    snapshot = coverage_fixture.with_name("snapshot.txt")
    snapshot.write_bytes(b"\xff")
    assert _observe(coverage_fixture, "--coverage-source-text", str(snapshot)) == 2
    assert "cannot decode --coverage-source-text as UTF-8" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("invalid_data", "message"),
    [
        ("UPDATE coverage_schema SET version = 255", "unsupported coverage.py database schema"),
        ("UPDATE meta SET value = '0'", "must record branch arcs"),
        ("DELETE FROM arc WHERE context_id != 9; DELETE FROM context WHERE id != 9;", "must record test contexts"),
        (
            "UPDATE context SET context = 'tests/test_delivery.py::TestClass::[broken]|run' WHERE id = 6",
            "invalid pytest coverage node ID",
        ),
        (
            "UPDATE context SET context = 'tests/test_delivery.py::test_key[payload.py::test_key[x]]|run' WHERE id = 6",
            "ambiguous pytest coverage node ID",
        ),
        (
            "UPDATE context SET context = 'tests/test_delivery.py::test_a[x]/test_probe.py::test_target]|run' WHERE id = 6",
            "ambiguous pytest coverage node ID",
        ),
        (
            "UPDATE context SET context = 'tests/test_delivery.py::test_other_phase[normal]|other' WHERE id = 6",
            "invalid pytest coverage phase",
        ),
        ("UPDATE file SET path = 'different_service.py' WHERE id = 1", "must match one measured path"),
        ("UPDATE file SET path = 'Service.py' WHERE id = 1", "must match one measured path"),
        ("UPDATE file SET path = './service.py' WHERE id = 2", "noncanonical measured file path"),
        ("UPDATE arc SET context_id = 77 WHERE context_id = 6", "arcs with missing file or context"),
        ("UPDATE arc SET file_id = 77 WHERE context_id = 6", "arcs with missing file or context"),
        ("UPDATE arc SET context_id = NULL WHERE context_id = 6", "arcs with missing file or context"),
        ("UPDATE arc SET fromno = NULL WHERE file_id = 2", "invalid pytest coverage arc values"),
        ("DROP INDEX arc_endpoints_key; INSERT INTO arc VALUES (1, 1, -1, 2);", "missing the unique key for arc"),
        (
            "DROP INDEX file_path_key; UPDATE file SET path = 'service.py' WHERE id = 2;",
            "missing the unique key for file",
        ),
        (
            "DROP INDEX context_label_key; UPDATE context SET context = (SELECT context FROM context WHERE id = 1) WHERE id = 2;",
            "missing the unique key for context",
        ),
        ("UPDATE arc SET fromno = 3, tono = 4 WHERE context_id = 1", "outside the selected source's lines"),
        ("UPDATE arc SET fromno = -3 WHERE context_id = 1", "outside the selected source's lines"),
        ("DELETE FROM arc WHERE fromno > 0; UPDATE arc SET fromno = -1, tono = 0;", "no pytest run arcs"),
        ("UPDATE context SET context = 'ci|' || context WHERE id = 15", "needs single test contexts"),
        (
            "UPDATE context SET context = 'tests/bad' || char(0) || '.py::test_example|run' WHERE id = 15",
            "invalid pytest coverage node ID",
        ),
        (
            "UPDATE context SET context = 'tests/test_delivery.py::test_original[one|two]|run' WHERE id = 1",
            "needs single test contexts",
        ),
    ],
    ids=[
        "unknown-schema",
        "no-branches",
        "no-contexts",
        "malformed-node",
        "ambiguous-node",
        "path-disguised-as-parameter",
        "unknown-phase",
        "wrong-source",
        "case-variant-source",
        "noncanonical-source-alias",
        "missing-context",
        "missing-file",
        "null-context",
        "null-endpoint-in-other-source",
        "duplicate-arc",
        "duplicate-file-path",
        "duplicate-context-label",
        "arc-past-end-of-source",
        "entry-sentinel-past-end-of-source",
        "no-executed-line",
        "static-context-in-other-source",
        "nul-in-path-in-other-source",
        "pipe-in-node-id",
    ],
)
def test_observe_surfaces_unusable_coverage_data(
    coverage_fixture: Path,
    invalid_data: str,
    message: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.chdir(coverage_fixture.parent)
    with closing(sqlite3.connect(coverage_fixture)) as db, db:
        db.executescript(invalid_data)
    assert _observe(coverage_fixture) == 2
    assert message in capsys.readouterr().err


@pytest.mark.parametrize("use_snapshot", [False, True], ids=["artifact", "source-snapshot"])
def test_observe_preserves_its_inputs_when_output_overlaps(
    coverage_fixture: Path, capsys: pytest.CaptureFixture[str], *, use_snapshot: bool
) -> None:
    data = coverage_fixture.rename(coverage_fixture.with_suffix(".json"))
    snapshot = data.with_name("source-snapshot.json")
    snapshot.write_text("def deliver():\n    return 42\n", encoding="utf-8")
    destination = snapshot if use_snapshot else data
    before = destination.read_bytes()
    assert (
        _observe(data, "--coverage-source-text", str(snapshot), "--format", "json", "--output", destination.name) == 2
    )
    assert "--output must differ from the pytest coverage input" in capsys.readouterr().err
    assert destination.read_bytes() == before


def test_observe_preserves_coverage_when_output_names_the_same_file(
    coverage_fixture: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    report = coverage_fixture.with_name("report.json")
    report.hardlink_to(coverage_fixture)
    before = report.read_bytes()
    assert _observe(coverage_fixture, "--format", "json", "--output", report.name) == 2
    assert "--output must differ from the pytest coverage input" in capsys.readouterr().err
    assert report.read_bytes() == before


@pytest.fixture
def unchanged_observation_base(coverage_fixture: Path) -> str:
    root = coverage_fixture.parent
    subprocess.run(("git", "init", "--quiet", "--template="), cwd=root, check=True, capture_output=True, timeout=30)
    subprocess.run(
        (
            "git",
            "-c",
            "user.name=Coverage Fixture",
            "-c",
            "user.email=test@example.invalid",
            "commit",
            "--allow-empty",
            "-qm",
            "base",
        ),
        cwd=root,
        check=True,
        capture_output=True,
        timeout=30,
    )
    return "HEAD"


def test_observe_returns_an_empty_report_with_valid_coverage_and_no_selected_tests(
    coverage_fixture: Path,
    unchanged_observation_base: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.chdir(coverage_fixture.parent)
    assert _observe(coverage_fixture, "--base", unchanged_observation_base, test_path=None) == 0
    assert "pytest-coverage-overlap" not in capsys.readouterr().out


@pytest.mark.parametrize("name", ["service.py", "encoded.pyw"])
def test_observe_requires_execution_in_the_requested_scope(
    coverage_fixture: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], name: str
) -> None:
    monkeypatch.chdir(coverage_fixture.parent)
    coverage_fixture.with_name(name).write_text("\ndef deliver():\n    return 42\n", encoding="utf-8")
    assert _observe(coverage_fixture, test_path=name, source=name) == 2
    assert "no pytest run arcs" in capsys.readouterr().err


def test_observe_validates_coverage_input_with_no_selected_tests(
    coverage_fixture: Path, unchanged_observation_base: str, capsys: pytest.CaptureFixture[str]
) -> None:
    missing_data = coverage_fixture.with_name("missing.coverage")
    assert _observe(missing_data, "--base", unchanged_observation_base, test_path=None) == 2
    assert "could not read pytest coverage data" in capsys.readouterr().err
    assert not missing_data.exists()


def test_observe_uses_the_reported_pytest_root_for_test_paths(
    coverage_fixture: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = coverage_fixture.parent
    workdir = root / "sub"
    nested = workdir / "tests/test_delivery.py"
    nested.parent.mkdir(parents=True)
    nested.write_text("from service import deliver\n", encoding="utf-8")
    (root / "service.py").rename(workdir / "service.py")
    monkeypatch.chdir(workdir)
    assert _observe(coverage_fixture, test_path="sub/tests/test_delivery.py", source="sub/service.py") == 2
    assert "no pytest run arcs" in capsys.readouterr().err


def test_observe_diagnoses_missing_execution_for_paths_outside_the_node_root(
    coverage_fixture: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = coverage_fixture.parent
    node_root = root / "pkg"
    node_root.mkdir()
    (root / "tests").rename(node_root / "tests")
    monkeypatch.chdir(root)
    assert _observe(coverage_fixture, "--pytest-root", node_root.name, test_path="service.py") == 2
    assert "no pytest run arcs" in capsys.readouterr().err
