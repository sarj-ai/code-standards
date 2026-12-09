from pathlib import Path

import pytest

from sarj_standards.libs.linting.text_rules.no_bare_python_script_launch import NoBarePythonScriptLaunch


@pytest.fixture
def checkout(tmp_path: Path) -> Path:
    (tmp_path / ".sarj-standards.toml").write_text("# fixture repository\n")
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts/run.py").write_text("from pathlib import Path\nprint(Path.cwd())\n")
    (tmp_path / "scripts/cli.py").write_text("import typer\n")
    return tmp_path


@pytest.mark.parametrize(
    "command",
    [
        "python3 scripts/run.py --check",
        "env PYTHONUTF8=1 python3.15 -W ignore scripts/run.py --check",
        "python3 -- scripts/run.py --check",
        "python3 scripts/cli.py",
        "python3 scripts/run.py < payload.json",
        "cat payload.json | python3 scripts/run.py",
    ],
)
def test_reports_scripts_with_inputs_or_dependencies(checkout: Path, command: str) -> None:
    (finding,) = NoBarePythonScriptLaunch().check(checkout / "run.sh", command)
    assert finding.line == 1
    assert finding.code == "SARJ324"


@pytest.mark.parametrize(
    "command",
    [
        "python3 scripts/run.py",
        'python3 -I scripts/run.py "$@"',
        "uv run --script scripts/cli.py --check",
        "mise exec -- python3 scripts/cli.py",
        "python3 -m scripts.cli.py",
        "python3 -c 'print(1)' scripts/run.py",
        "python3 scripts/run.py -- invoke-from-wrapper",
        "python3 missing.py --check",
        "./.venv/bin/python scripts/cli.py",
        "python3 scripts/run.py --check # sarj-noqa: SARJ324 -- Bootstrap installs the pinned toolchain.",
    ],
)
def test_documented_runtime_and_boundary_exceptions(checkout: Path, command: str) -> None:
    assert NoBarePythonScriptLaunch().check(checkout / "run.sh", command) == []


def test_workflow_projects_working_directory_and_literal_lines(checkout: Path) -> None:
    path = checkout / ".github/workflows/release.yml"
    source = """defaults:
  run:
    working-directory: scripts
jobs:
  release:
    runs-on: ubuntu-latest
    steps:
      - run: |
          echo running
          python3 run.py --check
"""
    (finding,) = NoBarePythonScriptLaunch().check(path, source)
    assert finding.line == 10
    assert "scripts/run.py" in finding.message


def test_system_service_provisioning_uses_host_python(checkout: Path) -> None:
    source = """#!/bin/bash
install -m 0644 gateway.service /etc/systemd/system/gateway.service
python3 scripts/run.py --provision
systemctl enable gateway
"""
    assert NoBarePythonScriptLaunch().check(checkout / "provision.sh", source) == []


def test_make_recipe_uses_the_declared_environment(checkout: Path) -> None:
    source = "release:\n\tpython3 scripts/run.py --check\n"
    (finding,) = NoBarePythonScriptLaunch().check(checkout / "Makefile", source)
    assert finding.line == 2
