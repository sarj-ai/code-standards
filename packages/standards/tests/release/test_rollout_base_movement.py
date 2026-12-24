from collections.abc import Mapping
from dataclasses import dataclass
import json
import os
from pathlib import Path
import subprocess
import sys
from typing import TYPE_CHECKING, TypedDict, Unpack

import pytest

from sarj_standards.libs.release import rollout


if TYPE_CHECKING:
    from collections.abc import Sequence


_BASE = "a" * 40
_LIVE = "b" * 40
_CONSUMER = rollout.Consumer("Example", "example/consumer", "main", ("true",))
_UPGRADE_PATHS = frozenset({"apps/web/oxlint.strict.mts", "apps/web/src/rewritten.ts"})


def _comparison(*names: str, status: str = "ahead", previous: str | None = None) -> str:
    return json.dumps(
        {"status": status, "files": [{"filename": name, "previous_filename": previous} for name in names]}
    )


class _RunOptions(TypedDict, total=False):
    cwd: Path | None
    check: bool
    env: Mapping[str, str] | None


@dataclass(frozen=True)
class _GitHubRunner:
    comparison: subprocess.CompletedProcess[str]

    def run(self, command: Sequence[str], **_options: Unpack[_RunOptions]) -> subprocess.CompletedProcess[str]:
        rendered = tuple(command)
        if rendered[:2] == ("git", "fetch"):
            return subprocess.CompletedProcess(rendered, 0, "", "")
        if rendered == ("git", "rev-parse", "FETCH_HEAD"):
            return subprocess.CompletedProcess(rendered, 0, f"{_LIVE}\n", "")
        assert rendered[:3] == ("gh", "api", f"repos/example/consumer/compare/{_BASE}...{_LIVE}")
        return self.comparison


def _recheck_before_push(repo: Path, comparison: subprocess.CompletedProcess[str]) -> None:
    rollout.assert_consumer_base_unchanged(
        repo, _CONSUMER, _BASE, _GitHubRunner(comparison), upgrade_paths=_UPGRADE_PATHS
    )


def test_unrelated_commits_on_the_base_keep_the_verified_candidate(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    comparison = _comparison("python/api/router.py", "apps/web/src/page.tsx", "docs/readme.md")

    _recheck_before_push(tmp_path, subprocess.CompletedProcess((), 0, comparison, ""))

    assert f"keeping base {_BASE}: {_LIVE} changed no upgrade input" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("comparison", "reason"),
    [
        pytest.param(_comparison(".sarj-standards.toml"), "upgrade inputs", id="standards-manifest"),
        pytest.param(_comparison("services/new/pyproject.toml"), "upgrade inputs", id="python-manifest"),
        pytest.param(_comparison("apps/other/pnpm-lock.yaml"), "upgrade inputs", id="javascript-lock"),
        pytest.param(_comparison(".github/workflows/deploy.yml"), "upgrade inputs", id="workflow"),
        pytest.param(_comparison(".repo-standards/repository.toml"), "upgrade inputs", id="repository-policy"),
        pytest.param(_comparison("python/diagnostic-baseline.json"), "upgrade inputs", id="baseline"),
        pytest.param(_comparison("apps/web/oxlint.strict.mts"), "upgrade inputs", id="generated-config"),
        pytest.param(_comparison("apps/web/src/rewritten.ts"), "upgrade inputs", id="file-the-upgrade-rewrote"),
        pytest.param(
            _comparison("docs/old.json", previous="python/diagnostic-baseline.json"),
            "upgrade inputs",
            id="renamed-away-input",
        ),
        pytest.param(_comparison("docs/readme.md", status="diverged"), "fast-forward", id="rewritten-history"),
        pytest.param(_comparison("docs/readme.md", status="behind"), "fast-forward", id="reset-to-older-commit"),
        pytest.param(
            _comparison(*(f"docs/{index}.md" for index in range(300))), "completely listed", id="truncated-file-list"
        ),
        pytest.param("not json", "completely listed", id="malformed-comparison"),
    ],
)
def test_base_movement_that_could_change_the_upgrade_restarts_it(tmp_path: Path, comparison: str, reason: str) -> None:
    with pytest.raises(rollout.ConsumerBaseMovedError, match=reason):
        _recheck_before_push(tmp_path, subprocess.CompletedProcess((), 0, comparison, ""))


def test_unreadable_comparison_never_publishes(tmp_path: Path) -> None:
    with pytest.raises(rollout.ConsumerBaseMovedError, match="could not be read"):
        _recheck_before_push(tmp_path, subprocess.CompletedProcess((), 1, "", "HTTP 502"))


@pytest.mark.skipif(os.name != "posix", reason="the base watcher requires POSIX process groups")
@pytest.mark.parametrize(
    ("changed", "cancelled"),
    [
        pytest.param("python/api/router.py", False, id="unrelated-source"),
        pytest.param("uv.lock", True, id="upgrade-input"),
    ],
)
def test_running_verification_is_cancelled_only_by_a_change_to_its_inputs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, changed: str, *, cancelled: bool
) -> None:
    compared = tmp_path / "compared"
    reference = json.dumps({"object": {"type": "commit", "sha": _LIVE}})
    executable = tmp_path / "bin" / "gh"
    executable.parent.mkdir()
    executable.write_text(
        f"#!{sys.executable}\n"
        "import pathlib, sys\n"
        "comparing = '/compare/' in sys.argv[2]\n"
        f"print({_comparison(changed)!r} if comparing else {reference!r})\n"
        f"comparing and pathlib.Path({str(compared)!r}).touch()\n"
    )
    executable.chmod(0o755)
    monkeypatch.setenv("PATH", str(executable.parent), prepend=os.pathsep)
    script = (
        "import pathlib, time\n"
        f"while not pathlib.Path({str(compared)!r}).exists(): time.sleep(0.01)\n"
        f"time.sleep({20 if cancelled else 0.2})\n"
        "print('verified')"
    )

    def verify() -> subprocess.CompletedProcess[str]:
        with rollout.consumer_work_runner(
            _CONSUMER, rollout.SubprocessRunner(30), _BASE, phase="verification", upgrade_paths=frozenset()
        ) as runner:
            return runner.run((sys.executable, "-c", script), check=False)

    if cancelled:
        with pytest.raises(rollout.ConsumerBaseMovedError, match="cancelled stale verification"):
            verify()
    else:
        assert verify().stdout.strip() == "verified"
