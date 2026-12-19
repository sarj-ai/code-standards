from __future__ import annotations

import ast
from pathlib import Path
import subprocess
import sys

from sarj_python_lint.__main__ import analyze
from sarj_python_lint._analysis_session import AnalysisSession
from sarj_python_lint._file_context import PythonFileContext
from sarj_python_lint.rules._exception_classes import exception_class_facts
from sarj_python_lint.rules._paths import is_generated_source
from sarj_python_lint.rules._project_index import ProjectIndexSet


def _write_project(root: Path, files: dict[str, str]) -> None:
    (root / "pyproject.toml").write_text('[project]\nname = "example"\nversion = "0.1.0"\n', encoding="utf-8")
    for rel, content in files.items():
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")


def test_project_index_build_and_snapshot_parse_units_lazily(tmp_path: Path) -> None:
    _write_project(
        tmp_path,
        {
            "app/__init__.py": "",
            "app/service.py": "import os\ndef run(value: int) -> int:\n    return value + len(os.sep)\n",
            "app/unrelated.py": "class Unrelated:\n    count: int = 0\n",
            "tests/test_unrelated.py": "import os\ndef test_something() -> None:\n    assert bool(os.sep)\n",
        },
    )
    selected = tmp_path / "app/service.py"
    loaded = {selected: selected.read_text(encoding="utf-8")}
    project = ProjectIndexSet.build([selected], loaded)

    assert all(unit.parsed_tree_if_loaded() is None for unit in project.source_units)

    restored = ProjectIndexSet.from_source_snapshot(project.source_snapshot())
    assert all(unit.parsed_tree_if_loaded() is None for unit in restored.source_units)

    service_unit = project.unit(selected)
    assert service_unit is not None
    assert service_unit.tree is not None
    assert service_unit.parsed_tree_if_loaded() is service_unit.tree
    unrelated_unit = project.unit(tmp_path / "app/unrelated.py")
    test_unit = project.unit(tmp_path / "tests/test_unrelated.py")
    assert unrelated_unit is not None
    assert unrelated_unit.parsed_tree_if_loaded() is None
    assert test_unit is not None
    assert test_unit.parsed_tree_if_loaded() is None


def test_lazy_field_consensus_matches_rule_diagnostics_and_skips_unrelated_units(tmp_path: Path) -> None:
    records = (
        "from enum import StrEnum\n"
        "from pydantic import BaseModel\n"
        "class Language(StrEnum):\n"
        "    EN = 'en'\n"
        "    ES = 'es'\n"
        "class A(BaseModel): language: Language\n"
        "class B(BaseModel): language: Language\n"
        "class C(BaseModel): language: Language\n"
        "class D(BaseModel): language: Language\n"
        "class E(BaseModel): language: Language\n"
    )
    _write_project(
        tmp_path,
        {
            "app/__init__.py": "",
            "app/models.py": records,
            "app/focus.py": "from pydantic import BaseModel\nclass Message(BaseModel):\n    language: str\n    note: str\n",
            "app/bare_note.py": "from pydantic import BaseModel\nclass Memo(BaseModel):\n    note: str = ''\n",
            "app/unrelated.py": "class Unrelated:\n    count: int = 1\n",
            "tests/test_models.py": "from pydantic import BaseModel\nclass T(BaseModel):\n    language: str\n",
        },
    )
    focus = tmp_path / "app/focus.py"
    loaded = {focus: focus.read_text(encoding="utf-8")}
    lazy_project = ProjectIndexSet.build([focus], loaded)

    consensus = lazy_project.consensus_for_field("language", "str")
    assert consensus is not None
    assert consensus.symbol.name == "Language"
    assert lazy_project.consensus_for_field("note", "str") is None

    bare_note = lazy_project.unit(tmp_path / "app/bare_note.py")
    unrelated = lazy_project.unit(tmp_path / "app/unrelated.py")
    test_unit = lazy_project.unit(tmp_path / "tests/test_models.py")
    assert bare_note is not None
    assert bare_note.parsed_tree_if_loaded() is None
    assert unrelated is not None
    assert unrelated.parsed_tree_if_loaded() is None
    assert test_unit is not None
    assert test_unit.parsed_tree_if_loaded() is None

    diags = analyze(["prefer-nominal-id-types"], [focus])
    assert len(diags) == 1
    assert diags[0].code == "SARJ093"


def test_lazy_nominal_for_field_supports_nfkc_identifiers(tmp_path: Path) -> None:
    _write_project(
        tmp_path,
        {
            "app/__init__.py": "",
            "app/ids.py": "from typing import NewType\nSipTrunkId = NewType('SipTrunkId', str)\n",
            "app/consumer.py": "from app.ids import ＳｉｐＴｒｕｎｋＩｄ\ndef connect(ｏｕｔｂｏｕｎｄ_ｔｒｕｎｋ_ｉｄ: ＳｉｐＴｒｕｎｋＩｄ) -> None: ...\n",
            "app/unrelated.py": "class Noise:\n    value: int = 0\n",
        },
    )
    focus = tmp_path / "app/ids.py"
    project = ProjectIndexSet.build([focus], {focus: focus.read_text(encoding="utf-8")})
    nominal = project.nominal_for_field("outbound_trunk_id")
    assert nominal is not None
    assert nominal.symbol.name == "SipTrunkId"
    unrelated = project.unit(tmp_path / "app/unrelated.py")
    assert unrelated is not None
    assert unrelated.parsed_tree_if_loaded() is None


def test_lazy_exception_class_facts_skips_non_exception_classes(tmp_path: Path) -> None:
    _write_project(
        tmp_path,
        {
            "app/__init__.py": "",
            "app/formatter.py": "import logging\nclass LocalFormatter(logging.Formatter):\n    pass\n",
            "app/errors.py": "class DomainMissingError(ValueError):\n    pass\n",
            "app/unrelated.py": "class UnrelatedHelper:\n    pass\n",
        },
    )
    formatter = tmp_path / "app/formatter.py"
    source = formatter.read_text(encoding="utf-8")
    session = AnalysisSession()
    session.project = ProjectIndexSet.build([formatter], {formatter: source})
    context = PythonFileContext(formatter, source, session)

    facts = exception_class_facts(context)
    assert facts.exception_class("LocalFormatter") is None
    unrelated = session.project.unit(tmp_path / "app/unrelated.py")
    assert unrelated is not None
    assert unrelated.parsed_tree_if_loaded() is None

    known = facts.exception_class("DomainMissingError")
    assert known is not None
    assert isinstance(known.node, ast.ClassDef)
    assert not facts.is_subclassed("DomainMissingError")
    assert not facts.handled("DomainMissingError")


def test_is_generated_source_prefilter_preserves_header_detection() -> None:
    assert is_generated_source("# Code generated by protoc. DO NOT EDIT.\nx = 1\n")
    assert is_generated_source('"""Auto-generated file."""\nx = 1\n')
    assert is_generated_source("# Do not edit.\nx = 1\n")
    assert not is_generated_source("from __future__ import annotations\n# generated by tool\n")
    assert not is_generated_source("# Generated by Claude\nx = 1\n")
    assert not is_generated_source('"""Regular module docstring."""\nx = 1\n')


def test_default_registry_defers_sqlglot_import() -> None:
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import sys\n"
                "from sarj_python_lint import __main__ as engine\n"
                "from sarj_python_lint.rules import DEFAULT_REGISTRY\n"
                "reg = engine._rule_registry()\n"
                "for rid in sorted(DEFAULT_REGISTRY):\n"
                "    reg[rid]()\n"
                "assert 'sqlglot' not in sys.modules, 'sqlglot eagerly imported'\n"
                "assert 'sarj_sql_lint' not in sys.modules, 'sarj_sql_lint eagerly imported'\n"
            ),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0


def test_lazy_project_rules_preserve_diagnostics_on_staged_file(tmp_path: Path) -> None:
    _write_project(
        tmp_path,
        {
            "app/__init__.py": "",
            "app/a.py": "from pydantic import BaseModel\n\nclass Record(BaseModel):\n    first: str\n    second: int\n",
            "app/b.py": "from pydantic import BaseModel\n\nclass Record(BaseModel):\n    first: str\n    second: int\n",
            "app/noise.py": "class Unrelated:\n    value: str = '—'\n",
        },
    )
    diags = analyze(["no-duplicate-record-class"], [tmp_path / "app/b.py"])
    assert len(diags) == 1
    assert diags[0].code == "SARJ793"
