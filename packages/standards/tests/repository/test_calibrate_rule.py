from __future__ import annotations

import os
from pathlib import Path
import subprocess

import pytest


_GIT = ("git", "-c", "user.name=test", "-c", "user.email=test@example.com", "-c", "core.hooksPath=/dev/null")
_SCRIPT = Path(__file__).resolve().parents[4] / ".github/scripts/make-calibrate-rule.sh"
_LINTER_DURING_WHICH_ANOTHER_RUN_FINISHES = """#!/usr/bin/env bash
[[ "$*" != *list-rules ]] || { echo "SARJ001 example-rule"; exit; }
[[ -n "${OTHER_RUN:-}" ]] || (cd "$REPOSITORY" && OTHER_RUN=1 bash "$SCRIPT" "$CORPUS" SARJ001 HEAD >/dev/null)
echo "/example.py:1:1: warning SARJ001"
"""


@pytest.mark.parametrize(
    ("tracked", "edited", "reason"),
    [
        pytest.param(
            "example.py",
            "value = 2\n",
            "results are cached by its HEAD",
            id="results-would-be-cached-for-the-wrong-tree",
        ),
        pytest.param("example.ts", None, "no tracked Python files", id="nothing-to-lint"),
    ],
)
def test_refuses_a_corpus_it_cannot_compare(tmp_path: Path, tracked: str, edited: str | None, reason: str) -> None:
    source = tmp_path / tracked
    source.write_text("value = 1\n")
    _commit(tmp_path)
    if edited is not None:
        source.write_text(edited)
    result = subprocess.run(["bash", str(_SCRIPT), str(tmp_path)], capture_output=True, text=True, check=False)
    assert result.returncode == 2
    assert reason in result.stderr


def test_a_run_that_ends_during_another_leaves_its_cached_findings_whole(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    corpus, repository, linter = tmp_path / "corpus", tmp_path / "repository", tmp_path / "bin/uv"
    for path in (
        corpus / "example.py",
        *(repository / f"packages/{name}/file" for name in ("python", "contracts", "sql")),
    ):
        path.parent.mkdir(parents=True)
        path.touch()
    _commit(corpus)
    _commit(repository)
    linter.parent.mkdir()
    linter.write_text(_LINTER_DURING_WHICH_ANOTHER_RUN_FINISHES)
    linter.chmod(0o755)
    monkeypatch.setenv("PATH", str(linter.parent), prepend=os.pathsep)
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    monkeypatch.setenv("REPOSITORY", str(repository))
    monkeypatch.setenv("SCRIPT", str(_SCRIPT))
    monkeypatch.setenv("CORPUS", str(corpus))

    result = subprocess.run(
        ["bash", str(_SCRIPT), str(corpus), "SARJ001", "HEAD"],
        cwd=repository,
        capture_output=True,
        text=True,
        check=True,
    )

    assert "1 findings on 1 files; 0 new, 0 resolved" in result.stdout


def _commit(repository: Path) -> None:
    for command in (("init", "--quiet"), ("add", "--", "."), ("commit", "--quiet", "--message", "base")):
        subprocess.run([*_GIT, *command], cwd=repository, check=True)
