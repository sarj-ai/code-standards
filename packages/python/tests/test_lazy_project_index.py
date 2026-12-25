from __future__ import annotations

import ast
from pathlib import Path
import subprocess
import sys

import pytest

from sarj_python_lint import rules
from sarj_python_lint.__main__ import analyze
from sarj_python_lint._analysis_session import AnalysisSession
from sarj_python_lint._file_context import PythonFileContext
from sarj_python_lint.rules._exception_classes import exception_class_facts
from sarj_python_lint.rules._paths import is_generated_source
from sarj_python_lint.rules._project_index import ProjectIndexSet, SymbolRef
from sarj_python_lint.rules.no_correlated_conditional_arguments import NoCorrelatedConditionalArguments
from sarj_python_lint.rules.no_duplicate_record_class import NoDuplicateRecordClass
from sarj_python_lint.rules.no_empty_string_absence_default import NoEmptyStringAbsenceDefault
from sarj_python_lint.rules.validator_returns_witness import ValidatorReturnsWitness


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


@pytest.mark.parametrize(
    ("source", "generated"),
    [
        pytest.param("# Code generated by protoc. DO NOT EDIT.\nx = 1\n", True, id="protoc-header"),
        pytest.param('"""Auto-generated file."""\nx = 1\n', True, id="docstring-header"),
        pytest.param("# Do not edit.\nx = 1\n", True, id="do-not-edit"),
        pytest.param("from __future__ import annotations\n# generated by tool\n", False, id="after-code"),
        pytest.param("# Generated by Claude\nx = 1\n", False, id="authoring-credit"),
        pytest.param('"""Regular module docstring."""\nx = 1\n', False, id="regular-docstring"),
    ],
)
def test_is_generated_source_prefilter_preserves_header_detection(source: str, *, generated: bool) -> None:
    assert is_generated_source(source) is generated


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


def test_project_index_build_loads_unrelated_sources_lazily(tmp_path: Path) -> None:
    _write_project(
        tmp_path,
        {
            "app/__init__.py": "",
            "app/focus.py": "import os\ndef run(x: int) -> int:\n    return x + len(os.sep)\n",
            "app/unrelated.py": "class Unrelated:\n    value: int = 1\n",
            "tests/test_unrelated.py": "def test_ok() -> None:\n    assert True\n",
        },
    )
    focus = tmp_path / "app/focus.py"
    project = ProjectIndexSet.build([focus], {focus: focus.read_text(encoding="utf-8")})

    focus_unit = project.unit(focus)
    unrelated_unit = project.unit(tmp_path / "app/unrelated.py")
    test_unit = project.unit(tmp_path / "tests/test_unrelated.py")
    assert focus_unit is not None
    assert focus_unit.loaded_source_if_present() is not None
    assert unrelated_unit is not None
    assert unrelated_unit.loaded_source_if_present() is None
    assert test_unit is not None
    assert test_unit.loaded_source_if_present() is None

    restored = ProjectIndexSet.from_source_snapshot(project.source_snapshot())
    restored_unrelated = restored.unit(tmp_path / "app/unrelated.py")
    assert restored_unrelated is not None
    assert restored_unrelated.loaded_source_if_present() is None
    assert "class Unrelated" in restored_unrelated.source


def test_a_staged_file_sees_callers_in_a_repository_over_50_mb(tmp_path: Path) -> None:
    _write_project(
        tmp_path,
        {
            "app/greeting.py": "def _greet(name, tone='kind'):\n    return name, tone\n\n\n_greet('Sara', 'dry')\n",
            "tests/test_greeting.py": "from app.greeting import _greet\n\n_greet('Omar')\n",
        },
    )
    filler = tmp_path / "filler"
    filler.mkdir()
    for index in range(100):
        with (filler / f"part_{index}.py").open("wb") as sparse:
            sparse.truncate(500_000)
    assert analyze(["no-unused-private-default"], [tmp_path / "app/greeting.py"]) == []


def test_scoped_subclass_and_consumer_queries_skip_unrelated_units(tmp_path: Path) -> None:
    files: dict[str, str] = {
        "app/__init__.py": "",
        "app/base.py": "class BaseService:\n    pass\n\nclass LeafService:\n    pass\n",
        "app/alias.py": "from app.base import BaseService as AliasedBase\n",
        "app/sub.py": "from app.alias import AliasedBase\nclass ChildService(AliasedBase):\n    pass\n",
        "app/consumer.py": "from app.base import LeafService\nclass Handler:\n    def __init__(self, svc: LeafService) -> None:\n        self.svc = svc\n",
    }
    for idx in range(40):
        files[f"app/noise_{idx:02d}.py"] = (
            f"class Noise{idx:02d}:\n    def __init__(self, x: int) -> None:\n        self.x = x\n"
        )
    _write_project(tmp_path, files)
    base_path = tmp_path / "app/base.py"
    project = ProjectIndexSet.build([base_path], {base_path: base_path.read_text(encoding="utf-8")})
    base_unit = project.unit(base_path)
    assert base_unit is not None

    assert project.may_be_subclassed(base_unit, "BaseService") is True
    assert project.may_be_subclassed(base_unit, "LeafService") is False
    consumers = project.typed_class_consumers(base_unit, "LeafService")
    assert consumers == frozenset({((tmp_path / "app/consumer.py").resolve(), "Handler")})

    noise_unit = project.unit(tmp_path / "app/noise_00.py")
    assert noise_unit is not None
    assert noise_unit.parsed_tree_if_loaded() is None
    assert noise_unit.loaded_source_if_present() is None


def test_lazy_nominal_project_facts_skips_unimported_distribution_files(tmp_path: Path) -> None:
    _write_project(
        tmp_path,
        {
            "app/__init__.py": "",
            "app/ids.py": "from typing import NewType\nUserId = NewType('UserId', str)\n",
            "app/focus.py": "def greet(name: str) -> str:\n    return name.upper()\n",
            "app/unrelated.py": "VALUE = 42\n",
        },
    )
    focus = tmp_path / "app/focus.py"
    source = focus.read_text(encoding="utf-8")
    session = AnalysisSession()
    session.project = ProjectIndexSet.build([focus], {focus: source})
    scope = session.nominal_project.scope(focus, session.first_party, project=session.project)

    unrelated_entry = next(src for _, src, _ in scope.iter_entries() if src.path.name == "unrelated.py")
    assert unrelated_entry.loaded_text_if_present() is None
    assert scope.get("app.ids") is not None
    assert unrelated_entry.loaded_text_if_present() is None


def test_scoped_constructor_operations_skips_unrelated_units(tmp_path: Path) -> None:
    files: dict[str, str] = {
        "app/__init__.py": "",
        "app/client.py": "class BillingClient:\n    def charge(self) -> None:\n        pass\n",
        "app/caller.py": ("from app.client import BillingClient\n\ndef run() -> None:\n    BillingClient().charge()\n"),
    }
    for idx in range(40):
        files[f"app/noise_{idx:02d}.py"] = f"def helper_{idx:02d}(value: int) -> int:\n    return value + 1\n"
    _write_project(tmp_path, files)
    client_path = tmp_path / "app/client.py"
    project = ProjectIndexSet.build([client_path], {client_path: client_path.read_text(encoding="utf-8")})
    client_unit = project.unit(client_path)
    assert client_unit is not None

    ops = project.constructor_operations(client_unit, "BillingClient")
    assert ops == frozenset({((tmp_path / "app/caller.py").resolve(), "charge")})
    noise_unit = project.unit(tmp_path / "app/noise_00.py")
    assert noise_unit is not None
    assert noise_unit.parsed_tree_if_loaded() is None
    assert noise_unit.loaded_source_if_present() is None


def test_indexed_scoped_nominal_escape_tracks_module_aliases_and_skips_mentions(tmp_path: Path) -> None:
    files: dict[str, str] = {
        "app/__init__.py": "",
        "app/target.py": "class StableContract:\n    pass\n\nclass EscapedContract:\n    pass\n",
        "app/reexport.py": "import app.target as target_alias\n",
        "app/escaper.py": "from app.reexport import target_alias\nEXPOSED = target_alias.EscapedContract\n",
        "app/typed_user.py": (
            "from app.target import StableContract\n"
            "def build(item: StableContract) -> StableContract:\n"
            "    return StableContract()\n"
        ),
        "tests/test_mention_only.py": (
            "def test_stable_contract_name() -> None:\n    label = 'StableContract'\n    assert label\n"
        ),
    }
    for idx in range(40):
        files[f"app/noise_{idx:02d}.py"] = f"VALUE_{idx:02d} = {idx}\n"
    _write_project(tmp_path, files)
    target_path = tmp_path / "app/target.py"
    project = ProjectIndexSet.build([target_path], {target_path: target_path.read_text(encoding="utf-8")})

    assert project.nominal_membership_is_dynamic(SymbolRef("app.target", "StableContract")) is False
    assert project.nominal_membership_is_dynamic(SymbolRef("app.target", "EscapedContract")) is True

    mention_test = project.unit(tmp_path / "tests/test_mention_only.py")
    assert mention_test is not None
    assert mention_test.parsed_tree_if_loaded() is None
    assert mention_test.loaded_source_if_present() is None


def test_autofix_and_sql_rules_defer_sqlglot_without_sql_candidates(tmp_path: Path) -> None:
    _write_project(
        tmp_path,
        {
            "app/__init__.py": "",
            "app/store.py": (
                "import psycopg\n\n"
                "class ItemStore:\n"
                "    def load(self, cur: psycopg.Cursor, item_id: str) -> None:\n"
                '        cur.execute("SELECT COALESCE(count, 0) FROM item WHERE id = %s", (item_id,))\n'
                "    def touch(self, cur: psycopg.Cursor, item_id: str) -> None:\n"
                '        cur.execute("UPDATE item SET touched = true WHERE id = %s", (item_id,))\n'
            ),
        },
    )
    store_path = tmp_path / "app/store.py"
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import sys\n"
                "from pathlib import Path\n"
                "import sarj_python_lint._autofix\n"
                "from sarj_python_lint.__main__ import analyze\n"
                "diags = analyze(['no-sql-absence-sentinel', 'prefer-named-state-transition'], [Path(sys.argv[1])])\n"
                "assert diags == [], diags\n"
                "assert 'sqlglot' not in sys.modules, 'sqlglot eagerly imported'\n"
            ),
            str(store_path),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0


def test_duplicate_record_class_keeps_unrelated_units_unloaded(tmp_path: Path) -> None:
    _write_project(
        tmp_path,
        {
            "app/__init__.py": "",
            "app/a.py": "from pydantic import BaseModel\n\nclass Payload(BaseModel):\n    first: str\n    second: int\n",
            "app/b.py": "from pydantic import BaseModel\n\nclass Payload(BaseModel):\n    first: str\n    second: int\n",
            "app/unrelated.py": "class CompletelyDifferent:\n    value: int = 1\n",
            "tests/test_unrelated.py": "class Payload:\n    pass\n",
        },
    )
    focus = tmp_path / "app/b.py"
    source = focus.read_text(encoding="utf-8")
    project = ProjectIndexSet.build([focus], {focus: source})
    session = AnalysisSession()
    session.project = project
    rule = NoDuplicateRecordClass()
    rule.prepare(project)
    rule.prepare_session(session)
    diags = rule.check_context(PythonFileContext(focus, source, session))
    assert [d.code for d in diags] == ["SARJ793"]
    assert (unrelated := project.unit(tmp_path / "app/unrelated.py")) is not None
    assert unrelated.loaded_source_if_present() is None
    assert (test_unit := project.unit(tmp_path / "tests/test_unrelated.py")) is not None
    assert test_unit.loaded_source_if_present() is None


def test_scoped_runtime_type_providers_opaque_skips_unrelated_units(tmp_path: Path) -> None:
    base_files: dict[str, str] = {
        "app/__init__.py": "",
        "app/models.py": (
            "from typing import Sequence\n\n"
            "class Item:\n"
            "    pass\n\n"
            "def count(items: Sequence[Item]) -> int:\n"
            "    return len(items)\n"
        ),
        "app/typing_only_any.py": "from typing import TYPE_CHECKING, Any\nVALUE: Any = 1\n",
        "app/unrelated.py": "VALUE = 42\n",
        "tests/test_unrelated.py": "def test_ok() -> None:\n    assert True\n",
    }
    for idx in range(40):
        base_files[f"app/noise_{idx:02d}.py"] = f"VALUE_{idx:02d} = {idx}\n"
    _write_project(tmp_path, base_files)
    models = tmp_path / "app/models.py"
    project = ProjectIndexSet.build([models], {models: models.read_text(encoding="utf-8")})
    assert project.nominal_membership_is_dynamic(SymbolRef("app.models", "Item")) is False
    for rel in ("app/typing_only_any.py", "app/unrelated.py", "tests/test_unrelated.py"):
        unit = project.unit(tmp_path / rel)
        assert unit is not None
        assert unit.parsed_tree_if_loaded() is None

    opaque_files: dict[str, str] = {
        "app/__init__.py": "",
        "app/models.py": (
            "from typing import Sequence\n\n"
            "class Item:\n"
            "    pass\n\n"
            "def count(items: Sequence[Item]) -> int:\n"
            "    return len(items)\n"
        ),
        "app/sdk.py": "from typing import Optional\nX: Optional[int] = None\n",
        "app/reexport.py": "from app.sdk import *\n",
        "app/unrelated.py": "VALUE = 1\n",
        "tests/test_noise.py": "def test_noise() -> None:\n    assert True\n",
    }
    for idx in range(40):
        opaque_files[f"app/noise_{idx:02d}.py"] = f"VALUE_{idx:02d} = {idx}\n"
    opaque_root = tmp_path / "opaque_repo"
    opaque_root.mkdir()
    _write_project(opaque_root, opaque_files)
    opaque_models = opaque_root / "app/models.py"
    opaque_project = ProjectIndexSet.build([opaque_models], {opaque_models: opaque_models.read_text(encoding="utf-8")})
    assert opaque_project.nominal_membership_is_dynamic(SymbolRef("app.models", "Item")) is True
    for rel in ("app/unrelated.py", "tests/test_noise.py"):
        unit = opaque_project.unit(opaque_root / rel)
        assert unit is not None
        assert unit.parsed_tree_if_loaded() is None


def test_validator_returns_witness_skips_stdlib_leaf_and_local_non_validator_methods(tmp_path: Path) -> None:
    _write_project(
        tmp_path,
        {
            "app/__init__.py": "",
            "app/focus.py": (
                "import logging\n\n"
                "class Service:\n"
                "    def _record(self, value: str) -> None:\n"
                "        self.last = value\n\n"
                "    def run(self, item: str) -> str:\n"
                "        logging.getLogger('a').setLevel(logging.DEBUG)\n"
                "        logging.getLogger('b').setLevel(logging.DEBUG)\n"
                "        self._record(item)\n"
                "        return item\n"
            ),
            "app/unrelated.py": (
                "class FakeValidator:\n"
                "    def setLevel(self, raw: int) -> bool:\n"
                "        if raw < 0:\n"
                "            raise ValueError(raw)\n"
                "        return True\n"
            ),
        },
    )
    focus = tmp_path / "app/focus.py"
    source = focus.read_text(encoding="utf-8")
    project = ProjectIndexSet.build([focus], {focus: source})
    session = AnalysisSession()
    session.project = project
    rule = ValidatorReturnsWitness()
    rule.prepare(project)
    rule.prepare_session(session)
    assert rule.check_context(PythonFileContext(focus, source, session)) == []
    unrelated = project.unit(tmp_path / "app/unrelated.py")
    assert unrelated is not None
    assert unrelated.loaded_source_if_present() is None
    assert unrelated.parsed_tree_if_loaded() is None


def test_scoped_empty_string_absence_and_correlated_args_skip_tests_and_unrelated(tmp_path: Path) -> None:
    _write_project(
        tmp_path,
        {
            "app/__init__.py": "",
            "app/config.py": ('from pydantic import BaseModel\n\nclass Creds(BaseModel):\n    api_token: str = ""\n'),
            "app/reader.py": (
                "from app.config import Creds\n\ndef ready(creds: Creds) -> bool:\n    return bool(creds.api_token)\n"
            ),
            "app/callee.py": (
                "def send(*, reason: str | None = None, notify: bool = True) -> None:\n    _ = (reason, notify)\n"
            ),
            "app/caller.py": (
                "from app.callee import send\n\n"
                "def dispatch(flag: bool, reason: str, notify: bool) -> None:\n"
                "    send(reason=reason if flag else None, notify=notify if flag else True)\n"
            ),
            "app/other_caller.py": (
                "from app.callee import send\n\ndef partial_call(reason: str) -> None:\n    send(reason=reason)\n"
            ),
            "app/unrelated.py": "VALUE = 123\n",
            "tests/test_unrelated.py": "def test_ok() -> None:\n    assert True\n",
        },
    )
    config = tmp_path / "app/config.py"
    cfg_src = config.read_text(encoding="utf-8")
    project1 = ProjectIndexSet.build([config], {config: cfg_src})
    session1 = AnalysisSession()
    session1.project = project1
    rule1 = NoEmptyStringAbsenceDefault()
    rule1.prepare(project1)
    rule1.prepare_session(session1)
    diags1 = rule1.check_context(PythonFileContext(config, cfg_src, session1))
    assert [d.code for d in diags1] == ["SARJ785"]
    for rel in ("app/unrelated.py", "tests/test_unrelated.py"):
        unit = project1.unit(tmp_path / rel)
        assert unit is not None
        assert unit.parsed_tree_if_loaded() is None

    caller = tmp_path / "app/caller.py"
    caller_src = caller.read_text(encoding="utf-8")
    project2 = ProjectIndexSet.build([caller], {caller: caller_src})
    session2 = AnalysisSession()
    session2.project = project2
    rule2 = NoCorrelatedConditionalArguments()
    rule2.prepare(project2)
    rule2.prepare_session(session2)
    assert rule2.check_context(PythonFileContext(caller, caller_src, session2)) == []
    for rel in ("app/unrelated.py", "tests/test_unrelated.py"):
        unit = project2.unit(tmp_path / rel)
        assert unit is not None
        assert unit.parsed_tree_if_loaded() is None


@pytest.mark.parametrize(
    ("use", "escapes"),
    [
        ("def use(item: Target) -> Target: ...", False),
        ("def use(item: list[dict[str, Target]]) -> None: ...", False),
        ("class Child(Target): ...", False),
        ("VALUE = Target()", False),
        ("VALUE = Target", True),
        ("def use(item: Target = Target) -> None: ...", True),
        ("def use(item: Target) -> None:\n    print(Target)", True),
        ("class Child(Target):\n    KIND = Target", True),
        ("def use(item: list[lambda: Target]) -> None: ...", True),
        ("def use(item: registry[list[Target]]) -> None: ...", True),
        ("def use(item: list[registry[Target]]) -> None: ...", True),
    ],
)
def test_a_class_escapes_only_when_it_is_used_as_a_value(tmp_path: Path, use: str, *, escapes: bool) -> None:
    files = {
        "app/__init__.py": "",
        "app/registry.py": "registry = {}\n",
        "app/target.py": "class Target: ...\n",
        "app/use.py": f"from app.registry import registry\nfrom app.target import Target\n{use}\n",
    }
    _write_project(tmp_path, files)
    project = ProjectIndexSet.build([], {tmp_path / name: source for name, source in files.items()})

    assert project.nominal_membership_is_dynamic(SymbolRef("app.target", "Target")) is escapes


def test_rules_walk_trees_through_the_shared_index() -> None:
    raw = ("ast.walk", "ast.iter_child_nodes")
    sources = {path.name: path.read_text(encoding="utf-8") for path in Path(rules.__file__).parent.glob("*.py")}

    assert [
        f"{name}:{node.lineno}"
        for name, source in sources.items()
        if any(call in source for call in raw)
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Attribute) and ast.unparse(node) in raw
    ] == []
