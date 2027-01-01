from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
import json
import os
from pathlib import Path
import stat
import subprocess
from typing import Final

import pytest

from sarj_standards import __version__
from sarj_standards.libs.adoption import manifest, transaction, typescript_tooling
from sarj_standards.libs.adoption.configs import OXLINT_SUPPRESSIONS
from sarj_standards.libs.linting import oxlint
from sarj_standards.libs.linting.process import ProcessCapabilities, ProcessOutput, ProcessRequest, RequestExecutor
from sarj_standards.libs.release import rollout
from tests.oxlint_project import MODULES, analyze, environment, project


_TYPED_RULE: Final = "@sarj/no-map-has-then-get"
_TYPED_CONFIG: Final = f"""
import {{ createConfig }} from "./oxlint.strict.ts";
export default {{ extends: [createConfig()], rules: {{ "{_TYPED_RULE}": "error" }} }};
"""
_TYPED_LOOKUP: Final = """
export function lookup(cache: ReadonlyMap<string, number>, key: string): number | null {
  if (cache.has(key)) {
    return cache.get(key)!;
  }
  return null;
}
"""


def _write_manifest(
    root: Path,
    *,
    configs: tuple[str, ...] = ("typescript",),
    excluded_paths: tuple[str, ...] = (),
) -> None:
    (root / manifest.MANIFEST_NAME).write_text(
        manifest.Manifest(__version__, configs, ".", ".", excluded_paths=excluded_paths).render(),
        encoding="utf-8",
    )


def _write_suppressions(
    root: Path, entries: Mapping[str, Mapping[str, int]], *, trailing_newline: bool = False
) -> Path:
    ledger = root / OXLINT_SUPPRESSIONS
    payload = {
        file_key: {rule_id: {"count": count} for rule_id, count in rules.items()} for file_key, rules in entries.items()
    }
    text = json.dumps(payload, indent=2) + ("\n" if trailing_newline else "")
    ledger.write_text(text, encoding="utf-8")
    return ledger


def _stub_oxlint_repo(root: Path, entries: Mapping[str, Mapping[str, int]], *, trailing_newline: bool = False) -> Path:
    (root / "src").mkdir(parents=True)
    (root / "src/a.ts").write_text("debugger;\n", encoding="utf-8")
    (root / "oxlint.config.ts").write_text("export default {};\n", encoding="utf-8")
    bin_dir = root / "node_modules/.bin"
    bin_dir.mkdir(parents=True)
    (bin_dir / "oxlint").write_text("", encoding="utf-8")
    (bin_dir / "tsgolint").write_text("", encoding="utf-8")
    _write_manifest(root)
    return _write_suppressions(root, entries, trailing_newline=trailing_newline)


def _with_type_server(root: Path, script: str) -> None:
    [real] = (MODULES / "@tsrs").glob("*/tsrs")
    server = root / "tsrs-server"
    server.write_text(
        f"#!/bin/sh\necho run >> '{root / 'runs'}'\n{script.replace('REAL', str(real))}\n",
        encoding="utf-8",
    )
    server.chmod(0o755)
    package = root / "node_modules/tsrs"
    package.unlink()
    package.mkdir()
    (package / "package.json").write_text(
        '{"name":"tsrs","exports":{"./sync":"./sync.cjs","./ast":"./ast.cjs"}}',
        encoding="utf-8",
    )
    installed = MODULES / "tsrs/dist"
    (package / "sync.cjs").write_text(
        f"process.env.TSRS_BINARY = {json.dumps(str(server))};\n"
        f"module.exports = require({json.dumps(str(installed / 'api/sync/api.js'))});\n",
        encoding="utf-8",
    )
    (package / "ast.cjs").write_text(
        f"module.exports = require({json.dumps(str(installed / 'ast/index.js'))});\n",
        encoding="utf-8",
    )


@dataclass(frozen=True, slots=True)
class _TypedProject:
    root: Path
    ledger: Path


@dataclass(frozen=True, slots=True)
class _RecordedCall:
    argv: tuple[str, ...]
    cwd: Path | None
    check: bool
    env: Mapping[str, str] | None


def _typed_project(tmp_path: Path, script: str) -> _TypedProject:
    root = project(
        tmp_path / "repo",
        {"src/typed.ts": _TYPED_LOOKUP, "src/stale.ts": "export const clean = 1;\n"},
        config=_TYPED_CONFIG,
    )
    _write_manifest(root)
    ledger = _write_suppressions(
        root,
        {"src/typed.ts": {_TYPED_RULE: 1}, "src/stale.ts": {"no-debugger": 1}},
    )
    _with_type_server(root, script.format(runs=root / "runs"))
    return _TypedProject(root, ledger)


class _RecordingRunner:
    def __init__(self, handler: Callable[[Sequence[str], Path | None], subprocess.CompletedProcess[str]]) -> None:
        self.handler = handler
        self.calls: list[_RecordedCall] = []

    def run(
        self,
        command: Sequence[str],
        *,
        cwd: Path | None = None,
        check: bool = True,
        env: Mapping[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        argv = tuple(command)
        self.calls.append(_RecordedCall(argv, cwd, check, env))
        return self.handler(argv, cwd)


def _ignore_report(_message: str) -> None:
    return None


def test_rollout_prunes_stale_oxlint_suppressions_and_unblocks_full_check(tmp_path: Path) -> None:
    root = project(
        tmp_path / "repo",
        {
            "src/stale.ts": "export const clean = 1;\n",
            "src/partial.ts": "debugger;\n",
            "src/live.ts": "debugger;\ndebugger;\n",
            "src/new.ts": "debugger;\n",
        },
    )
    _write_manifest(root)
    ledger = _write_suppressions(
        root,
        {
            "src/stale.ts": {"no-debugger": 1},
            "src/partial.ts": {"no-debugger": 3},
            "src/live.ts": {"no-debugger": 2},
        },
    )
    ledger.chmod(0o640)
    before_rules = {(item.rule_id, item.location.path) for item in analyze(root, oxlint.OxlintRequest()).diagnostics}
    assert (oxlint.UNUSED_SUPPRESSION, OXLINT_SUPPRESSIONS) in before_rules

    allowed = rollout.managed_rollout_paths(root, frozenset())
    pruned = rollout.prune_stale_oxlint_suppressions(
        root,
        rollout.SubprocessRunner(),
        (),
        environment=environment(),
        version=__version__,
        allowed_paths=allowed,
        preserved={},
        report=_ignore_report,
    )

    assert pruned == {OXLINT_SUPPRESSIONS: 3}
    assert oxlint.read_suppressions(root) == {
        "src/live.ts": {"no-debugger": 2},
        "src/partial.ts": {"no-debugger": 1},
    }
    assert stat.S_IMODE(ledger.stat(follow_symlinks=False).st_mode) == 0o640
    rollout.reject_unsafe_diff((OXLINT_SUPPRESSIONS,), allowed_paths=allowed)
    after_rules = {(item.rule_id, item.location.path) for item in analyze(root, oxlint.OxlintRequest()).diagnostics}
    assert (oxlint.UNUSED_SUPPRESSION, OXLINT_SUPPRESSIONS) not in after_rules
    assert ("no-debugger", "src/new.ts") in after_rules


def test_rollout_pruning_all_stale_entries_keeps_empty_ledger_file(tmp_path: Path) -> None:
    root = project(tmp_path / "repo", {"src/stale.ts": "export const clean = 1;\n"})
    _write_manifest(root)
    ledger = _write_suppressions(root, {"src/stale.ts": {"no-debugger": 1}})
    allowed = rollout.managed_rollout_paths(root, frozenset())

    pruned = rollout.prune_stale_oxlint_suppressions(
        root,
        rollout.SubprocessRunner(),
        (),
        environment=environment(),
        version=__version__,
        allowed_paths=allowed,
        preserved={},
        report=_ignore_report,
    )

    assert pruned == {OXLINT_SUPPRESSIONS: 1}
    assert ledger.is_file()
    assert oxlint.read_suppressions(root) == {}
    rollout.reject_unsafe_diff((OXLINT_SUPPRESSIONS,), allowed_paths=allowed)
    assert analyze(root, oxlint.OxlintRequest()).diagnostics == ()


def test_rollout_pruning_already_clean_ledger_preserves_exact_bytes(tmp_path: Path) -> None:
    root = project(tmp_path / "repo", {"src/live.ts": "debugger;\n"})
    _write_manifest(root)
    ledger = _write_suppressions(root, {"src/live.ts": {"no-debugger": 1}}, trailing_newline=True)
    before_bytes = ledger.read_bytes()
    allowed = rollout.managed_rollout_paths(root, frozenset())

    pruned = rollout.prune_stale_oxlint_suppressions(
        root,
        rollout.SubprocessRunner(),
        (),
        environment=environment(),
        version=__version__,
        allowed_paths=allowed,
        preserved={},
        report=_ignore_report,
    )

    assert pruned == {}
    assert ledger.read_bytes() == before_bytes


def test_rollout_pruning_respects_manifest_excluded_paths(tmp_path: Path) -> None:
    root = project(
        tmp_path / "repo",
        {"src/stale.ts": "export const clean = 1;\n", "src/excluded.ts": "export const excluded = 1;\n"},
    )
    _write_manifest(root, excluded_paths=("src/excluded.ts",))
    _write_suppressions(root, {"src/stale.ts": {"no-debugger": 1}, "src/excluded.ts": {"no-debugger": 1}})
    allowed = rollout.managed_rollout_paths(root, frozenset())

    pruned = rollout.prune_stale_oxlint_suppressions(
        root,
        rollout.SubprocessRunner(),
        (),
        environment=environment(),
        version=__version__,
        allowed_paths=allowed,
        preserved={},
        report=_ignore_report,
    )

    assert pruned == {OXLINT_SUPPRESSIONS: 1}
    assert oxlint.read_suppressions(root) == {"src/excluded.ts": {"no-debugger": 1}}


@pytest.mark.skipif(os.name == "nt", reason="needs SIGKILL and a shell script")
def test_rollout_pruning_recovers_after_one_type_server_kill(tmp_path: Path) -> None:
    fixture = _typed_project(tmp_path, '[ "$(wc -l < \'{runs}\')" -gt 1 ] || kill -9 $$\nexec REAL "$@"')
    messages: list[str] = []

    pruned = rollout.prune_stale_oxlint_suppressions(
        fixture.root,
        rollout.SubprocessRunner(),
        (),
        environment=environment(),
        version=__version__,
        allowed_paths=rollout.managed_rollout_paths(fixture.root, frozenset()),
        preserved={},
        report=messages.append,
    )

    assert pruned == {OXLINT_SUPPRESSIONS: 1}
    assert oxlint.read_suppressions(fixture.root) == {"src/typed.ts": {_TYPED_RULE: 1}}
    assert messages == []


@pytest.mark.skipif(os.name == "nt", reason="needs SIGKILL and a shell script")
def test_rollout_pruning_restores_ledger_after_repeated_type_server_kill(tmp_path: Path) -> None:
    fixture = _typed_project(tmp_path, "kill -9 $$")
    before_bytes = fixture.ledger.read_bytes()
    messages: list[str] = []

    pruned = rollout.prune_stale_oxlint_suppressions(
        fixture.root,
        rollout.SubprocessRunner(),
        (),
        environment=environment(),
        version=__version__,
        allowed_paths=rollout.managed_rollout_paths(fixture.root, frozenset()),
        preserved={},
        report=messages.append,
    )

    assert pruned == {}
    assert fixture.ledger.read_bytes() == before_bytes
    assert any(
        message.startswith("leaving stale Oxlint suppressions in oxlint-suppressions.json:") for message in messages
    )


@pytest.mark.parametrize(
    "mutation",
    [
        pytest.param("added-file", id="added-file"),
        pytest.param("added-rule", id="added-rule"),
        pytest.param("increased-count", id="increased-count"),
        pytest.param("deleted-ledger", id="deleted-ledger"),
        pytest.param("replaced-with-symlink", id="replaced-with-symlink"),
        pytest.param("invalid-json", id="invalid-json"),
    ],
)
def test_prune_suppressions_rejects_added_increased_or_deleted_ledger(tmp_path: Path, mutation: str) -> None:
    root = tmp_path / "repo"
    ledger = _stub_oxlint_repo(root, {"src/a.ts": {"no-debugger": 1}}, trailing_newline=True)
    ledger.chmod(0o640)
    before_bytes = ledger.read_bytes()
    outside = tmp_path / "outside.json"
    outside.write_text("{}", encoding="utf-8")

    def execute(_request: ProcessRequest) -> ProcessOutput:
        _mutate_ledger(root, ledger, outside, mutation)
        return ProcessOutput(0, '{"diagnostics":[],"number_of_files":1}', "")

    command = oxlint.select_oxlint_commands(root, [str(root)], label="prune").commands[0]
    with pytest.raises((OSError, ValueError)):
        oxlint.prune_suppressions(
            command, root=root, runner=RequestExecutor(execute, ProcessCapabilities()), environment={}
        )

    assert not ledger.is_symlink()
    assert ledger.read_bytes() == before_bytes
    assert stat.S_IMODE(ledger.stat(follow_symlinks=False).st_mode) == 0o640


def _mutate_ledger(root: Path, ledger: Path, outside: Path, mutation: str) -> None:
    match mutation:
        case "deleted-ledger":
            ledger.unlink()
        case "replaced-with-symlink":
            ledger.unlink()
            ledger.symlink_to(outside)
        case "invalid-json":
            ledger.write_text("{not-json", encoding="utf-8")
        case "added-file":
            _write_suppressions(root, {"src/a.ts": {"no-debugger": 1}, "src/b.ts": {"no-debugger": 1}})
        case "added-rule":
            _write_suppressions(root, {"src/a.ts": {"no-debugger": 1, "no-console": 1}})
        case _:
            _write_suppressions(root, {"src/a.ts": {"no-debugger": 2}})


def test_prune_suppressions_rejects_tsconfig_error_and_restores_ledger(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    ledger = _stub_oxlint_repo(root, {"src/a.ts": {"no-debugger": 1}}, trailing_newline=True)
    before_bytes = ledger.read_bytes()
    payload = json.dumps(
        {
            "diagnostics": [
                {
                    "message": "Invalid tsconfig",
                    "code": "typescript(tsconfig-error)",
                    "severity": "error",
                    "help": "Cannot find type definition file for 'missing-types'.",
                    "filename": "tsconfig.json",
                    "labels": [],
                }
            ],
            "number_of_files": 1,
        }
    )

    def execute(_request: ProcessRequest) -> ProcessOutput:
        ledger.write_text("{}", encoding="utf-8")
        return ProcessOutput(1, payload, "")

    command = oxlint.select_oxlint_commands(root, [str(root)], label="prune").commands[0]
    with pytest.raises(ValueError, match="Cannot find type definition file"):
        oxlint.prune_suppressions(
            command, root=root, runner=RequestExecutor(execute, ProcessCapabilities()), environment={}
        )

    assert ledger.read_bytes() == before_bytes


def test_rollout_skips_mismatched_controller_version_and_reports(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    _stub_oxlint_repo(root, {"src/a.ts": {"no-debugger": 1}})
    runner = _RecordingRunner(lambda argv, _cwd: subprocess.CompletedProcess(argv, 0, "", ""))
    messages: list[str] = []

    pruned = rollout.prune_stale_oxlint_suppressions(
        root,
        runner,
        (),
        environment={},
        version="0.0.0",
        allowed_paths=frozenset({OXLINT_SUPPRESSIONS}),
        preserved={},
        report=messages.append,
    )

    assert pruned == {}
    assert runner.calls == []
    assert "requires controller 0.0.0" in messages[0]


@pytest.mark.parametrize(
    ("allowed_paths", "preserve", "configs", "entries"),
    [
        pytest.param(frozenset[str](), False, ("typescript",), {"src/a.ts": {"no-debugger": 1}}, id="disallowed"),
        pytest.param(
            frozenset({OXLINT_SUPPRESSIONS}), True, ("typescript",), {"src/a.ts": {"no-debugger": 1}}, id="preserved"
        ),
        pytest.param(
            frozenset({OXLINT_SUPPRESSIONS}), False, ("ruff",), {"src/a.ts": {"no-debugger": 1}}, id="disabled"
        ),
        pytest.param(
            frozenset({OXLINT_SUPPRESSIONS}), False, ("typescript",), dict[str, dict[str, int]](), id="empty-ledger"
        ),
    ],
)
def test_rollout_skips_ineligible_and_empty_ledgers(
    tmp_path: Path,
    allowed_paths: frozenset[str],
    preserve: bool,
    configs: tuple[str, ...],
    entries: Mapping[str, Mapping[str, int]],
) -> None:
    root = tmp_path / "repo"
    ledger = _stub_oxlint_repo(root, entries)
    _write_manifest(root, configs=configs)
    preserved = {ledger: transaction.ManagedFile(ledger.read_bytes(), 0o644)} if preserve else {}
    runner = _RecordingRunner(lambda argv, _cwd: subprocess.CompletedProcess(argv, 0, "", ""))

    pruned = rollout.prune_stale_oxlint_suppressions(
        root,
        runner,
        (),
        environment={},
        version=__version__,
        allowed_paths=allowed_paths,
        preserved=preserved,
        report=_ignore_report,
    )

    assert pruned == {}
    assert runner.calls == []


def test_rollout_pruning_propagates_base_movement_and_restores_ledger(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    ledger = _stub_oxlint_repo(root, {"src/a.ts": {"no-debugger": 1}})
    before_bytes = ledger.read_bytes()

    def move_base(_argv: Sequence[str], _cwd: Path | None) -> subprocess.CompletedProcess[str]:
        ledger.write_text("{}", encoding="utf-8")
        msg = "base moved during prune"
        raise rollout.ConsumerBaseMovedError(msg)

    with pytest.raises(rollout.ConsumerBaseMovedError, match="base moved during prune"):
        rollout.prune_stale_oxlint_suppressions(
            root,
            _RecordingRunner(move_base),
            (),
            environment={},
            version=__version__,
            allowed_paths=frozenset({OXLINT_SUPPRESSIONS}),
            preserved={},
            report=_ignore_report,
        )

    assert ledger.read_bytes() == before_bytes


def test_typescript_tooling_finish_prunes_stale_suppressions(tmp_path: Path) -> None:
    root = project(
        tmp_path / "repo",
        {
            "src/stale.ts": "export const clean = 1;\n",
            "src/live.ts": "debugger;\n",
            "oxfmt.config.mts": 'import { createConfig } from "./oxfmt.strict.mts";\nexport default createConfig({});\n',
        },
    )
    ledger = _write_suppressions(
        root,
        {"src/stale.ts": {"no-debugger": 1}, "src/live.ts": {"no-debugger": 1}},
    )
    files = transaction.FileTransaction.capture(root, (ledger,), mode=transaction.CaptureMode.EXPLICIT)

    notes = typescript_tooling.finish(root, root, files, written=(ledger,))

    assert notes == ("pruned oxlint-suppressions.json to the findings Oxlint reports",)
    assert oxlint.read_suppressions(root) == {"src/live.ts": {"no-debugger": 1}}
    assert files.rollback().ok
    assert oxlint.read_suppressions(root) == {
        "src/stale.ts": {"no-debugger": 1},
        "src/live.ts": {"no-debugger": 1},
    }


def test_rollout_pruning_handles_multiple_projects_sharing_one_ledger(tmp_path: Path) -> None:
    root = project(
        tmp_path / "repo",
        {
            "packages/a/oxlint.config.ts": 'import { createConfig } from "../../oxlint.strict.ts";\nexport default { extends: [createConfig()] };\n',
            "packages/b/oxlint.config.ts": 'import { createConfig } from "../../oxlint.strict.ts";\nexport default { extends: [createConfig()] };\n',
            "packages/a/stale.ts": "export const clean = 1;\n",
            "packages/a/live.ts": "debugger;\n",
            "packages/b/stale.ts": "export const clean = 2;\n",
            "packages/b/live.ts": "debugger;\n",
        },
    )
    (root / "oxlint.config.ts").unlink()
    _write_manifest(root)
    _write_suppressions(
        root,
        {
            "packages/a/stale.ts": {"no-debugger": 1},
            "packages/a/live.ts": {"no-debugger": 1},
            "packages/b/stale.ts": {"no-debugger": 1},
            "packages/b/live.ts": {"no-debugger": 1},
        },
    )

    pruned = rollout.prune_stale_oxlint_suppressions(
        root,
        rollout.SubprocessRunner(),
        (),
        environment=environment(),
        version=__version__,
        allowed_paths=rollout.managed_rollout_paths(root, frozenset()),
        preserved={},
        report=_ignore_report,
    )

    assert pruned == {OXLINT_SUPPRESSIONS: 2}
    assert oxlint.read_suppressions(root) == {
        "packages/a/live.ts": {"no-debugger": 1},
        "packages/b/live.ts": {"no-debugger": 1},
    }


def _nested_project(parent: Path) -> None:
    (parent / "src").mkdir(parents=True)
    (parent / "src/a.ts").write_text("export const a = 1;\n", encoding="utf-8")
    (parent / "oxlint.config.ts").write_text("export default {};\n", encoding="utf-8")


def test_rollout_skips_symlink_and_protected_path_ledgers(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    _nested_project(root / "baseline")
    protected_ledger = _write_suppressions(root / "baseline", {"src/a.ts": {"no-debugger": 1}})
    target = tmp_path / "outside.json"
    target.write_text('{"src/a.ts":{"no-debugger":{"count":1}}}', encoding="utf-8")
    _nested_project(root / "linked")
    (root / "linked" / OXLINT_SUPPRESSIONS).symlink_to(target)
    _write_manifest(root)
    runner = _RecordingRunner(lambda argv, _cwd: subprocess.CompletedProcess(argv, 0, "", ""))

    pruned = rollout.prune_stale_oxlint_suppressions(
        root,
        runner,
        (),
        environment={},
        version=__version__,
        allowed_paths=frozenset({f"baseline/{OXLINT_SUPPRESSIONS}", f"linked/{OXLINT_SUPPRESSIONS}"}),
        preserved={},
        report=_ignore_report,
    )

    assert pruned == {}
    assert runner.calls == []
    assert protected_ledger.read_text(encoding="utf-8") == json.dumps(
        {"src/a.ts": {"no-debugger": {"count": 1}}}, indent=2
    )


def test_rollout_reports_discovery_errors_without_aborting(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    ledger = _stub_oxlint_repo(root, {"src/a.ts": {"no-debugger": 1}})
    (root / "package-lock.json").write_text("{}\n", encoding="utf-8")
    (root / "pnpm-lock.yaml").write_text("lockfileVersion: '9.0'\n", encoding="utf-8")
    before_bytes = ledger.read_bytes()
    runner = _RecordingRunner(lambda argv, _cwd: subprocess.CompletedProcess(argv, 0, "", ""))
    messages: list[str] = []

    pruned = rollout.prune_stale_oxlint_suppressions(
        root,
        runner,
        (),
        environment={},
        version=__version__,
        allowed_paths=frozenset({OXLINT_SUPPRESSIONS}),
        preserved={},
        report=messages.append,
    )

    assert pruned == {}
    assert runner.calls == []
    assert ledger.read_bytes() == before_bytes
    assert any(message.startswith("leaving stale Oxlint suppressions:") for message in messages)
