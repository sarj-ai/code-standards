import subprocess
from typing import TYPE_CHECKING, TypedDict

import pytest

from sarj_standards import api
from sarj_standards.libs.adoption import manifest
from sarj_standards.libs.diagnostics import Completion, ExecutionIssue, ToolReport
from sarj_standards.libs.linting.policy import Policy
from sarj_standards.libs.linting.unused_exclusions import find


if TYPE_CHECKING:
    from pathlib import Path


class _Options(TypedDict, total=False):
    rules: list[str]
    staged: bool
    mode: api.AnalysisMode


_DIRTY = """\
def counter() -> None:
    count = 0

    def add() -> None:
        nonlocal count
        count += 1

    add()
"""
_CLEAN = "VALUE = 1\n"
_RULE = "python:SARJ578"


def _repository(root: Path, sources: dict[str, str], *overrides: manifest.ExclusionOverride) -> api.Standards:
    for name, text in sources.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8")
    adopted = manifest.Manifest(
        version=api.__version__,
        configs=(),
        python_dest=".",
        typescript_dest=".",
        hook_manager="none",
        exclusion_overrides=overrides,
    )
    manifest.manifest_path(root).write_text(adopted.render(), encoding="utf-8")
    subprocess.run(("git", "init", "-q"), cwd=root, check=True)
    subprocess.run(("git", "add", "."), cwd=root, check=True)
    return api.Standards(root)


def _unused(report: api.AnalysisReport) -> list[api.Diagnostic]:
    return [item for item in report.diagnostics if item.code == "unused-exclusion"]


def _entry(path: str, *rules: str) -> manifest.ExclusionOverride:
    return manifest.ExclusionOverride((path,), rules or (_RULE,), "Reviewed.")


def test_names_only_the_rules_that_hide_nothing(tmp_path: Path) -> None:
    standards = _repository(tmp_path, {"app/load.py": _DIRTY}, _entry("app/load.py", _RULE, "python:SARJ547"))

    report = standards.analyze(["app/load.py"])

    [unused] = _unused(report)
    assert unused.message == (
        "The exclusion of python:SARJ547 for app/load.py hides no finding, so it would only hide a new one."
    )
    assert report.exit_code == 0


def test_points_at_the_entry_that_is_unused(tmp_path: Path) -> None:
    standards = _repository(
        tmp_path, {"app/load.py": _DIRTY}, _entry("app/load.py"), _entry("app/load.py", "python:SARJ547")
    )

    [unused] = _unused(standards.analyze(["app/load.py"]))

    assert unused.location.position is not None
    lines = manifest.manifest_path(tmp_path).read_text(encoding="utf-8").splitlines()
    assert unused.location.position.line == max(number for number, text in enumerate(lines) if '"app/load.py"' in text)


@pytest.mark.parametrize(
    ("other", "selected", "reported"),
    [
        pytest.param(_CLEAN, ["app/a.py"], False, id="part-of-the-pattern-was-checked"),
        pytest.param(_CLEAN, ["app"], True, id="every-match-is-clean"),
        pytest.param(_DIRTY, ["app"], False, id="another-match-needs-it"),
    ],
)
def test_a_glob_is_judged_only_when_every_match_was_checked(
    tmp_path: Path, other: str, selected: list[str], *, reported: bool
) -> None:
    standards = _repository(tmp_path, {"app/a.py": _CLEAN, "app/b.py": other}, _entry("app/*.py"))

    assert bool(_unused(standards.analyze(selected))) is reported


@pytest.mark.parametrize("rule", ["iac:SARJ216", "text:SARJ310", "basedpyright:reportAny", "sql:SARJ105"])
def test_leaves_an_engine_that_did_not_check_the_file(tmp_path: Path, rule: str) -> None:
    standards = _repository(tmp_path, {"app/load.py": _CLEAN}, _entry("app/load.py", rule))

    assert _unused(standards.analyze(["app/load.py"])) == []


def test_leaves_ruff_when_only_the_built_in_rules_ran(tmp_path: Path) -> None:
    standards = _repository(tmp_path, {"app/load.py": _CLEAN}, _entry("app/load.py", "ruff:S307"))

    assert _unused(standards.analyze(["app/load.py"])) == []


@pytest.mark.parametrize(("completion", "reported"), [(Completion.COMPLETE, 1), (Completion.FAILED, 0)])
def test_judges_a_tool_only_when_it_finished(tmp_path: Path, completion: Completion, reported: int) -> None:
    _repository(tmp_path, {"app/load.py": _CLEAN}, _entry("app/load.py", "ruff:S307"))
    adopted = manifest.load(tmp_path)
    assert adopted is not None
    issues = () if completion is Completion.COMPLETE else (ExecutionIssue("ruff", "analyzer-failure", "stopped"),)

    unused = find(
        Policy.from_manifest(tmp_path, adopted).recording_hidden(),
        adopted.exclusion_overrides,
        (ToolReport("ruff", Completion.COMPLETE), ToolReport("ruff", completion, issues=issues)),
        checked=(str(tmp_path / "app/load.py"),),
    )

    assert (len(unused.diagnostics) if unused is not None else 0) == reported


@pytest.mark.parametrize(
    "options",
    [
        pytest.param({"rules": [_RULE]}, id="selected-rules"),
        pytest.param({"staged": True}, id="staged"),
        pytest.param({"mode": api.AnalysisMode.CORPUS}, id="corpus"),
    ],
)
def test_a_partial_run_does_not_judge_exclusions(tmp_path: Path, options: _Options) -> None:
    standards = _repository(tmp_path, {"app/load.py": _CLEAN}, _entry("app/load.py"))

    assert _unused(standards.analyze(["app/load.py"], **options)) == []
