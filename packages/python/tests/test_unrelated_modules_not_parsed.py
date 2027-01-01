from pathlib import Path

from sarj_python_lint.__main__ import check_source
from sarj_python_lint._analysis_session import AnalysisSession
from sarj_python_lint.rule_base import ProjectRule
from sarj_python_lint.rules import DEFAULT_REGISTRY
from sarj_python_lint.rules._project_index import ProjectIndexSet, SourceUnit


_UNRELATED = (
    "from app.parts import Left, Middle, Right, Whole\n\n\n"
    "def build_whole_{number}(pool) -> Whole:\n"
    "    return Whole(left=Left(pool), middle=Middle(pool), right=Right(pool))\n\n\n"
    "def check_whole_{number}(whole: Whole) -> None:\n"
    "    if whole.left is None:\n"
    '        raise ValueError("The whole needs a left part")\n'
    "    if whole.right is None:\n"
    '        raise ValueError("The whole needs a right part")\n'
)
_PARTS = "class Left:\n    pass\n\n\nclass Middle:\n    pass\n\n\nclass Right:\n    pass\n\n\nclass Whole:\n    pass\n"
_FOCUS = (
    "def greeting(name: str) -> str:\n"
    "    if not name:\n"
    '        raise ValueError("A greeting needs a name to use")\n'
    '    return f"Hello, {name.strip()}"\n\n\n'
    "def farewell(name: str) -> str:\n"
    "    if not name:\n"
    '        raise ValueError("A farewell needs a name to use")\n'
    '    return f"Goodbye, {name.strip()}"\n'
)


def _check_alone(path: Path) -> ProjectIndexSet:
    source = path.read_text(encoding="utf-8")
    session = AnalysisSession()
    session.single_file_analysis = True
    project = ProjectIndexSet.build([path], {path: source}, facts=session.first_party, lazy_sources=True)
    session.project = project
    rules = [rule() for rule in DEFAULT_REGISTRY.values()]
    for rule in rules:
        rule.prepare_session(session)
        if isinstance(rule, ProjectRule):
            rule.prepare(project)
    check_source(rules, path, source, session=session)
    return project


def _was_parsed(unit: SourceUnit) -> bool:
    return unit.parsed_tree_if_loaded() is not None or "imports" in vars(unit)


def test_checking_one_module_does_not_parse_unrelated_modules(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "example"\nversion = "1"\n', encoding="utf-8")
    package = tmp_path / "app"
    package.mkdir()
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "parts.py").write_text(_PARTS, encoding="utf-8")
    for number in range(8):
        (package / f"stock_sync_{number}.py").write_text(_UNRELATED.format(number=number), encoding="utf-8")
    focus = package / "greeting.py"
    focus.write_text(_FOCUS, encoding="utf-8")

    parsed = {unit.path.name: _was_parsed(unit) for unit in _check_alone(focus).source_units}

    assert parsed == {"parts.py": False, "greeting.py": True} | {
        f"stock_sync_{number}.py": False for number in range(8)
    }
