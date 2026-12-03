from typing import TYPE_CHECKING

import pytest
from sarj_rule_contracts.examples import verify_examples

from sarj_standards.libs.linting.text_rules.uncollected_test_file import UncollectedTestFile
from sarj_standards.libs.repository.rule_examples import selected
from sarj_standards.libs.rules import RuleSelector


if TYPE_CHECKING:
    from pathlib import Path


_TOML = '[tool.pytest.ini_options]\ntestpaths = ["tests"]\n'


@pytest.fixture
def rule() -> UncollectedTestFile:
    return UncollectedTestFile()


def _tree(root: Path, *files: str) -> None:
    for name in files:
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("def test_x():\n    pass\n", encoding="utf-8")


def _check(rule: UncollectedTestFile, root: Path, name: str, source: str) -> list[str]:
    (root / name).write_text(source, encoding="utf-8")
    return [finding.message for finding in rule.check(root / name, source)]


def test_documented_examples() -> None:
    selected_rule = selected(RuleSelector.parse("text:test-file-outside-testpaths"))
    verify_examples(selected_rule.spec.examples, selected_rule.analyze)


def test_flags_file_outside_roots_and_reports_testpaths_line(rule: UncollectedTestFile, tmp_path: Path) -> None:
    _tree(tmp_path, "tests/test_a.py", "extras/test_b.py", "extras/deep/c_test.py")
    source = '[project]\nname = "x"\n\n[tool.pytest.ini_options]\naddopts = "-q"\ntestpaths = ["tests"]\n'
    (tmp_path / "pyproject.toml").write_text(source, encoding="utf-8")
    [finding] = rule.check(tmp_path / "pyproject.toml", source)
    assert finding.line == 6
    assert "2 test file(s)" in finding.message
    assert "extras/test_b.py" in finding.message


@pytest.mark.parametrize(
    ("name", "source"),
    [
        ("pytest.ini", "[pytest]\ntestpaths = tests\n"),
        ("tox.ini", "[pytest]\ntestpaths =\n    tests\n"),
        ("setup.cfg", "[tool:pytest]\ntestpaths = tests\n"),
        ("pyproject.toml", '[tool.pytest]\ntestpaths = ["tests"]\n'),
        ("pyproject.toml", '[tool.pytest.ini_options]\ntestpaths = "tests"\n'),
    ],
)
def test_reads_every_config_form(name: str, source: str, rule: UncollectedTestFile, tmp_path: Path) -> None:
    _tree(tmp_path, "tests/test_a.py", "other/test_b.py")
    assert len(_check(rule, tmp_path, name, source)) == 1


def test_accepts_files_under_roots_including_nested(rule: UncollectedTestFile, tmp_path: Path) -> None:
    _tree(tmp_path, "tests/test_a.py", "tests/unit/deep/test_b.py", "tests/b_test.py")
    assert _check(rule, tmp_path, "pyproject.toml", _TOML) == []


def test_glob_and_dot_slash_testpaths(rule: UncollectedTestFile, tmp_path: Path) -> None:
    _tree(tmp_path, "pkg_a/tests/test_a.py", "pkg_b/tests/test_b.py", "pkg_b/other/test_c.py")
    source = '[tool.pytest.ini_options]\ntestpaths = ["./pkg_*/tests"]\n'
    [message] = _check(rule, tmp_path, "pyproject.toml", source)
    assert "pkg_b/other/test_c.py" in message


def test_a_file_can_itself_be_a_root(rule: UncollectedTestFile, tmp_path: Path) -> None:
    _tree(tmp_path, "tests/test_a.py", "tests/test_b.py")
    source = '[tool.pytest.ini_options]\ntestpaths = ["tests/test_a.py"]\n'
    [message] = _check(rule, tmp_path, "pyproject.toml", source)
    assert "tests/test_b.py" in message


def test_without_testpaths_everything_is_collected(rule: UncollectedTestFile, tmp_path: Path) -> None:
    _tree(tmp_path, "tests/test_a.py", "extras/test_b.py")
    assert _check(rule, tmp_path, "pyproject.toml", "[tool.pytest.ini_options]\naddopts = '-q'\n") == []
    assert _check(rule, tmp_path, "pyproject.toml", "[project]\nname = 'x'\n") == []


def test_custom_python_files(rule: UncollectedTestFile, tmp_path: Path) -> None:
    _tree(tmp_path, "tests/check_a.py", "extras/check_b.py", "extras/test_c.py")
    source = '[tool.pytest.ini_options]\ntestpaths = ["tests"]\npython_files = ["check_*.py"]\n'
    [message] = _check(rule, tmp_path, "pyproject.toml", source)
    assert "extras/check_b.py" in message
    assert "test_c" not in message


@pytest.mark.parametrize(
    "skipped",
    [
        ".venv/lib/test_dep.py",
        "node_modules/pkg/test_dep.py",
        "build/test_dep.py",
        "venv/test_dep.py",
        "__pycache__/test_dep.py",
        "pkg.egg-info/test_dep.py",
        ".hidden/test_dep.py",
        "nested/pyproject.toml",
    ],
)
def test_skips_vendored_hidden_and_nested_projects(skipped: str, rule: UncollectedTestFile, tmp_path: Path) -> None:
    _tree(tmp_path, "tests/test_a.py", skipped)
    if skipped == "nested/pyproject.toml":
        _tree(tmp_path, "nested/test_inner.py")
    assert _check(rule, tmp_path, "pyproject.toml", _TOML) == []


def test_honours_norecursedirs_and_ignore_options(rule: UncollectedTestFile, tmp_path: Path) -> None:
    _tree(tmp_path, "tests/test_a.py", "legacy/test_b.py", "slow/test_c.py", "one/test_d.py")
    source = (
        "[tool.pytest.ini_options]\n"
        'testpaths = ["tests"]\n'
        'norecursedirs = ["legacy"]\n'
        'addopts = "--ignore=slow --ignore one/test_d.py"\n'
    )
    assert _check(rule, tmp_path, "pyproject.toml", source) == []


def test_reports_count_and_truncates_examples(rule: UncollectedTestFile, tmp_path: Path) -> None:
    _tree(tmp_path, "tests/test_a.py", *[f"extras/test_{index}.py" for index in range(5)])
    [message] = _check(rule, tmp_path, "pyproject.toml", _TOML)
    assert "5 test file(s)" in message
    assert "and 2 more" in message


def test_tolerates_malformed_or_unrelated_configs(rule: UncollectedTestFile, tmp_path: Path) -> None:
    _tree(tmp_path, "extras/test_b.py")
    assert _check(rule, tmp_path, "pyproject.toml", "[tool.pytest\n") == []
    assert _check(rule, tmp_path, "tox.ini", "[pytest\ntestpaths = tests\n") == []
    assert _check(rule, tmp_path, "tox.ini", "[testenv]\ncommands = pytest\n") == []
    assert _check(rule, tmp_path, "setup.cfg", "[tool:pytest]\naddopts = -q\n") == []
    assert _check(rule, tmp_path, "pyproject.toml", "[tool.pytest.ini_options]\ntestpaths = [1, 2]\n") == []
    assert rule.check(tmp_path / "other.toml", _TOML) == []


def test_no_existing_testpath_means_pytest_collects_everything(rule: UncollectedTestFile, tmp_path: Path) -> None:
    _tree(tmp_path, "extras/test_b.py")
    assert _check(rule, tmp_path, "pyproject.toml", '[tool.pytest.ini_options]\ntestpaths = ["gone"]\n') == []
    _tree(tmp_path, "tests/test_a.py")
    [message] = _check(rule, tmp_path, "pyproject.toml", '[tool.pytest.ini_options]\ntestpaths = ["gone", "tests"]\n')
    assert "extras/test_b.py" in message


def test_source_modules_named_like_tests_are_ignored(rule: UncollectedTestFile, tmp_path: Path) -> None:
    _tree(tmp_path, "tests/test_a.py")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "rule_test.py").write_text("def check(source):\n    return []\n", encoding="utf-8")
    (tmp_path / "src" / "case_test.py").write_text("class TestCase:\n    pass\n", encoding="utf-8")
    [message] = _check(rule, tmp_path, "pyproject.toml", _TOML)
    assert "src/case_test.py" in message
    assert "rule_test" not in message


def test_absolute_glob_testpaths_do_not_crash(rule: UncollectedTestFile, tmp_path: Path) -> None:
    _tree(tmp_path, "tests/test_a.py", "extras/test_b.py")
    source = f'[tool.pytest.ini_options]\ntestpaths = ["{tmp_path}/te*", "/nonexistent/zz*"]\n'
    assert _check(rule, tmp_path, "pyproject.toml", source) == [
        "1 test file(s) sit outside `testpaths` and are never collected: `extras/test_b.py`."
    ]


def test_only_the_config_file_pytest_picks_is_checked(rule: UncollectedTestFile, tmp_path: Path) -> None:
    _tree(tmp_path, "tests/test_a.py", "extras/test_b.py")
    bad = "[pytest]\ntestpaths = tests\n"
    toml = '[tool.pytest.ini_options]\ntestpaths = ["tests"]\n'
    (tmp_path / "pytest.ini").write_text("[pytest]\ntestpaths = tests extras\n", encoding="utf-8")
    assert _check(rule, tmp_path, "pyproject.toml", toml) == []
    assert _check(rule, tmp_path, "tox.ini", bad) == []
    (tmp_path / "pytest.ini").unlink()
    assert _check(rule, tmp_path, "tox.ini", bad) == []
    assert len(_check(rule, tmp_path, "pyproject.toml", toml)) == 1
    (tmp_path / "pyproject.toml").unlink()
    assert len(_check(rule, tmp_path, "tox.ini", bad)) == 1


def test_ignore_glob_applies_to_files_and_directories(rule: UncollectedTestFile, tmp_path: Path) -> None:
    _tree(tmp_path, "tests/test_a.py", "legacy/old/test_b.py", "extras/test_c.py", "extras/test_d.py")
    source = (
        "[tool.pytest.ini_options]\n"
        'testpaths = ["tests"]\n'
        "addopts = \"--ignore-glob='*/legacy/*' --ignore-glob=extras/test_c.py --ignore-glob test_d.py\"\n"
    )
    assert _check(rule, tmp_path, "pyproject.toml", source) == []


def test_toml_date_elsewhere_under_tool_does_not_hide_pytest(rule: UncollectedTestFile, tmp_path: Path) -> None:
    _tree(tmp_path, "tests/test_a.py", "extras/test_b.py")
    source = f"[tool.other]\nwhen = 2026-12-03\n\n{_TOML}"
    assert len(_check(rule, tmp_path, "pyproject.toml", source)) == 1
