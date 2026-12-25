from __future__ import annotations

from datetime import UTC, datetime
import json
import subprocess
from typing import TYPE_CHECKING, Literal

import pytest
from repo_standards.core.engine import baseline_from_report
from repo_standards.core.models import (
    ComponentId,
    CurrentRatchetEntry,
    Diagnostic as RepositoryDiagnostic,
    FindingsReport,
    Mode,
    PassedReport,
    PolicyId,
    RatchetClassification,
    RatchetComparison,
    RelatedLocation as RepositoryRelatedLocation,
    Remediation,
    RepositoryId,
    RuleId,
    SourceLocation,
)
from repo_standards.core.render import baseline_dict
from repo_standards.policy_sarj import SarjPolicy
from repo_standards.repository import RepositoryAnalysisRequest, analyze_repository

from sarj_standards import api
from sarj_standards.cli.main import main
from sarj_standards.libs.adoption import doctor, manifest as adoption_manifest, scaffold, service, upgrade
from sarj_standards.libs.diagnostics import baseline as diagnostic_baseline
from sarj_standards.libs.json_boundary import parse_json
from sarj_standards.libs.linting import repo_standards, repository_process


if TYPE_CHECKING:
    from pathlib import Path


_MAKEFILE_GROWTH_RULE = "repository/artifacts/makefile-growth"
_MIGRATION_CONSOLIDATION_RULE = "repository/artifacts/migration-consolidation"
_COMPARISON_RULES = (
    _MAKEFILE_GROWTH_RULE,
    _MIGRATION_CONSOLIDATION_RULE,
    "repository/documentation/generated-sources",
    "repository/documentation/local-links",
    "repository/documentation/markdown-word-growth",
)


def _makefile_severity() -> str:
    return next(
        rule.default_severity
        for rule in SarjPolicy.rules()
        if str(rule.rule_id) == "repository/artifacts/makefile-growth"
    )


def _commit(repository: Path) -> None:
    subprocess.run(("git", "add", "."), cwd=repository, check=True)
    subprocess.run(
        (
            "git",
            "-c",
            "user.name=Standards Test",
            "-c",
            "user.email=standards-test@example.invalid",
            "commit",
            "--quiet",
            "-m",
            "test: initialize fixture",
        ),
        cwd=repository,
        check=True,
    )


def _adopt(repository: Path) -> Path:
    (repository / ".sarj-standards.toml").write_text(
        f'schema = 4\nbundle = "{api.__version__}"\n[hooks]\nmanager = "none"\n',
        encoding="utf-8",
    )
    manifest = repository / ".repo-standards" / "repository.toml"
    manifest.parent.mkdir()
    manifest.write_text(
        'repository_id = "fixture"\ncomponents = []\n',
        encoding="utf-8",
    )
    return manifest


def test_policy_analysis_composes_repo_standards_in_process(tmp_path: Path) -> None:
    _adopt(tmp_path)
    subprocess.run(("git", "init", "--quiet"), cwd=tmp_path, check=True)
    _commit(tmp_path)

    report = api.Standards(tmp_path).analyze(())

    assert report.exit_code == 0
    assert [tool.name for tool in report.tools].count("repo-standards") == 1


def test_staged_policy_analysis_reads_repo_manifest_from_index(tmp_path: Path) -> None:
    manifest = _adopt(tmp_path)
    subprocess.run(("git", "init", "--quiet"), cwd=tmp_path, check=True)
    _commit(tmp_path)
    manifest.write_text("not valid TOML\n", encoding="utf-8")

    report = api.Standards(tmp_path).analyze((), staged=True)

    assert report.exit_code == 0
    assert not report.issues


def test_image_only_staged_commit_requires_a_staged_asset_declaration(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    manifest = _adopt(tmp_path)
    rule = "repository/artifacts/undeclared-images"
    manifest.write_text(
        f'repository_id = "fixture"\ncomponents = []\nenabled_rules = ["{rule}"]\n',
        encoding="utf-8",
    )
    (tmp_path / ".sarj-standards.toml").write_text(
        f'schema = 4\nbundle = "{api.__version__}"\n[capabilities]\ndisable = {json.dumps([name for name in adoption_manifest.ALL_CAPABILITIES if name != "taplo"])}\n[hooks]\nmanager = "none"\n',
        encoding="utf-8",
    )
    assert main(["--root", str(tmp_path), "setup", "--no-install"]) == 0
    subprocess.run(("git", "init", "--quiet"), cwd=tmp_path, check=True)
    _commit(tmp_path)
    arguments = ["--root", str(tmp_path), "check", "--staged"]
    assert main(arguments) == 0
    capsys.readouterr()
    (tmp_path / "frame.PNG").write_bytes(b"\x89PNG\r\n\x1a\n")
    subprocess.run(("git", "add", "frame.PNG"), cwd=tmp_path, check=True)

    assert main(arguments) == 1
    assert rule in capsys.readouterr().out

    with manifest.open("a", encoding="utf-8") as stream:
        stream.write(
            '\n[[images.artifacts]]\npath = "frame.PNG"\nkind = "fixture"\nreason = "Decoder regression input."\n'
        )
    assert main(arguments) == 1
    assert rule in capsys.readouterr().out

    subprocess.run(("git", "add", str(manifest)), cwd=tmp_path, check=True)
    assert main(arguments) == 0


def test_invalid_committed_repo_manifest_is_an_execution_issue(tmp_path: Path) -> None:
    manifest = _adopt(tmp_path)
    manifest.write_text("not valid TOML\n", encoding="utf-8")
    subprocess.run(("git", "init", "--quiet"), cwd=tmp_path, check=True)
    _commit(tmp_path)

    report = api.Standards(tmp_path).analyze(())

    assert report.exit_code == 2
    assert report.issues[0].source == "repo-standards"


def test_staged_manifest_deletion_cannot_be_hidden_by_worktree_recreation(tmp_path: Path) -> None:
    manifest = _adopt(tmp_path)
    subprocess.run(("git", "init", "--quiet"), cwd=tmp_path, check=True)
    _commit(tmp_path)
    subprocess.run(("git", "rm", str(manifest)), cwd=tmp_path, check=True, capture_output=True)
    manifest.parent.mkdir(exist_ok=True)
    manifest.write_text(
        'repository_id = "unstaged"\ncomponents = []\n',
        encoding="utf-8",
    )

    report = api.Standards(tmp_path).analyze((), staged=True)

    assert report.exit_code == 2
    assert report.issues[0].kind == "analysis.manifest-absent"


def test_staged_manifest_addition_survives_worktree_deletion_on_first_commit(tmp_path: Path) -> None:
    manifest = _adopt(tmp_path)
    subprocess.run(("git", "init", "--quiet"), cwd=tmp_path, check=True)
    subprocess.run(("git", "add", "."), cwd=tmp_path, check=True)
    manifest.unlink()

    report = api.Standards(tmp_path).analyze((), staged=True)

    assert report.exit_code == 0
    assert [tool.name for tool in report.tools].count("repo-standards") == 1


def test_committed_policy_waits_for_the_first_commit(tmp_path: Path) -> None:
    _adopt(tmp_path)
    subprocess.run(("git", "init", "--quiet"), cwd=tmp_path, check=True)

    report = api.Standards(tmp_path).analyze(())

    assert report.exit_code == 0
    assert not [tool for tool in report.tools if tool.name == "repo-standards"]


def test_committed_manifest_deletion_fails_closed(tmp_path: Path) -> None:
    manifest = _adopt(tmp_path)
    subprocess.run(("git", "init", "--quiet"), cwd=tmp_path, check=True)
    _commit(tmp_path)
    manifest.unlink()
    _commit(tmp_path)

    report = api.Standards(tmp_path).analyze(())

    assert report.exit_code == 2
    assert report.issues[0].kind == "analysis.manifest-absent"


def test_repository_adapter_failures_become_execution_issues(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _adopt(tmp_path)

    def fail(
        _root: Path,
        *,
        staged: bool,  # ruff: ignore[unused-function-parameter] -- adapter callback fixes this keyword.
    ) -> None:
        message = "incompatible dependency contract"
        raise TypeError(message)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- repository adapter interception is the behavior under test.
        repo_standards, "analyze", fail
    )
    subprocess.run(("git", "init", "--quiet"), cwd=tmp_path, check=True)
    _commit(tmp_path)

    report = api.Standards(tmp_path).analyze(())

    assert report.exit_code == 2
    assert report.issues[0].kind == "integration-failure"


@pytest.mark.parametrize(
    ("rule_id", "baselineable", "expected_severity", "baselined_count"),
    [
        ("repository.test", True, "info", 1),
        (_MAKEFILE_GROWTH_RULE, True, "error", 0),
        ("repository.test-uncappable", False, "error", 0),
    ],
)
def test_repository_diagnostic_preserves_ranges_and_related_locations(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    rule_id: str,
    *,
    baselineable: bool,
    expected_severity: str,
    baselined_count: int,
) -> None:
    diagnostic = RepositoryDiagnostic(
        rule_id=RuleId(rule_id),
        rule_version=1,
        severity="error",
        evidence_level="verified",
        component_id=ComponentId("repository"),
        subject_kind="file",
        observed="old",
        expected="new",
        message="replace the value",
        path="config.toml",
        manifest_anchor="rules.test",
        remediation=Remediation("Update it.", ("Edit it.",), ("Check it.",)),
        location=SourceLocation("config.toml", 2, 3, 2, 8, "/value"),
        related_locations=(RepositoryRelatedLocation(SourceLocation("other.toml", 4, 2), "declared here"),),
        fingerprint="a" * 64,
        baselineable=baselineable,
    )
    report = FindingsReport(
        mode=Mode.RATCHET,
        repository_id=RepositoryId("fixture"),
        policy_id=PolicyId("sarj"),
        policy_version=1,
        scope_digest="0" * 64,
        summary={"diagnostics": 1, "errors": 1, "warnings": 0},
        diagnostics=(diagnostic,),
        ratchet=RatchetComparison(
            (CurrentRatchetEntry(diagnostic.fingerprint, RatchetClassification.KNOWN, diagnostic),)
        ),
    )

    def analyze_repository(_request: RepositoryAnalysisRequest) -> FindingsReport:
        return report

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- repository adapter interception is the behavior under test.
        repo_standards, "analyze_repository", analyze_repository
    )
    _adopt(tmp_path)
    baseline = tmp_path / ".repo-standards" / "baseline.json"
    baseline.write_text("{}\n", encoding="utf-8")
    subprocess.run(("git", "init", "--quiet"), cwd=tmp_path, check=True)
    _commit(tmp_path)

    converted_report = repo_standards.analyze(tmp_path, staged=False)

    assert converted_report is not None
    converted = converted_report.diagnostics[0]

    assert converted.location.region is not None
    assert converted.location.region.start.line == 1
    assert converted.location.region.start.character == 2
    assert converted.location.region.end.character == 7
    assert converted.related[0].location.position is not None
    assert converted.related[0].location.position.line == 3
    assert converted.severity.value == expected_severity
    assert converted_report.baselined_count == baselined_count
    assert ("ratchet: known" in converted.notes) == bool(baselined_count)
    assert "manifest pointer: /value" in converted.notes
    assert diagnostic_baseline.is_baselineable(converted) == bool(baselined_count)
    captured = parse_json(diagnostic_baseline.render((converted,)))
    assert isinstance(captured, dict)
    assert bool(captured["diagnostics"]) == bool(baselined_count)


def test_ratchet_baseline_is_selected_from_the_exact_git_tree(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    requests: list[RepositoryAnalysisRequest] = []

    def analyze_repository(request: RepositoryAnalysisRequest) -> PassedReport:
        requests.append(request)
        return PassedReport(
            mode=request.mode,
            repository_id=RepositoryId("fixture"),
            policy_id=PolicyId("sarj"),
            policy_version=1,
            scope_digest="0" * 64,
            summary={"diagnostics": 0, "errors": 0, "warnings": 0},
            ratchet=RatchetComparison(()) if request.mode is Mode.RATCHET else None,
        )

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- repository adapter interception is the behavior under test.
        repo_standards, "analyze_repository", analyze_repository
    )
    _adopt(tmp_path)
    baseline = tmp_path / ".repo-standards" / "baseline.json"
    baseline.write_text("{}\n", encoding="utf-8")
    subprocess.run(("git", "init", "--quiet"), cwd=tmp_path, check=True)
    _commit(tmp_path)
    baseline.unlink()

    repo_standards.analyze(tmp_path, staged=False)
    subprocess.run(("git", "rm", str(baseline)), cwd=tmp_path, check=True, capture_output=True)
    baseline.write_text("{}\n", encoding="utf-8")
    repo_standards.analyze(tmp_path, staged=True)

    assert requests[0].mode is Mode.RATCHET
    assert requests[0].baseline_path == ".repo-standards/baseline.json"
    assert requests[1].mode is Mode.STRICT
    assert requests[1].baseline_path is None


@pytest.fixture
def repository_requests(monkeypatch: pytest.MonkeyPatch) -> list[RepositoryAnalysisRequest]:
    requests: list[RepositoryAnalysisRequest] = []

    def analyze_repository(request: RepositoryAnalysisRequest) -> PassedReport:
        requests.append(request)
        return PassedReport(
            mode=request.mode,
            repository_id=RepositoryId("fixture"),
            policy_id=PolicyId("sarj"),
            policy_version=1,
            scope_digest="0" * 64,
            summary={"diagnostics": 0, "errors": 0, "warnings": 0},
        )

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- the adapter request is the integration contract under test.
        repo_standards, "analyze_repository", analyze_repository
    )
    monkeypatch.delenv("SARJ_STANDARDS_BASE", raising=False)
    monkeypatch.delenv("GITHUB_EVENT_NAME", raising=False)
    monkeypatch.delenv("GITHUB_EVENT_PATH", raising=False)
    return requests


def _enable_comparison_policy(repository: Path, *, rule_id: str = _MAKEFILE_GROWTH_RULE) -> None:
    manifest = _adopt(repository)
    manifest.write_text(
        f'repository_id = "fixture"\ncomponents = []\nenabled_rules = ["{rule_id}"]\n',
        encoding="utf-8",
    )
    subprocess.run(("git", "init", "--quiet"), cwd=repository, check=True)
    _commit(repository)


@pytest.mark.parametrize("event", ["pull_request", "merge_group", "push", "new-branch-push"])
@pytest.mark.parametrize("rule_id", _COMPARISON_RULES)
def test_committed_repository_comparison_forwards_exact_event_base(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    repository_requests: list[RepositoryAnalysisRequest],
    event: str,
    rule_id: str,
) -> None:
    _enable_comparison_policy(tmp_path, rule_id=rule_id)
    base = "0" * 40 if event == "new-branch-push" else "a" * 40
    payloads = {
        "pull_request": {"pull_request": {"base": {"sha": base}}},
        "merge_group": {"merge_group": {"base_sha": base}},
        "push": {"before": base},
        "new-branch-push": {"before": base},
    }
    event_path = tmp_path / "event.json"
    event_path.write_text(json.dumps(payloads[event]), encoding="utf-8")
    monkeypatch.setenv("GITHUB_EVENT_NAME", "push" if event == "new-branch-push" else event)
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event_path))

    repo_standards.analyze(tmp_path, staged=False)

    assert repository_requests[0].base_revision == base
    assert repository_requests[0].as_of == datetime.now(UTC).date()


@pytest.mark.parametrize("base_source", ["explicit", "event", "initial-push", "local"])
def test_migration_only_analysis_matches_native_comparison_scope(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, base_source: str
) -> None:
    _enable_comparison_policy(tmp_path, rule_id=_MIGRATION_CONSOLIDATION_RULE)
    base = subprocess.run(
        ("git", "rev-parse", "HEAD"), cwd=tmp_path, check=True, capture_output=True, text=True
    ).stdout.strip()
    migrations = tmp_path / "migrations"
    migrations.mkdir()
    for revision in (1, 2):
        (migrations / f"{revision:03}.sql").write_text(f"SELECT {revision};\n", encoding="utf-8")
        _commit(tmp_path)
    for name in ("SARJ_STANDARDS_BASE", "GITHUB_EVENT_NAME", "GITHUB_EVENT_PATH"):
        monkeypatch.delenv(name, raising=False)
    comparison_base = "0" * 40 if base_source == "initial-push" else base
    events = {
        "event": ("pull_request", {"pull_request": {"base": {"sha": comparison_base}}}),
        "initial-push": ("push", {"before": comparison_base}),
    }
    if base_source == "explicit":
        monkeypatch.setenv("SARJ_STANDARDS_BASE", comparison_base)
    elif base_source in events:
        event_path = tmp_path / "github-event.json"
        event_name, payload = events[base_source]
        event_path.write_text(json.dumps(payload), encoding="utf-8")
        monkeypatch.setenv("GITHUB_EVENT_NAME", event_name)
        monkeypatch.setenv("GITHUB_EVENT_PATH", str(event_path))
    native = analyze_repository(
        RepositoryAnalysisRequest(root=tmp_path, base_revision=None if base_source == "local" else comparison_base)
    )

    report = api.Standards(tmp_path).analyze(())

    assert native.completion == "complete"
    assert len(native.diagnostics) == int(base_source != "local")
    assert report.completion.value == "complete"
    assert not report.issues
    converted = next(tool for tool in report.tools if tool.name == "repo-standards")
    assert [item.rule_id for item in converted.diagnostics] == [str(item.rule_id) for item in native.diagnostics]
    assert [item.fingerprint for item in converted.diagnostics] == [item.fingerprint for item in native.diagnostics]
    if native.diagnostics:
        assert native.diagnostics[0].observed_value == 2
        basis = "empty" if base_source == "initial-push" else "explicit"
        assert any(
            note.startswith(f"Git comparison: {basis}; base {comparison_base}/")
            for note in converted.diagnostics[0].notes
        )


@pytest.mark.parametrize("has_makefile", [False, True])
def test_initial_push_uses_native_empty_comparison_without_waiving_makefile_policy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, has_makefile: bool
) -> None:
    selected_manifest = _adopt(tmp_path)
    selected_manifest.write_text(
        'repository_id = "fixture"\ncomponents = []\nenabled_rules = ["repository/artifacts/makefile-growth"]\n',
        encoding="utf-8",
    )
    if has_makefile:
        (tmp_path / "Makefile").write_text("check:\n\tuv run pytest\n", encoding="utf-8")
    subprocess.run(("git", "init", "--quiet"), cwd=tmp_path, check=True)
    _commit(tmp_path)
    event_path = tmp_path / "github-event.json"
    event_path.write_text(json.dumps({"created": True, "before": "0" * 40}), encoding="utf-8")
    monkeypatch.setenv("SARJ_STANDARDS_BASE", "")
    monkeypatch.setenv("GITHUB_EVENT_NAME", "push")
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event_path))

    report = repo_standards.analyze(tmp_path, staged=False)

    assert report is not None
    assert report.issues == ()
    assert report.baselined_count == 0
    assert [item.rule_id for item in report.diagnostics] == (
        ["repository/artifacts/makefile-growth"] if has_makefile else []
    )
    if has_makefile:
        assert report.diagnostics[0].severity.value == _makefile_severity()
        assert any(note.startswith("Git comparison: empty; base ") for note in report.diagnostics[0].notes)


@pytest.mark.parametrize("rule_id", _COMPARISON_RULES)
def test_committed_repository_comparison_prefers_explicit_base_and_ignores_worktree_activation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    repository_requests: list[RepositoryAnalysisRequest],
    rule_id: str,
) -> None:
    _enable_comparison_policy(tmp_path, rule_id=rule_id)
    monkeypatch.setenv("SARJ_STANDARDS_BASE", "b" * 64)
    monkeypatch.setenv("GITHUB_EVENT_NAME", "pull_request")
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(tmp_path / "missing-event.json"))
    (tmp_path / ".repo-standards" / "repository.toml").write_text("invalid TOML\n", encoding="utf-8")

    repo_standards.analyze(tmp_path, staged=False)

    assert repository_requests[0].base_revision == "b" * 64


@pytest.mark.parametrize("rule_id", _COMPARISON_RULES)
def test_staged_repository_comparison_ignores_ci_base(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    repository_requests: list[RepositoryAnalysisRequest],
    rule_id: str,
) -> None:
    _enable_comparison_policy(tmp_path, rule_id=rule_id)
    monkeypatch.setenv("SARJ_STANDARDS_BASE", "main")
    monkeypatch.setenv("GITHUB_EVENT_NAME", "pull_request")

    repo_standards.analyze(tmp_path, staged=True)

    assert repository_requests[0].base_revision is None
    assert repository_requests[0].as_of == datetime.now(UTC).date()


def test_disabled_repository_comparison_does_not_parse_ci_base(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    repository_requests: list[RepositoryAnalysisRequest],
) -> None:
    _adopt(tmp_path)
    subprocess.run(("git", "init", "--quiet"), cwd=tmp_path, check=True)
    _commit(tmp_path)
    monkeypatch.setenv("SARJ_STANDARDS_BASE", "main")
    monkeypatch.setenv("GITHUB_EVENT_NAME", "pull_request")

    repo_standards.analyze(tmp_path, staged=False)

    assert repository_requests[0].base_revision is None


@pytest.mark.parametrize("input_kind", ["short-ref", "missing-event", "missing-base", "duplicate-key", "large-event"])
@pytest.mark.parametrize("rule_id", _COMPARISON_RULES)
def test_invalid_active_repository_comparison_is_an_execution_issue(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    input_kind: str,
    rule_id: str,
) -> None:
    _enable_comparison_policy(tmp_path, rule_id=rule_id)
    monkeypatch.delenv("SARJ_STANDARDS_BASE", raising=False)
    monkeypatch.setenv("GITHUB_EVENT_NAME", "push")
    event_path = tmp_path / "event.json"
    payload = '{"before":"' + "a" * 40 + '"}'
    match input_kind:
        case "short-ref":
            monkeypatch.setenv("SARJ_STANDARDS_BASE", "main")
        case "missing-base":
            payload = "{}"
        case "duplicate-key":
            payload = '{"before":"' + "a" * 40 + '","before":"' + "b" * 40 + '"}'
        case "large-event":
            payload = " " * (1024 * 1024 + 1)
        case _:
            pass
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event_path))
    if input_kind != "missing-event":
        event_path.write_text(payload, encoding="utf-8")

    report = api.Standards(tmp_path).analyze(())

    assert report.exit_code == 2
    assert report.issues[0].source == "repo-standards"
    assert report.issues[0].kind == "integration-failure"


def test_corrupt_symbolic_head_cannot_skip_committed_repository_analysis(tmp_path: Path) -> None:
    _adopt(tmp_path)
    subprocess.run(("git", "init", "--quiet"), cwd=tmp_path, check=True)
    branch = subprocess.run(
        ("git", "symbolic-ref", "HEAD"), cwd=tmp_path, check=True, capture_output=True, text=True
    ).stdout.strip()
    reference = tmp_path / ".git" / branch
    reference.parent.mkdir(parents=True, exist_ok=True)
    reference.write_text("f" * 40 + "\n", encoding="utf-8")

    report = api.Standards(tmp_path).analyze(())

    assert report.exit_code == 2
    assert report.issues[0].source == "repo-standards"


def test_ci_base_detects_growth_from_an_earlier_pr_commit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _enable_comparison_policy(tmp_path)
    makefile = tmp_path / "Makefile"
    makefile.write_text("check:\n\tuv run pytest\n", encoding="utf-8")
    _commit(tmp_path)
    base = subprocess.run(
        ("git", "rev-parse", "HEAD"), cwd=tmp_path, check=True, capture_output=True, text=True
    ).stdout.strip()
    makefile.write_text("check:\n\tuv run pytest\n\n", encoding="utf-8")
    _commit(tmp_path)
    (tmp_path / "README.md").write_text("Fixture\n", encoding="utf-8")
    _commit(tmp_path)
    monkeypatch.delenv("SARJ_STANDARDS_BASE", raising=False)
    monkeypatch.delenv("GITHUB_EVENT_NAME", raising=False)

    local = api.Standards(tmp_path).analyze(())
    monkeypatch.setenv("SARJ_STANDARDS_BASE", base)
    compared = api.Standards(tmp_path).analyze(())

    assert local.exit_code == 0
    assert local.diagnostics == ()
    assert compared.exit_code == int(_makefile_severity() == "error")
    assert len(compared.diagnostics) == 1
    assert compared.diagnostics[0].rule_id == "repository/artifacts/makefile-growth"
    assert compared.diagnostics[0].severity.value == _makefile_severity()
    assert any(note.startswith(f"Git comparison: explicit; base {base}/") for note in compared.diagnostics[0].notes)
    assert compared.tools[-1].baselined_count == 0


@pytest.mark.parametrize("staged", [False, True])
def test_selected_adoption_cannot_be_hidden_by_unstaged_marker_deletions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, staged: bool
) -> None:
    monkeypatch.delenv("SARJ_STANDARDS_BASE", raising=False)
    monkeypatch.delenv("GITHUB_EVENT_NAME", raising=False)
    monkeypatch.delenv("GITHUB_EVENT_PATH", raising=False)
    _enable_comparison_policy(tmp_path)
    (tmp_path / "Makefile").write_text("check:\n\tuv run pytest\n", encoding="utf-8")
    if staged:
        subprocess.run(("git", "add", "Makefile"), cwd=tmp_path, check=True)
    else:
        _commit(tmp_path)
    (tmp_path / ".repo-standards" / "repository.toml").unlink()
    (tmp_path / ".sarj-standards.toml").unlink()

    report = api.Standards(tmp_path).analyze((), staged=staged)

    assert report.exit_code == int(_makefile_severity() == "error")
    assert [item.rule_id for item in report.diagnostics] == ["repository/artifacts/makefile-growth"]


@pytest.mark.parametrize("staged", [False, True])
def test_untracked_adoption_markers_do_not_enable_selected_repository_policy(tmp_path: Path, staged: bool) -> None:
    subprocess.run(("git", "init", "--quiet"), cwd=tmp_path, check=True)
    (tmp_path / "README.md").write_text("Fixture\n", encoding="utf-8")
    _commit(tmp_path)
    _adopt(tmp_path)
    (tmp_path / ".repo-standards" / "repository.toml").write_text("invalid TOML\n", encoding="utf-8")

    assert repo_standards.analyze(tmp_path, staged=staged) is None


@pytest.mark.parametrize("staged", [False, True])
def test_selected_adoption_reports_missing_manifest_when_worktree_marker_is_deleted(
    tmp_path: Path, staged: bool
) -> None:
    _enable_comparison_policy(tmp_path)
    subprocess.run(("git", "rm", ".repo-standards/repository.toml"), cwd=tmp_path, check=True, capture_output=True)
    if not staged:
        _commit(tmp_path)
    (tmp_path / ".sarj-standards.toml").unlink()

    report = api.Standards(tmp_path).analyze((), staged=staged)

    assert report.exit_code == 2
    assert report.issues[0].source == "repo-standards"
    assert report.issues[0].kind == "analysis.manifest-absent"


_JAVASCRIPT_RULE = "repository/artifacts/untyped-javascript"
_OPERATIONAL_TEST_RULE = "repository/artifacts/operational-script-tests"
_LOCAL_RESIDUE_RULE = "repository/artifacts/local-residue"


def _typed_policy_repository(
    repository: Path,
    *,
    include_warnings: bool,
    artifact_kind: str | None = None,
    rule_id: str = _JAVASCRIPT_RULE,
) -> Path:
    manifest = _adopt(repository)
    manifest.write_text(
        f'repository_id = "fixture"\ncomponents = []\nenabled_rules = ["{rule_id}"]\n'
        + (
            f'\n[[javascript.artifacts]]\npath = "tool.mjs"\nkind = "{artifact_kind}"\nreason = "Reviewed loader compatibility fixture"\n'
            + ('source = "tool.ts"\n' if artifact_kind == "generated" else "")
            if artifact_kind is not None
            else ""
        ),
        encoding="utf-8",
    )
    (repository / ".sarj-standards.toml").write_text(
        f'schema = 4\nbundle = "{api.__version__}"\n[capabilities]\ndisable = {json.dumps([name for name in adoption_manifest.ALL_CAPABILITIES if name != "taplo"])}\n[hooks]\nmanager = "none"\n',
        encoding="utf-8",
    )
    if artifact_kind is not None:
        (repository / "tool.mjs").write_text("export const reviewed = true;\n", encoding="utf-8")
    if artifact_kind == "generated":
        (repository / "tool.ts").write_text("export const reviewed: boolean = true;\n", encoding="utf-8")
    assert main(["--root", str(repository), "setup", "--no-install"]) == 0
    subprocess.run(("git", "init", "--quiet"), cwd=repository, check=True)
    _commit(repository)
    clean = analyze_repository(RepositoryAnalysisRequest(root=repository))
    assert clean.execution_issues == ()
    assert clean.diagnostics == ()
    baseline = repository / ".repo-standards/baseline.json"
    baseline.write_text(
        json.dumps(baseline_dict(baseline_from_report(clean, include_warnings=include_warnings))) + "\n",
        encoding="utf-8",
    )
    _commit(repository)
    return baseline


def _send_nothing(_sender: object, _root: Path) -> None:
    return


def test_staged_check_reports_from_the_early_repository_process(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _typed_policy_repository(tmp_path, include_warnings=True, rule_id=_OPERATIONAL_TEST_RULE)
    (tmp_path / ".github/scripts").mkdir(parents=True)
    (tmp_path / ".github/scripts/app.test.mts").write_text("export {};\n", encoding="utf-8")
    subprocess.run(("git", "add", ".github/scripts/app.test.mts"), cwd=tmp_path, check=True)
    inline: list[bool] = []

    def analyze_inline(_root: Path, *, staged: bool) -> None:
        inline.append(staged)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- tell a report from the started process apart from one read in this process.
        repo_standards, "analyze", analyze_inline
    )
    capsys.readouterr()

    assert main(["--root", str(tmp_path), "check", "--staged", "--format", "json"]) == 1
    assert _OPERATIONAL_TEST_RULE in capsys.readouterr().out
    assert inline == []
    assert repository_process.staged_analysis(tmp_path)() is None
    assert inline == [True]


def test_repository_checks_run_inline_when_the_early_process_sends_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _typed_policy_repository(tmp_path, include_warnings=True, rule_id=_OPERATIONAL_TEST_RULE)
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- a process that exits without a report is the failure under test.
        repository_process, "_send_report", _send_nothing
    )

    with repository_process.started(tmp_path):
        report = repository_process.staged_analysis(tmp_path)()

    assert report == repo_standards.analyze(tmp_path, staged=True)
    assert report is not None


@pytest.mark.parametrize("staged", [False, True])
@pytest.mark.parametrize("include_warnings", [False, True])
def test_canonical_repository_gate_enforces_only_opted_in_new_warnings(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], *, staged: bool, include_warnings: bool
) -> None:
    _typed_policy_repository(tmp_path, include_warnings=include_warnings, rule_id=_OPERATIONAL_TEST_RULE)
    (tmp_path / ".github/scripts").mkdir(parents=True)
    (tmp_path / ".github/scripts/app.test.mts").write_text("export {};\n", encoding="utf-8")
    if staged:
        subprocess.run(("git", "add", ".github/scripts/app.test.mts"), cwd=tmp_path, check=True)
    else:
        _commit(tmp_path)

    report = api.Standards(tmp_path).analyze((), staged=staged)

    assert report.exit_code == int(include_warnings)
    assert report.completion.value == "complete"
    assert report.issues == ()
    assert len(report.diagnostics) == 1
    assert report.diagnostics[0].rule_id == _OPERATIONAL_TEST_RULE
    assert report.diagnostics[0].severity.value == "warning"
    native = next(tool for tool in report.tools if tool.name == "repo-standards")
    assert native.policy_failed is include_warnings
    if include_warnings:
        fingerprint = report.diagnostics[0].fingerprint
        assert fingerprint is not None
        visible = api._without_baselined_diagnostics(report, {fingerprint: 1})  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- A real native warning must survive an exact central budget.
        assert visible.exit_code == 1
        assert visible.diagnostics == report.diagnostics
    arguments = ["--root", str(tmp_path), "check", "--format", "json"]
    if staged:
        arguments.append("--staged")
    else:
        arguments.append(".github/scripts/app.test.mts")
    assert main(arguments) == int(include_warnings)
    if staged:
        capsys.readouterr()
        assert main(["--root", str(tmp_path), "check", "--staged"]) == int(include_warnings)
        output = capsys.readouterr().out
        assert _OPERATIONAL_TEST_RULE in output
        assert ("retry the commit" in output) is include_warnings
        assert ("code-standards blocking: .github/scripts/app.test.mts" in output) is include_warnings


def test_repository_baseline_does_not_suggest_the_diagnostic_baseline_command(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    baseline = _typed_policy_repository(tmp_path, include_warnings=True, rule_id=_OPERATIONAL_TEST_RULE)
    (tmp_path / ".github/scripts").mkdir(parents=True)
    (tmp_path / ".github/scripts/app.test.mts").write_text("export {};\n", encoding="utf-8")
    _commit(tmp_path)
    found = analyze_repository(RepositoryAnalysisRequest(root=tmp_path))
    baseline.write_text(
        json.dumps(baseline_dict(baseline_from_report(found, include_warnings=True))) + "\n", encoding="utf-8"
    )
    _commit(tmp_path)
    capsys.readouterr()

    main(["--root", str(tmp_path), "analyze"])

    output = capsys.readouterr().out
    assert "code-standards baseline: repo-standards: 1 existing finding(s)" in output
    assert "baseline show" not in output


@pytest.mark.parametrize("execution_failure", [False, True])
def test_staged_native_errors_keep_commit_retry_guidance(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], *, execution_failure: bool
) -> None:
    baseline = _typed_policy_repository(tmp_path, include_warnings=False)
    if execution_failure:
        baseline.write_text("invalid JSON\n", encoding="utf-8")
        subprocess.run(("git", "add", str(baseline)), cwd=tmp_path, check=True)
    (tmp_path / "service.py").write_text("logger.info('request', token=token)\n", encoding="utf-8")
    subprocess.run(("git", "add", "service.py"), cwd=tmp_path, check=True)
    capsys.readouterr()

    status = main(["--root", str(tmp_path), "check", "--staged"])
    output = capsys.readouterr().out

    assert status == (2 if execution_failure else 1)
    assert "SARJ012" in output
    assert "retry the commit" in output


@pytest.mark.parametrize("filename", ["cache.pyc", ".eslintcache", ".coverage"])
@pytest.mark.parametrize("staged", [False, True])
@pytest.mark.parametrize("include_warnings", [False, True])
def test_local_residue_error_survives_canonical_routing_for_non_source_extensions(
    tmp_path: Path, filename: str, capsys: pytest.CaptureFixture[str], *, staged: bool, include_warnings: bool
) -> None:
    baseline = _typed_policy_repository(tmp_path, include_warnings=include_warnings, rule_id=_LOCAL_RESIDUE_RULE)
    original_baseline = baseline.read_bytes()
    (tmp_path / filename).write_bytes(b"inert artifact fixture: never import or deserialize")
    if staged:
        subprocess.run(("git", "add", "--", filename), cwd=tmp_path, check=True)
    else:
        _commit(tmp_path)

    report = api.Standards(tmp_path).analyze((), staged=staged)

    assert report.exit_code == 1
    assert report.completion.value == "complete"
    assert report.issues == ()
    assert [(item.rule_id, item.location.path, item.severity.value) for item in report.diagnostics] == [
        (_LOCAL_RESIDUE_RULE, filename, "error")
    ]
    native = next(tool for tool in report.tools if tool.name == "repo-standards")
    assert native.policy_failed is False
    arguments = ["--root", str(tmp_path), "check", "--format", "json", filename]
    if staged:
        arguments.append("--staged")
    capsys.readouterr()
    # Explicit unsupported files still fail coverage; native findings remain visible.
    expected_exit = 1 if staged else 2
    assert main(arguments) == expected_exit
    payload = adoption_manifest.as_table(parse_json(capsys.readouterr().out))
    assert payload["completion"] == ("complete" if staged else "partial")
    diagnostics = tuple(
        adoption_manifest.as_table(item) for item in adoption_manifest.list_field(payload, "diagnostics")
    )
    assert [(item["code"], item["severity"]) for item in diagnostics] == [(_LOCAL_RESIDUE_RULE, "error")]
    if not staged:
        coverage = adoption_manifest.list_field(payload, "coverage")
        assert len(coverage) == 1
        assert adoption_manifest.as_table(coverage[0])["disposition"] == "failed"
    assert baseline.read_bytes() == original_baseline


@pytest.mark.parametrize("staged", [False, True])
@pytest.mark.parametrize("selected_marker", [False, True])
def test_warning_ratchet_marker_uses_exact_selected_git_baseline(
    tmp_path: Path, *, staged: bool, selected_marker: bool
) -> None:
    baseline = _typed_policy_repository(
        tmp_path, include_warnings=not selected_marker if staged else selected_marker, rule_id=_OPERATIONAL_TEST_RULE
    )
    (tmp_path / ".github/scripts").mkdir(parents=True)
    (tmp_path / ".github/scripts/app.test.mts").write_text("export {};\n", encoding="utf-8")
    _commit(tmp_path)
    contents = adoption_manifest.as_table(parse_json(baseline.read_text(encoding="utf-8")))
    contents["include_warnings"] = selected_marker
    baseline.write_text(json.dumps(contents), encoding="utf-8")
    if staged:
        subprocess.run(("git", "add", ".repo-standards/baseline.json"), cwd=tmp_path, check=True)
    contents["include_warnings"] = not selected_marker
    baseline.write_text(json.dumps(contents), encoding="utf-8")

    report = api.Standards(tmp_path).analyze((), staged=staged)

    assert report.exit_code == int(selected_marker)
    assert report.issues == ()
    assert report.diagnostics[0].severity.value == "warning"


def test_reviewed_exact_artifact_keeps_canonical_staged_gate_clean(tmp_path: Path) -> None:
    baseline = _typed_policy_repository(tmp_path, include_warnings=True, artifact_kind="runtime")
    (tmp_path / "tool.mjs").write_text("export const reviewed = false;\n", encoding="utf-8")
    subprocess.run(("git", "add", "tool.mjs"), cwd=tmp_path, check=True)

    report = api.Standards(tmp_path).analyze((), staged=True)

    assert report.exit_code == 0
    assert report.diagnostics == ()
    assert json.loads(baseline.read_text(encoding="utf-8"))["fingerprints"] == []
    assert main(["--root", str(tmp_path), "check", "--staged", "--format", "json"]) == 0


@pytest.mark.parametrize("kind", ["tool-config", "generated", "vendor", "fixture", "runtime"])
def test_setup_update_and_doctor_preserve_reviewed_artifact_provenance_and_warning_marker(
    tmp_path: Path, kind: str
) -> None:
    baseline = _typed_policy_repository(tmp_path, include_warnings=True, artifact_kind=kind)
    manifest = tmp_path / ".repo-standards/repository.toml"
    before = manifest.read_bytes()
    accepted = baseline.read_bytes()

    planned = service.plan_init(tmp_path)
    assert not planned.scaffold.errors
    scaffold.apply(planned.scaffold)
    assert manifest.read_bytes() == before
    assert baseline.read_bytes() == accepted
    assert upgrade.apply(upgrade.build_plan(tmp_path), install=False) == 0
    assert manifest.read_bytes() == before
    assert baseline.read_bytes() == accepted
    assert not [
        item
        for item in doctor.diagnose_commit_policy(tmp_path)
        if item.id.startswith("doctor.repository.") and item.level is doctor.Level.DRIFT
    ]
    assert manifest.read_bytes() == before
    assert baseline.read_bytes() == accepted
    assert json.loads(accepted)["include_warnings"] is True
    assert json.loads(accepted)["fingerprints"] == []


def test_invalid_selected_warning_marker_cannot_silently_disable_the_native_gate(tmp_path: Path) -> None:
    baseline = _typed_policy_repository(tmp_path, include_warnings=True)
    contents = adoption_manifest.as_table(parse_json(baseline.read_text(encoding="utf-8")))
    contents["include_warnings"] = "true"
    baseline.write_text(json.dumps(contents), encoding="utf-8")
    (tmp_path / "tool.mjs").write_text("export const authored = true;\n", encoding="utf-8")
    subprocess.run(("git", "add", ".repo-standards/baseline.json", "tool.mjs"), cwd=tmp_path, check=True)

    report = api.Standards(tmp_path).analyze((), staged=True)

    assert report.exit_code == 2
    assert report.issues
    assert all(item.source == "repo-standards" for item in report.issues)


def test_explicit_rule_selection_stays_narrow_without_corrupting_an_active_repository_gate(tmp_path: Path) -> None:
    _typed_policy_repository(tmp_path, include_warnings=True)
    (tmp_path / "tool.mjs").write_text("export const authored = true;\n", encoding="utf-8")
    (tmp_path / "sample.py").write_text("value = 1\n", encoding="utf-8")
    subprocess.run(("git", "add", "tool.mjs", "sample.py"), cwd=tmp_path, check=True)
    assert api.Standards(tmp_path).analyze((), staged=True).exit_code == 1

    assert (
        main(
            [
                "--root",
                str(tmp_path),
                "check",
                "--staged",
                "--rule",
                "python:no-broad-keyword-capture",
                "sample.py",
                "--format",
                "json",
            ]
        )
        == 0
    )

    assert api.Standards(tmp_path).analyze((), staged=True).exit_code == 1


_MARKDOWN_GROWTH_RULE = "repository/documentation/markdown-word-growth"


class _MergeFixture:
    def __init__(self, root: Path, rule: str) -> None:
        self.root = root
        self.rule = rule

    def git(self, *arguments: str, status: int = 0) -> None:
        completed = subprocess.run(
            ("git", "-c", "user.name=Standards Test", "-c", "user.email=standards-test@example.invalid", *arguments),
            cwd=self.root,
            check=False,
            capture_output=True,
        )
        assert completed.returncode == status, completed.stderr

    def commit(self, **pages: int) -> None:
        for name, words in pages.items():
            self.write(name, words)
        self.git("add", ".")
        self.git("commit", "-qm", "change")

    def write(self, name: str, words: int) -> None:
        (self.root / f"{name}.md").write_text(f"# {name}\n\n" + "word " * words + "\n", encoding="utf-8")

    def write_migration(self, version: str) -> None:
        (self.root / f"migrations/{version}.sql").write_text(
            f"-- migrate:up\nSELECT '{version}';\n-- migrate:down\n", encoding="utf-8"
        )

    def is_stopped(self) -> bool:
        report = repo_standards.analyze(self.root, staged=True)
        assert report is not None
        assert not report.issues
        assert [item.code for item in report.diagnostics] == [self.rule] * report.policy_failed
        return report.policy_failed


type _Fate = Literal["deleted", "renamed", "rewritten"]


@pytest.fixture
def conflicted_merge(tmp_path: Path) -> _MergeFixture:
    return _start_merge(tmp_path)


def _change_page(fixture: _MergeFixture, side: str, fate: _Fate | None) -> None:
    match fate:
        case "deleted":
            fixture.git("rm", "-q", "old.md")
        case "renamed":
            fixture.git("mv", "old.md", f"{side}-old.md")
        case "rewritten":
            fixture.write("old", 600 if side == "dev" else 300)
        case None:
            pass


def _start_merge(
    root: Path,
    *,
    dev: _Fate | None = None,
    feature: _Fate | None = None,
    rule: str = _MARKDOWN_GROWTH_RULE,
    own_migration: str | None = None,
) -> _MergeFixture:
    fixture = _MergeFixture(root, rule)
    fixture.write("guide", 5)
    fixture.write("old", 100)
    (root / "both.md").write_text("# both\n\nfirst\n\nmiddle\n\nlast\n", encoding="utf-8")
    baseline = _typed_policy_repository(root, include_warnings=True, rule_id=rule)
    with (root / ".repo-standards/repository.toml").open("a", encoding="utf-8") as manifest:
        manifest.write("[documentation]\nentrypoints = ['guide.md']\nmaximum_added_words = 150\n")
    (root / "code.txt").write_text("base\n", encoding="utf-8")
    fixture.commit()
    clean = analyze_repository(RepositoryAnalysisRequest(root=root))
    baseline.write_text(
        json.dumps(baseline_dict(baseline_from_report(clean, include_warnings=True))) + "\n",
        encoding="utf-8",
    )
    fixture.commit()
    fixture.git("branch", "-M", "feature")
    fixture.git("switch", "-qc", "dev")
    (root / "code.txt").write_text("dev\n", encoding="utf-8")
    (root / "both.md").write_text("# both\n\ndev\n\nmiddle\n\nlast\n", encoding="utf-8")
    _change_page(fixture, "dev", dev)
    (root / "migrations").mkdir()
    for version in ("20260101000001_first", "20260101000002_second"):
        fixture.write_migration(version)
    fixture.commit(guide=400)
    fixture.git("switch", "-q", "feature")
    (root / "code.txt").write_text("feature\n", encoding="utf-8")
    (root / "both.md").write_text("# both\n\nfirst\n\nmiddle\n\nfeature\n", encoding="utf-8")
    _change_page(fixture, "feature", feature)
    if own_migration is not None:
        (root / "migrations").mkdir()
        fixture.write_migration(own_migration)
    fixture.commit(own=5)
    dev_commit = (root / ".git/refs/heads/dev").read_text(encoding="ascii").strip()
    fixture.git("merge", "-q", dev_commit, status=1)
    (root / "code.txt").write_text("resolved\n", encoding="utf-8")
    fixture.git("add", ".")
    return fixture


def test_markdown_of_the_merged_branch_does_not_stop_the_merge(
    conflicted_merge: _MergeFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    assert not conflicted_merge.is_stopped()
    assert main(["--root", str(conflicted_merge.root), "check", "--staged"]) == 0
    assert _MARKDOWN_GROWTH_RULE not in capsys.readouterr().out


@pytest.mark.parametrize("page", ["own", "guide", "both", "new"])
def test_markdown_written_in_the_merge_still_stops_it(
    conflicted_merge: _MergeFixture, page: str, capsys: pytest.CaptureFixture[str]
) -> None:
    conflicted_merge.write(page, 700)
    conflicted_merge.git("add", ".")

    assert conflicted_merge.is_stopped()
    assert main(["--root", str(conflicted_merge.root), "check", "--staged"]) == 1
    assert _MARKDOWN_GROWTH_RULE in capsys.readouterr().out


@pytest.mark.parametrize(
    ("dev", "feature"),
    [
        pytest.param("rewritten", "rewritten", id="conflict-markers"),
        pytest.param("renamed", "renamed", id="both-renames-kept"),
        pytest.param("rewritten", "deleted", id="deleted-page-restored"),
    ],
)
def test_a_markdown_conflict_resolved_by_hand_still_stops_the_merge(tmp_path: Path, dev: _Fate, feature: _Fate) -> None:
    assert _start_merge(tmp_path, dev=dev, feature=feature).is_stopped()


def test_the_same_markdown_outside_a_merge_still_stops_the_commit(conflicted_merge: _MergeFixture) -> None:
    (conflicted_merge.root / ".git/MERGE_HEAD").unlink()

    assert conflicted_merge.is_stopped()


@pytest.mark.parametrize("merge_head", ["", "not a commit\n", f"{'0' * 40}\n", f"{'1' * 40}\n{'2' * 40}\n"])
def test_an_unreadable_merge_still_stops_the_commit(conflicted_merge: _MergeFixture, merge_head: str) -> None:
    (conflicted_merge.root / ".git/MERGE_HEAD").write_text(merge_head, encoding="ascii")

    assert conflicted_merge.is_stopped()


def test_migrations_of_the_merged_branch_do_not_stop_the_merge(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fixture = _start_merge(tmp_path, rule=_MIGRATION_CONSOLIDATION_RULE)

    assert not fixture.is_stopped()
    assert main(["--root", str(fixture.root), "check", "--staged"]) == 0
    assert _MIGRATION_CONSOLIDATION_RULE not in capsys.readouterr().out


@pytest.mark.parametrize("version", ["20260101000003_new", "20260101000001_first"])
def test_a_migration_written_in_the_merge_still_stops_it(tmp_path: Path, version: str) -> None:
    fixture = _start_merge(tmp_path, rule=_MIGRATION_CONSOLIDATION_RULE)
    (fixture.root / f"migrations/{version}.sql").write_text(
        "-- migrate:up\nSELECT 'by hand';\n-- migrate:down\n", encoding="utf-8"
    )
    fixture.git("add", ".")

    assert fixture.is_stopped()


def test_the_same_migrations_outside_a_merge_still_stop_the_commit(tmp_path: Path) -> None:
    fixture = _start_merge(tmp_path, rule=_MIGRATION_CONSOLIDATION_RULE)
    (fixture.root / ".git/MERGE_HEAD").unlink()

    assert fixture.is_stopped()


def test_a_migration_version_used_by_both_branches_still_stops_the_merge(tmp_path: Path) -> None:
    fixture = _start_merge(tmp_path, rule=_MIGRATION_CONSOLIDATION_RULE, own_migration="20260101000001_other")

    assert fixture.is_stopped()
