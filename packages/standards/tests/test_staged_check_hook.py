from dataclasses import dataclass
import os
from pathlib import Path
import subprocess
import sys
from typing import Final

import pytest

from sarj_standards.libs.adoption import hooks, manifest
from sarj_standards.libs.repository import hooks as repository_hooks
from sarj_standards.libs.yaml_boundary import parse_yaml


pytestmark = pytest.mark.skipif(os.name != "posix", reason="only Linux counts kills for lack of memory")

_ROOT: Final = Path(__file__).resolve().parents[3]
_UV: Final = f"""\
#!/bin/sh
while [ "$#" -gt 0 ]; do
  case "$1" in
    python) shift; PYTHONPATH="$HOOK_STATE:$PYTHONPATH" exec "{sys.executable}" "$@" ;;
    code-standards) exec "$@" ;;
  esac
  shift
done
exit 99
"""
_FAKE_MEMORY: Final = """\
import os
from pathlib import Path
from sarj_standards_bootstrap import cli, out_of_memory
out_of_memory.KERNEL_COUNTERS = Path(os.environ["HOOK_STATE"], "counters")
cli.REPEAT_AFTER_SECONDS = 0
"""
_CHECK: Final = """\
#!/bin/sh
cd "$HOOK_STATE" || exit 99
echo "$* PYTHONPATH=${PYTHONPATH-unset}" >> runs
run=$(($(wc -l < runs)))
echo "output $run"
"""
_KILLED_FOR_MEMORY: Final = "echo 'oom_kill 4' > counters; kill -9 $$\n"
_EXPECTED_RUN: Final = "check --staged --fix --trust-repository-code PYTHONPATH=unset"
_NOT_JUDGED: Final = "Not checked: the check was killed by SIGKILL"


@dataclass(frozen=True, slots=True)
class _Finished:
    status: int
    stdout: str
    stderr: str
    runs: tuple[str, ...]


def _hook_command() -> str:
    document = manifest.as_table(parse_yaml((_ROOT / "lefthook.yml").read_text(encoding="utf-8")))
    commands = manifest.table_field(manifest.table_field(document, "pre-commit"), "commands")
    command = manifest.text_field(manifest.table_field(commands, "standards"), "run")
    assert command is not None
    return command


def _run_hook(state: Path, check: str) -> _Finished:
    for name, source in (("uv", _UV), ("code-standards", f"{_CHECK}{check}")):
        (state / name).write_text(source, encoding="utf-8")
        (state / name).chmod(0o755)
    (state / "sitecustomize.py").write_text(_FAKE_MEMORY, encoding="utf-8")
    (state / "counters").write_text("oom_kill 3\n", encoding="utf-8")
    finished = subprocess.run(
        ("sh", "-c", _hook_command()),
        cwd=_ROOT,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
        env={
            **os.environ,  # ruff: ignore[banned-api] -- the hook runs a fake uv and a fake check from PATH.
            "PATH": f"{state}{os.pathsep}{os.environ['PATH']}",  # ruff: ignore[banned-api] -- as above.
            "HOOK_STATE": str(state),
        },
    )
    runs = tuple((state / "runs").read_text(encoding="utf-8").splitlines())
    return _Finished(finished.returncode, finished.stdout, finished.stderr, runs)


@pytest.mark.parametrize("answer", [0, 1, 2])
def test_a_commit_check_killed_for_memory_runs_once_more_and_the_second_answer_counts(
    tmp_path: Path, answer: int
) -> None:
    finished = _run_hook(tmp_path, f'[ "$run" -gt 1 ] || {{ {_KILLED_FOR_MEMORY}}}\nexit {answer}\n')

    assert finished.status == answer
    assert finished.runs == (_EXPECTED_RUN, _EXPECTED_RUN)
    assert _NOT_JUDGED not in finished.stderr


def test_a_commit_check_killed_twice_fails_and_says_that_nothing_was_judged(tmp_path: Path) -> None:
    finished = _run_hook(tmp_path, _KILLED_FOR_MEMORY)

    assert finished.status == 137
    assert finished.runs == (_EXPECTED_RUN, _EXPECTED_RUN)
    assert finished.stderr.count(_NOT_JUDGED) == 1


@pytest.mark.parametrize("answer", [0, 1, 2])
def test_a_commit_check_that_finishes_runs_once_and_keeps_its_answer(tmp_path: Path, answer: int) -> None:
    finished = _run_hook(tmp_path, f"exit {answer}\n")

    assert (finished.status, finished.stdout, finished.stderr) == (answer, "output 1\n", "")
    assert finished.runs == (_EXPECTED_RUN,)


def test_this_repository_passes_its_own_hook_check() -> None:
    assert hooks.lefthook_runs_staged_check(_ROOT)


def test_git_hooks_that_are_already_installed_stay_valid() -> None:
    gate = repository_hooks.empty_index_gate(_ROOT)

    assert (
        "  0) uv run --no-config --project packages/standards --frozen "
        'code-standards check --staged --fix --trust-repository-code || exit "$?" ;;\n'
    ) in gate
