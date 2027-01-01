from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from typing import ClassVar

from pydantic import BaseModel, ConfigDict, Field
import pytest
import yaml

from sarj_standards.libs.release.process import credential_free_environment
from sarj_standards.libs.release.reviewed_analysis import AnalysisProof, CheckKind


SCRIPT = Path(__file__).resolve().parents[3] / ".github/scripts/ci-scope.sh"
SCOPES = frozenset(
    {
        "bootstrap",
        "python",
        "sql",
        "iac",
        "typescript",
        "tsconfig",
        "standards",
        "docs",
        "mobile",
        "codeql-python",
        "codeql-javascript-typescript",
        "docs-audit",
    }
)


def git(root: Path, *args: str) -> str:
    return subprocess.run(
        ("git", "-c", "user.name=CI Test", "-c", "user.email=ci@example.invalid", *args),
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    ).stdout.strip()


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    git(tmp_path, "init", "-q")
    git(tmp_path, "commit", "--allow-empty", "-qm", "initial")
    return tmp_path


def route(root: Path, base: str, head: str, *, event: str = "pull_request") -> frozenset[str]:
    output = root / "scope-output"
    subprocess.run(
        ("bash", str(SCRIPT), event, base, head, str(output)),
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )
    return frozenset(line.removesuffix("=true") for line in output.read_text().splitlines() if line.endswith("=true"))


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        pytest.param(
            "packages/python/src/rule.py", {"python", "standards", "docs", "codeql-python"}, id="python-consumers"
        ),
        pytest.param(
            "packages/contracts/src/sarj_rule_contracts/contracts.py",
            {"python", "sql", "iac", "standards", "docs", "codeql-python"},
            id="shared-contract-consumers",
        ),
        pytest.param(
            "packages/typescript/src/rule.ts",
            {"typescript", "standards", "docs", "codeql-javascript-typescript"},
            id="typescript-consumers",
        ),
        pytest.param("packages/sql/src/rule.py", {"sql", "standards", "docs", "codeql-python"}, id="sql-consumers"),
        pytest.param("packages/iac/src/rule.py", {"iac", "standards", "docs", "codeql-python"}, id="iac-consumers"),
        pytest.param(
            "packages/bootstrap/src/cli.py",
            {"bootstrap", "standards", "docs", "codeql-python"},
            id="bootstrap-consumers",
        ),
        pytest.param(
            "packages/tsconfig/strict.json",
            {"tsconfig", "standards", "docs"},
            id="tsconfig-consumers",
        ),
        pytest.param("apps/docs/src/content/guide.mdx", {"docs"}, id="documentation-prose"),
        pytest.param("AGENTS.md", {"docs"}, id="root-agent-instructions"),
        pytest.param("README.md", {"docs"}, id="root-readme"),
        pytest.param("plugins/sarj-skills/.claude-plugin/plugin.json", {"docs"}, id="skill-plugin-metadata"),
        pytest.param("plugins/sarj-skills/commands/security.md", {"docs"}, id="skill-command"),
        pytest.param("plugins/sarj-skills/skills/audit-protocol/SKILL.md", {"docs"}, id="skill-instructions"),
        pytest.param("plugins/sarj-skills/skills/100-passes/agents/openai.yaml", {"docs"}, id="skill-agent-metadata"),
        pytest.param("plugins/sarj-skills/skills/test-value/references/oracles.md", {"docs"}, id="skill-reference"),
        pytest.param(
            "plugins/sarj-skills/skills/example/scripts/scan.py",
            {"standards", "docs", "codeql-python"},
            id="skill-executable-keeps-standards",
        ),
        pytest.param(
            "plugins/sarj-skills/config.json", {"standards", "docs"}, id="unknown-plugin-config-keeps-standards"
        ),
        pytest.param(
            "plugins/other/skills/example/SKILL.md", {"standards", "docs"}, id="unknown-plugin-keeps-standards"
        ),
        pytest.param(
            "apps/docs/package-lock.json",
            {"docs", "standards", "docs-audit"},
            id="docs-lock-audit",
        ),
        pytest.param(
            "packages/standards/src/sarj_standards/api.py",
            {"standards", "docs", "mobile", "codeql-python"},
            id="runner-mobile-dependency",
        ),
        pytest.param(
            "packages/standards/src/sarj_standards/libs/release/status.py",
            {"standards", "docs", "codeql-python"},
            id="release-no-mobile",
        ),
        pytest.param("packages/standards/tests/test_api.py", {"standards", "codeql-python"}, id="runner-test-only"),
        pytest.param("packages/standards/src/sarj_standards/configs/ruff.strict.toml", SCOPES, id="shared-config"),
        pytest.param(".github/scripts/ci-scope.sh", SCOPES, id="routing-change"),
        pytest.param(".github/workflows/ci.yml", SCOPES, id="shared-ci"),
        pytest.param(".github/workflows/commit-policy.yml", {"standards", "docs"}, id="commit-policy"),
        pytest.param(".github/workflows/standards-rollout.yml", {"standards", "docs"}, id="fleet-workflow"),
        pytest.param(".github/scripts/dispatch-standards-rollout.sh", {"standards", "docs"}, id="fleet-dispatch"),
        pytest.param(".github/scripts/verify-docs.sh", {"standards", "docs"}, id="complete-docs-gate"),
        pytest.param(
            ".github/scripts/verify_registry_publication.py",
            {"standards", "docs", "codeql-python"},
            id="registry-publication",
        ),
        pytest.param(".github/workflows/private-refs.yml", {"standards", "docs"}, id="private-probe"),
        pytest.param(".github/workflows/ruff-freshness.yml", {"standards", "docs"}, id="freshness-probe"),
        pytest.param(".sarj-standards.toml", {"standards", "docs"}, id="bundle-manifest"),
        pytest.param("packages/standards/uv.lock", {"standards", "docs", "mobile"}, id="runner-dependencies"),
        pytest.param(
            "packages/standards/src/sarj_standards/configs/oxlint.strict.mts",
            {"typescript", "standards", "docs", "codeql-javascript-typescript"},
            id="oxlint-consumer-config",
        ),
        pytest.param(
            "packages/standards/src/sarj_standards/configs/stylelint.strict.json",
            {"typescript", "standards", "docs"},
            id="stylelint-consumer-config",
        ),
        pytest.param(
            "packages/standards/oxlint.config.mts",
            {"typescript", "standards", "docs", "mobile", "codeql-javascript-typescript"},
            id="standards-oxlint-config",
        ),
        pytest.param(
            "packages/standards/src/sarj_standards/libs/repository/rule_imports.mts",
            {"typescript", "standards", "docs", "mobile", "codeql-javascript-typescript"},
            id="standards-typescript-helper",
        ),
        pytest.param("new-package/source.py", SCOPES, id="unknown-owner"),
        pytest.param(
            "packages/python/src/name with\na newline.py",
            {"python", "standards", "docs", "codeql-python"},
            id="nul-delimited-filename",
        ),
    ],
)
@pytest.mark.parametrize("event", ["pull_request", "push"])
def test_pr_selects_owners_and_consumers(repository: Path, path: str, expected: set[str], event: str) -> None:
    base = git(repository, "rev-parse", "HEAD")
    source = repository / path
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_text("fixture\n")
    git(repository, "add", "--", path)
    git(repository, "commit", "-qm", "change")
    assert route(repository, base, git(repository, "rev-parse", "HEAD"), event=event) == expected


@pytest.mark.parametrize("event", ["pull_request", "push"])
def test_skill_text_with_runtime_changes_keeps_package_checks(repository: Path, event: str) -> None:
    base = git(repository, "rev-parse", "HEAD")
    for relative in ("plugins/sarj-skills/skills/example/SKILL.md", "packages/python/src/rule.py"):
        source = repository / relative
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_text("fixture\n")
    git(repository, "add", "plugins", "packages")
    git(repository, "commit", "-qm", "skill and runtime change")
    assert route(repository, base, git(repository, "rev-parse", "HEAD"), event=event) == {
        "python",
        "standards",
        "docs",
        "codeql-python",
    }


def test_cross_package_rename_checks_old_and_new_owners(repository: Path) -> None:
    source = repository / "packages/python/fixture.py"
    source.parent.mkdir(parents=True)
    source.write_text("unchanged contents\n")
    git(repository, "add", "packages")
    git(repository, "commit", "-qm", "source")
    base = git(repository, "rev-parse", "HEAD")
    destination = repository / "packages/sql/fixture.py"
    destination.parent.mkdir()
    git(repository, "mv", str(source), str(destination))
    git(repository, "commit", "-qm", "move")
    assert route(repository, base, git(repository, "rev-parse", "HEAD")) == {
        "python",
        "sql",
        "standards",
        "docs",
        "codeql-python",
    }


@pytest.mark.parametrize(
    ("source_path", "owner", "local_linter", "security"),
    [
        ("packages/typescript/src/rules/new-rule.ts", "typescript", None, "codeql-javascript-typescript"),
        ("packages/python/src/new_rule.py", "python", "sarj-python-lint", "codeql-python"),
        ("packages/sql/src/new_rule.py", "sql", "sarj-sql-lint", "codeql-python"),
        ("packages/iac/src/new_rule.py", "iac", "sarj-iac-lint", "codeql-python"),
        (
            "packages/standards/src/sarj_standards/libs/linting/textlint.py",
            "standards",
            None,
            "codeql-python",
        ),
    ],
    ids=["typescript", "python", "sql", "iac", "text"],
)
def test_rule_with_generated_catalog_and_version_bump_skips_unrelated_jobs(
    repository: Path, source_path: str, owner: str, local_linter: str | None, security: str
) -> None:
    project = repository / "packages/standards/pyproject.toml"
    project.parent.mkdir(parents=True)
    project.write_text('[project]\nname = "code-standards"\nversion = "1.0.0"\n')
    lock = project.with_name("uv.lock")
    lock.write_text('[[package]]\nname = "code-standards"\nversion = "1.0.0"\nsource = { editable = "." }\n')
    if local_linter is not None:
        project.write_text(project.read_text() + f'dependencies = ["{local_linter}==1.0.0"]\n')
        lock.write_text(
            lock.read_text()
            + f'[[package]]\nname = "{local_linter}"\nversion = "1.0.0"\nsource = {{ editable = "../{owner}" }}\n'
        )
    git(repository, "add", "packages")
    git(repository, "commit", "-qm", "initial package")
    base = git(repository, "rev-parse", "HEAD")
    for path in (project, lock):
        path.write_text(path.read_text().replace("1.0.0", "1.1.0"))
    for relative in (
        source_path,
        "packages/standards/src/sarj_standards/schemas/rule-catalog.v1.json",
        "packages/standards/src/sarj_standards/configs/rule-inventory.v1.json",
        "packages/standards/src/sarj_standards/configs/cli-reference.v1.json",
        "apps/docs/src/generated/formatted-code.v1.json",
    ):
        source = repository / relative
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_text("fixture\n")
    git(repository, "add", "packages", "apps")
    git(repository, "commit", "-qm", "new rule and release metadata")
    assert route(repository, base, git(repository, "rev-parse", "HEAD")) == {
        owner,
        "standards",
        "docs",
        security,
    }


@pytest.mark.parametrize(
    ("filename", "before", "after"),
    [
        (
            "pyproject.toml",
            '[project]\nversion = "1"\ndependencies = ["semgrep==1"]\n',
            '[project]\nversion = "2"\ndependencies = ["semgrep==2"]\n',
        ),
        (
            "uv.lock",
            '[[package]]\nname = "semgrep"\nversion = "1"\n',
            '[[package]]\nname = "semgrep"\nversion = "2"\n',
        ),
        ("pyproject.toml", '[project]\nversion = "1"\n', "invalid toml"),
        ("pyproject.toml", '[project]\nversion = "1"\n', None),
        (
            "uv.lock",
            (
                '[[package]]\nname = "sarj-python-lint"\nversion = "1"\nsource = { editable = "../python" }\n'
                'dependencies = [{ name = "old-dependency" }]\n'
            ),
            (
                '[[package]]\nname = "sarj-python-lint"\nversion = "2"\nsource = { editable = "../python" }\n'
                'dependencies = [{ name = "new-dependency" }]\n'
            ),
        ),
        (
            "uv.lock",
            '[[package]]\nname = "sarj-python-lint"\nversion = "1"\nsource = { registry = "https://pypi.org/simple" }\n',
            '[[package]]\nname = "sarj-python-lint"\nversion = "2"\nsource = { registry = "https://pypi.org/simple" }\n',
        ),
    ],
    ids=["direct-dependency", "transitive-dependency", "malformed", "deleted", "local-dependency", "registry-linter"],
)
def test_dependency_changes_or_comparison_errors_keep_mobile(
    repository: Path, filename: str, before: str, after: str | None
) -> None:
    source = repository / "packages/standards" / filename
    source.parent.mkdir(parents=True)
    root_package = '[[package]]\nname = "code-standards"\nversion = "1"\nsource = { editable = "." }\n'
    prefix = root_package if filename == "uv.lock" else ""
    source.write_text(prefix + before)
    git(repository, "add", "packages")
    git(repository, "commit", "-qm", "initial dependencies")
    base = git(repository, "rev-parse", "HEAD")
    if after is None:
        source.unlink()
    else:
        source.write_text(prefix + after)
    git(repository, "add", "packages")
    git(repository, "commit", "-qm", "changed dependencies")
    assert "mobile" in route(repository, base, git(repository, "rev-parse", "HEAD"))


@pytest.mark.parametrize("event", ["push", "workflow_dispatch", "schedule"])
def test_non_pr_events_keep_complete_validation(repository: Path, event: str) -> None:
    assert route(repository, "", "", event=event) == SCOPES


@pytest.mark.parametrize("base", ["", "--help", "0" * 40])
def test_invalid_diff_fails_without_publishing_skip_outputs(repository: Path, base: str) -> None:
    output = repository / "scope-output"
    result = subprocess.run(
        ("bash", str(SCRIPT), "pull_request", base, git(repository, "rev-parse", "HEAD"), str(output)),
        cwd=repository,
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode != 0
    assert not output.exists()


@pytest.mark.parametrize(
    ("relative", "expected"),
    [
        ("packages/iac/last.py", {"iac", "standards", "docs", "codeql-python"}),
        ("plugins/sarj-skills/skills/example/SKILL.md", {"docs"}),
    ],
)
def test_deleting_the_last_package_file_still_selects_its_checks(
    repository: Path, relative: str, expected: set[str]
) -> None:
    source = repository / relative
    source.parent.mkdir(parents=True)
    source.write_text("fixture\n")
    git(repository, "add", "--", relative)
    git(repository, "commit", "-qm", "source")
    base = git(repository, "rev-parse", "HEAD")
    git(repository, "rm", str(source))
    git(repository, "commit", "-qm", "delete")
    assert route(repository, base, git(repository, "rev-parse", "HEAD")) == expected


def test_base_only_changes_do_not_trigger_unrelated_pr_checks(repository: Path) -> None:
    base = git(repository, "rev-parse", "HEAD")
    source = repository / "packages/python/rule.py"
    source.parent.mkdir(parents=True)
    source.write_text("fixture\n")
    git(repository, "add", "packages")
    git(repository, "commit", "-qm", "PR change")
    head = git(repository, "rev-parse", "HEAD")
    git(repository, "checkout", "--detach", base)
    workflow = repository / ".github/workflows/unrelated.yml"
    workflow.parent.mkdir(parents=True)
    workflow.write_text("fixture\n")
    git(repository, "add", ".github")
    git(repository, "commit", "-qm", "base advanced")
    assert route(repository, git(repository, "rev-parse", "HEAD"), head) == {
        "python",
        "standards",
        "docs",
        "codeql-python",
    }


class WorkflowStep(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(frozen=True, extra="ignore")
    name: str = ""
    condition: str = Field(default="", alias="if")
    run: str = ""
    env: dict[str, str] = Field(default_factory=dict)


class WorkflowJob(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(frozen=True, extra="ignore")
    needs: str | list[str] | None = None
    name: str = ""
    condition: str = Field(default="", alias="if")
    outputs: dict[str, str] = Field(default_factory=dict)
    steps: list[WorkflowStep] = Field(default_factory=list)
    concurrency: dict[str, str | bool] = Field(default_factory=dict)


class Workflow(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(frozen=True, extra="ignore")
    jobs: dict[str, WorkflowJob]


def workflow(name: str) -> Workflow:
    path = SCRIPT.parents[1] / "workflows" / name
    document: object = yaml.safe_load(path.read_text())  # pyright: ignore[reportAny] -- Pydantic validates the YAML boundary.
    return Workflow.model_validate(document)


def test_routing_failure_cannot_silently_skip_required_jobs() -> None:
    jobs = [job for job in workflow("ci.yml").jobs.values() if job.needs == "changes"]
    assert jobs
    for job in jobs:
        assert job.condition.startswith("${{ !cancelled() ")
        assert (
            job.condition.startswith("${{ !cancelled() && github.event_name")
            or job.condition == "${{ !cancelled() }}"
            or "needs.changes.result != 'success'" in job.condition
        )
        guard = job.steps[1]
        assert guard.condition == "needs.changes.result != 'success'"
        assert guard.run == "exit 1"


def test_only_verdict_jobs_keep_running_after_a_newer_push_cancels_the_run() -> None:
    jobs = workflow("ci.yml").jobs
    assert {name for name, job in jobs.items() if "always()" in job.condition} == {
        "standards",
        "packages-complete",
        "complete",
        "audit-report",
    }


def test_required_standards_gate_requires_both_lanes_and_routing() -> None:
    gate = workflow("ci.yml").jobs["standards"]
    assert gate.needs == ["changes", "static-analysis", "package-tests", "adoption-smoke"]
    assert gate.condition.startswith("always()")
    assert "needs.changes.result != 'success'" in gate.condition
    [guard] = [step for step in gate.steps if step.run]
    assert set(guard.condition.split(" || ")) == {
        "needs.changes.result != 'success'",
        "needs.static-analysis.result != 'success'",
        "needs.package-tests.result != 'success'",
        "needs.adoption-smoke.result != 'success'",
    }
    assert guard.run == "exit 1"


def test_required_matrix_checks_keep_their_names_when_unaffected() -> None:
    typescript = workflow("ci.yml").jobs["typescript"]
    assert typescript.condition == "${{ !cancelled() }}"
    assert {"needs.changes.outputs.typescript != 'false'" in step.condition for step in typescript.steps[2:]} == {True}
    assert workflow("ci.yml").jobs["portability-smoke"].name == "standards portability (ubuntu-26.04)"
    assert workflow("ci.yml").jobs["npm-audit"].name == "npm-audit (apps/docs)"


@pytest.mark.parametrize("job_name", ["portability-smoke", "adoption-smoke"])
def test_smoke_reuse_requires_complete_reviewed_ci_and_keeps_fresh_fallback(job_name: str) -> None:
    job = workflow("ci.yml").jobs[job_name]
    assert job.steps[1].condition == "needs.changes.result != 'success'"
    assert job.steps[1].run == "exit 1"
    summary = job.steps[2]
    assert summary.condition == "needs.changes.outputs.reviewed-ci == 'true'"
    assert summary.env == {"REVIEWED_RUN": "${{ needs.changes.outputs.reviewed-run }}"}
    assert "$REVIEWED_RUN" in summary.run
    assert summary.run.endswith('>>"$GITHUB_STEP_SUMMARY"')
    rule_local_summary = job.steps[3]
    assert (
        rule_local_summary.condition
        == "needs.changes.outputs.reviewed-ci != 'true' && needs.changes.outputs.rule-local == 'true'"
    )
    assert rule_local_summary.run.endswith('>>"$GITHUB_STEP_SUMMARY"')
    for step in job.steps[4:]:
        assert (
            step.condition
            == "needs.changes.outputs.reviewed-ci != 'true' && needs.changes.outputs.rule-local != 'true'"
        )
    assert any(step.run for step in job.steps[4:])


def test_minimum_runtime_and_codeql_run_fresh_after_merge_instead_of_on_pull_requests() -> None:
    ci = workflow("ci.yml")
    compatibility = ci.jobs["python-compatibility"]
    assert compatibility.condition.startswith(
        "${{ !cancelled() && github.event_name != 'pull_request' && github.event_name != 'push' && "
    )
    assert all("reviewed-ci" not in step.condition for step in compatibility.steps)
    for language in ("python", "javascript-typescript"):
        assert ci.jobs["changes"].outputs[f"codeql-{language}"] == (
            f"${{{{ github.event_name != 'pull_request' && steps.scope.outputs.codeql-{language} || 'false' }}}}"
        )


def test_private_reference_fetch_excludes_existing_main_history(repository: Path) -> None:
    ancestor = git(repository, "rev-parse", "HEAD")
    git(repository, "commit", "--allow-empty", "-qm", "main advanced")
    base = git(repository, "rev-parse", "HEAD")
    git(repository, "checkout", "--detach", ancestor)
    git(repository, "commit", "--allow-empty", "-qm", "PR change")
    head = git(repository, "rev-parse", "HEAD")
    workspace = repository / "workspace"
    workspace.mkdir()
    candidate = workspace / "candidate"
    git(repository, "clone", "--no-local", repository.as_uri(), str(candidate))
    [step] = [
        step for step in workflow("private-refs.yml").jobs["scan"].steps if step.name == "Fetch comparison commit"
    ]
    command = step.run.replace("https://github.com/${{ github.repository }}.git", repository.as_uri())
    subprocess.run(
        ("bash", "-c", command.replace("$BASE_SHA", base)),
        cwd=workspace,
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert git(candidate, "rev-list", f"{base}..{head}") == head
    assert git(candidate, "rev-parse", "--is-shallow-repository") == "false"


def test_skill_source_check_preserves_complete_rule_introduction_history(repository: Path) -> None:
    git(repository, "commit", "--allow-empty", "-qm", "comparison base")
    base = git(repository, "rev-parse", "HEAD")
    git(repository, "commit", "--allow-empty", "-qm", "skill changed")
    candidate = repository / "candidate"
    git(repository, "clone", "--no-local", repository.as_uri(), str(candidate))
    before = subprocess.run(("git", "cat-file", "-e", base), cwd=candidate, check=False, capture_output=True)
    assert before.returncode == 0
    [step] = [step for step in workflow("ci.yml").jobs["docs-build"].steps if step.name == "Check skill plugin source"]
    assert step.env["BASE_SHA"] == (
        "${{ github.event.pull_request.base.sha || github.event.merge_group.base_sha || github.event.before }}"
    )
    assert (
        step.condition == "needs.changes.outputs.reviewed-docs != 'true' && needs.changes.outputs.standards == 'false'"
        " && needs.changes.outputs.docs-artifacts != 'false'"
    )
    fetch, check = step.run.splitlines()
    subprocess.run(
        ("bash", "-eu", "-c", fetch),
        cwd=candidate,
        env={**credential_free_environment(), "BASE_SHA": base},
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert git(candidate, "rev-parse", f"{base}^{{commit}}") == base
    assert git(candidate, "rev-list", "--all", "--count") == "3"
    assert git(candidate, "rev-parse", "--is-shallow-repository") == "false"
    assert check.endswith("check plugins/sarj-skills")


def test_scheduled_ci_audits_every_package(repository: Path) -> None:
    assert route(repository, "", "", event="schedule") == SCOPES


def test_ci_detects_changes_once_and_never_deploys_on_schedule() -> None:
    workflows = SCRIPT.parents[1] / "workflows"
    assert (
        sum(path.read_text().count("bash .github/scripts/ci-select-scope.sh") for path in workflows.glob("*.yml")) == 1
    )
    assert SCRIPT.with_name("ci-select-scope.sh").read_text().count("bash .github/scripts/ci-scope.sh") == 1
    jobs = workflow("ci.yml").jobs
    assert jobs["changes"].name == "Detect affected checks"
    deploy = jobs["docs-deploy"]
    assert deploy.needs == ["docs-build", "npm-audit"]
    assert deploy.condition == (
        "github.ref == 'refs/heads/main' && (github.event_name == 'push' || github.event_name == 'workflow_dispatch')"
    )
    assert deploy.concurrency == {"group": "code-standards-docs-deploy", "queue": "max"}
    names = [step.name for step in deploy.steps]
    after = deploy.steps[names.index("Check whether a newer commit is already live") + 1 :]
    assert {"Deploy immutable build to Cloudflare Workers", "Verify deployed revision and catalog"} <= {
        step.name for step in after
    }
    assert {step.condition for step in after} == {"steps.live.outputs.superseded != 'true'"}


@pytest.mark.parametrize(
    ("health", "relation", "superseded"),
    [
        (json.dumps({"commit": "b" * 40}), "ahead", "true"),
        (json.dumps({"commit": "b" * 40}), "behind", "false"),
        (json.dumps({"commit": "b" * 40}), "identical", "false"),
        (json.dumps({"commit": "b" * 40}), "", "false"),
        (json.dumps({"commit": "main"}), "ahead", "false"),
        ("<html>", "ahead", "false"),
        ("", "ahead", "false"),
    ],
)
def test_docs_deploy_is_skipped_only_when_a_newer_commit_is_live(
    tmp_path: Path, health: str, relation: str, superseded: str
) -> None:
    for name, output in (("curl", health), ("gh", relation)):
        executable = tmp_path / "bin" / name
        executable.parent.mkdir(exist_ok=True)
        executable.write_text(f"#!/usr/bin/env bash\n[[ -n '{output}' ]] && echo '{output}'\n", encoding="utf-8")
        executable.chmod(0o755)
    environment = credential_free_environment()
    environment["PATH"] = str(tmp_path / "bin") + os.pathsep + environment.get("PATH", os.defpath)
    output_file = tmp_path / "output"
    environment |= {
        "DOCS_BASE_URL": "https://docs.example.invalid",
        "GITHUB_OUTPUT": str(output_file),
        "GITHUB_REPOSITORY": "owner/repo",
        "GITHUB_SHA": "a" * 40,
    }
    subprocess.run(
        ("bash", str(SCRIPT.with_name("ci-docs-superseded.sh"))),
        env=environment,
        check=True,
        capture_output=True,
        timeout=30,
    )
    assert output_file.read_text(encoding="utf-8") == f"superseded={superseded}\n"


@pytest.mark.parametrize(
    "case", ["success", "failed", "pending", "fork", "wrong-sha", "pr", "missing", "latest-failed"]
)
def test_incremental_checks_require_successful_exact_main_baseline(tmp_path: Path, case: str) -> None:
    sha = "a" * 40
    run = {
        "id": 1,
        "head_sha": "b" * 40 if case == "wrong-sha" else sha,
        "event": "pull_request" if case == "pr" else "push",
        "head_branch": "main",
        "head_repository": {"full_name": "fork/repo" if case == "fork" else "owner/repo"},
        "path": ".github/workflows/ci.yml",
        "conclusion": {"failed": "failure", "pending": None}.get(case, "success"),
    }
    runs = [] if case == "missing" else [run]
    if case == "latest-failed":
        runs.append({**run, "id": 2, "conclusion": "failure"})
    response = tmp_path / "response.json"
    response.write_text(json.dumps({"workflow_runs": runs}), encoding="utf-8")
    executable = tmp_path / "bin/gh"
    executable.parent.mkdir()
    executable.write_text('#!/usr/bin/env bash\ncat "$CI_TEST_RESPONSE"\n', encoding="utf-8")
    executable.chmod(0o755)
    environment = credential_free_environment()
    environment["PATH"] = str(executable.parent) + os.pathsep + environment.get("PATH", os.defpath)
    environment["CI_TEST_RESPONSE"] = str(response)
    result = subprocess.run(
        ("bash", str(SCRIPT.with_name("ci-base-certified.sh")), "owner/repo", sha),
        env=environment,
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert (result.returncode == 0) is (case == "success")
    assert not result.stdout


def test_ci_completion_runs_beside_package_qualification_and_covers_its_jobs() -> None:
    jobs = workflow("ci.yml").jobs
    terminal, packages = jobs["complete"].needs, jobs["packages-complete"].needs
    assert isinstance(terminal, list)
    assert isinstance(packages, list)
    assert {*packages, "standards"} <= set(terminal)
    assert "packages-complete" not in terminal


@pytest.mark.parametrize(
    ("result", "accepted"), [("success", True), ("skipped", True), ("failure", False), ("cancelled", False)]
)
def test_ci_completion_covers_every_job_and_rejects_failures(result: str, accepted: bool) -> None:
    jobs = workflow("ci.yml").jobs
    terminal = jobs["complete"]
    assert terminal.name == "CI complete"
    assert isinstance(terminal.needs, list)
    assert set(terminal.needs) == set(jobs) - {"complete", "audit-report", "packages-complete"}
    assert jobs["audit-report"].needs == "complete"
    assert terminal.condition == "always()"
    [step] = [step for step in terminal.steps if step.run and step.name == "Require all selected checks to succeed"]
    # GitHub defines needs.<job>.result as this closed four-value set:
    # https://docs.github.com/en/actions/reference/workflows-and-actions/contexts#needs-context
    assert step.run == "exit 1"
    assert step.condition == "contains(needs.*.result, 'failure') || contains(needs.*.result, 'cancelled')"
    rejected = {
        term.removeprefix("contains(needs.*.result, '").removesuffix("')") for term in step.condition.split(" || ")
    }
    for key in terminal.needs:
        candidate = dict.fromkeys(terminal.needs, "success") | {key: result}
        triggers_guard = not rejected.isdisjoint(candidate.values())
        previous_gate_accepts = all(value in {"success", "skipped"} for value in candidate.values())
        assert triggers_guard is not previous_gate_accepts
        assert previous_gate_accepts is accepted


@pytest.mark.parametrize("kind", list(CheckKind))
def test_analysis_certificate_records_checked_tree_and_comparison_base(repository: Path, kind: CheckKind) -> None:
    base = git(repository, "rev-parse", "HEAD")
    (repository / "source.py").write_text("VALUE = 1\n")
    git(repository, "add", "source.py")
    git(repository, "commit", "-qm", "checked source")
    event = repository / "event.json"
    event.write_text(json.dumps({"pull_request": {"base": {"sha": base}}}))
    destination = repository / "certificate"
    environment = credential_free_environment()
    environment.update(
        {
            "GITHUB_REPOSITORY": "owner/repo",
            "GITHUB_EVENT_PATH": str(event),
            "GITHUB_RUN_ID": "7",
            "GITHUB_RUN_ATTEMPT": "2",
        }
    )
    subprocess.run(
        ("bash", str(SCRIPT.with_name("ci-record-analysis.sh")), kind, str(destination)),
        cwd=repository,
        env=environment,
        check=True,
        capture_output=True,
        timeout=30,
    )
    proof = AnalysisProof.model_validate_json((destination / "proof.json").read_text())
    assert proof.source_commit == git(repository, "rev-parse", "HEAD")
    assert proof.tree == git(repository, "rev-parse", "HEAD^{tree}")
    assert proof.comparison_base == base
    assert proof.kind == kind
    assert proof.run_id == 7
    assert proof.run_attempt == 2


@pytest.mark.parametrize("failed", ["git", "event-json"])
def test_analysis_certificate_does_not_mask_metadata_failure(repository: Path, failed: str) -> None:
    event = repository / "event.json"
    event.write_text("broken JSON" if failed == "event-json" else '{"pull_request":{"base":{"sha":"base"}}}')
    environment = credential_free_environment()
    environment.update(
        {
            "GITHUB_REPOSITORY": "owner/repo",
            "GITHUB_EVENT_PATH": str(event),
            "GITHUB_RUN_ID": "7",
            "GITHUB_RUN_ATTEMPT": "2",
        }
    )
    if failed == "git":
        executable = repository / "bin/git"
        executable.parent.mkdir()
        executable.write_text("#!/usr/bin/env bash\nexit 7\n")
        executable.chmod(0o755)
        environment["PATH"] = str(executable.parent) + os.pathsep + environment.get("PATH", os.defpath)
    destination = repository / "certificate"
    result = subprocess.run(
        ("bash", str(SCRIPT.with_name("ci-record-analysis.sh")), "static", str(destination)),
        cwd=repository,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert result.returncode != 0
    assert not (destination / "proof.json").exists()


def test_pull_requests_check_changed_modules_and_their_imports_before_the_proof() -> None:
    steps = workflow("ci.yml").jobs["static-analysis"].steps
    names = [step.name for step in steps]
    related = steps[names.index("Check changed modules and the modules they import")]
    assert related.condition == steps[names.index("Check changed files against repository standards")].condition
    assert related.run == "bash ../../.github/scripts/ci-check-related-sources.sh"
    changed_rules = steps[names.index("Check every file with the changed rules")]
    assert changed_rules.condition == related.condition
    assert changed_rules.run == "bash ../../.github/scripts/ci-check-changed-rules.sh"
    assert max(map(steps.index, (related, changed_rules))) < names.index("Record the successfully checked PR tree")


def test_wheel_tests_of_a_rule_pull_request_are_no_proof_for_main() -> None:
    steps = {step.name: step.condition for step in workflow("ci.yml").jobs["package-tests"].steps}
    for name in ("Record the successfully tested PR wheel bytes", "Keep immutable reviewed distributions"):
        assert "steps.plan.outputs.rule-local != 'true'" in steps[name]


def test_related_check_reads_the_source_folders_that_main_checks() -> None:
    script = SCRIPT.with_name("ci-check-related-sources.sh").read_text()
    manifest = SCRIPT.parents[2].joinpath(".sarj-standards.toml").read_text()
    sources = re.search(r"^sources=\((.+)\)$", script, re.MULTILINE)
    assert sources is not None
    assert sources[1].split() == re.findall(r'^  "(packages/\w+/src)",$', manifest, re.MULTILINE)
    folders = re.findall(r'^  "(packages/\w+/(?:src|tests))",$', manifest, re.MULTILINE)
    pattern = "packages/{contracts,python,sql,iac,standards}/{src,tests}"
    printed = subprocess.run(("bash", "-c", f"echo {pattern}"), check=True, capture_output=True, text=True, timeout=30)
    assert sorted(printed.stdout.split()) == sorted(folders)
    assert pattern in script
    assert pattern in SCRIPT.with_name("ci-check-changed-rules.sh").read_text()


def test_related_check_leaves_out_what_main_changed_meanwhile(tmp_path: Path) -> None:
    source = tmp_path / "packages/python/src"
    git(tmp_path, "init", "--quiet", "--initial-branch=main")
    identity = ("-c", "user.name=Test", "-c", "user.email=test@example.com")
    git(tmp_path, *identity, "commit", "--quiet", "--allow-empty", "--message=base")
    for branch, name in (("change", "mine.py"), ("main", "theirs.py")):
        git(tmp_path, "checkout", "--quiet", "-B", branch, "main")
        source.mkdir(parents=True, exist_ok=True)
        source.joinpath(name).touch()
        git(tmp_path, "add", ".")
        git(tmp_path, *identity, "commit", "--quiet", f"--message={branch}")
    git(tmp_path, *identity, "merge", "--quiet", "--no-edit", "change")
    uv = tmp_path / "bin/uv"
    uv.parent.mkdir()
    uv.write_text('#!/usr/bin/env bash\n[[ "$*" == *" analyze "* ]] && echo "${@: -1}" || cat\n')
    uv.chmod(0o755)
    printed = subprocess.run(
        ("bash", str(SCRIPT.with_name("ci-check-related-sources.sh"))),
        cwd=tmp_path,
        env={"PATH": f"{uv.parent}:{os.defpath}"},
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    ).stdout
    assert printed == "packages/python/src/mine.py\n"


def test_changed_rules_check_every_file_and_the_files_that_suppress_them(tmp_path: Path) -> None:
    identity = ("-c", "user.name=Test", "-c", "user.email=test@example.com")
    rules = {
        "python/src/lint/rules/kept.py": '    id = "kept"\n    code = "SARJ402"\n',
        "python/src/lint/rules/removed.py": '    id = "removed"\n    code = "SARJ002"\n',
        "sql/src/lint/rules/other.py": '    id: ClassVar[str] = "other"\n    code = "SARJ003"\n',
        "standards/src/sarj_standards/libs/linting/text_rules/prose.py": '    id = "prose"\n',
        "python/src/lint/rules/_shared.py": "",
    }
    suppressing = {
        "standards/tests/test_a.py": "x = 1  # sarj-noqa: SARJ429, SARJ402 -- reason\n",
        "standards/tests/test_b.py": "x = 1  # sarj-noqa: SARJ429 -- SARJ4020\n",
    }
    git(tmp_path, "init", "--quiet", "--initial-branch=main")
    for name, text in {**rules, **suppressing}.items():
        path = tmp_path / "packages" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    git(tmp_path, "add", ".")
    git(tmp_path, *identity, "commit", "--quiet", "--message=base")
    for name, text in rules.items():
        (tmp_path / "packages" / name).write_text(text + "# changed\n")
    (tmp_path / "packages/python/src/lint/rules/removed.py").unlink()
    git(tmp_path, *identity, "commit", "--quiet", "--all", "--message=change")
    uv = tmp_path / "bin/uv"
    uv.parent.mkdir()
    uv.write_text('#!/usr/bin/env bash\ncase "$*" in *related_sources*) cat;; *) echo "${@:8}"; exit 1;; esac\n')
    uv.chmod(0o755)
    printed: dict[str, list[str]] = {}
    for script in ("ci-check-changed-rules.sh", "ci-check-related-sources.sh"):
        result = subprocess.run(
            ("bash", str(SCRIPT.with_name(script))),
            cwd=tmp_path,
            env={"PATH": f"{uv.parent}:{os.defpath}"},
            check=False,
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert result.returncode == 1, result.stderr
        printed[script] = result.stdout.splitlines()
    assert printed["ci-check-changed-rules.sh"][0] == "--rule python:kept --rule sql:other --rule text:prose ."
    assert "::error::" in printed["ci-check-changed-rules.sh"][1]
    assert printed["ci-check-related-sources.sh"][0].split() == [
        "packages/python/src/lint/rules/_shared.py",
        "packages/python/src/lint/rules/kept.py",
        "packages/sql/src/lint/rules/other.py",
        "packages/standards/src/sarj_standards/libs/linting/text_rules/prose.py",
        "packages/standards/tests/test_a.py",
    ]


def test_related_sources_are_changed_modules_and_what_they_import(tmp_path: Path) -> None:
    changed = tmp_path / "a/src/a/changed.py"
    modules = [tmp_path / "a/src/a" / name for name in ("sibling.py", "parent.py", "unrelated.py")]
    other = tmp_path / "b/src/b/other.py"
    for path in (*modules, other):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    changed.write_text(
        "import os\nfrom . import sibling\nfrom a.parent import name\n\ndef late():\n    import b.other\n"
    )
    printed = subprocess.run(
        (sys.executable, str(SCRIPT.with_name("ci_related_sources.py")), "--source=a/src", "--source=b/src"),
        input="a/src/a/changed.py\na/src/a/deleted.py\na/src/a/data.json\ntools/loose.py\n",
        cwd=tmp_path,
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    ).stdout
    assert printed.split() == ["a/src/a/changed.py", "a/src/a/parent.py", "a/src/a/sibling.py", "b/src/b/other.py"]


@pytest.mark.parametrize("failed", ["none", "ruff", "ruff-helpers", "types", "dogfood", "shellcheck", "shfmt"])
def test_parallel_static_gate_propagates_every_background_failure(tmp_path: Path, failed: str) -> None:
    job = workflow("ci.yml").jobs["static-analysis"]
    steps = [
        step
        for step in job.steps
        if step.name in {"Lint, typecheck, and native shell checks", "Check repository standards"}
    ]
    assert len(steps) == 2
    assert all(step.condition.startswith("needs.changes.outputs.reviewed-static != 'true'") for step in steps)
    [scoped] = [step for step in job.steps if step.name == "Check changed files against repository standards"]
    assert scoped.condition == (
        "needs.changes.outputs.reviewed-static != 'true' && github.event_name == 'pull_request'"
    )
    assert steps[1].condition.endswith("&& github.event_name != 'pull_request'")
    assert scoped.run.endswith("check --trust-repository-code --jobs 2")
    [certificate] = [step for step in job.steps if step.name == "Record the successfully checked PR tree"]
    assert job.steps.index(steps[1]) < job.steps.index(scoped) < job.steps.index(certificate)
    executable = tmp_path / "bin/uv"
    executable.parent.mkdir()
    executable.write_text(
        "#!/usr/bin/env bash\n"
        'case "$*" in\n'
        '  "run ruff check src/ tests/"*) label=ruff ;;\n'
        '  "run ruff check ../../.github/scripts/"*) label=ruff-helpers ;;\n'
        '  "run basedpyright src/ tests/ "*) label=types ;;\n'
        '  "run python -m sarj_standards.libs.repository.shell_checks --root ../.. --tool shellcheck") label=shellcheck ;;\n'
        '  "run python -m sarj_standards.libs.repository.shell_checks --root ../.. --tool shfmt") label=shfmt ;;\n'
        '  "run code-standards --root ../.. check --trust-repository-code --jobs 2 .") label=dogfood ;;\n'
        "  *) exit 99 ;;\n"
        "esac\n"
        'printf "%s\\n" "$label" >> "$CHECK_LOG"\n'
        '[[ "$label" != "$FAILED" ]]\n'
    )
    executable.chmod(0o755)
    native_launcher = executable.with_name("mise")
    native_launcher.write_text(
        "#!/usr/bin/env bash\n"
        '[[ "$MISE_OFFLINE" == true ]] || exit 98\n'
        'case "$*" in\n'
        '  "--no-config --no-env --no-hooks exec aqua:koalaman/shellcheck@0.12.0 -- "*) label=shellcheck ;;\n'
        '  "--no-config --no-env --no-hooks exec aqua:mvdan/sh@3.14.1 -- "*) label=shfmt ;;\n'
        "  *) exit 99 ;;\n"
        "esac\n"
        '[[ "$label" != "$FAILED" ]]\n'
    )
    native_launcher.chmod(0o755)
    scripts = tmp_path / ".github/scripts"
    scripts.mkdir(parents=True)
    scripts.joinpath("ci-static-analysis.sh").write_text(SCRIPT.with_name("ci-static-analysis.sh").read_text())
    workdir = tmp_path / "packages/standards"
    workdir.mkdir(parents=True)
    summary = tmp_path / "summary"
    environment = credential_free_environment()
    environment.update(
        {
            "PATH": str(executable.parent) + os.pathsep + environment.get("PATH", os.defpath),
            "FAILED": failed,
            "GITHUB_STEP_SUMMARY": str(summary),
            "CHECK_LOG": str(tmp_path / "checks.log"),
        }
    )

    def run_step(step: WorkflowStep) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ("bash", "-eu", "-o", "pipefail", "-c", step.run),
            cwd=workdir,
            env=environment,
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )

    result = static = run_step(steps[0])
    if result.returncode == 0:
        result = run_step(steps[1])
    assert result.returncode == (0 if failed == "none" else 1), result.stderr
    named = {
        "ruff": "Ruff",
        "ruff-helpers": "Ruff release helpers",
        "types": "Typecheck",
        "shellcheck": "ShellCheck",
        "shfmt": "ShellFormat",
    }
    assert static.stdout.splitlines() == ([f"::error::Failed: {named[failed]}"] if failed in named else [])
    assert len(summary.read_text().splitlines()) == 5
    checks = (tmp_path / "checks.log").read_text().splitlines()
    assert checks.count("dogfood") == (1 if failed in {"none", "dogfood"} else 0)


@dataclass(frozen=True, slots=True)
class _PythonChecks:
    pytest: str
    typed: set[str]


def _python_test_command(root: Path, *, event: str = "pull_request", base: str = "") -> _PythonChecks:
    package = root / "packages/python"
    executable = root / "bin/uv"
    executable.parent.mkdir(exist_ok=True)
    executable.write_text('#!/usr/bin/env bash\nprintf "%s\\n" "$*" >> "$UV_LOG"\n')
    executable.chmod(0o755)
    environment = credential_free_environment()
    environment.update(
        {
            "PATH": str(executable.parent) + os.pathsep + environment.get("PATH", os.defpath),
            "UV_LOG": str(root / "uv.log"),
        }
    )
    head = git(root, "rev-parse", "HEAD")
    subprocess.run(
        ("bash", str(SCRIPT.with_name("ci-python-tests.sh")), event, base or git(root, "rev-parse", "HEAD~1"), head),
        cwd=package,
        env=environment,
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )
    commands = (root / "uv.log").read_text().splitlines()
    typed = next((command.split()[2:] for command in commands if command.startswith("run basedpyright")), None)
    return _PythonChecks(
        pytest=next(command for command in commands if "pytest" in command),
        typed={"none"} if typed is None else set(typed) or {"all"},
    )


def _python_package(root: Path) -> None:
    package = root / "packages/python"
    for path, content in (
        ("pyproject.toml", '[project]\nversion = "1.0.0"\ndependencies = []\n'),
        ("src/sarj_python_lint/__main__.py", "from sarj_python_lint.rules._engine import VALUE\n"),
        ("src/sarj_python_lint/_rule_descriptors.py", ""),
        ("src/sarj_python_lint/rules/one_rule.py", ""),
        ("src/sarj_python_lint/rules/other_rule.py", "from sarj_python_lint.rules._shared import VALUE\n"),
        ("src/sarj_python_lint/rules/_shared.py", ""),
        ("src/sarj_python_lint/rules/_engine.py", ""),
        ("tests/test_registry.py", ""),
        ("tests/test_perf.py", ""),
        ("tests/rules/test_one_rule.py", ""),
        ("tests/rules/test_other_rule.py", ""),
    ):
        (package / path).parent.mkdir(parents=True, exist_ok=True)
        (package / path).write_text(content)
    git(root, "add", ".")
    git(root, "commit", "-qm", "package")


_MATRIX = "-k not test_every_safe_fixer_preserves_unrelated_quoted_shadow_source"
_CROSS_CUTTING = f"--dist worksteal {_MATRIX} tests/test_registry.py"
_FOCUSED_RULE = f"--dist worksteal {_MATRIX} or SARJ001 tests/test_registry.py tests/rules/test_one_rule.py"
_BROAD = f"--dist worksteal {_MATRIX} --ignore=tests/test_perf.py"
_COMPLETE = "--dist worksteal"
_RULES = "src/sarj_python_lint/rules"


@pytest.mark.parametrize(
    ("changed", "content", "selection", "typed"),
    [
        (
            f"{_RULES}/one_rule.py",
            'class OneRule:\n    code: str = "SARJ001"\n',
            _FOCUSED_RULE,
            {f"{_RULES}/one_rule.py", "tests/rules/test_one_rule.py"},
        ),
        ("pyproject.toml", '[project]\nversion = "1.1.0"\ndependencies = []\n', _CROSS_CUTTING, {"none"}),
        ("pyproject.toml", '[project]\nversion = "1.0.0"\ndependencies = ["x"]\n', _BROAD, {"all"}),
        (
            f"{_RULES}/_shared.py",
            "VALUE = 1\n",
            f"{_CROSS_CUTTING} tests/rules/test_other_rule.py",
            {f"{_RULES}/_shared.py", f"{_RULES}/other_rule.py", "tests/rules/test_other_rule.py"},
        ),
        (f"{_RULES}/_engine.py", "VALUE = 1\n", _BROAD, {"all"}),
        (
            "src/sarj_python_lint/_rule_descriptors.py",
            "VALUE = 1\n",
            _CROSS_CUTTING,
            {"src/sarj_python_lint/_rule_descriptors.py"},
        ),
        ("tests/test_registry.py", "VALUE = 1\n", _BROAD, {"all"}),
        ("../../.basedpyright-strict.json", "{}\n", _CROSS_CUTTING, {"all"}),
    ],
    ids=[
        "rule",
        "version-only",
        "dependency",
        "shared-helper",
        "engine-helper",
        "descriptors",
        "shared-test",
        "root-config",
    ],
)
def test_python_package_pull_requests_run_only_affected_tests(
    repository: Path, *, changed: str, content: str, selection: str, typed: set[str]
) -> None:
    _python_package(repository)
    (repository / "packages/python" / changed).write_text(content)
    git(repository, "add", ".")
    git(repository, "commit", "-qm", "change")
    assert _python_test_command(repository) == _PythonChecks(
        pytest=f"run --with pytest-xdist==3.9.0 pytest -q -n auto {selection}", typed=typed
    )


def test_python_package_pushes_run_the_complete_suite(repository: Path) -> None:
    _python_package(repository)
    (repository / f"packages/python/{_RULES}/one_rule.py").write_text("VALUE = 1\n")
    git(repository, "commit", "-qam", "change")
    assert _python_test_command(repository, event="push") == _PythonChecks(
        pytest=f"run --with pytest-xdist==3.9.0 pytest -q -n auto {_COMPLETE}", typed={"all"}
    )


def _select_scope(root: Path, *, event: str, base: str, head: str, certified: str) -> dict[str, str]:
    scripts = root / ".github/scripts"
    scripts.mkdir(parents=True, exist_ok=True)
    for name in ("ci-select-scope.sh", "ci-scope.sh", "ci-base-certified.sh", "ci-release-metadata-only.py"):
        shutil.copy2(SCRIPT.with_name(name), scripts / name)
    executable = root / "bin/gh"
    executable.parent.mkdir(exist_ok=True)
    executable.write_text(
        "#!/usr/bin/env bash\n"
        'sha=$(printf "%s\\n" "$@" | sed -n "s/^head_sha=//p")\n'
        "sha=${sha:-$CERTIFIED}\n"
        'conclusion=$([[ "$sha" == "$CERTIFIED" ]] && echo success || echo failure)\n'
        'printf \'{"workflow_runs":[{"id":1,"head_sha":"%s","event":"push","head_branch":"main",'
        '"head_repository":{"full_name":"owner/repo"},"path":".github/workflows/ci.yml","conclusion":"%s"}]}\' '
        '"$sha" "$conclusion"\n',
        encoding="utf-8",
    )
    executable.chmod(0o755)
    output = root / "select-output"
    environment = credential_free_environment()
    environment.update(
        {
            "PATH": str(executable.parent) + os.pathsep + environment.get("PATH", os.defpath),
            "CERTIFIED": certified,
            "EVENT_NAME": event,
            "BASE_SHA": base,
            "HEAD_SHA": head,
            "GITHUB_REPOSITORY": "owner/repo",
            "GITHUB_OUTPUT": str(output),
        }
    )
    subprocess.run(
        ("bash", ".github/scripts/ci-select-scope.sh"),
        cwd=root,
        env=environment,
        check=True,
        capture_output=True,
        text=True,
        timeout=60,
    )
    return dict(line.split("=", 1) for line in output.read_text().splitlines())


def _commit_file(root: Path, name: str) -> str:
    (root / name).parent.mkdir(parents=True, exist_ok=True)
    (root / name).write_text("VALUE = 0\n")
    git(root, "add", name)
    git(root, "commit", "-qm", name)
    return git(root, "rev-parse", "HEAD")


@pytest.mark.parametrize("certified_index", [0, 1, None], ids=["base", "ancestor", "none"])
def test_uncertified_push_base_compares_from_the_nearest_certified_main_ancestor(
    repository: Path, certified_index: int | None
) -> None:
    ancestor = _commit_file(repository, "packages/sql/src/a.py")
    base = _commit_file(repository, "packages/python/src/b.py")
    head = _commit_file(repository, "packages/iac/src/c.py")
    certified = {0: base, 1: ancestor, None: "0" * 40}[certified_index]

    outputs = _select_scope(repository, event="push", base=base, head=head, certified=certified)

    expected_event = "uncertified-base" if certified_index is None else "push"
    expected_base = base if certified_index is None else certified
    assert (outputs["test-event"], outputs["comparison-base"]) == (expected_event, expected_base)
    assert (outputs["python"], outputs["iac"]) == ("false" if certified_index == 0 else "true", "true")


def test_pull_request_compares_from_its_merge_base_even_when_main_is_uncertified(repository: Path) -> None:
    _commit_file(repository, "packages/sql/src/a.py")
    base = _commit_file(repository, "packages/python/src/b.py")
    head = _commit_file(repository, "packages/iac/src/c.py")

    outputs = _select_scope(repository, event="pull_request", base=base, head=head, certified="0" * 40)

    assert (outputs["test-event"], outputs["comparison-base"]) == ("pull_request", base)
    assert (outputs["python"], outputs["sql"], outputs["iac"]) == ("false", "false", "true")


@pytest.mark.parametrize(
    ("event", "path", "build", "artifacts"),
    [
        pytest.param("pull_request", "packages/python/src/sarj_python_lint/rules/rule.py", "false", "true", id="rule"),
        pytest.param("pull_request", "apps/docs/src/generated/formatted-code.v1.json", "false", "true", id="generated"),
        pytest.param("pull_request", "apps/docs/src/content/guide.mdx", "true", "true", id="site-source"),
        pytest.param("pull_request", ".github/workflows/ci.yml", "true", "true", id="workflow"),
        pytest.param("pull_request", ".github/scripts/verify-docs.sh", "true", "true", id="docs-script"),
        pytest.param(
            "pull_request", ".github/scripts/release-stamp-report.sh", "false", "true", id="script-docs-never-run"
        ),
        pytest.param("pull_request", "AGENTS.md", "false", "false", id="root-document"),
        pytest.param("push", "packages/python/src/sarj_python_lint/rules/rule.py", "true", "true", id="main-push"),
        pytest.param("push", "AGENTS.md", "true", "true", id="main-push-root-document"),
    ],
)
def test_documentation_site_builds_when_a_pull_request_changes_site_sources(
    repository: Path, event: str, path: str, build: str, artifacts: str
) -> None:
    for entrypoint in (".github/workflows/ci.yml", "Makefile", "apps/docs/package.json"):
        (repository / entrypoint).parent.mkdir(parents=True, exist_ok=True)
        (repository / entrypoint).write_bytes((SCRIPT.parents[2] / entrypoint).read_bytes())
        git(repository, "add", entrypoint)
    git(repository, "commit", "-qm", "documentation entrypoints")
    base = git(repository, "rev-parse", "HEAD")
    (repository / path).parent.mkdir(parents=True, exist_ok=True)
    (repository / path).write_text("changed\n")
    git(repository, "add", path)
    git(repository, "commit", "-qm", "change")
    output = repository / "site-output"
    environment = credential_free_environment()
    environment.update(
        {
            "DOCS_SITE_EVENT": event,
            "DOCS_SITE_BASE": base,
            "DOCS_SITE_HEAD": git(repository, "rev-parse", "HEAD"),
            "GITHUB_OUTPUT": str(output),
        }
    )
    subprocess.run(
        ("bash", str(SCRIPT.with_name("ci-docs-site-scope.sh"))),
        cwd=repository,
        env=environment,
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert output.read_text() == f"build={build}\nartifacts={artifacts}\n"


@pytest.mark.parametrize(
    ("event", "path", "expected"),
    [
        pytest.param("pull_request", "packages/python/src/sarj_python_lint/rules/rule.py", "true", id="python-rule"),
        pytest.param("pull_request", "packages/typescript/src/rules/rule.ts", "true", id="typescript-rule"),
        pytest.param(
            "pull_request", "packages/standards/src/sarj_standards/configs/rule-ledger.json", "true", id="rule-ledger"
        ),
        pytest.param("pull_request", "packages/standards/src/sarj_standards/api.py", "false", id="standards-runtime"),
        pytest.param("pull_request", "packages/typescript/package.json", "false", id="typescript-manifest"),
        pytest.param("push", "packages/python/src/sarj_python_lint/rules/rule.py", "false", id="main-push"),
        pytest.param(
            "release-stamp", "packages/python/src/sarj_python_lint/rules/rule.py", "false", id="release-stamp"
        ),
    ],
)
def test_rule_local_smoke_scope_only_skips_rule_local_pull_requests(
    repository: Path, event: str, path: str, expected: str
) -> None:
    base = git(repository, "rev-parse", "HEAD")
    (repository / path).parent.mkdir(parents=True, exist_ok=True)
    (repository / path).write_text("changed\n")
    git(repository, "add", path)
    git(repository, "commit", "-qm", "change")
    output = repository / "rule-local-output"
    environment = credential_free_environment()
    environment.update(
        {
            "RULE_LOCAL_EVENT": event,
            "RULE_LOCAL_BASE": base,
            "RULE_LOCAL_HEAD": git(repository, "rev-parse", "HEAD"),
            "GITHUB_OUTPUT": str(output),
        }
    )
    subprocess.run(
        ("bash", str(SCRIPT.with_name("ci-rule-local-scope.sh"))),
        cwd=repository,
        env=environment,
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert output.read_text() == f"rule-local={expected}\n"


@pytest.mark.parametrize("failed", ["none", "pytest", "precommit"])
def test_parallel_portability_smoke_propagates_every_failure(tmp_path: Path, failed: str) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake_uv = bin_dir / "uv"
    fake_uv.write_text('#!/usr/bin/env bash\n[[ "$FAILED" != pytest ]]\n')
    fake_uv.chmod(0o755)
    scripts = tmp_path / ".github/scripts"
    scripts.mkdir(parents=True)
    scripts.joinpath("ci-portability-smoke.sh").write_text(SCRIPT.with_name("ci-portability-smoke.sh").read_text())
    scripts.joinpath("ci-precommit-smoke.sh").write_text('#!/usr/bin/env bash\n[[ "$FAILED" != precommit ]]\n')
    workdir = tmp_path / "packages/standards"
    workdir.mkdir(parents=True)
    environment = credential_free_environment()
    environment.update(
        {
            "PATH": str(bin_dir) + os.pathsep + environment.get("PATH", os.defpath),
            "FAILED": failed,
            "GITHUB_STEP_SUMMARY": str(tmp_path / "summary"),
        }
    )
    result = subprocess.run(
        ("bash", "../../.github/scripts/ci-portability-smoke.sh"),
        cwd=workdir,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert result.returncode == (0 if failed == "none" else 1), result.stderr


def test_native_tool_setup_passes_github_token_and_complete_guards_reviewed_ci() -> None:
    ci = workflow("ci.yml")
    assert all(
        any(
            step.name == "Install and attest applicable native tools"
            and step.env.get("GITHUB_TOKEN") == "${{ github.token }}"
            for step in ci.jobs[job_name].steps
        )
        for job_name in ("static-analysis", "adoption-smoke")
    )
    assert {
        "needs.changes.outputs.rule-local != 'true'" in step.condition for step in ci.jobs["complete"].steps[2:]
    } == {True}
