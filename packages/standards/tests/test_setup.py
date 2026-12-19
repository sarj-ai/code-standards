from collections.abc import Iterable
import json
from pathlib import Path
import shutil
import stat
from typing import TYPE_CHECKING, Final

import sarj_standards.cli.main as cli
from sarj_standards.libs.adoption.lifecycle import Command
from sarj_standards.libs.setup import SetupPlan, apply_setup, plan_setup


if TYPE_CHECKING:
    import pytest


_NPM_CI_ARGV: Final = ("npm", "ci", "--ignore-scripts", "--no-audit", "--no-fund")


class _RecordingRunner:
    def __init__(self, *, absolute_symlink: bool = False) -> None:
        self.calls: list[Path] = []
        self.labels: list[str] = []
        self._absolute_symlink = absolute_symlink

    def __call__(self, commands: Iterable[Command]) -> int:
        for command in commands:
            self.calls.append(command.cwd)
            self.labels.append(command.label)
            if tuple(command.argv) == _NPM_CI_ARGV:
                pkg_text = (command.cwd / "package.json").read_text(encoding="utf-8")
                lock_text = (command.cwd / "package-lock.json").read_text(encoding="utf-8")
                if '"alpha": "2.0.0"' in pkg_text and '"version": "1.0.0"' in lock_text:
                    return 1
                _materialize_fake_node_modules(command.cwd, absolute_symlink=self._absolute_symlink)
        return 0


def _write_npm_project(project: Path, *, lock_version: str = "1.0.0", pkg_version: str = "1.0.0") -> None:
    project.mkdir(parents=True, exist_ok=True)
    (project / "package.json").write_text(
        json.dumps({"name": "demo", "version": "1.0.0", "dependencies": {"alpha": pkg_version}}),
        encoding="utf-8",
    )
    (project / "package-lock.json").write_text(
        json.dumps(
            {"name": "demo", "lockfileVersion": 3, "packages": {"node_modules/alpha": {"version": lock_version}}}
        ),
        encoding="utf-8",
    )


def _materialize_fake_node_modules(project: Path, *, absolute_symlink: bool = False) -> None:
    nm = project / "node_modules"
    if nm.exists():
        shutil.rmtree(nm)
    (nm / "alpha").mkdir(parents=True, exist_ok=True)
    (nm / "alpha" / "index.js").write_text("export const value = 'v1';\n", encoding="utf-8")
    (nm / ".bin").mkdir(parents=True, exist_ok=True)
    bin_link = nm / ".bin" / "alpha"
    if bin_link.is_symlink() or bin_link.exists():
        bin_link.unlink()
    target = (nm / "alpha" / "index.js").resolve() if absolute_symlink else Path("../alpha/index.js")
    bin_link.symlink_to(target)
    (nm / ".package-lock.json").write_text('{"lockfileVersion": 3}\n', encoding="utf-8")


def _enable_local_cache(monkeypatch: pytest.MonkeyPatch, cache_dir: Path) -> None:
    monkeypatch.setenv("SARJ_SETUP_CACHE_DIR", str(cache_dir))
    monkeypatch.setenv("SARJ_SETUP_CACHE", "1")
    monkeypatch.delenv("CI", raising=False)
    monkeypatch.delenv("NODE_ENV", raising=False)


def _npm_plan(project: Path) -> SetupPlan:
    return SetupPlan(project, (Command("pkg", _NPM_CI_ARGV, project),), install_hooks=False)


def test_setup_plan_owns_every_development_environment(tmp_path: Path) -> None:
    plan = plan_setup(tmp_path)
    commands = plan.commands

    assert plan.install_hooks
    assert [command.argv[:2] for command in commands] == [
        ("uv", "sync"),
        ("uv", "sync"),
        ("uv", "sync"),
        ("uv", "sync"),
        ("npm", "ci"),
        ("npm", "ci"),
        ("npm", "ci"),
    ]
    assert all(command.argv == _NPM_CI_ARGV for command in commands[-3:])
    assert commands[-3].cwd == tmp_path / "packages" / "typescript"
    assert commands[-2].cwd == tmp_path / "packages/standards/src/sarj_standards/configs/action-parser"
    assert commands[-1].cwd == tmp_path / "apps" / "docs"


def test_setup_check_reports_hooks_and_commands(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["--root", str(tmp_path), "maintain", "setup", "--check"]) == 0

    output = capsys.readouterr().out
    assert "would install: Lefthook repository hooks" in output
    assert output.count("would run:") == 7


def test_apply_setup_reuses_readonly_hardlinked_cache_across_worktrees(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _enable_local_cache(monkeypatch, tmp_path / "cache")
    wt1, wt2 = tmp_path / "wt1", tmp_path / "wt2"
    _write_npm_project(wt1)
    _write_npm_project(wt2)
    runner = _RecordingRunner()

    assert apply_setup(_npm_plan(wt1), runner=runner) == 0
    assert apply_setup(_npm_plan(wt1), runner=runner) == 0
    assert apply_setup(_npm_plan(wt2), runner=runner) == 0
    assert runner.calls == [wt1]
    cached_file = wt2 / "node_modules" / "alpha" / "index.js"
    assert cached_file.stat().st_ino == (wt1 / "node_modules" / "alpha" / "index.js").stat().st_ino
    assert stat.S_IMODE(cached_file.stat().st_mode) & stat.S_IWUSR == 0
    assert (wt2 / "node_modules" / ".bin" / "alpha").readlink() == Path("../alpha/index.js")
    assert (wt2 / "node_modules" / ".package-lock.json").stat().st_ino != (
        wt1 / "node_modules" / ".package-lock.json"
    ).stat().st_ino


def test_apply_setup_reinstalls_when_direct_dependency_deleted_without_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache_dir = tmp_path / "cache"
    _enable_local_cache(monkeypatch, cache_dir)
    wt = tmp_path / "wt"
    _write_npm_project(wt)
    runner = _RecordingRunner()

    assert apply_setup(_npm_plan(wt), runner=runner) == 0
    for marker in cache_dir.rglob(".complete"):
        marker.unlink()
    (wt / "node_modules" / "alpha" / "index.js").unlink()
    (wt / "node_modules" / "alpha").rmdir()
    assert apply_setup(_npm_plan(wt), runner=runner) == 0
    assert len(runner.calls) == 2
    assert (wt / "node_modules" / "alpha" / "index.js").is_file()


def test_apply_setup_misses_cache_and_fails_on_lockfile_drift(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _enable_local_cache(monkeypatch, tmp_path / "cache")
    wt = tmp_path / "wt"
    _write_npm_project(wt, lock_version="1.0.0", pkg_version="1.0.0")
    runner = _RecordingRunner()

    assert apply_setup(_npm_plan(wt), runner=runner) == 0
    _write_npm_project(wt, lock_version="1.0.0", pkg_version="2.0.0")
    assert apply_setup(_npm_plan(wt), runner=runner) == 1
    assert len(runner.calls) == 2


def test_apply_setup_falls_back_on_corrupted_stamp_and_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cache_dir = tmp_path / "cache"
    _enable_local_cache(monkeypatch, cache_dir)
    wt1, wt2 = tmp_path / "wt1", tmp_path / "wt2"
    _write_npm_project(wt1)
    _write_npm_project(wt2)
    runner = _RecordingRunner()

    assert apply_setup(_npm_plan(wt1), runner=runner) == 0
    for cached_alpha in cache_dir.rglob("alpha/index.js"):
        cached_alpha.unlink()
        cached_alpha.parent.rmdir()
    (wt1 / "node_modules" / ".sarj-npm-ci-key").write_bytes(b"\xff\xfe\x00")
    assert apply_setup(_npm_plan(wt1), runner=runner) == 0
    assert apply_setup(_npm_plan(wt2), runner=runner) == 0
    assert runner.calls == [wt1, wt1, wt2]


def test_apply_setup_bypasses_cache_for_ci_node_env_and_npm_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache_dir = tmp_path / "cache"
    _enable_local_cache(monkeypatch, cache_dir)
    wt = tmp_path / "wt"
    _write_npm_project(wt)
    runner = _RecordingRunner()
    monkeypatch.setenv("CI", "true")
    assert apply_setup(_npm_plan(wt), runner=runner) == 0
    monkeypatch.delenv("CI")
    monkeypatch.setenv("NODE_ENV", "production")
    assert apply_setup(_npm_plan(wt), runner=runner) == 0
    monkeypatch.delenv("NODE_ENV")
    monkeypatch.setenv("npm_config_omit", "dev")
    assert apply_setup(_npm_plan(wt), runner=runner) == 0
    assert len(runner.calls) == 3
    assert not cache_dir.exists()


def test_apply_setup_rejects_absolute_symlinks_and_accepts_list_argv(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache_dir = tmp_path / "cache"
    _enable_local_cache(monkeypatch, cache_dir)
    wt1, wt2 = tmp_path / "wt1", tmp_path / "wt2"
    _write_npm_project(wt1)
    _write_npm_project(wt2)
    runner = _RecordingRunner(absolute_symlink=True)
    plan1 = SetupPlan(wt1, (Command("pkg", list(_NPM_CI_ARGV), wt1),), install_hooks=False)
    plan2 = SetupPlan(wt2, (Command("pkg", list(_NPM_CI_ARGV), wt2),), install_hooks=False)

    assert apply_setup(plan1, runner=runner) == 0
    assert apply_setup(plan2, runner=runner) == 0
    assert runner.calls == [wt1, wt2]
    assert not list(cache_dir.rglob(".complete"))


def test_apply_setup_honors_cache_disable_and_runs_prefix_before_parallel(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache_dir = tmp_path / "cache"
    monkeypatch.setenv("SARJ_SETUP_CACHE_DIR", str(cache_dir))
    monkeypatch.setenv("SARJ_SETUP_CACHE", "0")
    monkeypatch.delenv("CI", raising=False)
    wt = tmp_path / "wt"
    _write_npm_project(wt)
    runner = _RecordingRunner()
    plan = SetupPlan(
        wt,
        (
            Command("devops", ("mise", "install"), wt),
            Command("py", ("uv", "sync", "--frozen"), wt),
            Command("ts", _NPM_CI_ARGV, wt),
        ),
        install_hooks=False,
    )

    assert apply_setup(plan, runner=runner) == 0
    assert runner.labels[0] == "devops"
    assert set(runner.labels[1:]) == {"py", "ts"}
    assert not cache_dir.exists()
