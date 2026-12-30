from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING

import pytest
from typer.testing import CliRunner

from sarj_standards.cli.main import build_app, main
from sarj_standards.libs.adoption.manifest import as_table, list_field
from sarj_standards.libs.json_boundary import parse_json
from sarj_standards.libs.repository import rule_lifecycle
from sarj_standards.libs.rules import RuleEngine, RuleId, RuleSelector


if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from pydantic import JsonValue

    from sarj_standards.cli.main import _Args  # pyright: ignore[reportPrivateUsage]  # sarj-noqa: SARJ048 -- mirrors the private callback contract intercepted by this test.


def _parse(argv: Sequence[str]) -> _Args:
    captured: list[_Args] = []

    def capture(args: _Args) -> int:
        captured.append(args)
        return 0

    result = CliRunner().invoke(build_app(capture), list(argv))
    if result.exception is not None:
        raise result.exception
    assert len(captured) == 1
    return captured[0]


def _report(output: str) -> dict[str, JsonValue]:
    value = parse_json(output)
    assert isinstance(value, dict)
    return value


@pytest.mark.parametrize(
    "argv",
    [
        ("check", "--rule", "python:no-print", "app.py"),
        ("observe", "--rule", "python:no-print", "app.py"),
        ("maintain", "rules", "evaluate", "--rule", "python:no-print"),
    ],
    ids=("check", "observe", "evaluate"),
)
def test_selected_rule_arguments_are_typed_at_the_parser_boundary(argv: tuple[str, ...]) -> None:
    args = _parse(argv)

    assert args.selected_rules == [RuleSelector(RuleEngine.PYTHON, RuleId("no-print"))]


def test_stage_warning_selector_is_typed_at_the_parser_boundary() -> None:
    args = _parse(("maintain", "rules", "stage-warning", "python:no-print"))

    assert args.selector == RuleSelector(RuleEngine.PYTHON, RuleId("no-print"))


def test_check_concurrency_defaults_to_two_and_can_be_serial() -> None:
    assert _parse(("check",)).jobs == 2
    assert _parse(("check", "--jobs", "1")).jobs == 1
    assert _parse(("check", "--jobs", "2")).jobs == 2
    result = CliRunner().invoke(build_app(), ["check", "--jobs", "3"])
    assert result.exit_code == 2


def test_check_runs_python_type_checking_unless_skipped() -> None:
    assert _parse(("check",)).python_type_check is True
    assert _parse(("check", "--skip-python-type-check")).python_type_check is False


def test_check_runs_typescript_unless_skipped() -> None:
    assert _parse(("check",)).typescript is True
    assert _parse(("check", "--skip-typescript")).typescript is False


def test_skip_eslint_is_a_hidden_alias_for_skip_typescript() -> None:
    assert _parse(("check", "--skip-eslint")).typescript is False
    result = CliRunner().invoke(build_app(), ["check", "--help"])
    assert result.exit_code == 0
    assert "--skip-typescript" in result.output
    assert "--skip-eslint" not in result.output


def test_baseline_rule_selectors_accept_eslint_spellings() -> None:
    legacy = _parse(("baseline", "update", "--rule", "eslint:@sarj/no-enum", "--rule", "eslint:no-enum"))
    current = _parse(("baseline", "update", "--rule", "oxlint:@sarj/no-enum", "--rule", "oxlint:no-enum"))

    assert legacy.baseline_rules == current.baseline_rules == ["oxlint:@sarj/no-enum", "oxlint:no-enum"]


def test_baseline_rule_selectors_rename_third_party_eslint_rules() -> None:
    args = _parse(("baseline", "update", "--rule", "eslint:@typescript-eslint/no-explicit-any"))

    assert args.baseline_rules == ["oxlint:typescript/no-explicit-any"]


def test_baseline_rule_selector_for_a_dropped_eslint_rule_is_rejected() -> None:
    result = CliRunner().invoke(
        build_app(),
        ["baseline", "update", "--rule", "eslint:shadcn/no-restyle"],
    )

    assert result.exit_code == 2
    assert "Oxlint does not run" in result.output


def test_rule_selector_accepts_the_eslint_engine_alias() -> None:
    args = _parse(("check", "--rule", "eslint:no-enum", "app.ts"))

    assert args.selected_rules == [RuleSelector(RuleEngine.OXLINT, RuleId("no-enum"))]


def test_promote_error_selector_is_typed_at_the_parser_boundary() -> None:
    args = _parse(("maintain", "rules", "promote-error", "python:no-print"))

    assert args.selector == RuleSelector(RuleEngine.PYTHON, RuleId("no-print"))


@pytest.mark.parametrize("profile", ["standard", "application"])
def test_legacy_profile_is_accepted_but_not_advertised(profile: str) -> None:
    args = _parse(("setup", "--profile", profile))
    assert args.profile == profile
    result = CliRunner().invoke(build_app(), ["setup", "--help"])
    assert result.exit_code == 0
    assert "--profile" not in result.output


def test_stage_warning_prints_copy_pasteable_author_validation_steps(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    selector = RuleSelector(RuleEngine.PYTHON, RuleId("no-print"))

    def stage_warning(_root: Path, selected: RuleSelector, *, check: bool) -> rule_lifecycle.StageResult:
        return rule_lifecycle.StageResult(0, not check, f"staged: {selected}")

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- intercepts lifecycle CLI dispatch
        rule_lifecycle,
        "stage_warning",
        stage_warning,
    )

    status = main(["--root", str(tmp_path), "maintain", "rules", "stage-warning", str(selector)])

    output = capsys.readouterr().out
    assert status == 0
    assert f"maintain rules evaluate --rule {selector} --scope corpus" in output
    assert "make verify" in output
    assert "maintain rules changes --before origin/main --after HEAD" in output


def test_evaluation_scope_is_typed_at_the_parser_boundary() -> None:
    args = _parse(("maintain", "rules", "evaluate", "--rule", "python:no-print", "--scope", "effective"))

    scope = args.evaluation_scope
    assert isinstance(scope, str)
    assert scope == "effective"
    assert type(scope) is not str


@pytest.mark.parametrize(
    "selector",
    ["python", "unknown:no-print", "python:no_print", "python:no-print:extra"],
)
def test_rule_selector_arguments_reject_noncanonical_values(selector: str) -> None:
    with pytest.raises(SystemExit, match="2"):
        _parse(("maintain", "rules", "evaluate", "--rule", selector))


@pytest.mark.parametrize("paths", [[], ["sample.py"]], ids=["repository", "file"])
@pytest.mark.parametrize("extra_rules", [[], ["--rule", "python:no-dunder-all"]], ids=["single", "multiple"])
def test_check_rule_reports_only_selected_findings(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], paths: list[str], extra_rules: list[str]
) -> None:
    (tmp_path / "sample.py").write_text(
        '__all__ = ["sample"]\n\ndef sample():\n' + "    if ready: work()\n" * 21, encoding="utf-8"
    )

    status = main(
        [
            "--root",
            str(tmp_path),
            "check",
            "--rule",
            "python:no-excessive-cognitive-complexity",
            "--format",
            "json",
            *extra_rules,
            *paths,
        ]
    )

    report = _report(capsys.readouterr().out)
    assert status == 1
    expected = (
        ["no-dunder-all", "no-excessive-cognitive-complexity"] if extra_rules else ["no-excessive-cognitive-complexity"]
    )
    assert [as_table(item)["ruleId"] for item in list_field(report, "diagnostics")] == expected


def test_check_rule_passes_despite_unselected_violations(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / "sample.py").write_text("def sample():\n    if ready: work()\n", encoding="utf-8")
    status = main(
        ["--root", str(tmp_path), "check", "--rule", "python:no-excessive-cognitive-complexity", "--format", "json"]
    )
    report = _report(capsys.readouterr().out)
    assert status == 0
    assert report["diagnostics"] == []


def test_check_unknown_rule_fails_closed(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    status = main(["--root", str(tmp_path), "check", "--rule", "python:nonexistent-rule", "--format", "json"])
    assert status == 2
    assert "unknown" in capsys.readouterr().out.lower()


@pytest.mark.parametrize("staged", [False, True], ids=("file-check", "staged-check"))
@pytest.mark.parametrize(
    ("selector", "filename", "source", "code"),
    [
        (
            "python:no-magic-arithmetic",
            "audio.py",
            "def normalize(sample):\n    return sample / 32768\n",
            "SARJ570",
        ),
        (
            "python:no-create-verb-in-post-path",
            "api.py",
            (
                "from fastapi import APIRouter\nrouter = APIRouter()\n"
                "@router.post('/tickets/create')\nasync def create_ticket(): pass\n"
            ),
            "SARJ500",
        ),
        (
            "iac:canonical-terraform-declarations",
            "service.tf",
            'variable "region" { type = string }\n',
            "SARJ224",
        ),
    ],
)
def test_promoted_source_policies_block_core_file_and_staged_cli(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    *,
    selector: str,
    filename: str,
    source: str,
    code: str,
    staged: bool,
) -> None:
    (tmp_path / filename).write_text(source)
    if staged:
        for arguments in (("init", "--template="), ("add", "--", filename)):
            subprocess.run(("git", "-C", str(tmp_path), *arguments), check=True, capture_output=True)
    paths = ["--staged"] if staged else [filename]

    status = main(["--root", str(tmp_path), "check", "--rule", selector, "--format", "json", *paths])

    report = _report(capsys.readouterr().out)
    assert status == 1
    assert report["completion"] == "complete"
    assert [(as_table(item)["code"], as_table(item)["severity"]) for item in list_field(report, "diagnostics")] == [
        (code, "error")
    ]


@pytest.mark.parametrize(
    ("filename", "suppression", "expected_status"),
    [
        ("tests/test_orders.py", "", 1),
        (
            "tests/test_orders.py",
            "  # sarj-noqa: SARJ429 — verify transaction locking on a dedicated connection",
            0,
        ),
        (
            "tests/test_orders.py",
            "  # sarj-noqa: SARJ020 — verify transaction locking on a dedicated connection",
            1,
        ),
        ("tests/fixtures/database.py", "", 1),
    ],
    ids=("blocking-default", "exact-transaction-exception", "unrelated-suppression", "shared-fixture"),
)
def test_raw_sql_requires_store_or_exact_database_exception(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    filename: str,
    suppression: str,
    expected_status: int,
) -> None:
    target = tmp_path / filename
    target.parent.mkdir(parents=True)
    target.write_text(
        "from psycopg_pool import AsyncConnectionPool\n\n"
        "async def test_orders(pool: AsyncConnectionPool):\n"
        "    async with pool.connection() as conn:\n"
        f"        await conn.execute('TABLE orders'){suppression}\n"
    )

    status = main(
        ["--root", str(tmp_path), "check", "--rule", "python:no-raw-connection-in-tests", "--format", "json", filename]
    )

    report = _report(capsys.readouterr().out)
    assert status == expected_status
    assert [(as_table(item)["code"], as_table(item)["severity"]) for item in list_field(report, "diagnostics")] == (
        [("SARJ429", "error")] if expected_status else []
    )


@pytest.mark.parametrize(("stage", "partial", "expected"), [(False, False, 0), (True, False, 1), (True, True, 2)])
def test_check_rule_respects_staged_content(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], *, stage: bool, partial: bool, expected: int
) -> None:
    subprocess.run(["git", "init", str(tmp_path)], check=True, capture_output=True)
    (tmp_path / "sample.py").write_text("def sample():\n" + "    if ready: work()\n" * 21, encoding="utf-8")
    if stage:
        subprocess.run(["git", "-C", str(tmp_path), "add", "sample.py"], check=True, capture_output=True)
    if partial:
        (tmp_path / "sample.py").write_text("pass\n", encoding="utf-8")
    status = main(
        [
            "--root",
            str(tmp_path),
            "check",
            "--staged",
            "--rule",
            "python:no-excessive-cognitive-complexity",
            "--format",
            "json",
        ]
    )
    report = _report(capsys.readouterr().out)
    assert status == expected
    match expected:
        case 0:
            assert report["diagnostics"] == []
        case 1:
            assert [as_table(item)["ruleId"] for item in list_field(report, "diagnostics")] == [
                "no-excessive-cognitive-complexity"
            ]
        case _:
            assert "unstaged content" in str(report)
