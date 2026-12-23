from __future__ import annotations

from pathlib import Path
import subprocess

import pytest


_SCRIPT = Path(__file__).resolve().parents[4] / ".github/scripts/make-calibrate-rule.sh"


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
    git = ("git", "-c", "user.name=test", "-c", "user.email=test@example.com", "-c", "core.hooksPath=/dev/null")
    for command in (("init", "--quiet"), ("add", "--", "."), ("commit", "--quiet", "--message", "corpus")):
        subprocess.run([*git, *command], cwd=tmp_path, check=True)
    if edited is not None:
        source.write_text(edited)
    result = subprocess.run(["bash", str(_SCRIPT), str(tmp_path)], capture_output=True, text=True, check=False)
    assert result.returncode == 2
    assert reason in result.stderr
