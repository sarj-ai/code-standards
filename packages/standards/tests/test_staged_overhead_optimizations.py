from __future__ import annotations

import json
import shutil
import subprocess
import sys
from typing import TYPE_CHECKING

import pytest
import yaml

from sarj_standards.libs.adoption import doctor, manifest, scaffold
from sarj_standards.libs.diagnostics import Completion
from sarj_standards.libs.linting import (
    analysis,
    format_only,
    format_only_state,
    iac_guard_contracts,
    repo_standards,
    repository_process,
)
from sarj_standards.libs.yaml_boundary import parse_yaml


if TYPE_CHECKING:
    from pathlib import Path

    from repo_standards.repository import RepositoryAnalysisRequest


def _git(root: Path, *arguments: str) -> None:
    executable = shutil.which("git")
    assert executable is not None
    subprocess.run([executable, "-C", str(root), *arguments], check=True, capture_output=True, timeout=10)


def _baseline_payload(*, include_warnings: bool) -> str:
    return json.dumps(
        {
            "fingerprints": [],
            "include_warnings": include_warnings,
            "policy": "sarj",
            "policy_version": 58,
            "repository_id": "fixture-repo",
            "schema_version": 2,
            "scope_digest": "0" * 64,
        }
    )


def _write_outdated_pin(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('[project]\ndependencies = ["sarj-python-lint==0.0.1"]\n', encoding="utf-8")


def test_adoption_health_files_skips_ignored_directories_and_keeps_shallow_pyprojects(tmp_path: Path) -> None:
    _write_outdated_pin(tmp_path / "service" / "pyproject.toml")
    _write_outdated_pin(tmp_path / "service" / "api" / "pyproject.toml")
    _write_outdated_pin(tmp_path / "node_modules" / "pkg" / "pyproject.toml")
    _write_outdated_pin(tmp_path / ".venv" / "lib" / "pyproject.toml")

    pin_locations = {
        finding.where.split(":", 1)[0]
        for finding in doctor.diagnose_adoption_health(tmp_path)
        if finding.id == "doctor.version.pin"
    }

    assert "service/pyproject.toml" in pin_locations
    assert "service/api/pyproject.toml" in pin_locations
    assert "node_modules/pkg/pyproject.toml" not in pin_locations
    assert ".venv/lib/pyproject.toml" not in pin_locations


def test_diagnose_adoption_health_avoids_redundant_manifest_loads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / ".sarj-standards.toml").write_text(
        f'schema = 4\nbundle = "{manifest.adopted_version()}"\n',
        encoding="utf-8",
    )
    calls: list[Path] = []
    original = manifest.load

    def counting_load(root: Path) -> manifest.Manifest | None:
        calls.append(root)
        return original(root)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- count manifest reads across one health pass.
        manifest, "load", counting_load
    )

    findings = doctor.diagnose_adoption_health(tmp_path)

    assert findings
    assert len(calls) == 1


def test_parse_yaml_matches_safe_load_semantics() -> None:
    sample = "name: ci\non: [push, pull_request]\njobs:\n  check:\n    steps:\n      - run: echo café\n"

    assert parse_yaml(sample) == yaml.safe_load(sample)


def test_standards_check_workflows_skips_non_standards_workflows(tmp_path: Path) -> None:
    workflows = tmp_path / ".github" / "workflows"
    workflows.mkdir(parents=True)
    (workflows / "release.yml").write_text("jobs:\n  build:\n    steps:\n      - run: echo hello\n", encoding="utf-8")
    (workflows / "ci.yml").write_text(
        "jobs:\n  standards:\n    steps:\n      - run: uvx --no-config --isolated --python 3.14 --from sarj-standards-bootstrap code-standards check\n",
        encoding="utf-8",
    )

    assert scaffold.standards_check_workflows(tmp_path) == (workflows / "ci.yml",)


@pytest.mark.parametrize("include_warnings", [False, True])
def test_repo_standards_baseline_warnings_reads_staged_index_blob(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, include_warnings: bool
) -> None:
    _git(tmp_path, "init", "--quiet", "--template=")
    (tmp_path / ".sarj-standards.toml").write_text('schema = 4\nbundle = "9.0.0"\n', encoding="utf-8")
    baseline = tmp_path / ".repo-standards" / "baseline.json"
    baseline.parent.mkdir(parents=True)
    baseline.write_text(_baseline_payload(include_warnings=include_warnings), encoding="utf-8")
    _git(tmp_path, "add", ".sarj-standards.toml", ".repo-standards/baseline.json")
    captured: list[RepositoryAnalysisRequest] = []

    def capture_request(request: RepositoryAnalysisRequest) -> object:
        captured.append(request)
        message = "stop after request capture"
        raise RuntimeError(message)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- capture the selection built from the staged baseline blob.
        repo_standards, "analyze_repository", capture_request
    )

    with pytest.raises(RuntimeError, match="stop after request capture"):
        repo_standards.analyze(tmp_path, staged=True)

    assert len(captured) == 1
    assert captured[0].selection.include_warnings is include_warnings


def test_revision_analysis_skips_repository_wide_iac_outputs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = tmp_path / "sample.py"
    target.write_text("VALUE = 1\n", encoding="utf-8")

    def fail_project_report(root: Path, *, staged: bool, rule_ids: frozenset[str], required: bool) -> None:
        message = f"module-outputs must not run for {root} ({staged}, {required}, {len(rule_ids)})"
        raise AssertionError(message)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- assert revision analysis never invokes repo-wide module-output scans.
        analysis, "_iac_project_report", fail_project_report
    )

    report = analysis.analyze(
        [str(target)],
        root=tmp_path,
        revision={target.resolve(): b"VALUE = 1\n"},
    )

    assert report.completion is Completion.COMPLETE


def test_staged_startup_helpers_keep_heavy_modules_lazy() -> None:
    assert format_only.kept_proof is format_only_state.kept_proof
    assert (
        repository_process._CONTRACT_PATH  # pyright: ignore[reportPrivateUsage]  # ruff: ignore[private-member-access] -- verify the lazy path constant matches the canonical contract path.
        == iac_guard_contracts.CONTRACT_PATH
    )
    probe = (
        "import sys; "
        "import sarj_standards.libs.linting.format_only_state; "
        "import sarj_standards.libs.linting.repository_process; "
        "loaded = sorted(m for m in ("
        "'yaml', 'pydantic', "
        "'sarj_standards.libs.linting.format_only', "
        "'sarj_standards.libs.linting.iac_guard_contracts', "
        "'sarj_standards.libs.diagnostics'"
        ") if m in sys.modules); "
        "assert not loaded, loaded"
    )
    completed = subprocess.run([sys.executable, "-c", probe], check=False, capture_output=True, text=True, timeout=15)
    assert completed.returncode == 0, completed.stderr
