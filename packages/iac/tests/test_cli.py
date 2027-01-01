from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from sarj_iac_lint.__main__ import main, read_baseline
from sarj_iac_lint.rules import REGISTRY


if TYPE_CHECKING:
    from pathlib import Path

    from sarj_rule_contracts import RuleId


_RULE = "no-environment-conditional"


@pytest.mark.parametrize(
    "rule_id",
    ["no-project-secret-access-for-service-account", "no-plaintext-secret-env", "no-timeout-on-serverless-backend"],
)
def test_promoted_findings_block_the_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str], rule_id: RuleId) -> None:
    rule_type = REGISTRY[rule_id]
    example = next(
        case for case in rule_type.public_examples().values() if case.expected_count and len(case.files) == 1
    )
    source = tmp_path / example.focus_path
    source.write_text(example.focus_source, encoding="utf-8")
    assert main(["check", "--rule", rule_id, str(source)]) == 1
    captured = capsys.readouterr()
    assert rule_type.code in captured.out
    assert "warning:" not in captured.out
    assert not captured.err


_TWO_BRANCHES = """
module "iam" {
  source                             = "./iam"
  team_platform_owner_privilege      = var.environment == "dev"
  developer_secret_access_v2_enabled = var.environment == "dev"
}
"""

_THREE_BRANCHES = (
    _TWO_BRANCHES
    + """
resource "google_storage_bucket" "b" {
  count = var.environment == "sandbox" ? 1 : 0
}
"""
)


@pytest.mark.parametrize("rule_id", ["no-dead-environment-input", "no-restated-comment"])
def test_advisory_findings_preserve_success(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], rule_id: RuleId
) -> None:
    rule = REGISTRY[rule_id]
    example = next(case for case in rule.public_examples().values() if case.expected_count)
    for file_path, file_source in example.files.items():
        path = tmp_path / file_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(file_source, encoding="utf-8")
    assert main(["check", "--rule", rule_id, str(tmp_path / example.focus_path)]) == 0
    captured = capsys.readouterr()
    assert f"{rule.code} warning:" in captured.out
    assert not captured.err


def test_explicit_missing_input_is_an_operator_error(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    missing = tmp_path / "missing.tf"

    assert main(["check", "--rule", "require-deletion-protection", str(missing)]) == 2
    assert f"input does not exist: {missing}" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("rule_id", "broken", "source"),
    [
        ("require-deletion-protection", "bad.tf", 'resource "a" "b-${local.suffix}" {}\n'),
        ("require-deletion-protection", "bad.tf", "locals {\n  a = 1\n  a = 2\n}\n"),
        ("require-deletion-protection", "bad.tf", "locals {\n"),
        ("require-deletion-protection", "bad.tf.json", '{"locals": '),
        ("no-dead-environment-input", "bad.tfvars", 'group "b-${local.suffix}" {}\n'),
    ],
)
def test_an_unparseable_input_is_named(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], rule_id: RuleId, broken: str, source: str
) -> None:
    checked = tmp_path / "main.tf"
    checked.write_text('variable "region" {}\n', encoding="utf-8")
    path = tmp_path / broken
    path.write_text(source, encoding="utf-8")

    assert main(["check", "--rule", rule_id, str(checked), str(path)]) == 2

    captured = capsys.readouterr()
    assert captured.err.startswith("error: Cannot analyze Terraform ")
    assert captured.err.count(str(path)) == 1
    assert str(checked) not in captured.err


def test_a_module_error_names_the_file_at_fault(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    checked = tmp_path / "main.tf"
    checked.write_text("", encoding="utf-8")
    sibling = tmp_path / "names.tf"
    sibling.write_text('resource "a" "b-${local.suffix}" {}\n', encoding="utf-8")

    assert main(["check", "--rule", "no-comment-cruft", str(checked)]) == 2

    reason = "HCL block labels must be static strings with valid escapes"
    assert capsys.readouterr().err == f"error: Cannot analyze Terraform source {sibling}: {reason}\n"


def test_a_terragrunt_file_with_a_rejected_label_is_named(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = tmp_path / "terragrunt.hcl"
    path.write_text('build "b-${local.suffix}" {}\n', encoding="utf-8")

    assert main(["check", "--rule", "no-environment-conditional", str(path)]) == 2

    assert capsys.readouterr().err.startswith(f"error: Cannot analyze {path}: HCL block labels")


def test_update_baseline_records_the_counts_and_exits_zero(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    src = tmp_path / "main.tf"
    src.write_text(_TWO_BRANCHES, encoding="utf-8")
    out = tmp_path / "baseline.json"

    assert main(["check", "--rule", _RULE, "--update-baseline", str(out), str(src)]) == 0
    assert "baseline written" in capsys.readouterr().out
    recorded = read_baseline(out)
    assert list(recorded.values()) == [{"SARJ204": 2}]


def test_a_baselined_file_stops_failing(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    src = tmp_path / "main.tf"
    src.write_text(_TWO_BRANCHES, encoding="utf-8")
    out = tmp_path / "baseline.json"
    assert main(["check", "--rule", _RULE, "--update-baseline", str(out), str(src)]) == 0
    capsys.readouterr()

    assert main(["check", "--rule", _RULE, "--baseline", str(out), str(src)]) == 0
    assert not capsys.readouterr().out


def test_a_new_finding_beyond_the_baseline_still_fails(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    src = tmp_path / "main.tf"
    src.write_text(_TWO_BRANCHES, encoding="utf-8")
    out = tmp_path / "baseline.json"
    assert main(["check", "--rule", _RULE, "--update-baseline", str(out), str(src)]) == 0
    capsys.readouterr()

    src.write_text(_THREE_BRANCHES, encoding="utf-8")

    assert main(["check", "--rule", _RULE, "--baseline", str(out), str(src)]) == 1
    reported = capsys.readouterr().out.strip().splitlines()
    assert len(reported) == 1
    assert "sandbox" in reported[0]


def test_removing_a_finding_does_not_bank_credit(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    src = tmp_path / "main.tf"
    src.write_text(_THREE_BRANCHES, encoding="utf-8")
    out = tmp_path / "baseline.json"
    assert main(["check", "--rule", _RULE, "--update-baseline", str(out), str(src)]) == 0
    capsys.readouterr()

    src.write_text(_TWO_BRANCHES, encoding="utf-8")
    assert main(["check", "--rule", _RULE, "--baseline", str(out), str(src)]) == 0
    assert not capsys.readouterr().out


def test_an_unreadable_baseline_is_an_operator_error(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    src = tmp_path / "main.tf"
    src.write_text(_TWO_BRANCHES, encoding="utf-8")
    broken = tmp_path / "baseline.json"
    broken.write_text("{not json", encoding="utf-8")

    assert main(["check", "--rule", _RULE, "--baseline", str(broken), str(src)]) == 2
    assert "invalid baseline" in capsys.readouterr().err


def test_cli_usage_errors_exit_two(subtests: pytest.Subtests) -> None:
    cases: dict[str, list[str]] = {
        "missing-command": [],
        "missing-files-and-rule": ["check"],
        "missing-rule": ["check", "missing.tf"],
        "unknown-command": ["unknown"],
    }
    for case, argv in cases.items():
        with subtests.test(case):
            with pytest.raises(SystemExit) as failure:
                main(argv)
            assert failure.value.code == 2


@pytest.mark.parametrize(
    "argv",
    [["--help"], ["-h"], ["--version"], ["check", "--help"]],
    ids=("help", "short-help", "version", "check-help"),
)
def test_cli_help_and_version_exit_zero(argv: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    assert main(argv) == 0
    assert "sarj-iac-lint" in capsys.readouterr().out


def test_cli_repeated_rules_and_option_like_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "--source.tf").write_text("", encoding="utf-8")
    assert (
        main(
            [
                "check",
                "--rule",
                "require-deletion-protection",
                "--rule",
                "require-deletion-protection",
                "--",
                "--source.tf",
            ]
        )
        == 0
    )


def test_catalog_warning_remains_visible_without_consuming_literal_error_baseline(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    src = tmp_path / "main.tf"
    src.write_text('locals { selected = var.environment == "prod" }\n', encoding="utf-8")
    baseline = tmp_path / "baseline.json"
    assert main(["check", "--rule", _RULE, "--update-baseline", str(baseline), str(src)]) == 0
    capsys.readouterr()
    src.write_text(
        "locals {\n"
        "  count = var.project == local.catalog.prod.project ? 1 : 0\n"
        '  selected = var.environment == "prod"\n'
        "}\n",
        encoding="utf-8",
    )

    assert main(["check", "--rule", _RULE, "--baseline", str(baseline), str(src)]) == 0
    [line] = capsys.readouterr().out.strip().splitlines()
    assert "SARJ204 warning:" in line
    assert "local.catalog.prod.project" in line


@pytest.mark.parametrize(
    ("expression", "expected_status", "warning_label"),
    [
        ("var.project == local.catalog.prod.project ? 1 : 0", 0, "warning: "),
        ('var.environment == "prod" ? 1 : 0', 1, ""),
    ],
    ids=["catalog-advisory", "existing-literal-error"],
)
def test_environment_rule_cli_preserves_per_finding_severity(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    expression: str,
    expected_status: int,
    warning_label: str,
) -> None:
    src = tmp_path / "main.tf"
    src.write_text(f"locals {{ selected = {expression} }}\n", encoding="utf-8")

    assert main(["check", "--rule", _RULE, str(src)]) == expected_status
    assert f"SARJ204 {warning_label}`selected`" in capsys.readouterr().out


def test_baseline_paths_follow_each_cli_working_directory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    first = tmp_path / "first"
    first.mkdir()
    second = tmp_path / "second"
    second.mkdir()
    target = first / "example.tf"
    target.write_text(_TWO_BRANCHES, encoding="utf-8")
    baseline = tmp_path / "baseline.json"
    command = ["check", "--rule", _RULE]
    monkeypatch.chdir(first)

    assert main([*command, "--update-baseline", str(baseline), str(target)]) == 0
    assert read_baseline(baseline) == {"example.tf": {"SARJ204": 2}}
    assert main([*command, "--baseline", str(baseline), str(target)]) == 0

    monkeypatch.chdir(second)
    assert main([*command, "--baseline", str(baseline), str(target)]) == 1
    assert main([*command, "--update-baseline", str(baseline), str(target)]) == 0
    assert read_baseline(baseline) == {str(target): {"SARJ204": 2}}
    assert main([*command, "--baseline", str(baseline), str(target)]) == 0
