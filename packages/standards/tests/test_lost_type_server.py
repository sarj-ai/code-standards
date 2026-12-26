from __future__ import annotations

import json
import os
from typing import TYPE_CHECKING, Final

import pytest

from sarj_standards.libs.adoption.configs import OXLINT_SUPPRESSIONS
from sarj_standards.libs.diagnostics import Completion, TrustMode
from sarj_standards.libs.linting import oxlint
from sarj_standards.libs.linting.external import LocalProcessExecutor, analyze_external
from sarj_standards.libs.linting.process import ProcessOutput
from tests.oxlint_project import MODULES, project


if TYPE_CHECKING:
    from pathlib import Path

    from sarj_standards.libs.diagnostics import ToolReport
    from sarj_standards.libs.linting.process import ProcessRequest


pytestmark = pytest.mark.skipif(os.name == "nt", reason="needs SIGKILL and a shell script")

_TYPED_RULE: Final = "@sarj/no-map-has-then-get"
_CONFIG: Final = f"""
import {{ createConfig }} from "./oxlint.strict.ts";
export default {{ extends: [createConfig()], rules: {{ "{_TYPED_RULE}": "error" }} }};
"""
_LOOKUP: Final = """
export function NAME(cache: ReadonlyMap<string, number>, key: string): number | null {
  if (cache.has(key)) {
    return cache.get(key)!;
  }
  return null;
}
"""
_DIRECTIVE: Final = f"// eslint-disable-next-line {_TYPED_RULE} -- The fixture accepts this lookup.\n"
_ACCEPTED: Final = _LOOKUP.replace("NAME", "accepted")
_EXCUSED: Final = _LOOKUP.replace("NAME", "excused").replace("  if (", f"  {_DIRECTIVE}  if (")
_NEW: Final = _LOOKUP.replace("NAME", "added")


def _accept(root: Path, file: str) -> None:
    accepted = json.dumps({file: {_TYPED_RULE: {"count": 1}}})
    (root / OXLINT_SUPPRESSIONS).write_text(accepted, encoding="utf-8")


def _with_type_server(root: Path, script: str) -> None:
    [real] = (MODULES / "@tsrs").glob("*/tsrs")
    server = root / "tsrs-server"
    server.write_text(
        f"#!/bin/sh\necho run >> '{root / 'runs'}'\n{script.replace('REAL', str(real))}\n", encoding="utf-8"
    )
    server.chmod(0o755)
    package = root / "node_modules/tsrs"
    package.unlink()
    package.mkdir()
    (package / "package.json").write_text(
        '{"name":"tsrs","exports":{"./sync":"./sync.cjs","./ast":"./ast.cjs"}}', encoding="utf-8"
    )
    installed = MODULES / "tsrs/dist"
    (package / "sync.cjs").write_text(
        f"process.env.TSRS_BINARY = {json.dumps(str(server))};\n"
        f"module.exports = require({json.dumps(str(installed / 'api/sync/api.js'))});\n",
        encoding="utf-8",
    )
    (package / "ast.cjs").write_text(
        f"module.exports = require({json.dumps(str(installed / 'ast/index.js'))});\n", encoding="utf-8"
    )


def _oxlint_report(root: Path) -> ToolReport:
    reports = analyze_external([str(root)], root=root, trust=TrustMode.TRUSTED, capabilities=frozenset({"typescript"}))
    [report] = [item for item in reports if item.name == "oxlint"]
    return report


def _runs(root: Path) -> int:
    return len((root / "runs").read_text(encoding="utf-8").splitlines())


def _killed_on_first_run(root: Path) -> str:
    return f'[ "$(wc -l < \'{root / "runs"}\')" -gt 1 ] || kill -9 $$\nexec REAL "$@"'


def _lost_after(*messages: str) -> ProcessOutput:
    failure = f"{oxlint.TSRS_FAILURE}, type-aware rules take their untyped path for the rest of the run: x"
    records = [
        {"message": message, "code": "eslint(no-debugger)", "severity": "error", "filename": "src/a.ts"}
        for message in messages
    ]
    return ProcessOutput(1, json.dumps({"diagnostics": records, "number_of_files": 1}), failure)


def _found(report: ToolReport) -> set[tuple[str, str]]:
    return {(item.rule_id or item.code, item.location.path) for item in report.diagnostics}


def test_accepted_findings_are_not_called_unused_after_the_type_server_was_killed_once(tmp_path: Path) -> None:
    root = project(tmp_path / "repo", {"src/a.ts": _ACCEPTED, "src/b.ts": _EXCUSED}, config=_CONFIG)
    _accept(root, "src/a.ts")
    _with_type_server(root, _killed_on_first_run(root))

    report = _oxlint_report(root)

    assert (report.completion, report.issues, _found(report), _runs(root)) == (Completion.COMPLETE, (), set(), 2)


def test_the_second_run_still_reports_new_findings_and_what_is_really_unused(tmp_path: Path) -> None:
    unused = f"{_DIRECTIVE}export const unused = 1;\n"
    root = project(
        tmp_path / "repo", {"src/a.ts": "export const a = 1;\n", "src/b.ts": unused, "src/c.ts": _NEW}, config=_CONFIG
    )
    _accept(root, "src/a.ts")
    _with_type_server(root, _killed_on_first_run(root))

    report = _oxlint_report(root)

    assert (report.completion, report.issues, _runs(root)) == (Completion.COMPLETE, (), 2)
    assert _found(report) == {
        (_TYPED_RULE, "src/c.ts"),
        (oxlint.UNUSED_DIRECTIVE, "src/b.ts"),
        (oxlint.UNUSED_SUPPRESSION, OXLINT_SUPPRESSIONS),
    }


def test_a_type_server_killed_twice_leaves_the_check_unfinished_without_blaming_the_code(tmp_path: Path) -> None:
    files = {"src/a.ts": _ACCEPTED, "src/b.ts": _EXCUSED, "src/c.ts": "debugger;\n"}
    root = project(tmp_path / "repo", files, config=_CONFIG)
    _accept(root, "src/a.ts")
    _with_type_server(root, "kill -9 $$")

    report = _oxlint_report(root)

    assert (report.completion, _found(report), _runs(root)) == (Completion.FAILED, {("no-debugger", "src/c.ts")}, 2)
    assert {issue.kind for issue in report.issues} == {"type-server-lost"}


def test_findings_of_both_unfinished_runs_are_kept_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = project(tmp_path / "repo", {"src/a.ts": "export const a = 1;\n"}, config=_CONFIG)
    outputs = iter((_lost_after("typed", "shared"), _lost_after("shared", "late")))

    def run(_executor: LocalProcessExecutor, _request: ProcessRequest) -> ProcessOutput:
        return next(outputs)

    monkeypatch.setattr(LocalProcessExecutor, "run", run)  # sarj-noqa: SARJ445 -- each run must fail at its own point.

    report = _oxlint_report(root)

    assert report.completion is Completion.FAILED
    assert [item.message for item in report.diagnostics] == ["typed", "shared", "late"]


@pytest.mark.parametrize(
    ("failure", "kind"),
    [
        (
            f"{oxlint.TSRS_FAILURE}, type-aware rules take their untyped path for the rest of the run: x",
            "type-server-lost",
        ),
        (
            f"{oxlint.TSRS_FAILURE} on /src/a.ts, type-aware rules take their untyped path for this file: x",
            "tool-failure",
        ),
    ],
)
def test_a_failed_type_request_never_reports_unused_suppressions(tmp_path: Path, failure: str, kind: str) -> None:
    stale = {
        "message": "There are suppressions that do not occur anymore.",
        "severity": "error",
        "filename": OXLINT_SUPPRESSIONS,
    }
    output = ProcessOutput(1, json.dumps({"diagnostics": [stale], "number_of_files": 1}), failure)

    result = oxlint.read_oxlint(output, root=tmp_path, cwd=tmp_path, selected=False)

    assert (result.diagnostics, [issue.kind for issue in result.issues]) == ((), [kind])
