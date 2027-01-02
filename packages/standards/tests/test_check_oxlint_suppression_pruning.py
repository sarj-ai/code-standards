from collections.abc import Mapping
import json
from pathlib import Path
import shutil
import subprocess
from typing import Final

import pytest

import sarj_standards.cli.main as cli
from sarj_standards.libs.adoption.configs import OXLINT_SUPPRESSIONS
from sarj_standards.libs.adoption.lifecycle import Command
from sarj_standards.libs.diagnostics import AnalysisReport, Completion, Diagnostic, Location, Severity, ToolReport
from sarj_standards.libs.json_boundary import parse_json
from sarj_standards.libs.linting import external, oxlint
from sarj_standards.libs.linting.process import ProcessCapabilities, ProcessOutput, ProcessRequest, RequestExecutor
from tests.oxlint_project import MODULES, PLUGIN, TYPESCRIPT, environment, project, require_oxlint


_CONFIG: Final = """
import { createConfig } from "./oxlint.strict.ts";
export default {
  extends: [createConfig()],
  rules: {
    "no-debugger": "error",
  },
};
"""


def test_prune_suppressions_preserve_unselected_prunes_only_selected_files(tmp_path: Path) -> None:
    root = project(
        tmp_path / "repo",
        {
            "src/fixed.ts": "export const fixed = 1;\n",
            "src/partial.ts": "debugger;\nexport const partial = 1;\n",
            "src/other-stale.ts": "export const other = 1;\n",
            "src/other-live.ts": "debugger;\n",
        },
        config=_CONFIG,
    )
    ledger = _write_suppressions(
        root,
        {
            "src/fixed.ts": {"no-debugger": 1},
            "src/partial.ts": {"no-debugger": 2},
            "src/other-stale.ts": {"no-debugger": 1},
            "src/other-live.ts": {"no-debugger": 1},
        },
    )
    [command] = oxlint.select_oxlint_commands(root, [str(root / "src/fixed.ts"), str(root / "src/partial.ts")]).commands

    result = oxlint.prune_suppressions(
        command, root=root, runner=external.DEFAULT_EXECUTOR, environment=environment(), preserve_unselected=True
    )

    assert result == oxlint.SuppressionPruneResult(ledger, changed=True, removed=2)
    assert oxlint.read_suppressions(root) == {
        "src/partial.ts": {"no-debugger": 1},
        "src/other-stale.ts": {"no-debugger": 1},
        "src/other-live.ts": {"no-debugger": 1},
    }


def test_prune_suppressions_preserve_unselected_rejects_unselected_mutation_and_restores(tmp_path: Path) -> None:
    root = _stub_oxlint_repo(
        tmp_path / "repo",
        {"src/a.ts": {"no-debugger": 1}, "src/other.ts": {"no-debugger": 1}},
    )
    ledger = root / OXLINT_SUPPRESSIONS
    before = ledger.read_bytes()
    [command] = oxlint.select_oxlint_commands(root, [str(root / "src/a.ts")]).commands

    def mutate_unselected(_request: ProcessRequest) -> ProcessOutput:
        ledger.write_text("{}", encoding="utf-8")
        return ProcessOutput(0, '{"diagnostics": [], "number_of_files": 1}', "")

    with pytest.raises(ValueError, match="unselected files"):
        oxlint.prune_suppressions(
            command,
            root=root,
            runner=RequestExecutor(mutate_unselected, ProcessCapabilities()),
            environment={},
            preserve_unselected=True,
        )

    assert ledger.read_bytes() == before


def test_with_command_files_replaces_operands_and_rejects_missing_separator(tmp_path: Path) -> None:
    root = _stub_oxlint_repo(tmp_path / "repo", {"src/a.ts": {"no-debugger": 1}})
    [command] = oxlint.select_oxlint_commands(root, [str(root / "src/a.ts")]).commands
    narrowed = oxlint.with_command_files(command, (root / "src/b.ts", root / "src/a.ts"))

    assert oxlint.command_files(narrowed) == frozenset({(root / "src/a.ts").resolve(), (root / "src/b.ts").resolve()})
    with pytest.raises(ValueError, match="operand separator"):
        oxlint.with_command_files(Command("Oxlint", ("oxlint", "-c", "oxlint.config.ts"), root), (root / "src/a.ts",))


def test_check_fix_prunes_selected_stale_suppression_and_passes(tmp_path: Path) -> None:
    root = _git_oxlint_repo(
        tmp_path / "repo",
        files={"src/a.ts": "export const a = 1;\n", "src/other.ts": "export const other = 1;\n"},
        suppressions={"src/a.ts": {"no-debugger": 1}, "src/other.ts": {"no-debugger": 1}},
    )

    assert cli.main(["--root", str(root), "check", "--trust-repository-code", "src/a.ts"]) == 1
    assert "src/a.ts" in oxlint.read_suppressions(root)
    assert cli.main(["--root", str(root), "check", "--fix", "--trust-repository-code", "src/a.ts"]) == 0
    assert oxlint.read_suppressions(root) == {"src/other.ts": {"no-debugger": 1}}


def test_check_fix_json_prunes_selected_stale_suppression_and_passes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _git_oxlint_repo(
        tmp_path / "repo",
        files={"src/a.ts": "export const a = 1;\n", "src/other.ts": "export const other = 1;\n"},
        suppressions={"src/a.ts": {"no-debugger": 1}, "src/other.ts": {"no-debugger": 1}},
    )
    capsys.readouterr()

    status = cli.main(
        ["--root", str(root), "check", "--fix", "--trust-repository-code", "--format", "json", "src/a.ts"]
    )

    assert status == 0
    assert _diagnostic_codes(capsys.readouterr().out) == []
    assert oxlint.read_suppressions(root) == {"src/other.ts": {"no-debugger": 1}}


def test_check_staged_fix_prunes_stale_suppression_without_staging_ledger(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _git_oxlint_repo(
        tmp_path / "repo",
        files={"src/a.ts": "debugger;\n", "src/other.ts": "export const other = 1;\n"},
        suppressions={"src/a.ts": {"no-debugger": 1}, "src/other.ts": {"no-debugger": 1}},
    )
    (root / "src/a.ts").write_text("export const a = 1;\n", encoding="utf-8")
    _git(root, "add", "src/a.ts")
    before_index = _git(root, "ls-files", "--stage", OXLINT_SUPPRESSIONS)
    capsys.readouterr()

    first = cli.main(["--root", str(root), "check", "--staged", "--fix", "--trust-repository-code"])
    output = capsys.readouterr()

    assert first == 1
    assert oxlint.read_suppressions(root) == {"src/other.ts": {"no-debugger": 1}}
    assert _git(root, "ls-files", "--stage", OXLINT_SUPPRESSIONS) == before_index
    assert "oxlint/unused-suppression" not in output.out
    assert "Safe fixes applied." in output.err
    assert OXLINT_SUPPRESSIONS in output.err


def test_check_staged_fix_passes_after_staging_pruned_ledger(tmp_path: Path) -> None:
    root = _git_oxlint_repo(
        tmp_path / "repo",
        files={"src/a.ts": "debugger;\n", "src/other.ts": "export const other = 1;\n"},
        suppressions={"src/a.ts": {"no-debugger": 1}, "src/other.ts": {"no-debugger": 1}},
    )
    (root / "src/a.ts").write_text("export const a = 1;\n", encoding="utf-8")
    _git(root, "add", "src/a.ts")

    assert cli.main(["--root", str(root), "check", "--staged", "--fix", "--trust-repository-code"]) == 1
    _git(root, "add", OXLINT_SUPPRESSIONS)
    assert cli.main(["--root", str(root), "check", "--staged", "--fix", "--trust-repository-code"]) == 0


def test_check_staged_fix_json_prunes_and_requires_review(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = _git_oxlint_repo(
        tmp_path / "repo",
        files={"src/a.ts": "debugger;\n", "src/other.ts": "export const other = 1;\n"},
        suppressions={"src/a.ts": {"no-debugger": 1}, "src/other.ts": {"no-debugger": 1}},
    )
    (root / "src/a.ts").write_text("export const a = 1;\n", encoding="utf-8")
    _git(root, "add", "src/a.ts")
    capsys.readouterr()

    status = cli.main(
        ["--root", str(root), "check", "--staged", "--fix", "--trust-repository-code", "--format", "json"]
    )
    assert status == 1
    assert _diagnostic_codes(capsys.readouterr().out) == ["fix.review-required"]
    assert oxlint.read_suppressions(root) == {"src/other.ts": {"no-debugger": 1}}


def test_check_staged_fix_prunes_ledger_alongside_source_formatting_fix(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _git_oxlint_repo(
        tmp_path / "repo",
        files={"src/a.ts": "debugger;\n", "src/other.ts": "export const other = 1;\n"},
        suppressions={"src/a.ts": {"no-debugger": 1}, "src/other.ts": {"no-debugger": 1}},
    )
    (root / "src/a.ts").write_text("export const a=1\n", encoding="utf-8")
    _git(root, "add", "src/a.ts")
    capsys.readouterr()

    status = cli.main(["--root", str(root), "check", "--staged", "--fix", "--trust-repository-code"])
    output = capsys.readouterr()

    assert status == 1
    assert (root / "src/a.ts").read_text(encoding="utf-8") == "export const a = 1;\n"
    assert oxlint.read_suppressions(root) == {"src/other.ts": {"no-debugger": 1}}
    assert "oxlint/unused-suppression" not in output.out
    assert "src/a.ts" in output.err
    assert OXLINT_SUPPRESSIONS in output.err


def test_check_staged_fix_refuses_to_overwrite_unstaged_ledger_edits(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _git_oxlint_repo(
        tmp_path / "repo",
        files={"src/a.ts": "debugger;\n", "src/other.ts": "export const other = 1;\n"},
        suppressions={"src/a.ts": {"no-debugger": 1}, "src/other.ts": {"no-debugger": 1}},
    )
    (root / "src/a.ts").write_text("export const a = 1;\n", encoding="utf-8")
    _git(root, "add", "src/a.ts")
    dirty = (root / OXLINT_SUPPRESSIONS).read_text(encoding="utf-8") + "\n"
    (root / OXLINT_SUPPRESSIONS).write_text(dirty, encoding="utf-8")
    capsys.readouterr()

    status = cli.main(["--root", str(root), "check", "--staged", "--fix", "--trust-repository-code"])
    output = capsys.readouterr()

    assert status == 1
    assert (root / OXLINT_SUPPRESSIONS).read_text(encoding="utf-8") == dirty
    assert oxlint.UNUSED_SUPPRESSION in output.out


def test_check_staged_fix_refuses_to_edit_untracked_ledger(tmp_path: Path) -> None:
    root = _git_oxlint_repo(
        tmp_path / "repo",
        files={"src/a.ts": "debugger;\n"},
        suppressions={},
        commit_ledger=False,
    )
    ledger = _write_suppressions(root, {"src/a.ts": {"no-debugger": 1}})
    before = ledger.read_bytes()
    (root / "src/a.ts").write_text("export const a = 1;\n", encoding="utf-8")
    _git(root, "add", "src/a.ts")

    status = cli.main(["--root", str(root), "check", "--staged", "--fix", "--trust-repository-code"])

    assert status == 1
    assert ledger.read_bytes() == before


@pytest.mark.parametrize(
    ("flags", "expected_status"),
    [
        pytest.param(("--staged", "--trust-repository-code"), 1, id="read-only-staged"),
        pytest.param(("--staged", "--fix", "--trust-repository-code", "--skip-typescript"), 0, id="skip-typescript"),
        pytest.param(
            ("--staged", "--trust-repository-code", "--rule", "oxlint:no-oxlint-directive"), 0, id="selected-rule"
        ),
    ],
)
def test_check_leaves_ledger_untouched_when_pruning_does_not_apply(
    tmp_path: Path, flags: tuple[str, ...], expected_status: int
) -> None:
    root = _git_oxlint_repo(
        tmp_path / "repo",
        files={"src/a.ts": "debugger;\n"},
        suppressions={"src/a.ts": {"no-debugger": 1}},
    )
    before = (root / OXLINT_SUPPRESSIONS).read_bytes()
    (root / "src/a.ts").write_text("export const a = 1;\n", encoding="utf-8")
    _git(root, "add", "src/a.ts")

    assert cli.main(["--root", str(root), "check", *flags]) == expected_status
    assert (root / OXLINT_SUPPRESSIONS).read_bytes() == before


def test_check_staged_fix_supports_nested_typescript_dest_with_external_file(tmp_path: Path) -> None:
    root = _git_nested_typescript_repo(tmp_path / "repo")
    report = _stale_suppression_report(root, ledger=f"frontend/{OXLINT_SUPPRESSIONS}")

    assert external.prune_stale_oxlint_suppressions(root, [str(root / "scripts/tool.ts")], report, scoped=True) == ()
    assert oxlint.read_suppressions(root / "frontend") == {
        "src/app.ts": {"no-debugger": 1},
        "src/other.ts": {"no-debugger": 1},
    }


def test_check_staged_fix_prunes_subdirectory_ledger_and_preserves_custom_index(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _git_nested_typescript_repo(tmp_path / "repo")
    (root / "frontend/src/app.ts").write_text("export const app = 1;\n", encoding="utf-8")
    custom_index = root / ".git/custom-index"
    shutil.copy2(root / ".git/index", custom_index)
    monkeypatch.setenv("GIT_INDEX_FILE", str(custom_index))
    _git_with_env(root, {"GIT_INDEX_FILE": str(custom_index)}, "add", "frontend/src/app.ts")
    before_index = _git_with_env(
        root, {"GIT_INDEX_FILE": str(custom_index)}, "ls-files", "--stage", f"frontend/{OXLINT_SUPPRESSIONS}"
    )

    assert cli.main(["--root", str(root), "check", "--staged", "--fix", "--trust-repository-code"]) == 1
    assert oxlint.read_suppressions(root / "frontend") == {"src/other.ts": {"no-debugger": 1}}
    assert (
        _git_with_env(
            root, {"GIT_INDEX_FILE": str(custom_index)}, "ls-files", "--stage", f"frontend/{OXLINT_SUPPRESSIONS}"
        )
        == before_index
    )


def test_check_staged_fix_prunes_already_staged_clean_ledger_and_refuses_dirty_staged_ledger(tmp_path: Path) -> None:
    root = _git_oxlint_repo(
        tmp_path / "repo",
        files={"src/a.ts": "debugger;\n", "src/other.ts": "export const other = 1;\n"},
        suppressions={"src/a.ts": {"no-debugger": 1}, "src/other.ts": {"no-debugger": 1}},
    )
    (root / "src/a.ts").write_text("export const a = 1;\n", encoding="utf-8")
    staged_ledger = _write_suppressions(root, {"src/a.ts": {"no-debugger": 1}, "src/other.ts": {"no-debugger": 1}})
    _git(root, "add", "src/a.ts", OXLINT_SUPPRESSIONS)
    dirty_bytes = staged_ledger.read_bytes() + b"\n"
    staged_ledger.write_bytes(dirty_bytes)

    assert cli.main(["--root", str(root), "check", "--staged", "--fix", "--trust-repository-code", "src/a.ts"]) == 1
    assert staged_ledger.read_bytes() == dirty_bytes
    _git(root, "add", OXLINT_SUPPRESSIONS)
    assert cli.main(["--root", str(root), "check", "--staged", "--fix", "--trust-repository-code", "src/a.ts"]) == 1
    assert oxlint.read_suppressions(root) == {"src/other.ts": {"no-debugger": 1}}


def test_prune_stale_oxlint_suppressions_skips_symlink_ledger(tmp_path: Path) -> None:
    root = _stub_oxlint_repo(tmp_path / "repo", {"src/a.ts": {"no-debugger": 1}})
    target = tmp_path / "outside.json"
    target.write_text('{"src/a.ts": {"no-debugger": {"count": 1}}}\n', encoding="utf-8")
    ledger = root / OXLINT_SUPPRESSIONS
    ledger.unlink()
    ledger.symlink_to(target)
    report = _stale_suppression_report(root)

    assert external.prune_stale_oxlint_suppressions(root, [str(root / "src/a.ts")], report, scoped=True) == ()
    assert target.read_text(encoding="utf-8") == '{"src/a.ts": {"no-debugger": {"count": 1}}}\n'


def test_check_staged_fix_reports_remaining_error_after_pruning_stale_suppression(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _git_oxlint_repo(
        tmp_path / "repo",
        files={"src/a.ts": "debugger;\n", "src/b.ts": "export const b = 1;\n", "src/other.ts": "export const c = 1;\n"},
        suppressions={"src/a.ts": {"no-debugger": 1}, "src/other.ts": {"no-debugger": 1}},
    )
    (root / "src/a.ts").write_text("export const a = 1;\n", encoding="utf-8")
    (root / "src/b.ts").write_text("debugger;\n", encoding="utf-8")
    _git(root, "add", "src/a.ts", "src/b.ts")
    capsys.readouterr()

    status = cli.main(["--root", str(root), "check", "--staged", "--fix", "--trust-repository-code"])
    output = capsys.readouterr()

    assert status == 1
    assert oxlint.read_suppressions(root) == {"src/other.ts": {"no-debugger": 1}}
    assert "no-debugger" in output.out
    assert oxlint.UNUSED_SUPPRESSION not in output.out


def test_check_fix_repository_wide_prunes_stale_and_deleted_file_entries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("SARJ_STANDARDS_BASE", raising=False)
    monkeypatch.delenv("GITHUB_EVENT_NAME", raising=False)
    monkeypatch.delenv("GITHUB_EVENT_PATH", raising=False)
    monkeypatch.delenv("GITHUB_BASE_REF", raising=False)
    root = _git_oxlint_repo(
        tmp_path / "repo",
        files={"src/a.ts": "export const a = 1;\n"},
        suppressions={"src/a.ts": {"no-debugger": 1}, "src/deleted.ts": {"no-debugger": 1}},
    )

    assert cli.main(["--root", str(root), "check", "--fix", "--trust-repository-code"]) == 0
    assert oxlint.read_suppressions(root) == {}


def _git_oxlint_repo(
    target: Path,
    *,
    files: Mapping[str, str],
    suppressions: Mapping[str, Mapping[str, int]],
    commit_ledger: bool = True,
) -> Path:
    require_oxlint()
    target.mkdir(parents=True, exist_ok=True)
    (target / "package.json").write_text('{"name":"fixture","type":"module","private":true}\n', encoding="utf-8")
    (target / "tsconfig.json").write_text(
        '{"compilerOptions":{"strict":true,"module":"nodenext","moduleResolution":"nodenext","noEmit":true,'
        '"skipLibCheck":true,"allowImportingTsExtensions":true},"include":["src/**/*.ts"]}\n',
        encoding="utf-8",
    )
    (target / ".gitignore").write_text("node_modules/\n", encoding="utf-8")
    for name, text in files.items():
        path = target / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    _git(target, "init", "-q")
    assert cli.main(["--root", str(target), "setup", "--no-install"]) == 0
    _link_typescript_toolchain(target)
    if commit_ledger:
        _write_suppressions(target, suppressions)
    _git(target, "add", "--all")
    _git(target, "-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-qm", "init")
    return target


def _link_typescript_toolchain(root: Path) -> None:
    modules = root / "node_modules"
    modules.mkdir(exist_ok=True)
    for entry in MODULES.iterdir():
        if entry.name != "@sarj":
            (modules / entry.name).symlink_to(entry, target_is_directory=entry.is_dir())
    plugin = modules / "@sarj" / "eslint-plugin"
    plugin.mkdir(parents=True)
    (plugin / "package.json").write_text((TYPESCRIPT / "package.json").read_text(encoding="utf-8"), encoding="utf-8")
    (plugin / "dist").symlink_to(PLUGIN.parent, target_is_directory=True)


def _stub_oxlint_repo(root: Path, entries: Mapping[str, Mapping[str, int]]) -> Path:
    (root / "src").mkdir(parents=True)
    (root / "src/a.ts").write_text("export const a = 1;\n", encoding="utf-8")
    (root / "src/b.ts").write_text("export const b = 1;\n", encoding="utf-8")
    (root / "oxlint.config.ts").write_text("export default {};\n", encoding="utf-8")
    bin_dir = root / "node_modules/.bin"
    bin_dir.mkdir(parents=True)
    (bin_dir / "oxlint").write_text("", encoding="utf-8")
    (bin_dir / "tsgolint").write_text("", encoding="utf-8")
    _write_suppressions(root, entries)
    return root


def _write_suppressions(root: Path, entries: Mapping[str, Mapping[str, int]]) -> Path:
    ledger = root / OXLINT_SUPPRESSIONS
    payload = {
        file_key: {rule_id: {"count": count} for rule_id, count in rules.items()} for file_key, rules in entries.items()
    }
    ledger.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return ledger


def _diagnostic_codes(raw: str) -> list[str]:
    payload = parse_json(raw)
    assert isinstance(payload, dict)
    diagnostics = payload.get("diagnostics")
    assert isinstance(diagnostics, list)
    codes: list[str] = []
    for item in diagnostics:
        assert isinstance(item, dict)
        code = item.get("code")
        assert isinstance(code, str)
        codes.append(code)
    return codes


def _git(root: Path, *arguments: str) -> str:
    return _git_with_env(root, {}, *arguments)


def _git_with_env(root: Path, env: Mapping[str, str], *arguments: str) -> str:
    return subprocess.run(
        ("git", *arguments), cwd=root, check=True, capture_output=True, text=True, env=dict(env)
    ).stdout


def _git_nested_typescript_repo(target: Path) -> Path:
    require_oxlint()
    frontend = target / "frontend"
    frontend.mkdir(parents=True, exist_ok=True)
    (frontend / "package.json").write_text('{"name":"frontend","type":"module","private":true}\n', encoding="utf-8")
    (frontend / "tsconfig.json").write_text(
        '{"compilerOptions":{"strict":true,"module":"nodenext","moduleResolution":"nodenext","noEmit":true,'
        '"skipLibCheck":true,"allowImportingTsExtensions":true},"include":["src/**/*.ts","../scripts/**/*.ts"]}\n',
        encoding="utf-8",
    )
    (target / ".gitignore").write_text("node_modules/\n", encoding="utf-8")
    (frontend / "src").mkdir(parents=True, exist_ok=True)
    (frontend / "src/app.ts").write_text("debugger;\n", encoding="utf-8")
    (frontend / "src/other.ts").write_text("export const other = 1;\n", encoding="utf-8")
    (target / "scripts").mkdir(parents=True, exist_ok=True)
    (target / "scripts/tool.ts").write_text("export const tool = 1;\n", encoding="utf-8")
    _git(target, "init", "-q")
    assert cli.main(["--root", str(target), "setup", "--no-install", "--typescript-dest", "frontend"]) == 0
    _link_typescript_toolchain(frontend)
    _write_suppressions(frontend, {"src/app.ts": {"no-debugger": 1}, "src/other.ts": {"no-debugger": 1}})
    _git(target, "add", "--all")
    _git(target, "-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-qm", "init")
    return target


def _stale_suppression_report(root: Path, *, ledger: str = OXLINT_SUPPRESSIONS) -> AnalysisReport:
    diagnostic = Diagnostic(
        oxlint.UNUSED_SUPPRESSION,
        "There are suppressions that do not occur anymore.",
        Severity.ERROR,
        "oxlint",
        Location(ledger),
        rule_id=oxlint.UNUSED_SUPPRESSION,
    )
    return AnalysisReport.from_tools(root, (ToolReport("oxlint", Completion.COMPLETE, diagnostics=(diagnostic,)),))
