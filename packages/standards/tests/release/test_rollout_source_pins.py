from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

import pytest

from sarj_standards.libs.adoption import doctor, manifest
from sarj_standards.libs.release import retirement, rollout


if TYPE_CHECKING:
    from pathlib import Path


_RELATIVE = "scripts/project.py"
_BASE = 'REPOSITORY_STANDARDS = "repo-standards==1.2.3"\nTIMEOUT = 30\n'


@dataclass(frozen=True, slots=True)
class _Consumer:
    repo: Path
    base: str
    runner: rollout.SubprocessRunner

    def expected(self, *, version: str) -> dict[str, retirement.NativePinRewrite]:
        return rollout.native_bootstrap_rewrites(self.repo, self.base, (_RELATIVE,), self.runner, version=version)

    def write(self, contents: str) -> None:
        (self.repo / _RELATIVE).write_text(contents, encoding="utf-8")

    def commit(self) -> None:
        for command in (("git", "add", "."), ("git", "commit", "--allow-empty", "-m", "synthetic")):
            self.runner.run(command, cwd=self.repo)


@pytest.fixture
def consumer(tmp_path: Path) -> _Consumer:
    runner = rollout.SubprocessRunner()
    (tmp_path / "scripts").mkdir()
    pending = _Consumer(tmp_path, "", runner)
    pending.write(_BASE)
    for command in (
        ("git", "init", "-b", "main"),
        ("git", "config", "user.name", "Standards Test"),
        ("git", "config", "user.email", "standards@example.com"),
    ):
        runner.run(command, cwd=tmp_path)
    pending.commit()
    return _Consumer(tmp_path, rollout.stdout(runner.run(("git", "rev-parse", "HEAD"), cwd=tmp_path)), runner)


@pytest.fixture
def running() -> str:
    return manifest.installed_versions()["code-standards"]


def test_rollout_accepts_the_pin_its_own_update_moved_in_a_python_script(consumer: _Consumer, running: str) -> None:
    updated = doctor.rewrite_version_pins(_BASE, manifest.installed_versions()).contents
    consumer.write(updated)

    expected = consumer.expected(version=running)
    worktree = rollout.validate_rollout_native_pins(consumer.repo, expected, consumer.runner)
    consumer.commit()
    committed = rollout.validate_rollout_native_pins(consumer.repo, expected, consumer.runner, revision="HEAD")

    assert updated != _BASE
    assert worktree.kind == "success"
    assert committed.kind == "success"
    rollout.reject_unsafe_diff((_RELATIVE,), allowed_source_paths=worktree.value)


def test_rollout_refuses_any_other_edit_beside_the_moved_pin(consumer: _Consumer, running: str) -> None:
    updated = doctor.rewrite_version_pins(_BASE, manifest.installed_versions()).contents
    consumer.write(updated.replace("TIMEOUT = 30", "TIMEOUT = 0"))

    result = rollout.validate_rollout_native_pins(consumer.repo, consumer.expected(version=running), consumer.runner)

    assert result.kind == "failure"


@pytest.mark.parametrize(
    ("base", "version"),
    [
        pytest.param("TIMEOUT = 30\n", None, id="no-pin-in-the-base"),
        pytest.param(_BASE, "0.0.1", id="controller-of-another-release"),
    ],
)
def test_a_python_script_without_a_provable_pin_stays_protected(
    consumer: _Consumer, running: str, base: str, version: str | None
) -> None:
    consumer.write(base)
    consumer.commit()
    head = rollout.stdout(consumer.runner.run(("git", "rev-parse", "HEAD"), cwd=consumer.repo))
    later = _Consumer(consumer.repo, head, consumer.runner)
    later.write(base + "EXTRA = True\n")

    expected = later.expected(version=version or running)

    assert expected == {}
    with pytest.raises(rollout.RolloutError, match=r"protected paths: scripts/project\.py"):
        rollout.reject_unsafe_diff((_RELATIVE,), allowed_source_paths=frozenset(expected))


def test_only_scripts_the_update_plans_to_change_can_prove_a_pin(consumer: _Consumer) -> None:
    unplanned = consumer.repo / "src" / "deps.py"
    unplanned.parent.mkdir()
    unplanned.write_text(_BASE, encoding="utf-8")
    consumer.commit()

    pin_scripts = rollout.planned_pin_scripts(consumer.repo)

    assert pin_scripts == {_RELATIVE}
    assert rollout.provable_pin_paths(
        ("bootstrap.sh", _RELATIVE, "src/deps.py"), pin_scripts=pin_scripts, retired_paths=frozenset()
    ) == ("bootstrap.sh", _RELATIVE)


def test_a_script_with_a_retired_suppression_keeps_its_own_proof() -> None:
    assert (
        rollout.provable_pin_paths(
            (_RELATIVE,), pin_scripts=frozenset({_RELATIVE}), retired_paths=frozenset({_RELATIVE})
        )
        == ()
    )
