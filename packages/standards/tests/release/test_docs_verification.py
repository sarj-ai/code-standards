from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess

import pytest


REPO_ROOT = Path(__file__).resolve().parents[4]


def _fake_docs_tools(tmp_path: Path) -> Path:
    signals = tmp_path / "signals"
    signals.mkdir()
    npm = tmp_path / "npm"
    npm.write_text(
        '#!/bin/sh\ncase "$*" in\n'
        '"run code-examples:check") name=examples;;\n'
        '"run third-party-catalog:check") name=catalog;;\n'
        '"run test:routing") name=routing;;\n'
        '"--ignore-scripts run lint") name=lint;;\n'
        '"--ignore-scripts run check") name=types;;\n'
        '"--ignore-scripts run build") name=build;;\n'
        "*) exit 8;; esac\n"
        'if [ "$name" = lint ] || [ "$name" = types ]; then\n'
        'touch "$SIGNALS/$name.started"\n'
        'until test -f "$SIGNALS/lint.started" && test -f "$SIGNALS/types.started"; do sleep 0.01; done\n'
        'touch "$SIGNALS/$name.done"\nfi\n'
        'if [ "$name" = build ]; then\n'
        'test -f "$SIGNALS/lint.done" && test -f "$SIGNALS/types.done" || exit 9\nfi\n'
        'printf "%s\\n" "$name" >> "$SIGNALS/order"\n'
        '[ "$FAILURE" != "$name" ]\n'
    )
    npm.chmod(0o755)
    node = tmp_path / "node"
    node.write_text(
        '#!/bin/sh\ntest "$*" = "scripts/verify-third-party-catalog.ts --dist" || exit 8\n'
        'printf "distribution\\n" >> "$SIGNALS/order"\n[ "$FAILURE" != distribution ]\n'
    )
    node.chmod(0o755)
    return signals


def _run_docs_gate(tmp_path: Path, signals: Path, **environment: str) -> subprocess.CompletedProcess[str]:
    script = (REPO_ROOT / ".github/scripts/verify-docs.sh").read_text()
    commands = script[script.index("run_check()") :]
    return subprocess.run(
        (shutil.which("bash") or "/bin/bash", "-eu", "-o", "pipefail", "-c", commands),
        check=False,
        capture_output=True,
        text=True,
        timeout=10,
        env={
            **os.environ,  # ruff: ignore[banned-api] -- actual verification shell with controlled package-manager inputs.
            "PATH": str(tmp_path) + os.pathsep + os.defpath,
            "SIGNALS": str(signals),
            **environment,
        },
    )


@pytest.mark.parametrize(
    "failure", ["none", "examples", "catalog", "routing", "lint", "types", "build", "distribution"]
)
def test_complete_docs_gate_checks_projections_once_and_stops_on_failure(tmp_path: Path, failure: str) -> None:
    signals = _fake_docs_tools(tmp_path)
    result = _run_docs_gate(tmp_path, signals, FAILURE=failure, DOCS_SITE_BUILD="true")
    expected = ["examples", "catalog", "routing", "lint", "types", "build", "distribution"]
    if failure != "none":
        expected = expected[: (5 if failure in {"lint", "types"} else expected.index(failure) + 1)]
    observed = (signals / "order").read_text().splitlines()
    assert observed[:3] == expected[:3]
    assert sorted(observed[3:5]) == sorted(expected[3:5])
    assert observed[5:] == expected[5:]
    assert (result.returncode == 0) == (failure == "none")
    assert len(result.stdout.splitlines()) == len(expected)


@pytest.mark.parametrize("failure", ["none", "lint"])
def test_docs_gate_without_site_changes_still_lints_the_site(tmp_path: Path, failure: str) -> None:
    signals = _fake_docs_tools(tmp_path)
    (signals / "types.started").touch()
    result = _run_docs_gate(tmp_path, signals, FAILURE=failure, DOCS_SITE_BUILD="false")
    assert (signals / "order").read_text().splitlines() == ["examples", "catalog", "routing", "lint"]
    assert (result.returncode == 0) == (failure == "none")
