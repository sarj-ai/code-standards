from __future__ import annotations

import ast
from concurrent.futures import ProcessPoolExecutor
import json
import multiprocessing
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from sarj_iac_lint.rules.no_environment_conditional import NoEnvironmentConditional

from sarj_standards import api
from sarj_standards.libs.diagnostics import Completion, to_github, to_json, to_text
from sarj_standards.libs.diagnostics.failure import failure_text


if TYPE_CHECKING:
    from collections.abc import Callable


_NOT_JUDGED = "code-standards itself failed, so this check did not judge your code"


def _length_of_a_number(value: int) -> int:
    return len(value)  # pyright: ignore[reportArgumentType] -- break the way a defect in a rule breaks.


def _crashing_rule(*_: object) -> int:
    return _length_of_a_number(7)


def _refuse(value: int) -> int:
    message = f"unsupported value: {value}"
    raise TypeError(message)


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
    assert issue.message.startswith(f"TypeError: object of type 'int' has no len() ({_NOT_JUDGED}: ")
    assert "test_failure_text.py:" in issue.message
    assert "in _length_of_a_number, called from " in issue.message
    for rendered in (to_text(report), to_github(report), to_json(report)):
        assert "in _length_of_a_number" in rendered
    logged = [line for line in to_github(report).splitlines() if not line.startswith("::")]
    assert f"code-standards incomplete: sarj-iac-lint: analyzer-failure: {issue.message}" in logged


def test_a_crash_in_a_worker_process_names_the_place_in_the_worker() -> None:
    text = _in_a_worker(_length_of_a_number)

    assert _NOT_JUDGED in text
    assert "in _length_of_a_number" in text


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
    assert _NOT_JUDGED not in _failure(read)
