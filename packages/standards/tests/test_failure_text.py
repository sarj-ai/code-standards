from __future__ import annotations

import ast
from concurrent.futures import ProcessPoolExecutor
from functools import partial
import json
import multiprocessing
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from sarj_iac_lint.rules.no_environment_conditional import NoEnvironmentConditional

from sarj_standards import api
from sarj_standards.libs.diagnostics import Completion, ToolReport, to_github, to_json, to_text
from sarj_standards.libs.diagnostics.failure import failure_text
from sarj_standards.libs.diagnostics.unfinished import unfinished_steps_text
from sarj_standards.libs.linting import analysis
from sarj_standards.libs.linting.iac_guard_contracts import CoreIAC
from sarj_standards.libs.linting.scheduling import analyze_groups


if TYPE_CHECKING:
    from collections.abc import Callable
    from types import ModuleType


_STOPPED_AT = "stopped at"


def _length_of_a_number(value: int) -> int:
    return len(value)  # pyright: ignore[reportArgumentType] -- break the way a defect in a rule breaks.


def _crashing_check(
    value: int, *_: object, **_options: object
) -> int:  # sarj-noqa: SARJ477 -- stands in for checks with different options.
    return _length_of_a_number(value)


def _crashing_rule(*_: object) -> int:
    return _length_of_a_number(7)


def _refuse(value: int) -> int:
    message = f"unsupported value: {value}"
    raise TypeError(message)


def _fail_after_another_failure(value: int) -> int:
    try:
        return _length_of_a_number(value)
    except TypeError:
        return {"known": 1}["unknown"]


def _refuse_with_a_broken_message(value: int) -> int:
    raise ValueError(str(_length_of_a_number(value)))


def _failure(action: Callable[[], object]) -> str:
    with pytest.raises(Exception) as caught:  # ruff: ignore[pytest-raises-too-broad] -- each case names the exact text it expects.
        action()
    return failure_text(caught.value)


def _in_a_worker(action: Callable[[int], int]) -> str:
    with ProcessPoolExecutor(1, mp_context=multiprocessing.get_context("spawn")) as pool:
        return _failure(pool.submit(action, 7).result)


def test_a_crashed_rule_names_its_check_and_place_and_keeps_other_findings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "main.tf").write_text('locals {\n  name = "a"\n}\n', encoding="utf-8")
    (tmp_path / "service.py").write_text("logger.info('request', token=token)\n", encoding="utf-8")
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- a defect inside a rule is what this test needs.
        NoEnvironmentConditional, "check", _crashing_rule
    )

    report = api.Standards(tmp_path).analyze(
        ["main.tf", "service.py"], rules=["iac:no-environment-conditional", "python:no-secret-in-log"]
    )

    assert report.exit_code == 2
    assert report.completion is Completion.PARTIAL
    assert [item.code for item in report.diagnostics] == ["SARJ012"]
    (issue,) = report.issues
    assert issue.message.startswith(f"TypeError: object of type 'int' has no len() ({_STOPPED_AT}: ")
    assert "test_failure_text.py:" in issue.message
    assert issue.message.endswith("in _length_of_a_number)")
    assert "in _length_of_a_number)" in unfinished_steps_text(report)
    for rendered in (to_text(report), to_github(report), to_json(report)):
        assert "in _length_of_a_number" in rendered
    logged = [line for line in to_github(report).splitlines() if not line.startswith("::")]
    assert f"code-standards incomplete: sarj-iac-lint: analyzer-failure: {issue.message}" in logged


def test_a_crash_in_a_worker_process_names_the_place_in_the_worker() -> None:
    text = _in_a_worker(_length_of_a_number)

    assert _STOPPED_AT in text
    assert "in _length_of_a_number" in text


def test_a_failure_after_another_one_in_a_worker_names_only_the_last_call_chain() -> None:
    text = _in_a_worker(_fail_after_another_failure)

    assert text.startswith("KeyError: 'unknown'")
    assert text.endswith("in _fail_after_another_failure)")
    assert "_length_of_a_number" not in text


def test_a_crash_while_building_a_rejection_names_its_place() -> None:
    assert _failure(lambda: _refuse_with_a_broken_message(7)).endswith("in _length_of_a_number)")


@pytest.mark.parametrize(
    ("module", "function", "kind"),
    [
        (analysis, "_run_text", "analyzer-failure"),
        (analysis, "_iac_project_report", "module-output-consumer-failure"),
        (api, "_policy_report", "policy-failure"),
        (CoreIAC, "prepare", "guard-contract-failure"),
    ],
    ids=("text", "module-outputs", "library-policy", "guard-contracts"),
)
def test_every_part_of_an_analysis_names_where_it_crashed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, module: ModuleType | type, function: str, kind: str
) -> None:
    (tmp_path / "main.tf").write_text('locals {\n  name = "a"\n}\n', encoding="utf-8")
    (tmp_path / "README.md").write_text("# Service\n", encoding="utf-8")
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- a defect inside the check is what this test needs.
        module, function, partial(_crashing_check, 7)
    )

    report = api.Standards(tmp_path).analyze(["main.tf", "README.md"])

    assert report.exit_code == 2
    (message,) = [issue.message for issue in report.issues if issue.kind == kind]
    assert message.endswith("in _length_of_a_number)")


def test_a_crashed_group_and_repository_check_name_their_place(tmp_path: Path) -> None:
    def crash() -> tuple[ToolReport, ...]:
        return (ToolReport(str(_length_of_a_number(7)), Completion.COMPLETE),)

    reports = (
        *analyze_groups(tmp_path, crash, tuple, jobs=2),
        *api._repository_reports(lambda: crash()[0]),  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- the policy process has no public seam for a defect.
    )

    assert [issue.kind for report in reports for issue in report.issues] == ["execution-failure", "integration-failure"]
    assert all(issue.message.endswith("in _length_of_a_number)") for report in reports for issue in report.issues)


def test_a_deliberate_rejection_stays_as_it_is() -> None:
    expected = "TypeError: unsupported value: 7"

    assert _failure(lambda: _refuse(7)) == expected
    assert _in_a_worker(_refuse) == expected


@pytest.mark.parametrize(
    "read",
    [
        lambda: ast.parse("def broken(:\n"),
        lambda: json.JSONDecoder().raw_decode("{"),
        lambda: b"\xff".decode("utf-8"),
        lambda: Path("/nonexistent/input").read_text(encoding="utf-8"),
    ],
    ids=("python", "json", "utf8", "missing"),
)
def test_input_that_cannot_be_read_is_not_called_a_defect_of_the_check(read: Callable[[], object]) -> None:
    assert _STOPPED_AT not in _failure(read)
