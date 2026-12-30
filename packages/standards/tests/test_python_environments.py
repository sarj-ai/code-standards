from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess

import pytest

from sarj_standards.api import Standards, TrustMode
from sarj_standards.cli import main as cli
from sarj_standards.libs.diagnostics.models import Severity
from sarj_standards.libs.diagnostics.unfinished import unresolved_imports_text
from sarj_standards.libs.linting import needed_tools, python_environments
from sarj_standards.libs.linting.process import ProcessCapabilities, ProcessOutput, ProcessRequest


_LOCK = """version = 1

[[package]]
name = "ours"
version = "0"
source = { virtual = "." }

[[package]]
name = "absent-package"
version = "1.0"
source = { registry = "https://pypi.org/simple" }

[[package]]
name = "requests"
version = "2.0"
source = { registry = "https://pypi.org/simple" }
"""
_SOURCE = "import absent_package\n\n\ndef total() -> int:\n    return absent_package.total()\n"
_STRICT = {"typeCheckingMode": "strict"}
_LOCAL = {"venvPath": ".", "venv": ".venv"}


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    root = tmp_path.resolve() / "repository"
    _write(root / "pyproject.toml", '[project]\nname = "fixture"\nversion = "0.0.0"\nrequires-python = ">=3.14"\n')
    subprocess.run(("git", "init", "-q"), cwd=root, check=True)
    assert cli.main(["--root", str(root), "setup", "--no-install"]) == 0
    _write(root / "service/pyproject.toml", '[project]\nname = "ours"\nversion = "0"\nrequires-python = ">=3.14"\n')
    _write(root / "service/uv.lock", _LOCK)
    _write(root / "service/pyrightconfig.json", json.dumps(_STRICT | _LOCAL))
    _write(root / "service/app.py", _SOURCE)
    subprocess.run(("git", "add", "."), cwd=root, check=True)
    return root


def _missing(root: Path, *names: str, python_types: bool = True) -> list[needed_tools.MissingTool]:
    files = [str(root / name) for name in names or ("service/app.py",)]
    found = needed_tools.missing_tools(root, files, trusted=True, typescript=False, python_types=python_types)
    return [tool for tool in found if tool.name.startswith("Python packages")]


def _unresolved(root: Path) -> bool:
    report = Standards(root).analyze([str(root / "service/app.py")], external=True, trust=TrustMode.TRUSTED)
    return any(item.rule_id == "reportMissingImports" for item in report.diagnostics)


@pytest.mark.parametrize(
    "config",
    [
        pytest.param(json.dumps(_STRICT | _LOCAL), id="declared"),
        pytest.param(json.dumps(_STRICT), id="undeclared"),
        pytest.param('{\n  // shared\n  "extends": "../shared.json",\n}\n', id="inherited"),
    ],
)
def test_an_environment_that_was_never_installed_is_named_before_the_check(repository: Path, config: str) -> None:
    _write(repository / "shared.json", json.dumps(_STRICT))
    _write(repository / "service/pyrightconfig.json", config)

    (missing,) = _missing(repository)

    assert _unresolved(repository)
    assert missing.name == "Python packages (absent_package)"
    assert missing.place == "in service/.venv"
    assert missing.setup == (
        f"uv sync --locked --inexact --all-packages --project {shlex.quote(str(repository / 'service'))}"
    )


@pytest.mark.parametrize(
    "source",
    [
        pytest.param("import json\n\nVALUE = json.dumps(1)\n", id="standard-library"),
        pytest.param("import requests\n\nVALUE = requests.codes\n", id="bundled-type-stubs"),
        pytest.param("import absent_package  # pyright: ignore[reportMissingImports]\n", id="accepted-in-the-line"),
        pytest.param("# pyright: reportMissingImports=false\nimport absent_package\n", id="accepted-in-the-file"),
        pytest.param("import absent_package  # type: ignore\n", id="ignored-in-the-line"),
    ],
)
def test_a_file_that_the_type_checker_can_judge_is_not_stopped(repository: Path, source: str) -> None:
    _write(repository / "service/app.py", source)

    assert not _unresolved(repository)
    assert not _missing(repository)


@pytest.mark.parametrize(
    "source",
    [
        pytest.param("import misspelled_package\n", id="not-locked"),
        pytest.param("import ours\n", id="own-package"),
        pytest.param("from . import absent_package\n", id="relative"),
    ],
)
def test_without_proof_the_check_decides(repository: Path, source: str) -> None:
    _write(repository / "service/app.py", source)

    assert not _missing(repository)


@pytest.mark.parametrize(
    ("name", "text"),
    [
        pytest.param("service/.venv/pyvenv.cfg", "", id="installed"),
        pytest.param("service/pyrightconfig.json", '{"reportMissingImports": "warning"}', id="only-a-warning"),
        pytest.param("service/pyrightconfig.json", '{"typeCheckingMode": "off"}', id="types-off"),
        pytest.param(
            "service/pyrightconfig.json",
            '{"executionEnvironments": [{"root": ".", "reportMissingImports": false}]}',
            id="accepted-in-one-folder",
        ),
        pytest.param("service/pyrightconfig.json", '{"ignore": ["app.py"]}', id="ignored-by-the-config"),
        pytest.param("service/pyrightconfig.json", "{", id="unreadable-config"),
        pytest.param("service/uv.lock", "[", id="unreadable-lock"),
        pytest.param("service/pyrightconfig.json", '{"venvPath": "../..", "venv": "x"}', id="outside-the-repository"),
    ],
)
def test_a_setting_that_may_change_the_answer_leaves_it_to_the_check(repository: Path, name: str, text: str) -> None:
    _write(repository / name, text)

    assert not _missing(repository)


@pytest.mark.parametrize(
    ("config", "stub"),
    [
        pytest.param({}, "service/typings/absent_package/__init__.pyi", id="default-stub-folder"),
        pytest.param({"stubPath": "../types"}, "types/absent_package.pyi", id="stub-folder"),
        pytest.param({"extraPaths": ["../other"]}, "other/absent_package/__init__.py", id="extra-path"),
        pytest.param(
            {"executionEnvironments": [{"root": ".", "extraPaths": ["../other"]}]},
            "other/absent_package/__init__.py",
            id="extra-path-of-one-folder",
        ),
    ],
)
def test_an_untracked_module_that_the_type_checker_finds_counts_as_present(
    repository: Path, config: dict[str, object], stub: str
) -> None:
    _write(repository / "service/pyrightconfig.json", json.dumps(_STRICT | config))
    assert _missing(repository)

    _write(repository / stub, "def total() -> int: ...\n")

    assert not _unresolved(repository)
    assert not _missing(repository)


@pytest.mark.parametrize(
    "source",
    [
        pytest.param("from absent_package import total\n", id="from-import"),
        pytest.param("def load() -> None:\n    import absent_package\n", id="inside-a-function"),
    ],
)
def test_every_form_of_import_is_noticed(repository: Path, source: str) -> None:
    _write(repository / "service/app.py", source)

    assert _unresolved(repository)
    assert _missing(repository)


_ACCEPTED_ROW = {
    "code": "reportMissingImports",
    "range": {"startColumn": 7, "endColumn": 21, "lineCount": 1},
}


@pytest.mark.parametrize(
    ("files", "removed"),
    [
        pytest.param(
            {
                "pyrightconfig.json": '{"venvPath": "python", "venv": ".venv"}',
                "python/.venv/pyvenv.cfg": "",
                "python/.venv/lib/python3.14/site-packages/absent_package/__init__.py": "def total() -> int: ...\n",
            },
            ("service/pyrightconfig.json",),
            id="installed-environment-of-a-parent",
        ),
        pytest.param(
            {"pyrightconfig.json": '{"reportMissingImports": "none"}'},
            ("service/pyrightconfig.json",),
            id="accepted-by-a-parent",
        ),
        pytest.param({"service/pyrightconfig.json": '{"exclude": ["app.py"]}'}, (), id="excluded"),
        pytest.param(
            {
                "service/pyrightconfig.json": '{"baselineFile": "accepted.json"}',
                "service/accepted.json": json.dumps({"files": {"./app.py": [_ACCEPTED_ROW]}}),
            },
            (),
            id="baseline-of-the-type-checker",
        ),
        pytest.param({"service/app.py": f"# type: ignore\n{_SOURCE}"}, (), id="ignored-file"),
        pytest.param({"service/typings/absent_package-stubs/__init__.pyi": ""}, (), id="stub-package"),
        pytest.param({"service/src/absent_package/__init__.py": ""}, (), id="source-folder"),
    ],
)
def test_what_the_full_check_accepts_is_not_stopped(
    repository: Path, files: dict[str, str], removed: tuple[str, ...]
) -> None:
    for name in removed:
        (repository / name).unlink()
        _write(repository / "service/pyproject.toml", "[tool.basedpyright]\ntypeCheckingMode = 'strict'\n")
    for name, text in files.items():
        _write(repository / name, text)

    assert not _unresolved(repository)
    assert not _missing(repository)


@pytest.mark.parametrize(
    ("include", "is_named"),
    [
        pytest.param(["other"], False, id="other-folder"),
        pytest.param(["app.py"], True, id="this-file"),
        pytest.param(["."], True, id="whole-project"),
    ],
)
def test_a_folder_check_judges_only_included_files(repository: Path, include: list[str], *, is_named: bool) -> None:
    _write(repository / "service/pyrightconfig.json", json.dumps({"include": include}))

    assert bool(_missing(repository, "service")) is is_named


def test_an_environment_that_uv_would_create_elsewhere_is_left_to_the_check(
    repository: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert _missing(repository)
    monkeypatch.setenv("UV_PROJECT_ENVIRONMENT", "elsewhere")

    assert not _missing(repository)


def test_an_environment_with_another_name_is_left_to_the_check(repository: Path) -> None:
    _write(repository / "service/pyrightconfig.json", '{"venvPath": ".", "venv": "env"}')

    assert not _missing(repository)


class _KilledTypeChecker:
    capabilities = ProcessCapabilities()

    def run(self, request: ProcessRequest) -> ProcessOutput:
        assert "basedpyright" in request.argv[0]
        return ProcessOutput(137, "", "")


class _SlowTypeChecker:
    capabilities = ProcessCapabilities()

    def run(self, request: ProcessRequest) -> ProcessOutput:
        raise subprocess.TimeoutExpired(request.argv, request.timeout_seconds)


@pytest.mark.parametrize("runner", [_KilledTypeChecker(), _SlowTypeChecker()], ids=["killed", "too-slow"])
def test_a_type_checker_without_an_answer_stops_nobody(
    repository: Path, runner: _KilledTypeChecker | _SlowTypeChecker
) -> None:
    files = [str(repository / "service/app.py")]

    assert not list(
        python_environments.confirmed_unresolved_imports(repository, files, project_mode=False, runner=runner)
    )


def test_untrusted_code_and_disabled_types_need_no_environment(repository: Path) -> None:
    files = [str(repository / "service/app.py")]
    assert not needed_tools.missing_tools(repository, files, trusted=False, typescript=False)

    manifest = repository / ".sarj-standards.toml"
    manifest.write_text(
        manifest.read_text(encoding="utf-8").replace("disable = [", 'disable = [\n  "pyright",'), encoding="utf-8"
    )
    assert not _missing(repository)


def test_a_push_that_leaves_types_to_another_step_needs_no_environment(repository: Path) -> None:
    assert _missing(repository)
    assert not _missing(repository, python_types=False)


def test_a_python_on_the_path_that_has_the_package_is_enough(
    repository: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tools = tmp_path / "tools"
    real = shutil.which("python3")
    assert real is not None
    _write(tmp_path / "packages/absent_package/__init__.py", "")
    executable = _write(
        tools / "python3", f'#!/bin/sh\nPYTHONPATH={shlex.quote(str(tmp_path / "packages"))} exec {real} "$@"\n'
    )
    executable.chmod(0o755)
    monkeypatch.setenv("PATH", str(tools), prepend=os.pathsep)

    assert not _missing(repository)


def test_accepted_imports_are_not_a_missing_environment(repository: Path) -> None:
    manifest = repository / ".sarj-standards.toml"
    accepted = '\n[[exclude.overrides]]\npaths = ["service/**"]\nrules = ["basedpyright:reportMissingImports"]\n'
    manifest.write_text(
        manifest.read_text(encoding="utf-8") + accepted + 'reason = "Installed only in the image."\n', encoding="utf-8"
    )

    assert not _missing(repository)


def test_an_import_in_the_central_baseline_is_not_a_missing_environment(repository: Path) -> None:
    assert cli.main(["--root", str(repository), "baseline", "update", "--trust-repository-code", "."]) == 0
    manifest = repository / ".sarj-standards.toml"
    linked = '\n[baseline]\ndiagnostics = "diagnostic-baseline.json"\n'
    manifest.write_text(manifest.read_text(encoding="utf-8") + linked, encoding="utf-8")

    assert not _unresolved(repository)

    assert not _missing(repository)


def test_the_command_says_that_nothing_was_judged(repository: Path, capsys: pytest.CaptureFixture[str]) -> None:
    status = cli.main(
        [
            "--root",
            str(repository),
            "check",
            "--tools-only",
            "--trust-repository-code",
            str(repository / "service/app.py"),
        ]
    )

    printed = capsys.readouterr().err
    assert status != 0
    assert "your code was not judged" in printed
    assert "missing in service/.venv: Python packages (absent_package)" in printed


@pytest.mark.parametrize(
    ("installed", "reason"),
    [
        pytest.param(
            (), "service/.venv is not installed: run `uv sync --locked --inexact --all-packages --project", id="absent"
        ),
        pytest.param(
            ("service/.venv/pyvenv.cfg",),
            "If the import is right, service/.venv is out of date: run `uv sync --locked --inexact --all-packages --project",
            id="outdated",
        ),
    ],
)
def test_errors_from_an_incomplete_environment_name_it_and_stay_errors(
    repository: Path, capsys: pytest.CaptureFixture[str], installed: tuple[str, ...], reason: str
) -> None:
    for name in installed:
        _write(repository / name, "")
    _write(repository / "service/app.py", f'{_SOURCE}\n\nWRONG: int = "text"\n')

    status = cli.main(
        ["--root", str(repository), "check", "--trust-repository-code", str(repository / "service/app.py")]
    )

    printed = capsys.readouterr().out
    assert status == 1
    assert "reportAssignmentType" in printed
    assert "may be false, because these imports were not found: absent_package. " in printed
    assert reason in printed


def test_type_errors_without_a_missing_import_get_no_hint(repository: Path) -> None:
    path = _write(repository / "service/app.py", 'WRONG: int = "text"\n')
    report = Standards(repository).analyze([str(path)], external=True, trust=TrustMode.TRUSTED)

    assert not report.ok
    assert not unresolved_imports_text(report)


def test_the_hint_counts_only_errors_of_the_same_project(repository: Path) -> None:
    other = _write(repository / "other/app.py", 'WRONG: int = "text"\n')
    _write(repository / "other/pyrightconfig.json", json.dumps(_STRICT))
    _write(repository / "service/pyrightconfig.json", '{"reportMissingImports": "error", "typeCheckingMode": "off"}')
    report = Standards(repository).analyze(
        [str(repository / "service/app.py"), str(other)], external=True, trust=TrustMode.TRUSTED
    )

    assert "code-standards: 1 type error(s) above may be false" in unresolved_imports_text(report)


@pytest.mark.parametrize(
    "folder", [pytest.param(".", id="config-of-a-parent"), pytest.param("shared", id="inherited-config")]
)
def test_the_environment_named_by_another_config_is_the_missing_one(repository: Path, folder: str) -> None:
    (repository / "service/pyrightconfig.json").unlink()
    _write(repository / "service/pyproject.toml", "[tool.basedpyright]\ntypeCheckingMode = 'strict'\n")
    _write(repository / "pyrightconfig.json", json.dumps({"extends": f"./{folder}/environment.json"}))
    _write(repository / folder / "environment.json", '{"venvPath": "../repository/python", "venv": ".venv"}')
    _write(repository / "python/uv.lock", _LOCK)
    environment = python_environments.environment_of(repository / "service")

    assert environment.folder == (repository / folder / "../repository/python/.venv").resolve()


def test_only_locked_packages_are_named(repository: Path) -> None:
    _write(repository / "service/app.py", "import absent_package\nimport misspelled_package\n")

    (missing,) = _missing(repository)

    assert missing.name == "Python packages (absent_package)"


def test_the_hint_does_not_count_warnings(repository: Path) -> None:
    _write(
        repository / "service/pyrightconfig.json", '{"typeCheckingMode": "basic", "reportUndefinedVariable": "warning"}'
    )
    path = _write(repository / "service/app.py", "import absent_package as absent_package\n\nprint(undefined)\n")
    report = Standards(repository).analyze([str(path)], external=True, trust=TrustMode.TRUSTED)

    assert any(item.source == "basedpyright" and item.severity is Severity.WARNING for item in report.diagnostics)
    assert "code-standards: 1 type error(s) above may be false" in unresolved_imports_text(report)


def _tools_only(root: Path, *arguments: str) -> int:
    return cli.main(["--root", str(root), "check", "--tools-only", "--trust-repository-code", *arguments])


_UNUSED = "import absent_package\n\nVALUE = 1\n"


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(_UNUSED, id="import"),
        pytest.param("from absent_package import total\n\nVALUE = 1\n", id="from-import"),
        pytest.param("import absent_package.parts\n\nVALUE = 1\n", id="submodule"),
        pytest.param("import absent_package as other\n\nVALUE = 1\n", id="renamed"),
        pytest.param(
            "from absent_package import total\n\n\ndef double(total: int) -> int:\n    return total * 2\n",
            id="name-of-a-parameter",
        ),
    ],
)
def test_an_import_that_the_fixes_remove_needs_no_environment(repository: Path, source: str) -> None:
    _write(repository / "service/__init__.py", "")
    path = _write(repository / "service/app.py", source)

    assert _tools_only(repository, str(path)) != 0
    assert _tools_only(repository, "--fix", str(path)) == 0
    assert cli.main(["--root", str(repository), "check", "--fix", "--trust-repository-code", str(path)]) == 0
    assert "absent_package" not in path.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(_SOURCE, id="import"),
        pytest.param("from absent_package import other, total\n\nVALUE = total()\n", id="one-of-two-names"),
        pytest.param("import absent_package.parts\n\nVALUE = absent_package.parts\n", id="submodule"),
        pytest.param("import absent_package as other\n\nVALUE = other.total()\n", id="renamed"),
        pytest.param("from absent_package import *\n", id="every-name"),
        pytest.param("from json import *\nfrom absent_package import *\n", id="every-name-of-two"),
        pytest.param(
            "import absent_package.one\nimport absent_package.two\n\nVALUE = absent_package.one\n", id="two-submodules"
        ),
        pytest.param("def load() -> object:\n    import absent_package\n\n    return absent_package\n", id="nested"),
    ],
)
def test_an_import_that_the_fixes_keep_still_needs_its_environment(repository: Path, source: str) -> None:
    path = _write(repository / "service/app.py", source)

    assert _tools_only(repository, "--fix", str(path)) != 0


def test_a_folder_beside_the_python_project_needs_no_environment(repository: Path) -> None:
    for name in ("service/pyrightconfig.json", "service/uv.lock"):
        shutil.move(repository / name, _write(repository / "python" / Path(name).name, ""))
    _write(repository / "python/pyproject.toml", '[project]\nname = "ours"\nversion = "0"\n')
    (repository / "pyrightconfig.json").unlink()
    manifest = repository / ".sarj-standards.toml"
    text = re.sub(r'(?m)^python = ".*"$', 'python = "python"', manifest.read_text(encoding="utf-8"))
    manifest.write_text(text, encoding="utf-8")
    report = Standards(repository).analyze([str(repository / "service")], external=True, trust=TrustMode.TRUSTED)

    assert all(item.rule_id != "reportMissingImports" for item in report.diagnostics)
    assert not _missing(repository, "service")
    assert _missing(repository)


def test_an_environment_outside_the_repository_is_left_to_the_check(repository: Path) -> None:
    _write(repository / "service/pyrightconfig.json", '{"venvPath": "../..", "venv": ".venv"}')
    _write(repository.parent / "uv.lock", _LOCK)

    assert _unresolved(repository)
    assert not _missing(repository)


def test_a_config_decides_before_the_one_it_extends(repository: Path) -> None:
    _write(repository / "shared/base.json", '{"venvPath": "base", "venv": "base"}')
    _write(
        repository / "service/pyrightconfig.json",
        '{"extends": "../shared/base.json", "venvPath": "own", "venv": ".venv"}',
    )

    environment = python_environments.environment_of(repository / "service")

    assert environment.folder == repository / "service/own/.venv"


@pytest.mark.parametrize(
    "binding",
    [
        pytest.param("for total in range(3):\n    print(total)\n", id="loop"),
        pytest.param("def total() -> int:\n    return 1\n\n\nprint(total())\n", id="function"),
        pytest.param("async def total() -> int:\n    return 1\n\n\nprint(total())\n", id="async-function"),
        pytest.param("class total: ...\n\n\nprint(total())\n", id="class"),
        pytest.param("try:\n    print()\nexcept OSError as total:\n    print(total)\n", id="exception"),
        pytest.param("match [1]:\n    case total:\n        print(total)\n", id="match"),
        pytest.param("match [1]:\n    case [*total]:\n        print(total)\n", id="match-star"),
        pytest.param("from json import loads as total\n\nprint(total)\n", id="from-another-module"),
        pytest.param("import json as total\n\nprint(total)\n", id="another-module"),
        pytest.param("def first[total](value: total) -> total:\n    return value\n", id="type-parameter"),
        pytest.param("match {}:\n    case {**total}:\n        print(total)\n", id="match-mapping"),
        pytest.param("VALUE = " + "+".join(["1"] * 60_000) + "\n", id="too-deep-to-parse"),
    ],
)
def test_a_name_that_may_not_come_from_the_import_is_left_to_the_fixing_check(repository: Path, binding: str) -> None:
    path = _write(
        repository / "service/app.py", f"def load() -> None:\n    from absent_package import total\n\n\n{binding}"
    )

    assert _tools_only(repository, "--fix", str(path)) == 0
