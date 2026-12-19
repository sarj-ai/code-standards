from __future__ import annotations

import json
from pathlib import Path
import shlex
import shutil
import subprocess
import sys

import pytest

from sarj_standards.libs.adoption import doctor, hooks, launcher, manifest, retired_suppressions, scaffold, upgrade
from sarj_standards.libs.diagnostics import Completion
from sarj_standards.libs.linting import analysis, iac_module_outputs
from sarj_standards.libs.repository import hooks as repository_hooks, ledger
from sarj_standards.libs.yaml_boundary import parse_yaml


def _git(root: Path, *arguments: str) -> None:
    executable = shutil.which("git")
    assert executable is not None
    subprocess.run([executable, "-C", str(root), *arguments], check=True, capture_output=True, timeout=10)


def test_cli_main_import_defers_heavy_non_dispatch_modules() -> None:
    probe = (
        "import sys, sarj_standards.cli.main as cli; "
        "blocked = ("
        "'pydantic', 'sarj_rule_contracts', 'pathspec', 'repo_standards', "
        "'sarj_standards.libs.adoption.manifest', 'sarj_standards.libs.rules', "
        "'sarj_standards.libs.diagnostics', 'concurrent.futures', 'packaging.version'"
        "); "
        "loaded = [name for name in blocked if name in sys.modules]; "
        "assert not loaded, f'unexpectedly imported: {loaded}'; "
        "assert cli.build_app() is not None"
    )
    subprocess.run([sys.executable, "-c", probe], check=True, capture_output=True, text=True)


def test_analysis_import_does_not_eagerly_import_sarj_iac_lint() -> None:
    probe = "import sys, sarj_standards.libs.linting.analysis; assert 'sarj_iac_lint' not in sys.modules"
    subprocess.run([sys.executable, "-c", probe], check=True, capture_output=True, text=True)


def test_iac_outputs_disk_cache_reuses_report_without_importing_iac_and_invalidates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "repo"
    (root / "infra" / "child").mkdir(parents=True)
    contract = manifest.TerraformOutputContract(
        module="infra/child",
        output="external",
        reason="Preserve documented external output",
        evidence="contract.md",
    )
    adopted = manifest.Manifest(
        version=manifest.adopted_version(),
        configs=(),
        python_dest=".",
        typescript_dest=".",
        terraform_internal_modules=("infra/child",),
        terraform_output_contracts=(contract,),
    )
    (root / manifest.MANIFEST_NAME).write_text(adopted.render(), encoding="utf-8")
    (root / "contract.md").write_text("external contract\n", encoding="utf-8")
    (root / "infra" / "main.tf").write_text(
        'module "child" { source = "./child" }\noutput "public" { value = module.child.used }\n',
        encoding="utf-8",
    )
    (root / "infra" / "child" / "outputs.tf").write_text(
        'output "used" { value = "used" }\noutput "external" { value = "external" }\n',
        encoding="utf-8",
    )
    _git(root, "init", "--quiet", "--template=")
    _git(root, "add", ".")

    cache_dir = tmp_path / "cache"
    cache_file = cache_dir / "sarj-standards" / "iac-module-outputs-v1.json"
    monkeypatch.setenv("XDG_CACHE_HOME", str(cache_dir))
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- re-enable persistent project-output cache isolated by conftest.
        iac_module_outputs, "_DISK_CACHE_ENABLED", True
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- isolate persistent project-output cache file under tmp_path.
        iac_module_outputs, "_DISK_CACHE_PATH", cache_file
    )

    cold = analysis._iac_outputs_report(  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- exercise project outputs report directly with isolated cache.
        root, staged=True, rule_ids=None
    )
    assert cold is not None
    assert cold.completion is Completion.COMPLETE
    assert cold.file_count == 2
    assert not cold.diagnostics
    assert cache_file.is_file()

    warm_probe = (
        "import sys; from pathlib import Path; "
        "from sarj_standards.libs.linting import analysis; "
        f"report = analysis._iac_outputs_report(Path({str(root)!r}), staged=True, rule_ids=None); "
        "assert 'sarj_iac_lint' not in sys.modules; "
        "assert report is not None and report.completion.value == 'complete' and report.file_count == 2 and not report.diagnostics"
    )
    completed = subprocess.run([sys.executable, "-c", warm_probe], check=True, capture_output=True, text=True)
    assert completed.returncode == 0

    _git(root, "rm", "--cached", "contract.md")
    after_rm = analysis._iac_outputs_report(  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- verify missing evidence invalidates cached hit.
        root, staged=True, rule_ids=None
    )
    assert after_rm is not None
    assert after_rm.completion is Completion.FAILED
    assert after_rm.issues

    _git(root, "add", "contract.md")
    cache_file.write_text("{corrupt", encoding="utf-8")
    recovered = analysis._iac_outputs_report(  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- verify corrupt cache recovery.
        root, staged=True, rule_ids=None
    )
    assert recovered is not None
    assert recovered.completion is Completion.COMPLETE


def test_inspect_hook_configs_matches_individual_predicates_and_rejects_duplicate_keys(tmp_path: Path) -> None:
    (tmp_path / "lefthook.yml").write_text(
        "pre-commit:\n"
        "  commands:\n"
        "    standards:\n"
        f"      run: {hooks.canonical_staged_command(tmp_path)}\n"
        "    standards:\n"
        "      run: echo duplicate\n",
        encoding="utf-8",
    )
    snap = hooks.inspect_hook_configs(tmp_path)
    assert snap.lefthook_runs_staged is hooks.lefthook_runs_staged_check(tmp_path)
    assert snap.lefthook_runs_staged is False
    assert snap.lefthook_runs_commit_message is hooks.lefthook_runs_commit_message_check(tmp_path)
    assert snap.direct_repo_standards is hooks.runs_direct_repo_standards_check(tmp_path)


def test_durable_binary_digest_disk_cache_invalidates_on_replacement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    native = tmp_path / "native-lefthook"
    durable = tmp_path / ".sarj-lefthook"
    native.write_bytes(b"#!/bin/sh\n# v1\n")
    durable.write_bytes(b"#!/bin/sh\n# v1\n")
    native.chmod(0o755)
    durable.chmod(0o755)
    cache_file = tmp_path / "cache" / "digests.json"

    repository_hooks._cached_sha256.cache_clear()  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- isolate digest cache test.
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- re-enable persistent digest cache isolated by conftest.
        repository_hooks, "_DIGEST_DISK_CACHE_ENABLED", True
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- isolate persistent digest cache file under tmp_path.
        repository_hooks, "_DIGEST_DISK_CACHE_PATH", cache_file
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- isolate native binary path for digest cache test.
        repository_hooks, "_native_binary", lambda: native
    )

    assert repository_hooks.is_durable_binary(durable)
    assert cache_file.is_file()

    repository_hooks._cached_sha256.cache_clear()  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- exercise disk cache hit.
    assert repository_hooks.is_durable_binary(durable)

    replacement = tmp_path / ".sarj-lefthook.new"
    replacement.write_bytes(b"#!/bin/sh\n# v2\n")
    replacement.chmod(0o755)
    replacement.replace(durable)
    assert not repository_hooks.is_durable_binary(durable)


def test_upgrade_build_plan_walks_repository_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    adopted = manifest.Manifest(
        version=manifest.adopted_version(),
        configs=("ruff",),
        python_dest=".",
        typescript_dest=".",
        hook_manager="none",
    )
    (tmp_path / manifest.MANIFEST_NAME).write_text(adopted.render(), encoding="utf-8")
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "demo"\nversion = "0.1.0"\nrequires-python = ">=3.14"\n',
        encoding="utf-8",
    )
    (tmp_path / "demo.py").write_text("VALUE = 1\n", encoding="utf-8")
    _git(tmp_path, "init", "--quiet", "--template=")
    _git(tmp_path, "add", ".")

    walk_calls: list[Path] = []
    original_walk = doctor._walk  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- count repository walks during upgrade.build_plan.

    def counting_walk(root: Path) -> tuple[Path, ...]:
        walk_calls.append(root)
        return original_walk(root)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- prove upgrade.build_plan walks the repository at most once.
        doctor, "_walk", counting_walk
    )

    plan = upgrade.build_plan(tmp_path)
    assert plan.adopted.version == manifest.adopted_version()
    assert len(walk_calls) == 1


def test_retired_matcher_handles_multiline_mappings_and_custom_retired_ids(tmp_path: Path) -> None:
    custom = (
        ledger.Retired(
            id="custom-rule",
            kind="python",
            status=ledger.Status.REMOVED,
            replacement=None,
            note="removed",
        ),
        ledger.Retired(
            id="weird.custom/id",
            kind="code",
            status=ledger.Status.REMOVED,
            replacement=None,
            note="removed",
        ),
    )
    py_file = tmp_path / "sample.py"
    text = 'CONFIG = """\nid: sarj-custom-rule\n"""\n'
    assert retired_suppressions.reference_counts(py_file, text, retired=custom) == {"custom-rule": 1}

    ts_file = tmp_path / "sample.ts"
    ts_text = "// eslint-disable-next-line weird.custom/id\nexport const x = 1;\n"
    assert retired_suppressions.reference_counts(ts_file, ts_text, retired=custom) == {"weird.custom/id": 1}

    cfg_file = tmp_path / "config.json"
    cfg_text = json.dumps({"rule": "python:custom-rule"})
    assert doctor.retired_rule_counts(cfg_file, cfg_text, configured=True, retired=custom) == {"custom-rule": 1}


def test_check_commit_policy_ci_reuses_loaded_manifest_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    adopted = manifest.Manifest(
        version=manifest.adopted_version(),
        configs=(),
        python_dest=".",
        typescript_dest=".",
        hook_manager="none",
    )
    (tmp_path / manifest.MANIFEST_NAME).write_text(adopted.render(), encoding="utf-8")
    repo_policy = tmp_path / ".repo-standards" / "repository.toml"
    repo_policy.parent.mkdir(parents=True)
    repo_policy.write_text(
        'repository_id = "example"\ncomponents = []\n[commit_message]\nenforcement = "strict"\n',
        encoding="utf-8",
    )
    workflow = tmp_path / ".github" / "workflows" / "commit-policy.yml"
    workflow.parent.mkdir(parents=True)
    workflow.write_text(scaffold.managed_commit_policy_workflow(tmp_path), encoding="utf-8")

    def fail_load_for_setup(root: Path) -> manifest.Manifest | None:
        msg = f"unexpected load_for_setup({root})"
        raise AssertionError(msg)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- prove _check_commit_policy_ci reuses loaded manifest state.
        manifest, "load_for_setup", fail_load_for_setup
    )
    findings = doctor.diagnose_adoption_health(tmp_path)
    assert any(finding.id == "doctor.ci.commit-policy" and finding.level is doctor.Level.OK for finding in findings)


def test_linting_imports_and_nontext_analysis_defer_textlint(tmp_path: Path) -> None:
    py_file = tmp_path / "module.py"
    py_file.write_text("VALUE = 1\n", encoding="utf-8")
    probe = (
        "import sys; from pathlib import Path; "
        "import sarj_standards.libs.linting.runner; "
        "import sarj_standards.libs.linting.shell_format; "
        "import sarj_standards.libs.linting.autofix; "
        "from sarj_standards.libs.linting import analysis; "
        "blocked = ('sarj_standards.libs.linting.textlint', 'sarj_standards.libs.linting.text_rules._registry'); "
        "assert not [m for m in blocked if m in sys.modules], f'eagerly imported: {sys.modules.keys()}'; "
        f"report = analysis.analyze([{str(py_file)!r}], root=Path({str(tmp_path)!r}), staged=False, use_guard_contracts=False); "
        "assert report.completion.value == 'complete'; "
        "assert not [m for m in blocked if m in sys.modules], 'nontext analysis imported textlint'"
    )
    subprocess.run([sys.executable, "-c", probe], check=True, capture_output=True, text=True)


def test_retired_bytes_prefilter_and_count_matches_equal_regex_patterns(tmp_path: Path) -> None:
    entries = (
        ledger.Retired(id="SARJ999", kind=ledger.CODE, status=ledger.Status.REMOVED, replacement=None, note="removed"),
        ledger.Retired(
            id="@sarj/retired-rule", kind=ledger.OXLINT, status=ledger.Status.REMOVED, replacement=None, note="removed"
        ),
        ledger.Retired(id="old-check", kind="python", status=ledger.Status.REMOVED, replacement=None, note="removed"),
        ledger.Retired(
            id="weird.custom/id", kind="code", status=ledger.Status.REMOVED, replacement=None, note="removed"
        ),
    )
    matcher = ledger.retired_matcher(entries)
    samples = (
        "SARJ999 SARJ9990 _SARJ999 (SARJ999)",
        "@sarj/retired-rule @sarj/retired-rule-extra x@sarj/retired-rule '@sarj/retired-rule'",
        "sarj-old-check --rule old-check --rule=python:old-check x--rule python:old-check python:old-check-2",
        "weird.custom/id",
    )
    for sample in samples:
        for entry in entries:
            assert entry.count_matches(sample) == len(entry.pattern.findall(sample))

    sh_path = tmp_path / "run.sh"
    assert retired_suppressions.may_have_retired_bytes(sh_path, b"# sarj-noqa: sarj999\n", matcher)
    assert not retired_suppressions.may_have_retired_bytes(sh_path, b"# sarj-noqa: sarj888\n", matcher)

    ts_path = tmp_path / "app.ts"
    assert retired_suppressions.may_have_retired_bytes(ts_path, b"/* eslint-disable\n@sarj/retired-rule */\n", matcher)
    assert retired_suppressions.may_have_retired_bytes(ts_path, b"// eslint-disable-next-line old-check\n", matcher)
    assert not retired_suppressions.may_have_retired_bytes(ts_path, b"// uses @sarj/eslint-plugin\n", matcher)

    bad_utf8_py = tmp_path / "latin.py"
    bad_utf8_py.write_bytes(b"# \xff sarj-noqa: SARJ999\n")
    assert retired_suppressions.may_have_retired_bytes(bad_utf8_py, bad_utf8_py.read_bytes(), matcher)
    assert doctor.retired_rule_counts(
        bad_utf8_py, bad_utf8_py.read_bytes().decode("utf-8", errors="replace"), retired=entries
    ) == {"SARJ999": 1}


def test_javascript_comment_spans_preserves_escape_and_newline_semantics() -> None:
    source = (
        "const a = 'escaped quote \\' // not comment';\n"
        "const b = 'line break \\\n// real comment';\n"
        "const c = `template\n// not comment`; // trailing comment\n"
        "const d = \\/// slashed comment\n"
        "/* block */\n"
    )
    spans = retired_suppressions._javascript_comment_spans(  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- verify regex comment scanner edge cases directly.
        source
    )
    comments = [source[span.start : span.end] for span in spans]
    assert comments == ["// real comment';", "// trailing comment", "// slashed comment", "/* block */"]


def test_authored_files_preserves_exclusions_symlinks_and_path_ordering(tmp_path: Path) -> None:
    adopted = manifest.Manifest(
        version=manifest.adopted_version(),
        configs=(),
        python_dest=".",
        typescript_dest=".",
        hook_manager="none",
        doctor_excluded_paths=("generated/**",),
    )
    (tmp_path / manifest.MANIFEST_NAME).write_text(adopted.render(), encoding="utf-8")
    (tmp_path / "a").mkdir()
    (tmp_path / "a-b").mkdir()
    (tmp_path / "generated").mkdir()
    (tmp_path / ".claude" / "skills").mkdir(parents=True)
    (tmp_path / "a" / "z.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "a-b" / "a.py").write_text("x = 2\n", encoding="utf-8")
    (tmp_path / "generated" / "skip.py").write_text("x = 3\n", encoding="utf-8")
    (tmp_path / ".claude" / "skills" / "skill.md").write_text("# skill\n", encoding="utf-8")
    (tmp_path / "link.py").symlink_to(tmp_path / "a" / "z.py")
    _git(tmp_path, "init", "--quiet", "--template=")
    _git(tmp_path, "add", ".")

    files = doctor.authored_files(tmp_path)
    rel = [path.relative_to(tmp_path).as_posix() for path in files]
    assert rel == [".sarj-standards.toml", "a/z.py", "a-b/a.py"]


def test_workflow_prefilter_handles_multiline_yaml_and_skips_unrelated_workflows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workflows = tmp_path / ".github" / "workflows"
    workflows.mkdir(parents=True)
    command = shlex.join(launcher.repository_argv())
    release = workflows / "release.yml"
    release.write_text(
        f"jobs:\n  release:\n    steps:\n      - run: {command} maintain release verify-wheel dist/*.whl\n",
        encoding="utf-8",
    )
    folded = workflows / "folded.yml"
    folded.write_text(
        f"jobs:\n  gate:\n    steps:\n      - run: >\n          {command}\n          check\n",
        encoding="utf-8",
    )
    continued = workflows / "continued.yml"
    continued.write_text(
        f"jobs:\n  gate:\n    steps:\n      - run: |\n          {command} \\\n            check\n",
        encoding="utf-8",
    )
    parsed_files: list[str] = []

    def spy_parse(text: str) -> object:
        parsed_files.append(text)
        return parse_yaml(text)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- prove non-check workflows skip YAML parsing while multiline check workflows still parse.
        scaffold, "parse_yaml", spy_parse
    )
    found = scaffold.standards_check_workflows(tmp_path)
    assert [path.name for path in found] == ["continued.yml", "folded.yml"]
    assert len(parsed_files) == 2
