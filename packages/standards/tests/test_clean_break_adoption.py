from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from sarj_standards._meta import CONFIGS_DIR
from sarj_standards.libs.adoption import doctor, launcher, manifest, scaffold
from sarj_standards.libs.json_boundary import parse_unique_json
from sarj_standards.libs.linting import runner
from sarj_standards.libs.repository import cli_reference_artifact


if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize("name", [".ruff.toml", "ruff.toml"])
def test_setup_rejects_standalone_ruff_config_that_would_shadow_pyproject(tmp_path: Path, name: str) -> None:
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'example'\nversion = '1'\n", encoding="utf-8")
    (tmp_path / name).write_text("line-length = 88\n", encoding="utf-8")

    plan = scaffold.build_plan(tmp_path, force=False)

    assert any("standalone config" in error and name in error for error in plan.errors)
    assert not any(path.name == "pyproject.toml" for path, _contents in (*plan.writes, *plan.edits))


def test_doctor_reports_standalone_ruff_config_that_bypasses_adopted_chain(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(
        '[tool.ruff]\nextend = ".ruff-strict.toml"\n',
        encoding="utf-8",
    )
    (tmp_path / "ruff.toml").write_text("line-length = 88\n", encoding="utf-8")
    (tmp_path / ".ruff-strict.toml").write_bytes((CONFIGS_DIR / "ruff.strict.toml").read_bytes())
    adopted = manifest.Manifest(
        version=manifest.adopted_version(),
        configs=("ruff",),
        python_dest=".",
        typescript_dest=".",
        hook_manager="none",
    )
    (tmp_path / manifest.MANIFEST_NAME).write_text(adopted.render(), encoding="utf-8")

    findings = doctor.diagnose(tmp_path)

    assert "doctor.ruff.ambiguous-config" in {finding.id for finding in findings}


@pytest.mark.parametrize("name", ["client.gen.ts", "client.generated.ts"])
def test_explicit_generated_client_file_is_ignored_like_directory_discovery(tmp_path: Path, name: str) -> None:
    generated = tmp_path / name
    generated.write_text("export const generated = true;\n", encoding="utf-8")

    assert runner.group_paths([str(generated)]) == runner.GroupedPaths()


def test_explicit_hands_off_generated_client_is_ignored(tmp_path: Path) -> None:
    generated = tmp_path / "client.py"
    generated.write_text("# AUTO-GENERATED; DO NOT EDIT.\nvalue = 1\n", encoding="utf-8")

    assert runner.group_paths([str(generated)]) == runner.GroupedPaths()


def test_setup_does_not_treat_a_direct_standards_command_as_canonical_ci(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'example'\nversion = '1'\n", encoding="utf-8")
    workflow = tmp_path / ".github" / "workflows" / "quality.yml"
    workflow.parent.mkdir(parents=True)
    workflow.write_text(
        "jobs:\n  quality:\n    steps:\n      - run: uv run sarj-standards --root . check\n",
        encoding="utf-8",
    )

    plan = scaffold.build_plan(tmp_path, force=False)

    generated = tmp_path / ".github" / "workflows" / "standards.yml"
    assert any(path == generated for path, _contents in plan.writes)


def test_setup_generates_ci_when_workflow_only_mentions_standards(tmp_path: Path) -> None:
    workflow = tmp_path / ".github" / "workflows" / "quality.yml"
    workflow.parent.mkdir(parents=True)
    workflow.write_text(
        "jobs:\n  quality:\n    steps:\n      - name: sarj-standards check\n        run: echo check\n",
        encoding="utf-8",
    )

    plan = scaffold.build_plan(tmp_path, force=False, configs=("markdownlint",))

    assert any(path.name == "standards.yml" for path, _contents in plan.writes)


def test_doctor_rejects_a_direct_standards_command_as_noncanonical_ci(tmp_path: Path) -> None:
    workflow = tmp_path / ".github" / "workflows" / "standards-ci.yml"
    workflow.parent.mkdir(parents=True)
    workflow.write_text(
        "jobs:\n  quality:\n    steps:\n      - run: |\n          uv run sarj-standards --root . check\n",
        encoding="utf-8",
    )
    adopted = manifest.Manifest(
        version=manifest.adopted_version(),
        configs=(),
        python_dest=".",
        typescript_dest=".",
        hook_manager="none",
    )
    (tmp_path / manifest.MANIFEST_NAME).write_text(adopted.render(), encoding="utf-8")

    findings = doctor.diagnose(tmp_path)

    gates = [finding for finding in findings if finding.id == "doctor.ci.gate"]
    assert len(gates) == 1
    assert gates[0].level is doctor.Level.DRIFT


def test_doctor_rejects_staged_check_in_a_clean_ci_checkout(tmp_path: Path) -> None:
    workflow = tmp_path / ".github" / "workflows" / "standards.yml"
    workflow.parent.mkdir(parents=True)
    workflow.write_text(
        "jobs:\n"
        "  standards:\n"
        "    steps:\n"
        f"      - run: {launcher.repository_command()} check --staged --trust-repository-code -- changed.py\n",
        encoding="utf-8",
    )
    adopted = manifest.Manifest(
        version=manifest.adopted_version(),
        configs=(),
        python_dest=".",
        typescript_dest=".",
        hook_manager="none",
    )
    (tmp_path / manifest.MANIFEST_NAME).write_text(adopted.render(), encoding="utf-8")

    findings = doctor.diagnose(tmp_path)

    gates = [finding for finding in findings if finding.id == "doctor.ci.gate"]
    assert len(gates) == 1
    assert gates[0].level is doctor.Level.DRIFT


def test_doctor_reports_missing_ci_gate(tmp_path: Path) -> None:
    adopted = manifest.Manifest(
        version=manifest.adopted_version(),
        configs=(),
        python_dest=".",
        typescript_dest=".",
        hook_manager="none",
    )
    (tmp_path / manifest.MANIFEST_NAME).write_text(adopted.render(), encoding="utf-8")

    findings = doctor.diagnose(tmp_path)

    gates = [finding for finding in findings if finding.id == "doctor.ci.gate"]
    assert len(gates) == 1
    assert gates[0].level is doctor.Level.DRIFT


@pytest.mark.parametrize(
    "workflow_text",
    [
        pytest.param(
            "jobs:\n"
            "  standards:\n"
            "    steps:\n"
            f"      - run: {launcher.repository_command()} check --trust-repository-code products/app/tests products/api\n",
            id="subdirectory-paths",
        ),
        pytest.param(
            "jobs:\n"
            "  standards:\n"
            "    steps:\n"
            f"      - run: {launcher.repository_command()} check --trust-repository-code -- .github\n",
            id="path-after-double-dash",
        ),
        pytest.param(
            "jobs:\n"
            "  standards:\n"
            "    steps:\n"
            f"      - run: {launcher.repository_command()} check --trust-repository-code . products/app\n",
            id="multiple-paths-including-dot",
        ),
        pytest.param(
            "jobs:\n"
            "  standards:\n"
            "    steps:\n"
            f"      - run: {launcher.repository_command()} check --fix --trust-repository-code\n",
            id="fix-mode",
        ),
        pytest.param(
            f"jobs:\n  standards:\n    steps:\n      - run: {launcher.repository_command()} check --tools-only\n",
            id="tools-only",
        ),
        pytest.param(
            "jobs:\n"
            "  standards:\n"
            "    steps:\n"
            f"      - run: {launcher.repository_command()} check --rule python:stepdown\n",
            id="single-rule",
        ),
        pytest.param(
            "jobs:\n"
            "  standards:\n"
            "    steps:\n"
            f"      - run: {launcher.repository_command()} check --rule=python:stepdown\n",
            id="single-rule-equals",
        ),
        pytest.param(
            "jobs:\n"
            "  standards:\n"
            "    steps:\n"
            "      - continue-on-error: true\n"
            f"        run: {launcher.repository_command()} check --trust-repository-code\n",
            id="step-continue-on-error",
        ),
        pytest.param(
            "jobs:\n"
            "  standards:\n"
            "    continue-on-error: true\n"
            "    steps:\n"
            f"      - run: {launcher.repository_command()} check --trust-repository-code\n",
            id="job-continue-on-error",
        ),
        pytest.param(
            "jobs:\n"
            "  standards:\n"
            "    steps:\n"
            "      - continue-on-error: ${{ inputs.soft }}\n"
            f"        run: {launcher.repository_command()} check --trust-repository-code\n",
            id="dynamic-continue-on-error",
        ),
        pytest.param(
            "jobs:\n"
            "  standards:\n"
            "    steps:\n"
            "      - if: false\n"
            f"        run: {launcher.repository_command()} check --trust-repository-code\n",
            id="step-if-false",
        ),
        pytest.param(
            "jobs:\n"
            "  standards:\n"
            "    if: ${{ false }}\n"
            "    steps:\n"
            f"      - run: {launcher.repository_command()} check --trust-repository-code\n",
            id="job-if-false",
        ),
        pytest.param(
            "jobs:\n"
            "  standards:\n"
            "    steps:\n"
            "      - working-directory: products/app\n"
            f"        run: {launcher.repository_command()} check --trust-repository-code\n",
            id="step-working-directory",
        ),
        pytest.param(
            "jobs:\n"
            "  standards:\n"
            "    defaults:\n"
            "      run:\n"
            "        working-directory: products/app\n"
            "    steps:\n"
            f"      - run: {launcher.repository_command()} check --trust-repository-code\n",
            id="job-working-directory",
        ),
        pytest.param(
            "defaults:\n"
            "  run:\n"
            "    working-directory: products/app\n"
            "jobs:\n"
            "  standards:\n"
            "    steps:\n"
            f"      - run: {launcher.repository_command()} check --trust-repository-code\n",
            id="workflow-working-directory",
        ),
    ],
)
def test_doctor_rejects_narrowed_or_nonblocking_ci_gate(tmp_path: Path, workflow_text: str) -> None:
    workflow = tmp_path / ".github" / "workflows" / "standards.yml"
    workflow.parent.mkdir(parents=True)
    workflow.write_text(workflow_text, encoding="utf-8")
    adopted = manifest.Manifest(
        version=manifest.adopted_version(),
        configs=(),
        python_dest=".",
        typescript_dest=".",
        hook_manager="none",
    )
    (tmp_path / manifest.MANIFEST_NAME).write_text(adopted.render(), encoding="utf-8")

    findings = doctor.diagnose(tmp_path)

    gates = [finding for finding in findings if finding.id == "doctor.ci.gate"]
    assert len(gates) == 1
    assert gates[0].level is doctor.Level.DRIFT


@pytest.mark.parametrize(
    "workflow_text",
    [
        pytest.param(
            "jobs:\n"
            "  standards:\n"
            "    steps:\n"
            f"      - run: {launcher.repository_command()} check --trust-repository-code --format github\n",
            id="omitted-paths",
        ),
        pytest.param(
            "jobs:\n"
            "  standards:\n"
            "    steps:\n"
            f"      - run: {launcher.repository_command()} check --trust-repository-code --skip-typescript .\n",
            id="explicit-dot",
        ),
        pytest.param(
            "jobs:\n"
            "  standards:\n"
            "    steps:\n"
            f'      - run: {launcher.repository_command()} check ${{SARJ_STANDARDS_SCOPE:+"$SARJ_STANDARDS_SCOPE"}} --trust-repository-code --skip-python-type-check --format github\n',
            id="optional-scope-expansion",
        ),
        pytest.param(
            "jobs:\n"
            "  standards:\n"
            "    steps:\n"
            f"      - run: {launcher.repository_command()} check ${{SCOPE:-.}} --trust-repository-code\n",
            id="default-dot-expansion",
        ),
        pytest.param(
            "jobs:\n"
            "  standards:\n"
            "    defaults:\n"
            "      run:\n"
            "        working-directory: .\n"
            "    steps:\n"
            "      - name: Restore cache\n"
            "        continue-on-error: true\n"
            "        run: echo cache\n"
            "      - name: Narrow scan\n"
            f"        run: {launcher.repository_command()} check --trust-repository-code products/app\n"
            "      - name: Full changed-files scan\n"
            "        continue-on-error: false\n"
            f"        run: {launcher.repository_command()} check --trust-repository-code --skip-python-type-check\n",
            id="mixed-steps-with-blocking-full-check",
        ),
    ],
)
def test_doctor_accepts_blocking_repository_wide_ci_gate(tmp_path: Path, workflow_text: str) -> None:
    workflow = tmp_path / ".github" / "workflows" / "standards.yml"
    workflow.parent.mkdir(parents=True)
    workflow.write_text(workflow_text, encoding="utf-8")
    adopted = manifest.Manifest(
        version=manifest.adopted_version(),
        configs=(),
        python_dest=".",
        typescript_dest=".",
        hook_manager="none",
    )
    (tmp_path / manifest.MANIFEST_NAME).write_text(adopted.render(), encoding="utf-8")

    findings = doctor.diagnose(tmp_path)

    gates = [finding for finding in findings if finding.id == "doctor.ci.gate"]
    assert len(gates) == 1
    assert gates[0].level is doctor.Level.OK


def test_setup_generates_ci_when_existing_workflow_only_checks_a_subdirectory(tmp_path: Path) -> None:
    workflow = tmp_path / ".github" / "workflows" / "quality.yml"
    workflow.parent.mkdir(parents=True)
    workflow.write_text(
        "jobs:\n"
        "  quality:\n"
        "    steps:\n"
        f"      - run: {launcher.repository_command()} check --trust-repository-code products/app\n",
        encoding="utf-8",
    )

    plan = scaffold.build_plan(tmp_path, force=False, configs=("markdownlint",))

    assert any(path.name == "standards.yml" for path, _contents in plan.writes)


def test_setup_accepts_compatible_unowned_mobile_ci_workflow(tmp_path: Path) -> None:
    (tmp_path / "Package.swift").write_text("let package = Package(platforms: [.iOS(.v16)])\n", encoding="utf-8")
    workflow = tmp_path / ".github" / "workflows" / "custom.yml"
    workflow.parent.mkdir(parents=True)
    workflow.write_text(
        "jobs:\n"
        "  standards:\n"
        "    runs-on: macos-15\n"
        "    steps:\n"
        f"      - run: {launcher.repository_command()} check --trust-repository-code\n",
        encoding="utf-8",
    )

    plan = scaffold.build_plan(tmp_path, force=False)

    assert not any("mobile runner prerequisites" in error for error in plan.errors)
    assert not any(path.name == "standards.yml" for path, _contents in plan.writes)


def _check_cli_option_names() -> tuple[str, ...]:
    reference = cli_reference_artifact.validate(
        parse_unique_json((CONFIGS_DIR / "cli-reference.v1.json").read_text(encoding="utf-8"))
    )
    check_command = next(command for command in reference["commands"] if command["name"] == "check")
    return tuple(
        name
        for option in check_command["options"]
        if option["kind"] == "option"
        for name in option["names"]
        if name not in {"-h", "--help"}
    )


@pytest.mark.parametrize("option_name", _check_cli_option_names())
def test_ci_gate_option_classification_covers_every_check_cli_option(tmp_path: Path, option_name: str) -> None:
    disqualifying = {"--fix", "--rule", "--staged", "--tools-only"}
    valued_samples = {
        "--format": "github",
        "--jobs": "2",
        "--max-annotations-per-level": "10",
        "--output": "report.json",
        "--rule": "python:stepdown",
    }
    workflow = tmp_path / ".github" / "workflows" / "standards.yml"
    workflow.parent.mkdir(parents=True)
    sample = f"{option_name} {valued_samples[option_name]}" if option_name in valued_samples else option_name
    workflow.write_text(
        f"jobs:\n  standards:\n    steps:\n      - run: {launcher.repository_command()} check {sample}\n",
        encoding="utf-8",
    )
    found = scaffold.standards_check_workflows(tmp_path)
    expected = () if option_name in disqualifying else (workflow,)
    assert found == expected, f"unexpected CI gate classification for {option_name}"
