from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from sarj_standards import api
from sarj_standards.libs.adoption.manifest import MANIFEST_NAME, Manifest
from sarj_standards.libs.diagnostics import Diagnostic, Location, Severity, baseline
from sarj_standards.libs.linting import autofix


if TYPE_CHECKING:
    from pathlib import Path


_ACCEPTED = '# ========\nvalue = setattr(object, "name", 1)\n'
_ACCEPTED_RULES = ("python:no-comment-cruft", "python:no-dynamic-builtins")


@pytest.fixture
def accepted_file(tmp_path: Path) -> Path:
    path = tmp_path / "source.py"
    path.write_text(_ACCEPTED, encoding="utf-8")
    report = api.Standards(tmp_path).analyze([path.name], mode=api.AnalysisMode.RAW, rules=list(_ACCEPTED_RULES))
    assert {item.rule_id for item in report.diagnostics} == {"no-comment-cruft", "no-dynamic-builtins"}
    _accept(tmp_path, tuple(report.diagnostics))
    return path


def _accept(root: Path, diagnostics: tuple[Diagnostic, ...]) -> None:
    (root / "baseline.json").write_text(baseline.render(diagnostics), encoding="utf-8")
    adopted = Manifest("9.0.0", ("ruff",), ".", ".", diagnostic_baseline="baseline.json")
    (root / MANIFEST_NAME).write_text(adopted.render(), encoding="utf-8")


def _fixed(path: Path, source: str) -> str:
    path.write_text(source, encoding="utf-8")
    result = autofix.run(path.parent, [path.name])
    assert result.status == 0
    fixed = path.read_text(encoding="utf-8")
    assert result.changed == ((path,) if fixed != source else ())
    return fixed


def test_a_new_finding_is_fixed_and_the_accepted_ones_stay(accepted_file: Path) -> None:
    fixed = _fixed(accepted_file, f"{_ACCEPTED}limit = 10000000\n")

    assert fixed == f"{_ACCEPTED}limit = 10_000_000\n"
    assert _fixed(accepted_file, fixed) == fixed


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(f"{_ACCEPTED}\n\n# ========\nlimit = 1\n", id="the rule has accepted findings in this file"),
        pytest.param(
            '# ========\nvalue = setattr(object, "name", 1) + 10000000\n',
            id="the edit is on the line of an accepted finding",
        ),
        pytest.param(f"{_ACCEPTED}import json\n\nlimit = 10000000\n", id="Ruff would still report the file"),
        pytest.param(f"{_ACCEPTED}limit  =  10000000\n", id="the file is not formatted"),
    ],
)
def test_the_file_keeps_its_bytes_when(accepted_file: Path, source: str) -> None:
    assert _fixed(accepted_file, source) == source


def test_accepted_findings_of_another_tool_stop_the_fix(tmp_path: Path) -> None:
    path = tmp_path / "source.py"
    accepted = Diagnostic(
        "F401", "unused", Severity.ERROR, "ruff", Location(path.name), rule_id="unused-import", fingerprint="a" * 64
    )
    _accept(tmp_path, (accepted,))

    assert _fixed(path, "limit = 10000000\n") == "limit = 10000000\n"


def test_a_fix_that_would_leave_a_new_finding_is_dropped(tmp_path: Path) -> None:
    path = tmp_path / "source.py"
    accepted = 'value = setattr(object, "name", 1)\n'
    path.write_text(accepted, encoding="utf-8")
    rules = ["python:no-dynamic-builtins"]
    report = api.Standards(tmp_path).analyze([path.name], mode=api.AnalysisMode.RAW, rules=rules)
    _accept(tmp_path, tuple(report.diagnostics))
    guards = (
        "\n\ndef first(closed: str, messages: list[str]) -> str | None:\n"
        '    if closed or "left" in messages or "ended" in messages:\n        return None\n{}'
        '    if "muted" in messages or "held" in messages or "lost" in messages:\n        return None\n    return messages[0]\n'
    )
    source = accepted + guards.format("    # ========\n")

    assert _fixed(path, source) == source
    path.write_text(accepted + guards.format(""), encoding="utf-8")
    after = api.Standards(tmp_path).analyze([path.name], mode=api.AnalysisMode.RAW)
    assert "merge-converging-adjacent-guards" in {item.rule_id for item in after.diagnostics}
