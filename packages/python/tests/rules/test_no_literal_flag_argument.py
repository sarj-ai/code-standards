from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rules.no_literal_flag_argument import NoLiteralFlagArgument


_RULE = "no-literal-flag-argument"
_STATUS = (
    "class Numbers:\n"
    "    async def set_status(self, number_id: str, *, active: bool) -> str:\n"
    "        if active:\n"
    "            return await self.activate(number_id)\n"
    "        return await self.deactivate(number_id)\n"
)


@pytest.fixture
def project(tmp_path: Path) -> Path:
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'fixture'\nversion = '0.1.0'\n", encoding="utf-8")
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "__init__.py").write_text("", encoding="utf-8")
    return tmp_path


def _write(root: Path, name: str, source: str) -> Path:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")
    return path


def test_documented_examples() -> None:
    verify_native_rule(NoLiteralFlagArgument, analyze)


def test_reports_flag_whose_callers_in_other_modules_pass_literals(project: Path) -> None:
    numbers = _write(project, "app/numbers.py", _STATUS)
    _write(
        project,
        "app/router.py",
        "async def enable(n, i):\n    return await n.set_status(i, active=True)\n\n\n"
        "async def disable(n, i):\n    return await n.set_status(i, active=False)\n",
    )
    [finding] = analyze([_RULE], [numbers])
    assert (finding.line, finding.col) == (2, 51)
    assert "`active=` to `set_status`" in finding.message


@pytest.mark.parametrize(
    ("caller", "count"),
    [
        ("n.set_status(i, active=flag)", 0),
        ("n.set_status(i, active=True); n.set_status(i, active=flag)", 0),
        ("n.set_status(i)", 0),
        ("n.set_status(i, active=True)", 1),
    ],
)
def test_requires_every_production_call_to_pass_a_literal(project: Path, caller: str, count: int) -> None:
    numbers = _write(project, "app/numbers.py", _STATUS)
    _write(project, "app/router.py", f"def call(n, i, flag):\n    {caller}\n")
    assert len(analyze([_RULE], [numbers])) == count


def test_ignores_test_callers(project: Path) -> None:
    numbers = _write(project, "app/numbers.py", _STATUS)
    _write(project, "tests/test_numbers.py", "def test_status(n):\n    n.set_status('1', active=True)\n")
    assert analyze([_RULE], [numbers]) == []


@pytest.mark.parametrize(
    ("body", "count"),
    [
        ("    if not flag:\n        return 1\n    return 2\n", 1),
        ("    return 1 if flag else 2\n", 1),
        ("    if changed and flag:\n        return 1\n    return 2\n", 1),
        ("    while flag:\n        return 1\n    return 2\n", 1),
        ("    return other(flag=flag)\n", 0),
        ("    if flag == other:\n        return 1\n    return 2\n", 0),
    ],
)
def test_flag_must_select_a_branch(body: str, count: int) -> None:
    source = f"def run(changed: bool, *, flag: bool) -> int:\n{body}\n\nrun(True, flag=False)\n"
    assert len(NoLiteralFlagArgument().check(Path("app/run.py"), source)) == count


def test_positional_and_unannotated_flags_are_left_to_ruff() -> None:
    source = "def run(flag: bool, *, other=False) -> int:\n    if flag or other:\n        return 1\n    return 2\n\n\nrun(True, other=True)\n"
    assert NoLiteralFlagArgument().check(Path("app/run.py"), source) == []


@pytest.mark.parametrize(
    ("annotation", "condition"),
    [
        ("Annotated[bool, 'mode']", "flag is True"),
        ("bool", "flag is False"),
        ("bool", "True is flag"),
    ],
    ids=["annotated-is-true", "is-false", "swapped-is-true"],
)
def test_reports_annotated_bool_and_identity_flag_tests(annotation: str, condition: str) -> None:
    source = (
        "from typing import Annotated\n\n"
        f"def run(*, flag: {annotation}) -> int:\n"
        f"    if {condition}:\n"
        "        return 1\n"
        "    return 2\n\n\n"
        "run(flag=True)\n"
    )
    assert len(NoLiteralFlagArgument().check(Path("app/run.py"), source)) == 1
