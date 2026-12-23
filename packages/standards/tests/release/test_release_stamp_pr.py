from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest


_SCRIPT = Path(__file__).resolve().parents[4] / ".github/scripts/release-stamp-pr.sh"
_REQUIRED = ["documentation build", "standards package"]
_GITHUB = r"""
import json
import os
from pathlib import Path
import sys

args = sys.argv[1:]
events = Path(os.environ["EVENTS"])
seen = events.read_text().splitlines() if events.exists() else []
rounds = json.loads(os.environ["ROUNDS"])
with events.open("a") as stream:
    stream.write(" ".join(args[:2]) + (" --watch" if "--watch" in args else "") + "\n")
if args[0] == "api":
    print("\n".join(json.loads(os.environ["REQUIRED"])))
elif args[:2] == ["pr", "list"]:
    print("7")
elif args[:2] == ["pr", "view"]:
    print(os.environ["MERGEABLE"])
elif args[:2] == ["pr", "checks"]:
    assert "--required" in args
    started = rounds[min(seen.count("pr checks"), len(rounds) - 1)]
    if "--watch" in args:
        raise SystemExit(os.environ["FAILING"] in rounds[min(seen.count("pr checks") - 1, len(rounds) - 1)])
    if not started:
        raise SystemExit(1)
    print("\n".join(started))
elif args[:2] == ["pr", "merge"]:
    assert "--match-head-commit" in args
"""


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    root = tmp_path / "repository"
    root.mkdir()
    for command in (
        ("init", "--quiet"),
        ("config", "user.name", "Test"),
        ("config", "user.email", "test@example.com"),
    ):
        subprocess.run(["git", *command], cwd=root, check=True)
    (root / "version").write_text("1\n")
    subprocess.run(["git", "add", "version"], cwd=root, check=True)
    subprocess.run(["git", "commit", "--quiet", "-m", "first"], cwd=root, check=True)
    (root / "version").write_text("2\n")
    return root


def _run(root: Path, rounds: list[list[str]], *, mergeable: str = "MERGEABLE", failing: str = "nothing") -> int:
    git = shutil.which("git")
    assert git is not None
    tools = root.parent / "tools"
    tools.mkdir()
    for name, program in (
        ("gh", f"#!{sys.executable}\n{_GITHUB}"),
        ("git", f'#!/bin/sh\n[ "$1" = push ] || exec "{git}" "$@"\n'),
        ("sleep", "#!/bin/sh\n"),
    ):
        (tools / name).write_text(program)
        (tools / name).chmod(0o755)
    events = root.parent / "events"
    return subprocess.run(
        ["bash", str(_SCRIPT)],
        cwd=root,
        env={
            "PATH": f"{tools}{os.pathsep}/usr/bin{os.pathsep}/bin",
            "GH_TOKEN": "token",
            "GITHUB_REPOSITORY": "example/repository",
            "RELEASE_STAMP_SOURCE": "a test",
            "RELEASE_STAMP_ROUNDS": "3",
            "EVENTS": str(events),
            "REQUIRED": json.dumps(_REQUIRED),
            "ROUNDS": json.dumps(rounds),
            "MERGEABLE": mergeable,
            "FAILING": failing,
        },
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    ).returncode


def _events(root: Path) -> list[str]:
    return (root.parent / "events").read_text().splitlines()


def test_stamp_merges_once_every_required_check_has_started(repository: Path) -> None:
    assert _run(repository, [[], _REQUIRED[:1], _REQUIRED]) == 0
    events = _events(repository)
    assert events.count("pr checks") == 3
    assert events[-2:] == ["pr checks --watch", "pr merge"]


@pytest.mark.parametrize(
    ("rounds", "mergeable", "failing"),
    [
        pytest.param([_REQUIRED[:1]], "MERGEABLE", "nothing", id="check-never-starts"),
        pytest.param([_REQUIRED[:1], _REQUIRED], "MERGEABLE", _REQUIRED[0], id="check-fails"),
        pytest.param([_REQUIRED[:0]], "CONFLICTING", "nothing", id="conflict"),
    ],
)
def test_stamp_does_not_merge(repository: Path, rounds: list[list[str]], mergeable: str, failing: str) -> None:
    assert _run(repository, rounds, mergeable=mergeable, failing=failing) == 1
    assert "pr merge" not in _events(repository)
