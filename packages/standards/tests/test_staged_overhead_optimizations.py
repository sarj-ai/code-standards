from __future__ import annotations

import json
import shutil
import subprocess
import sys
from threading import Event
from typing import TYPE_CHECKING

import pytest
import yaml

from sarj_standards import api
from sarj_standards.libs.adoption import devops, doctor, manifest, scaffold
from sarj_standards.libs.diagnostics import (
    Completion,
    Diagnostic,
    Location,
    Severity,
    ToolReport,
    baseline,
)
from sarj_standards.libs.linting import (
    analysis,
    cloudbuild,
    devops_programs,
    devops_schema,
    format_only,
    format_only_state,
    iac_guard_contracts,
    repo_standards,
    repository_process,
)
from sarj_standards.libs.linting.policy import Policy
from sarj_standards.libs.linting.process import ProcessCancelledError, initialize_process_cancellation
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


def test_required_tools_probes_json_last_and_keeps_json_shell_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    openapi = tmp_path / "docs/api-reference/openapi.json"
    openapi.parent.mkdir(parents=True)
    openapi.write_text('{"openapi": "3.1.0", "paths": {}}\n', encoding="utf-8")
    workflow = tmp_path / ".github/workflows/ci.yml"
    workflow.parent.mkdir(parents=True)
    workflow.write_text(
        "on: push\njobs:\n  check:\n    runs-on: ubuntu-latest\n    steps:\n      - run: echo ok\n",
        encoding="utf-8",
    )
    probed: list[str] = []
    original = devops_programs.execution_blocks

    def tracking_blocks(relative: str, source: str, *, platform: str = "linux") -> list[devops_programs.ExecutionBlock]:
        probed.append(relative)
        return original(relative, source, platform=platform)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- observe probe ordering across DevOps source files.
        devops_programs, "execution_blocks", tracking_blocks
    )

    tools = devops.required_tools(tmp_path, (openapi, workflow), capabilities=("shellcheck",))

    assert tools == ("shfmt",)
    assert probed == [".github/workflows/ci.yml"]

    cloudbuild_json = tmp_path / "cloudbuild.json"
    cloudbuild_json.write_text('{"steps": [{"name": "alpine", "script": "echo hi"}]}\n', encoding="utf-8")
    assert devops.required_tools(tmp_path, (cloudbuild_json,), capabilities=("shellcheck",)) == ("shfmt",)


def test_json_fast_paths_skip_yaml_loaders_and_preserve_consumer_detection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    non_consumer = '{"openapi": "3.1.0", "info": {"title": "API"}, "paths": {}}\n'

    def fail_yaml_loader(*_args: object, **_kwargs: object) -> object:
        message = "non-consumer JSON must not enter PyYAML composition"
        raise AssertionError(message)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- verify non-consumer JSON bypasses PyYAML loader construction.
        devops_programs, "_OccurrenceLoader", fail_yaml_loader
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- verify non-schema JSON bypasses PyYAML schema document parsing.
        devops_schema, "_documents", fail_yaml_loader
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- verify non-build JSON bypasses PyYAML Cloud Build composition.
        cloudbuild, "compose_documents", fail_yaml_loader
    )

    assert devops_programs.execution_blocks("docs/openapi.json", non_consumer) == []
    assert devops_programs.execution_blocks("docs/list.json", "[1, 2, 3]\n") == []

    data_file = tmp_path / "docs/openapi.json"
    data_file.parent.mkdir(parents=True)
    data_file.write_text(non_consumer, encoding="utf-8")
    assert devops_schema.analyze_source_schemas(root=tmp_path, paths=("docs/openapi.json",)) == ()
    assert cloudbuild.check_cloudbuild(data_file, non_consumer, selected=False) == []


def test_json_fast_paths_preserve_consumer_and_edge_case_fallbacks(tmp_path: Path) -> None:
    build_json = json.dumps({"steps": [{"name": "alpine", "script": "echo ok"}]}, indent=2) + "\n"
    blocks = devops_programs.execution_blocks("deploy/steps.json", build_json)
    assert len(blocks) == 1
    assert blocks[0].source == "echo ok"

    bad_build = json.dumps(
        {"steps": [{"name": "gcr.io/cloud-builders/gcloud", "entrypoint": "sh", "args": ["-c", "echo $_VAR"]}]},
        indent=2,
    )
    bad_path = tmp_path / "deploy/build.json"
    bad_path.parent.mkdir(parents=True)
    bad_path.write_text(bad_build, encoding="utf-8")
    assert cloudbuild.check_cloudbuild(bad_path, bad_build, selected=False)

    skaffold_path = tmp_path / "deploy/custom.json"
    skaffold_path.write_text('{"apiVersion": "skaffold/v4beta7", "kind": "Config", "build": {"artifacts": true}}\n')
    reports = devops_schema.analyze_source_schemas(root=tmp_path, paths=("deploy/custom.json",))
    assert len(reports) == 1
    assert reports[0].diagnostics

    with pytest.raises(devops_programs.ProgramProjectionError, match="duplicate YAML key"):
        devops_programs.execution_blocks("docs/dup.json", '{"a": 1, "a": 2}\n')


def test_precompute_staged_scope_reuses_result_with_unstaged_project_findings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _git(tmp_path, "init", "--quiet", "--template=")
    _git(tmp_path, "config", "user.name", "Standards fixture")
    _git(tmp_path, "config", "user.email", "standards-fixture@example.invalid")
    (tmp_path / "docs.md").write_text("before\n", encoding="utf-8")
    (tmp_path / "iac.tf").write_text('variable "x" {}\n', encoding="utf-8")
    _git(tmp_path, "add", "--all")
    _git(tmp_path, "-c", "core.hooksPath=/dev/null", "commit", "--quiet", "-m", "base")

    (tmp_path / "docs.md").write_text("after\n", encoding="utf-8")
    _git(tmp_path, "add", "docs.md")

    pre = baseline.precompute_staged_changed_scope(tmp_path, frozenset())
    assert isinstance(pre.scope, baseline.KnownChangedLines)
    assert pre.scope.paths == frozenset()
    assert pre.all_changed_paths == frozenset({"docs.md"})
    assert pre.renamed is False

    finding = Diagnostic(
        "SARJ220",
        "unused output",
        Severity.ERROR,
        "sarj-iac-lint/module-outputs",
        Location("iac.tf"),
        rule_id="unused-output",
        fingerprint="a" * 64,
    )
    report = analysis.report_from_tools(
        tmp_path,
        (ToolReport("sarj-iac-lint/module-outputs", Completion.COMPLETE, diagnostics=(finding,)),),
    )
    budget = baseline.Budget({"a" * 64: 1}, None, paths=frozenset({"iac.tf"}))

    def fail_changed_line_scope(*_args: object, **_kwargs: object) -> object:
        message = "precomputed staged scope must be reused for unstaged project findings"
        raise AssertionError(message)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- prove unstaged findings reuse the precomputed staged scope.
        baseline, "changed_line_scope", fail_changed_line_scope
    )

    reused = api._analysis_changed_scope(  # pyright: ignore[reportPrivateUsage]  # ruff: ignore[private-member-access] -- verify the precomputed scope reuse contract directly.
        tmp_path,
        report,
        budget,
        staged=True,
        trusted=True,
        sources=(str(tmp_path / "docs.md"),),
        precomputed=pre.scope,
        precomputed_paths=frozenset(),
        precomputed_format_checked=False,
        precomputed_all_changed=pre.all_changed_paths,
        precomputed_renamed=pre.renamed,
    )
    assert isinstance(reused, baseline.KnownChangedLines)
    assert reused.paths == frozenset()


def test_manifest_cache_revalidates_on_edit_and_escaping_symlink(tmp_path: Path) -> None:
    manifest_file = tmp_path / manifest.MANIFEST_NAME
    (tmp_path / "allowed").mkdir()
    content = f'schema = 4\nbundle = "{manifest.adopted_version()}"\n[verify]\npaths = ["allowed"]\n'
    manifest_file.write_text(content, encoding="utf-8")

    first = manifest.load(tmp_path)
    second = manifest.load(tmp_path)
    assert first is not None
    assert first == second

    outside = tmp_path.parent / f"outside-{tmp_path.name}"
    outside.mkdir(exist_ok=True)
    (tmp_path / "allowed").rmdir()
    (tmp_path / "allowed").symlink_to(outside, target_is_directory=True)
    with pytest.raises(ValueError, match="escapes repository root"):
        manifest.load(tmp_path)

    (tmp_path / "allowed").unlink()
    (tmp_path / "allowed").mkdir()
    updated = f'schema = 4\nbundle = "{manifest.adopted_version()}"\n[verify]\npaths = ["."]\n'
    manifest_file.write_text(updated, encoding="utf-8")
    reloaded = manifest.load(tmp_path)
    assert reloaded is not None
    assert reloaded.verify_paths == (".",)


def test_policy_from_manifest_caches_identical_exclusions(tmp_path: Path) -> None:
    first_manifest = manifest.Manifest(manifest.adopted_version(), (), ".", ".", excluded_paths=("dist/**",))
    second_manifest = manifest.Manifest(manifest.adopted_version(), (), ".", ".", excluded_paths=("build/**",))

    cached_one = Policy.from_manifest(tmp_path, first_manifest)
    cached_two = Policy.from_manifest(tmp_path, first_manifest)
    different = Policy.from_manifest(tmp_path, second_manifest)

    assert cached_one is cached_two
    assert cached_one is not different
    assert not cached_one.allows_path("dist/app.py")
    assert cached_one.allows_path("build/app.py")
    assert not different.allows_path("build/app.py")


def test_core_iac_parallel_prepare_verifies_deleted_and_staged_guards(tmp_path: Path) -> None:
    _git(tmp_path, "init", "--quiet", "--template=")
    _git(tmp_path, "config", "user.name", "Standards fixture")
    _git(tmp_path, "config", "user.email", "standards-fixture@example.invalid")
    guarded = (
        'variable "approved" {\n  type = bool\n  default = false\n}\n'
        'resource "terraform_data" "protected" {\n  input = "ok"\n  lifecycle {\n'
        '    precondition {\n      condition = var.approved\n      error_message = "required"\n'
        "    }\n  }\n}\n"
    )
    (tmp_path / "keep.tf").write_text(guarded, encoding="utf-8")
    (tmp_path / "retire.tf").write_text(guarded, encoding="utf-8")
    _git(tmp_path, "add", "--all")
    _git(tmp_path, "-c", "core.hooksPath=/dev/null", "commit", "--quiet", "-m", "initial guards")
    base_rev = subprocess.check_output(["git", "-C", str(tmp_path), "rev-parse", "HEAD"], text=True).strip()

    contract_json = iac_guard_contracts.CoreIAC(tmp_path).initialize(
        ("keep.tf", "retire.tf"), original_revision=base_rev
    )
    (tmp_path / iac_guard_contracts.CONTRACT_PATH).write_text(contract_json, encoding="utf-8")
    (tmp_path / manifest.MANIFEST_NAME).write_text(
        manifest.Manifest(
            manifest.adopted_version(),
            (),
            ".",
            ".",
            terraform_guard_contracts=iac_guard_contracts.CONTRACT_PATH,
        ).render(),
        encoding="utf-8",
    )
    _git(tmp_path, "add", "--all")
    _git(tmp_path, "-c", "core.hooksPath=/dev/null", "commit", "--quiet", "-m", "add guard contract")

    (tmp_path / "retire.tf").write_text(
        'variable "approved" {\n  type = bool\n  default = false\n}\n', encoding="utf-8"
    )
    _git(tmp_path, "add", "retire.tf")
    _git(tmp_path, "-c", "core.hooksPath=/dev/null", "commit", "--quiet", "-m", "retire guard")

    (tmp_path / "retire.tf").unlink()
    _git(tmp_path, "rm", "--quiet", "retire.tf")
    _git(tmp_path, "-c", "core.hooksPath=/dev/null", "commit", "--quiet", "-m", "delete retired file")

    prepared = iac_guard_contracts.CoreIAC(tmp_path, staged=True).prepare()
    assert prepared is not None
    assert {entry.path for entry in prepared.entries} == {"keep.tf"}

    (tmp_path / iac_guard_contracts.CONTRACT_PATH).write_text(contract_json + "\n", encoding="utf-8")
    _git(tmp_path, "add", iac_guard_contracts.CONTRACT_PATH)
    with pytest.raises(ValueError, match="immutable guard contract manifest was changed"):
        iac_guard_contracts.CoreIAC(tmp_path, staged=True).prepare()


def test_format_only_python_scopes_ls_files_and_detects_index_mutation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _git(tmp_path, "init", "--quiet", "--template=")
    _git(tmp_path, "config", "user.name", "Standards fixture")
    _git(tmp_path, "config", "user.email", "standards-fixture@example.invalid")
    source = tmp_path / "app.py"
    source.write_text("value = 1  # type: ignore[attr-defined]\n", encoding="utf-8")
    _git(tmp_path, "add", "--all")
    _git(tmp_path, "-c", "core.hooksPath=/dev/null", "commit", "--quiet", "-m", "base")

    source.write_text("value = 1  # type: ignore[attr-defined] -- boundary\n", encoding="utf-8")
    _git(tmp_path, "add", "app.py")

    git_calls: list[tuple[str, ...]] = []
    original_git = format_only._git  # pyright: ignore[reportPrivateUsage]  # ruff: ignore[private-member-access] -- record exact Git argv for scoped Python proof.

    def recording_git(root: Path, environment: dict[str, str], *arguments: str, source: bytes = b"") -> bytes:
        git_calls.append(arguments)
        return original_git(root, environment, *arguments, source=source)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- observe Git commands run by Python-only format proof.
        format_only, "_git", recording_git
    )

    with format_only.kept_proof():
        assert format_only.equivalent_paths(tmp_path, ("app.py",), staged=True) == frozenset({"app.py"})
        assert format_only.equivalent_paths(tmp_path, ("app.py",), staged=True) == frozenset({"app.py"})

    assert not any(args == ("ls-files", "--stage", "--full-name", "-z") for args in git_calls)
    assert any("--" in args and "app.py" in args for args in git_calls)


def test_collect_native_reports_runs_python_before_guard_proof_when_no_iac_staged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "sample.py"
    target.write_text("VALUE = 1\n", encoding="utf-8")
    order: list[str] = []

    def fake_native_report(
        name: str,
        _package: str,
        _files: object,
        _root: Path,
        *,
        sources: object = None,  # ruff: ignore[unused-function-parameter] -- match _native_report signature.
        python_baseline: object = None,  # ruff: ignore[unused-function-parameter] -- match _native_report signature.
        rule_ids: object = None,  # ruff: ignore[unused-function-parameter] -- match _native_report signature.
        only_python_rules: object = None,  # ruff: ignore[unused-function-parameter] -- match _native_report signature.
        python_jobs: object = None,  # ruff: ignore[unused-function-parameter] -- match _native_report signature.
        guard_contracts: object = None,  # ruff: ignore[unused-function-parameter] -- match _native_report signature.
        module_summaries: object = None,  # ruff: ignore[unused-function-parameter] -- match _native_report signature.
        policy: object = None,  # ruff: ignore[unused-function-parameter] -- match _native_report signature.
        staged: bool = False,  # ruff: ignore[unused-function-parameter] -- match _native_report signature.
        use_cache: bool = True,  # ruff: ignore[unused-function-parameter] -- match _native_report signature.
    ) -> ToolReport | None:
        if name == "sarj-python-lint":
            order.append("python")
            return ToolReport(name, Completion.COMPLETE)
        return None

    def fake_iac_contracts(
        _root: Path,
        *,
        staged: bool,  # ruff: ignore[unused-function-parameter] -- match _iac_contracts signature.
        enabled: bool,  # ruff: ignore[unused-function-parameter] -- match _iac_contracts signature.
        has_sources: bool,  # ruff: ignore[unused-function-parameter] -- match _iac_contracts signature.
    ) -> object:
        order.append("iac_contracts")
        return analysis._NoGuardContracts()  # pyright: ignore[reportPrivateUsage]  # ruff: ignore[private-member-access] -- verify native report call ordering directly.

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- record native analyzer execution order.
        analysis, "_native_report", fake_native_report
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- record guard proof timing relative to Python analysis.
        analysis, "_iac_contracts", fake_iac_contracts
    )

    def no_outputs(
        _root: Path,
        *,
        staged: bool,  # ruff: ignore[unused-function-parameter] -- match _iac_outputs_report signature.
        rule_ids: object,  # ruff: ignore[unused-function-parameter] -- match _iac_outputs_report signature.
        revision_only: bool,
    ) -> None:
        assert not revision_only

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- isolate native ordering from module-outputs inspection.
        analysis, "_iac_outputs_report", no_outputs
    )

    report = analysis.analyze([str(target)], root=tmp_path, staged=True)

    assert report.completion is Completion.COMPLETE
    assert order == ["python", "iac_contracts"]


def test_external_import_defers_scaffold_and_optional_tool_adapters() -> None:
    probe = (
        "import sys; "
        "import sarj_standards.libs.linting.external as ext; "
        "assert 'sarj_standards.libs.adoption.scaffold' not in sys.modules; "
        "assert 'sarj_standards.libs.linting.mobile_tools' not in sys.modules; "
        "assert 'sarj_standards.libs.linting.security_tools' not in sys.modules; "
        "assert ext.mobile_tools is sys.modules['sarj_standards.libs.linting.mobile_tools']"
    )
    completed = subprocess.run([sys.executable, "-c", probe], check=False, capture_output=True, text=True, timeout=30)
    assert completed.returncode == 0, completed.stderr


def _init_moved_guards_repo(tmp_path: Path) -> None:
    _git(tmp_path, "init", "--quiet", "--template=")
    _git(tmp_path, "config", "user.name", "Standards fixture")
    _git(tmp_path, "config", "user.email", "standards-fixture@example.invalid")
    guard_a = (
        'variable "a_count" {\n  type = number\n  validation {\n'
        '    condition     = var.a_count > 0\n    error_message = "a > 0"\n  }\n}\n'
    )
    guard_b = (
        'variable "b_count" {\n  type = number\n  validation {\n'
        '    condition     = var.b_count > 0\n    error_message = "b > 0"\n  }\n}\n'
    )
    for name, content in (("mod_a", guard_a), ("mod_b", guard_b)):
        (tmp_path / name).mkdir()
        (tmp_path / name / "main.tf").write_text(content, encoding="utf-8")
    _git(tmp_path, "add", "--all")
    _git(tmp_path, "-c", "core.hooksPath=/dev/null", "commit", "--quiet", "-m", "initial")
    base_rev = subprocess.check_output(["git", "-C", str(tmp_path), "rev-parse", "HEAD"], text=True).strip()
    contract_json = iac_guard_contracts.CoreIAC(tmp_path).initialize(
        ("mod_a/main.tf", "mod_b/main.tf"), original_revision=base_rev
    )
    (tmp_path / iac_guard_contracts.CONTRACT_PATH).write_text(contract_json, encoding="utf-8")
    (tmp_path / manifest.MANIFEST_NAME).write_text(
        manifest.Manifest(
            manifest.adopted_version(), (), ".", ".", terraform_guard_contracts=iac_guard_contracts.CONTRACT_PATH
        ).render(),
        encoding="utf-8",
    )
    _git(tmp_path, "add", "--all")
    _git(tmp_path, "-c", "core.hooksPath=/dev/null", "commit", "--quiet", "-m", "adopt")
    for name, moved, content in (("mod_a", "moved_a.tf", guard_a), ("mod_b", "moved_b.tf", guard_b)):
        (tmp_path / name / moved).write_text(content, encoding="utf-8")
        (tmp_path / name / "main.tf").unlink()
    _git(tmp_path, "add", "--all")
    _git(tmp_path, "-c", "core.hooksPath=/dev/null", "commit", "--quiet", "-m", "move both guards")


def test_core_iac_parallel_relocations_verify_multiple_moved_files(tmp_path: Path) -> None:
    _init_moved_guards_repo(tmp_path)

    prepared = iac_guard_contracts.CoreIAC(tmp_path, staged=True).prepare()
    assert prepared is not None
    assert prepared.entries == frozenset()


def test_batch_cat_file_respects_cancellation(tmp_path: Path) -> None:
    cancelled = Event()
    cancelled.set()
    batch = iac_guard_contracts._BatchCatFile(  # pyright: ignore[reportPrivateUsage]  # ruff: ignore[private-member-access] -- verify cooperative cancellation on the batch helper directly.
        tmp_path, {}
    )
    initialize_process_cancellation(cancelled)
    try:
        with pytest.raises(ProcessCancelledError):
            batch.fetch(["HEAD:.sarj-terraform-guards.json"], strict=True)
    finally:
        initialize_process_cancellation(None)
        batch.close()
