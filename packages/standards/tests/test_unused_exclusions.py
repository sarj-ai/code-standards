import subprocess
from typing import TYPE_CHECKING, TypedDict

import pytest

from sarj_standards import api
from sarj_standards.libs.adoption import manifest
from sarj_standards.libs.diagnostics import Completion, ExecutionIssue, ToolReport
from sarj_standards.libs.linting.policy import Policy
from sarj_standards.libs.linting.runner import GroupedPaths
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
    ("pattern", "selected"),
    [
        pytest.param("app/**", ["app"], id="glob"),
        pytest.param("load.py", ["app", "load.py"], id="name-in-any-folder"),
        pytest.param("app/load.py", ["app/other.py"], id="file-not-checked"),
    ],
)
def test_judges_only_an_entry_that_names_a_checked_file(tmp_path: Path, pattern: str, selected: list[str]) -> None:
    sources = {"app/load.py": _CLEAN, "app/other.py": _CLEAN, "load.py": _CLEAN}
    standards = _repository(tmp_path, sources, _entry(pattern))

    assert _unused(standards.analyze(selected)) == []


@pytest.mark.parametrize("rule", ["iac:SARJ216", "text:SARJ310", "basedpyright:reportAny", "sql:SARJ105"])
def test_leaves_an_engine_that_did_not_check_the_file(tmp_path: Path, rule: str) -> None:
    standards = _repository(tmp_path, {"app/load.py": _CLEAN}, _entry("app/load.py", rule))

    assert _unused(standards.analyze(["app/load.py"])) == []


@pytest.mark.parametrize(
    ("source", "rule", "reported"),
    [
        pytest.param("locals { value = 1 }\n", "iac:SARJ216", 1, id="code-hides-nothing"),
        pytest.param("locals { value = 1 }\n", "iac:no-terraform-comments", 1, id="name-hides-nothing"),
        pytest.param("# Why one.\nlocals { value = 1 }\n", "iac:SARJ216", 0, id="hides-a-comment"),
        pytest.param("locals { value = 1 }\n", "iac:SARJ205", 0, id="code-of-a-rule-that-reads-the-last-commit"),
        pytest.param(
            "locals { value = 1 }\n", "iac:no-unused-module-outputs", 0, id="name-of-a-rule-that-reads-the-last-commit"
        ),
    ],
)
def test_judges_infrastructure_rules_that_read_the_file(tmp_path: Path, source: str, rule: str, reported: int) -> None:
    standards = _repository(tmp_path, {"iac/main.tf": source}, _entry("iac/main.tf", rule))

    assert len(_unused(standards.analyze(["iac/main.tf"]))) == reported


@pytest.mark.parametrize("rule", ["iac:SARJ204", "iac:SARJ254"])
def test_keeps_an_infrastructure_exclusion_that_another_module_can_make_necessary(tmp_path: Path, rule: str) -> None:
    caller = 'module "app" {\n  source = "../modules/app"\n  target = terraform.workspace\n}\n'
    child = 'variable "target" { type = string }\n\nlocals { size = var.target == "prod" ? 1 : 0 }\n'
    sources = {"live/main.tf": caller, "modules/app/main.tf": child}
    standards = _repository(tmp_path, sources, _entry("modules/app/main.tf", rule))

    assert _unused(standards.analyze(list(sources))) == []


def test_keeps_a_guard_exclusion_that_a_source_comment_cannot_replace(tmp_path: Path) -> None:
    guard = (
        'variable "size" {\n  type = number\n'
        "  validation { # sarj-noqa: SARJ222 -- reviewed\n    condition = var.size > 0\n"
        '    error_message = "Positive."\n  }\n}\n'
    )
    standards = _repository(tmp_path, {"iac/main.tf": guard}, _entry("iac/main.tf", "iac:SARJ222"))

    assert _unused(standards.analyze(["iac/main.tf"])) == []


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
        groups=GroupedPaths(python=[str(tmp_path / "app/load.py")]),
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
