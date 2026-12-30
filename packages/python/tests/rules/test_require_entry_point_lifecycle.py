from pathlib import Path

import pytest

from sarj_python_lint.rule_base import AutofixPolicy, Severity
from sarj_python_lint.rules.require_entry_point_lifecycle import RequireEntryPointLifecycle


_GUARD = 'if __name__ == "__main__":\n    run()\n'
_PERMANENT = '__permanent__ = "Operators inspect the archive on demand."\n'
_RETIRE = '__retire_by__ = "2099-12-31"\n'
_REMOVE = '__remove_when__ = "Delete after the archive backfill finishes."\n'


def test_reports_error_at_module_guard_without_an_autofix() -> None:
    [finding] = RequireEntryPointLifecycle().check(Path("seed.py"), "\n\n" + _GUARD)
    assert (finding.line, finding.code, finding.severity) == (3, "SARJ720", Severity.ERROR)
    assert "has no lifecycle declaration" in finding.message
    documentation = RequireEntryPointLifecycle.documentation
    assert documentation is not None
    assert documentation.autofix is AutofixPolicy.NONE
    assert not finding.fixes


@pytest.mark.parametrize(
    "declaration",
    [_PERMANENT, _RETIRE + _REMOVE, _PERMANENT.replace(" =", ": str =")],
    ids=["permanent", "dated", "annotated"],
)
def test_accepts_literal_permanent_or_dated_lifecycle(declaration: str) -> None:
    assert RequireEntryPointLifecycle().check(Path("seed.py"), f"{declaration}{_GUARD}") == []


def test_invalid_declarations(subtests: pytest.Subtests) -> None:
    for declaration, issue in [
        ('__permanent__ = ""\n', "has no permanent rationale"),
        ('__permanent__ = "needed"\n', "has no permanent rationale"),
        (_RETIRE.replace("2099-12-31", "next month") + _REMOVE, "literal YYYY-MM-DD"),
        (_RETIRE.replace("2099-12-31", "2026-02-30") + _REMOVE, "literal YYYY-MM-DD"),
        (_RETIRE.replace("2099-12-31", "20261209") + _REMOVE, "literal YYYY-MM-DD"),
        (_RETIRE, "needs a __remove_when__"),
        (_RETIRE + '__remove_when__ = "   "\n', "needs a __remove_when__"),
        (_REMOVE, "removal condition without a retirement date"),
        (_PERMANENT + _RETIRE, "declares more than one lifecycle"),
        (_PERMANENT + _PERMANENT, "assigns __permanent__ more than once"),
        ("__retire_by__ = DEADLINE\n", "__retire_by__ must be a string literal"),
    ]:
        with subtests.test(declaration=declaration, issue=issue):
            [finding] = RequireEntryPointLifecycle().check(Path("seed.py"), f"{declaration}{_GUARD}")
            assert issue in finding.message


@pytest.mark.parametrize(
    ("caller", "caller_source", "is_valid"),
    [
        ("Makefile", "check:\n\tpython scripts/seed.py\n", True),
        ("Makefile", "check:\n\tpython -m scripts.seed\n", True),
        ("Makefile", None, False),
        ("Makefile", "check:\n\tpython scripts/other_seed.py\n", False),
        ("README.md", "python scripts/seed.py\n", False),
        ("tests/test_seed.py", "python scripts/seed.py\n", False),
        (".claude/skills/seed/run.sh", "python scripts/seed.py\n", False),
        ("../outside.sh", "python scripts/seed.py\n", False),
        ("scripts/seed.py", None, False),
    ],
)
def test_checks_the_named_caller(tmp_path: Path, caller: str, caller_source: str | None, is_valid: bool) -> None:
    root = tmp_path / "repo"
    (root / ".git").mkdir(parents=True)
    path = root / "scripts/seed.py"
    path.parent.mkdir()
    source = f"__run_by__ = {caller!r}\n{_GUARD}"
    path.write_text(source, encoding="utf-8")
    if caller_source is not None:
        caller_path = root / caller
        caller_path.parent.mkdir(parents=True, exist_ok=True)
        caller_path.write_text(caller_source, encoding="utf-8")
    assert (RequireEntryPointLifecycle().check(path, source) == []) is is_valid


@pytest.mark.parametrize(
    ("caller_source", "is_valid"),
    [
        ("from tools.jobs import seed\n", True),
        ("def start():\n    from tools.jobs import other, seed as job\n", True),
        ("from . import seed\n", True),
        ("from .seed import PATH\n", True),
        ("from ..jobs import seed\n", True),
        ("from seed import run\n", True),
        ("import seed\n", True),
        ("import other.seed\n", False),
        ("from tools.other import seed\n", False),
        ("from jobs import seed\n", False),
        ("from .other import seed\n", False),
        ("from .. import seed\n", False),
        ("from ......... import seed\n" + "from " + "." * 99 + " import seed\n", False),
        ("from tools.jobs import other as seed\n", False),
        ("# from tools.jobs import seed\n", False),
        ("from tools.jobs import seed\nif [\n", False),
    ],
)
def test_python_caller_can_import_the_entry_point(tmp_path: Path, caller_source: str, is_valid: bool) -> None:
    (tmp_path / ".git").mkdir()
    caller = tmp_path / "tools/jobs/start.py"
    caller.parent.mkdir(parents=True)
    caller.write_text(caller_source, encoding="utf-8")
    source = '__run_by__ = "tools/jobs/start.py"\n' + _GUARD
    assert (RequireEntryPointLifecycle().check(caller.with_name("seed.py"), source) == []) is is_valid


def test_import_resolves_below_a_nested_src_layout(tmp_path: Path) -> None:
    (tmp_path / ".git").mkdir()
    project = tmp_path / "services/api"
    entry = project / "src/app/seed.py"
    entry.parent.mkdir(parents=True)
    (project / "pyproject.toml").write_text("", encoding="utf-8")
    (project / "start.py").write_text("from app import seed\n", encoding="utf-8")
    assert RequireEntryPointLifecycle().check(entry, '__run_by__ = "services/api/start.py"\n' + _GUARD) == []


def test_caller_symlink_cannot_leave_checkout(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    (root / ".git").mkdir(parents=True)
    outside = tmp_path / "outside.sh"
    outside.write_text("python seed.py\n", encoding="utf-8")
    (root / "run.sh").symlink_to(outside)
    [finding] = RequireEntryPointLifecycle().check(root / "seed.py", '__run_by__ = "run.sh"\n' + _GUARD)
    assert "caller that does not run this file" in finding.message


@pytest.mark.parametrize(
    ("path", "source", "lines"),
    [
        ("seed.py", 'if "__main__" == __name__:\n    run()\n', [1]),
        ("seed.py", 'def run():\n    if __name__ == "__main__":\n        start()\n', []),
        ("seed.py", "def run():\n    start()\n", []),
        ("seed.py", "if [\n", []),
        ("app/__main__.py", "\nrun()\n", [1]),
        ("filter.py", "#!/usr/bin/env python3\nimport sys\n\nsys.stdout.write(sys.stdin.read())\n", [1]),
        ("filter.py", "#!/usr/bin/env -S uv run --script\nrun()\n", [1]),
        ("filter.py", "#!/usr/bin/env python3\n" + _PERMANENT + "run()\n", []),
        ("render.py", "#!/usr/bin/env python3\nif TYPE_CHECKING:\n    import app\n\ndef run():\n    start()\n", []),
        ("render.py", "import logging\n\nlogging.captureWarnings(True)\n", []),
        ("seed.pyi", _GUARD, []),
        ("tests/probe.py", _GUARD, []),
        ("app/testing/probe.py", _GUARD, []),
        ("test_seed.py", _GUARD, []),
        ("seed.py", "# Generated by a compiler. Do not edit.\n" + _GUARD, []),
        ("seed.py", _GUARD.replace(":", ":  # sarj-noqa: SARJ720 -- test the lifecycle suppression."), []),
    ],
)
def test_entry_point_scope(path: str, source: str, lines: list[int]) -> None:
    assert [finding.line for finding in RequireEntryPointLifecycle().check(Path(path), source)] == lines


def test_exempts_test_only_launcher_with_a_resolved_pytest_call() -> None:
    rule = RequireEntryPointLifecycle()
    source = (
        'from pytest import main as run_tests\n\n\ndef run():\n    return run_tests(["tests/voice"])\n\n\n' + _GUARD
    )
    assert rule.check(Path("offline_tests.py"), source) == []
    assert rule.check(Path("offline_checks.py"), source)
    assert rule.check(Path("provision_tests.py"), _GUARD)


@pytest.mark.parametrize(
    ("relative", "manifest", "exempt"),
    [
        ("app/cli.py", '[project.scripts]\ntool = "app.cli:main"\n', True),
        ("src/app/cli.py", '[project.gui-scripts]\ntool = "app.cli:main"\n', True),
        ("app/__main__.py", '[project.scripts]\ntool = "app.__main__:main"\n', True),
        ("app/__main__.py", '[project.scripts]\ntool = "app:main"\n', False),
        ("app/cli.py", '[project.scripts]\ntool = "other.cli:main"\n', False),
        ("app/cli.py", "[project.scripts\n", False),
    ],
)
def test_consults_the_nearest_project_manifest(tmp_path: Path, relative: str, manifest: str, exempt: bool) -> None:
    (tmp_path / "pyproject.toml").write_text('[project.scripts]\ntool = "app.cli:main"\n', encoding="utf-8")
    directory = tmp_path / "nested"
    path = directory / relative
    path.parent.mkdir(parents=True)
    (directory / "pyproject.toml").write_text(manifest, encoding="utf-8")
    assert (RequireEntryPointLifecycle().check(path, _GUARD) == []) is exempt
