from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint._fixes import apply_fixes
from sarj_python_lint.autofix import fix_source
from sarj_python_lint.rule_base import AutofixPolicy, Severity
from sarj_python_lint.rules.nominal_return_erasure import NoErasedNominalReturn


_RULE = NoErasedNominalReturn.id


_RECORDS = """\
from typing import NewType, override
from uuid import UUID

from pydantic import BaseModel

DockId = NewType("DockId", str)
BayId = NewType("BayId", int)
VisitId = NewType("VisitId", UUID)
CraneId = NewType("CraneId", str)


class Visit(BaseModel):
    id: VisitId
    dock_id: DockId
    crane_id: CraneId | None = None
    label: str


class Settings(BaseModel):
    north_dock_id: DockId
    south_dock_id: DockId
"""


def _check(body: str, path: str = "app/docks.py") -> list[str]:
    return [item.message for item in NoErasedNominalReturn().check(Path(path), _RECORDS + body)]


def test_documented_examples() -> None:
    assert verify_native_rule(NoErasedNominalReturn, analyze) == 3


@pytest.mark.parametrize(
    ("body", "count"),
    [
        pytest.param("def dock(visit: Visit) -> str:\n    return visit.dock_id\n", 1, id="field-str"),
        pytest.param("def visit_key(visit: Visit) -> UUID:\n    return visit.id\n", 1, id="uuid-carrier"),
        pytest.param("def bay(raw: int) -> int:\n    return BayId(raw)\n", 1, id="wrapped-then-erased"),
        pytest.param(
            "def dock(settings: Settings, north: bool) -> str:\n"
            "    if north:\n"
            "        return settings.north_dock_id\n"
            "    return settings.south_dock_id\n",
            2,
            id="every-branch-same-id",
        ),
        pytest.param(
            "def crane(visit: Visit) -> str | None:\n    return visit.crane_id\n", 1, id="optional-into-optional"
        ),
        pytest.param(
            "def crane(visit: Visit) -> str | None:\n"
            "    if visit.crane_id is not None:\n"
            "        return visit.crane_id\n"
            "    return None\n",
            1,
            id="bare-none-return",
        ),
        pytest.param(
            "class Berth(BaseModel):\n"
            "    visit: Visit\n\n"
            "    @property\n"
            "    def dock(self) -> str:\n"
            "        return self.visit.dock_id\n",
            1,
            id="property",
        ),
        pytest.param(
            "async def dock(dock_id: DockId) -> str:\n    current = dock_id\n    return current\n",
            1,
            id="local-of-param",
        ),
    ],
)
def test_reports_nominal_id_returned_as_carrier(body: str, count: int) -> None:
    messages = _check(body)
    assert len(messages) == count
    assert all("annotate the return" in message for message in messages)


@pytest.mark.parametrize(
    "body",
    [
        pytest.param("def dock(visit: Visit) -> DockId:\n    return visit.dock_id\n", id="already-nominal"),
        pytest.param("def dock(visit: Visit) -> str:\n    return str(visit.dock_id)\n", id="explicit-conversion"),
        pytest.param(
            "def dock(visit: Visit, north: bool) -> str:\n"
            "    if north:\n"
            "        return visit.dock_id\n"
            "    return visit.label\n",
            id="raw-branch",
        ),
        pytest.param(
            "def dock(visit: Visit, north: bool) -> str:\n"
            "    if north:\n"
            "        return visit.dock_id\n"
            "    return visit.crane_id or ''\n",
            id="unresolved-branch",
        ),
        pytest.param(
            "def dock(visit: Visit, north: bool) -> str | None:\n"
            "    if north:\n"
            "        return visit.dock_id\n"
            "    return visit.crane_id\n",
            id="two-id-types",
        ),
        pytest.param("def crane(visit: Visit) -> str:\n    return visit.crane_id or visit.label\n", id="fallback"),
        pytest.param("def crane(visit: Visit) -> str:\n    return visit.crane_id\n", id="unguarded-optional"),
        pytest.param("def dock(visit: Visit) -> object:\n    return visit.dock_id\n", id="not-a-carrier"),
        pytest.param("def dock(visit: Visit) -> int:\n    return visit.dock_id\n", id="other-carrier"),
        pytest.param(
            "def docks(visits: list[Visit]):\n    for visit in visits:\n        yield visit.dock_id\n",
            id="generator-unannotated",
        ),
        pytest.param(
            "def docks(visit: Visit) -> str:\n    yield visit.dock_id\n    return visit.dock_id\n",
            id="generator",
        ),
        pytest.param(
            "class Base:\n    def dock(self) -> str: ...\n\n\n"
            "class Berth(Base, BaseModel):\n"
            "    visit: Visit\n\n"
            "    @override\n"
            "    def dock(self) -> str:\n"
            "        return self.visit.dock_id\n",
            id="override",
        ),
    ],
)
def test_ignores_typed_converted_or_mixed_returns(body: str) -> None:
    assert _check(body) == []


def test_ignores_test_modules() -> None:
    assert _check("def dock(visit: Visit) -> str:\n    return visit.dock_id\n", "tests/test_docks.py") == []


def test_finding_names_the_function_and_type_as_an_error() -> None:
    [finding] = NoErasedNominalReturn().check(
        Path("app/docks.py"), _RECORDS + "def dock(visit: Visit) -> str:\n    return visit.dock_id\n"
    )
    assert finding.severity is Severity.ERROR
    assert "`dock` returns `DockId`" in finding.message


@pytest.fixture
def declaration_project(tmp_path: Path) -> Path:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "fixture"\n', encoding="utf-8")
    app = tmp_path / "app"
    app.mkdir()
    (app / "__init__.py").touch()
    declaration = 'from typing import NewType\n\nDockId = NewType("DockId", str)\n'
    for module in ("north", "south"):
        (app / f"{module}.py").write_text(declaration, encoding="utf-8")
    (app / "provider.py").write_text(
        "from app.north import DockId as North\n\nclass Record:\n    dock: North\n", encoding="utf-8"
    )
    return app / "access.py"


@pytest.mark.parametrize(
    ("parameters", "first", "second", "expected"),
    [
        pytest.param("first: North, second: South", "first", "second", [], id="different-annotations"),
        pytest.param("raw: str", "North(raw)", "South(raw)", [], id="different-constructors"),
        pytest.param("first: North, raw: str", "first", "North(raw)", [7, 8], id="same-origin"),
        pytest.param("record: Record, raw: str", "record.dock", "North(raw)", [7, 8], id="same-origin-field"),
    ],
)
def test_return_declaration_identity(
    declaration_project: Path, parameters: str, first: str, second: str, expected: list[int]
) -> None:
    target = declaration_project
    target.write_text(
        "from app.north import DockId as North\n"
        "from app.provider import Record\n"
        "from app.south import DockId as South\n\n"
        f"def carrier({parameters}, flag: bool) -> str:\n"
        f"    if flag:\n        return {first}\n"
        f"    return {second}\n",
        encoding="utf-8",
    )

    findings = analyze([NoErasedNominalReturn.id], [target])

    assert sorted(item.line for item in findings) == expected
    assert all(item.severity is Severity.ERROR for item in findings)


@pytest.mark.parametrize(
    ("annotation", "alternative", "expected"),
    [
        pytest.param("North", "second", [5], id="same-declaration"),
        pytest.param("North", "first if flag else " * 1100 + "second", [5], id="deep-same-declaration"),
        pytest.param("South", "first if flag else " * 1100 + "second", [], id="deep-different-declaration"),
        pytest.param("South", "second", [], id="different-declarations"),
        pytest.param("str", "second", [], id="raw"),
        pytest.param("North", "str(second)", [], id="conversion"),
        pytest.param("North | None", "second", [5], id="optional-alternative"),
        pytest.param("South | None", "second", [], id="optional-different-declaration"),
        pytest.param("North", "None", [5], id="none-alternative"),
        pytest.param("North", "None if second else second", [5], id="nested-none-alternative"),
        pytest.param("str | None", "second", [], id="optional-raw"),
    ],
)
def test_conditional_return(declaration_project: Path, annotation: str, alternative: str, expected: list[int]) -> None:
    target = declaration_project
    target.write_text(
        "from app.north import DockId as North\n"
        "from app.south import DockId as South\n\n"
        f"def carrier(first: North, second: {annotation}, flag: bool) -> str | None:\n"
        f"    return first if flag else {alternative}\n",
        encoding="utf-8",
    )

    findings = analyze([NoErasedNominalReturn.id], [target])

    assert [item.line for item in findings] == expected
    assert all(item.col == 12 and item.severity is Severity.ERROR for item in findings)


@pytest.mark.parametrize(
    "value",
    [
        pytest.param("first if flag else None", id="none-alternative"),
        pytest.param("first if flag else second", id="optional-alternative"),
        pytest.param("None if flag else None", id="only-none"),
    ],
)
def test_conditional_return_that_may_be_absent_needs_an_optional_annotation(
    declaration_project: Path, value: str
) -> None:
    target = declaration_project
    target.write_text(
        "from app.north import DockId as North\n\n"
        f"def carrier(first: North, second: North | None, flag: bool) -> str:\n    return {value}\n",
        encoding="utf-8",
    )

    assert analyze([NoErasedNominalReturn.id], [target]) == []


def test_documented_public_example_autofixes_to_good() -> None:
    documentation = NoErasedNominalReturn.documentation
    assert documentation is not None
    assert documentation.autofix is AutofixPolicy.SAFE
    example = documentation.examples["erased-carrier-return"]
    expected = example.fixed_files[example.focus_path]
    path = Path(example.focus_path)
    fixed = fix_source(path, example.focus_source, rule_ids=[_RULE])
    assert fixed == expected
    assert NoErasedNominalReturn().check(path, fixed) == []
    assert fix_source(path, fixed, rule_ids=[_RULE]) == fixed
    assert fix_source(path, example.focus_source, rule_ids=[]) == example.focus_source


@pytest.mark.parametrize(
    ("body", "expected_body"),
    [
        pytest.param(
            "def dock(visit: Visit) -> str:\n    return visit.dock_id\n",
            "def dock(visit: Visit) -> DockId:\n    return visit.dock_id\n",
            id="bare-str",
        ),
        pytest.param(
            "def bay(raw: int) -> int:\n    return BayId(raw)\n",
            "def bay(raw: int) -> BayId:\n    return BayId(raw)\n",
            id="bare-int",
        ),
        pytest.param(
            "def crane(visit: Visit, flag: bool) -> str | None:\n    return visit.crane_id if flag else None\n",
            "def crane(visit: Visit, flag: bool) -> CraneId | None:\n    return visit.crane_id if flag else None\n",
            id="optional-conditional",
        ),
        pytest.param(
            "def visit_key(visit: Visit) -> UUID:\n    return visit.id\n",
            "def visit_key(visit: Visit) -> VisitId:\n    return visit.id\n",
            id="uuid-retained-import",
        ),
        pytest.param(
            "import uuid\n_RAW_UUID = uuid.uuid4()\n\ndef visit_key(visit: Visit) -> uuid.UUID:\n    return visit.id\n",
            "import uuid\n_RAW_UUID = uuid.uuid4()\n\ndef visit_key(visit: Visit) -> VisitId:\n    return visit.id\n",
            id="qualified-uuid-retained-import",
        ),
        pytest.param(
            "def crane(visit: Visit) -> str | None:\n    return visit.crane_id\n",
            "def crane(visit: Visit) -> CraneId | None:\n    return visit.crane_id\n",
            id="optional-bitor",
        ),
        pytest.param(
            "def crane(visit: Visit) -> None | str:\n    return visit.crane_id\n",
            "def crane(visit: Visit) -> None | CraneId:\n    return visit.crane_id\n",
            id="optional-bitor-reversed",
        ),
        pytest.param(
            "from typing import Optional\n\ndef dock(visit: Visit) -> Optional[str]:\n    return visit.dock_id\n",
            "from typing import Optional\n\ndef dock(visit: Visit) -> Optional[DockId]:\n    return visit.dock_id\n",
            id="typing-optional",
        ),
        pytest.param(
            "from typing import Union\n\ndef crane(visit: Visit) -> Union[str, None]:\n    return visit.crane_id\n",
            "from typing import Union\n\ndef crane(visit: Visit) -> Union[CraneId, None]:\n    return visit.crane_id\n",
            id="typing-union",
        ),
        pytest.param(
            "async def dock(dock_id: DockId) -> str:\n    return dock_id\n",
            "async def dock(dock_id: DockId) -> DockId:\n    return dock_id\n",
            id="async-function",
        ),
        pytest.param(
            'def dock(visit: Visit, label: str = "café") -> str:\n    return visit.dock_id\n',
            'def dock(visit: Visit, label: str = "café") -> DockId:\n    return visit.dock_id\n',
            id="non-ascii-before-return-annotation",
        ),
        pytest.param(
            "def crane(visit: Visit) -> (\n    str\n    | None\n):\n    return visit.crane_id\n",
            "def crane(visit: Visit) -> (\n    CraneId\n    | None\n):\n    return visit.crane_id\n",
            id="multiline-return-annotation",
        ),
        pytest.param(
            "class PublicBerth:\n    @staticmethod\n    def dock(visit: Visit) -> str:\n        return visit.dock_id\n",
            "class PublicBerth:\n    @staticmethod\n    def dock(visit: Visit) -> DockId:\n        return visit.dock_id\n",
            id="staticmethod-on-public-class",
        ),
        pytest.param(
            "class PublicBerth(BaseModel):\n    visit: Visit\n\n    def _dock(self) -> str:\n        return self.visit.dock_id\n",
            "class PublicBerth(BaseModel):\n    visit: Visit\n\n    def _dock(self) -> DockId:\n        return self.visit.dock_id\n",
            id="private-method-on-public-class",
        ),
        pytest.param(
            "class _PrivateBerth(BaseModel):\n    visit: Visit\n\n    @property\n    def dock(self) -> str:\n        return self.visit.dock_id\n",
            "class _PrivateBerth(BaseModel):\n    visit: Visit\n\n    @property\n    def dock(self) -> DockId:\n        return self.visit.dock_id\n",
            id="property-on-private-class",
        ),
        pytest.param(
            "from typing import final\n\n@final\nclass FinalBerth:\n    @classmethod\n    def dock(cls, visit: Visit) -> str:\n        return visit.dock_id\n",
            "from typing import final\n\n@final\nclass FinalBerth:\n    @classmethod\n    def dock(cls, visit: Visit) -> DockId:\n        return visit.dock_id\n",
            id="classmethod-on-final-class",
        ),
        pytest.param(
            "from typing import final\n\n@final\nclass FinalBerth:\n    @final\n    def dock(self, visit: Visit) -> str:\n        return visit.dock_id\n",
            "from typing import final\n\n@final\nclass FinalBerth:\n    @final\n    def dock(self, visit: Visit) -> DockId:\n        return visit.dock_id\n",
            id="final-method-on-final-class",
        ),
    ],
)
def test_autofix_rewrites_safe_carrier_returns(body: str, expected_body: str) -> None:
    path = Path("app/docks.py")
    source = _RECORDS + body
    expected = _RECORDS + expected_body
    fixed = fix_source(path, source, rule_ids=[_RULE])
    assert fixed == expected
    assert NoErasedNominalReturn().check(path, fixed) == []
    assert fix_source(path, fixed, rule_ids=[_RULE]) == fixed


def test_autofix_deduplicates_multi_return_function() -> None:
    path = Path("app/docks.py")
    source = (
        _RECORDS
        + "def dock(settings: Settings, north: bool) -> str:\n"
        + "    if north:\n"
        + "        return settings.north_dock_id\n"
        + "    return settings.south_dock_id\n"
    )
    findings = NoErasedNominalReturn().check(path, source)
    assert len(findings) == 2
    assert len(findings[0].fixes) == 1
    assert findings[1].fixes == ()
    fixed = fix_source(path, source, rule_ids=[_RULE])
    assert "def dock(settings: Settings, north: bool) -> DockId:" in fixed
    assert NoErasedNominalReturn().check(path, fixed) == []


def test_autofix_bails_out_when_one_return_is_suppressed() -> None:
    path = Path("app/docks.py")
    source = (
        _RECORDS
        + "def dock(settings: Settings, north: bool) -> str:\n"
        + "    if north:\n"
        + "        return settings.north_dock_id  # sarj-noqa: SARJ790 -- intentional\n"
        + "    return settings.south_dock_id\n"
    )
    findings = NoErasedNominalReturn().check(path, source)
    assert len(findings) == 1
    assert findings[0].fixes == ()
    assert fix_source(path, source, rule_ids=[_RULE]) == source


def test_autofix_preserves_crlf_and_respects_full_suppression() -> None:
    path = Path("app/docks.py")
    crlf_source = (_RECORDS + "def dock(visit: Visit) -> str:\n    return visit.dock_id\n").replace("\n", "\r\n")
    fixed = fix_source(path, crlf_source, rule_ids=[_RULE])
    assert fixed == crlf_source.replace("-> str:\r\n", "-> DockId:\r\n")
    suppressed = _RECORDS + "def dock(visit: Visit) -> str:\n    return visit.dock_id  # sarj-noqa: SARJ790\n"
    assert fix_source(path, suppressed, rule_ids=[_RULE]) == suppressed
    assert fix_source(path, crlf_source, rule_ids=[]) == crlf_source


@pytest.mark.parametrize(
    "body",
    [
        pytest.param(
            "class PublicBerth(BaseModel):\n    visit: Visit\n\n    def dock(self) -> str:\n        return self.visit.dock_id\n",
            id="public-class-single-file",
        ),
        pytest.param(
            "class PublicBerth(BaseModel):\n    visit: Visit\n\n    def __str__(self) -> str:\n        return self.visit.dock_id\n",
            id="dunder-method-public-class",
        ),
        pytest.param(
            "class _Base(BaseModel):\n    visit: Visit\n\n    def dock(self) -> str:\n        return self.visit.dock_id\n\n\nclass _Child(_Base):\n    pass\n",
            id="locally-subclassed-private-class",
        ),
        pytest.param(
            "from typing import final\n\n@final\nclass Base(BaseModel):\n    visit: Visit\n\n    def dock(self) -> str:\n        return self.visit.dock_id\n\n\nclass Child(Base):\n    pass\n",
            id="locally-subclassed-final-class",
        ),
        pytest.param(
            "class _Base(BaseModel):\n    visit: Visit\n\n    def dock(self) -> str:\n        return self.visit.dock_id\n\n\n_Dynamic = type('_Dynamic', (_Base,), {})\n",
            id="dynamic-type-subclass",
        ),
        pytest.param(
            "from typing import Protocol\n\nclass _Proto(Protocol):\n    visit: Visit\n\n    def dock(self) -> str:\n        return self.visit.dock_id\n",
            id="protocol-class",
        ),
        pytest.param(
            "def outer(visit: Visit) -> str:\n    def inner(item: Visit) -> str:\n        return item.dock_id\n    return str(inner(visit))\n",
            id="nested-function",
        ),
        pytest.param(
            "def route(fn):\n    return fn\n\n@route\ndef dock(visit: Visit) -> str:\n    return visit.dock_id\n",
            id="custom-decorator",
        ),
        pytest.param(
            "from functools import singledispatch\n\n@singledispatch\ndef dock(visit: Visit) -> str:\n    return visit.dock_id\n",
            id="singledispatch-decorator",
        ),
        pytest.param(
            "def property(fn):\n    return fn\n\nclass _Berth:\n    @property\n    def dock(self, visit: Visit) -> str:\n        return visit.dock_id\n",
            id="shadowed-builtin-decorator",
        ),
        pytest.param(
            "def dock(visit: Visit, DockId: int = 0) -> str:\n    _ = DockId\n    return visit.dock_id\n",
            id="parameter-shadowed-nominal",
        ),
        pytest.param(
            "def dock(visit: Visit) -> str:\n    DockId = 1\n    _ = DockId\n    return visit.dock_id\n",
            id="local-shadowed-nominal",
        ),
        pytest.param(
            "class _Berth(BaseModel):\n    DockId: int = 1\n    visit: Visit\n\n    def dock(self) -> str:\n        return self.visit.dock_id\n",
            id="class-scope-shadowed-nominal",
        ),
        pytest.param(
            "def dock[DockId](visit: Visit) -> str:\n    return visit.dock_id\n",
            id="pep695-function-type-param-shadowed-nominal",
        ),
        pytest.param(
            "class _Berth[DockId](BaseModel):\n    visit: Visit\n\n    def dock(self) -> str:\n        return self.visit.dock_id\n",
            id="pep695-class-type-param-shadowed-nominal",
        ),
        pytest.param(
            "def crane(visit: Visit) -> (\n    str  # keep carrier comment\n    | None\n):\n    return visit.crane_id\n",
            id="comment-inside-return-annotation",
        ),
        pytest.param(
            "def dock(visit: Visit) -> 'str':\n    return visit.dock_id\n",
            id="stringized-return-annotation",
        ),
        pytest.param(
            "from typing import Annotated\n\ndef dock(visit: Visit) -> Annotated[str, 'meta']:\n    return visit.dock_id\n",
            id="annotated-wrapper",
        ),
        pytest.param(
            "type Text = str\n\ndef dock(visit: Visit) -> Text:\n    return visit.dock_id\n",
            id="type-alias-return-annotation",
        ),
        pytest.param(
            "def dock(visit: Visit) -> str:\n    _ = dock.__annotations__\n    return visit.dock_id\n",
            id="dunder-annotations-attribute",
        ),
        pytest.param(
            "def dock(visit: Visit) -> str:\n    _ = getattr(dock, '__annotations__')\n    return visit.dock_id\n",
            id="dunder-annotations-getattr",
        ),
        pytest.param(
            "from typing import get_type_hints\n\ndef dock(visit: Visit) -> str:\n    _ = get_type_hints(dock)\n    return visit.dock_id\n",
            id="get-type-hints-reference",
        ),
        pytest.param(
            "from inspect import get_annotations\n\ndef dock(visit: Visit) -> str:\n    _ = get_annotations(dock)\n    return visit.dock_id\n",
            id="get-annotations-reference",
        ),
        pytest.param(
            "import inspect\n\ndef dock(visit: Visit) -> str:\n    _ = inspect.signature(dock)\n    return visit.dock_id\n",
            id="inspect-signature-reference",
        ),
    ],
)
def test_autofix_bails_out_while_keeping_diagnostic(body: str) -> None:
    path = Path("app/docks.py")
    source = _RECORDS + body
    findings = NoErasedNominalReturn().check(path, source)
    assert findings
    assert all(finding.fixes == () for finding in findings)
    assert fix_source(path, source, rule_ids=[_RULE]) == source


def test_autofix_cross_module_runtime_and_type_checking_imports(declaration_project: Path) -> None:
    runtime_source = "from app.north import DockId\n\ndef dock(dock_id: DockId) -> str:\n    return dock_id\n"
    declaration_project.write_text(runtime_source, encoding="utf-8")
    assert fix_source(declaration_project, runtime_source, rule_ids=[_RULE]) == runtime_source.replace(
        "-> str:", "-> DockId:"
    )
    tc_source = (
        "from __future__ import annotations\nfrom typing import TYPE_CHECKING\nfrom app.provider import Record\n\n"
        "if TYPE_CHECKING:\n    from app.north import DockId\n\n"
        "def dock(record: Record) -> str:\n    return record.dock\n"
    )
    declaration_project.write_text(tc_source, encoding="utf-8")
    [finding] = analyze([_RULE], [declaration_project])
    assert apply_fixes(tc_source, finding.fixes) == tc_source.replace("-> str:", "-> DockId:")


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            "from app.provider import Record\n\ndef dock(record: Record) -> str:\n    return record.dock\n",
            id="unbound-newtype",
        ),
        pytest.param(
            "from app.north import DockId as North\nfrom app.provider import Record\n\n"
            "def dock(record: Record) -> str:\n    return record.dock\n",
            id="aliased-newtype",
        ),
        pytest.param(
            "from app.south import DockId\nfrom app.provider import Record\n\n"
            "def dock(record: Record) -> str:\n    _ = DockId\n    return record.dock\n",
            id="different-declaration-same-name",
        ),
        pytest.param(
            "from typing import TYPE_CHECKING\nfrom app.provider import Record\n\n"
            "if TYPE_CHECKING:\n    from app.north import DockId\n\n"
            "def dock(record: Record) -> str:\n    return record.dock\n",
            id="type-checking-without-future-annotations",
        ),
        pytest.param(
            "from app.provider import Record\n\ndef dock(record: Record) -> str:\n    return record.dock\n\n"
            "from app.north import DockId\n",
            id="late-import-without-future-annotations",
        ),
    ],
)
def test_autofix_bails_out_on_cross_module_binding_hazards(declaration_project: Path, source: str) -> None:
    declaration_project.write_text(source, encoding="utf-8")
    findings = analyze([_RULE], [declaration_project])
    assert findings
    assert all(finding.fixes == () for finding in findings)
    assert fix_source(declaration_project, source, rule_ids=[_RULE]) == source


@pytest.mark.parametrize(
    ("name", "source"),
    [
        pytest.param(
            "single.py",
            "from uuid import UUID\nfrom app.ids import VisitId\n\ndef key(visit_id: VisitId) -> UUID:\n    return visit_id\n",
            id="from-uuid-import",
        ),
        pytest.param(
            "qualified.py",
            "import uuid\nfrom app.ids import VisitId\n\ndef key(visit_id: VisitId) -> uuid.UUID:\n    return visit_id\n",
            id="import-uuid-module",
        ),
    ],
)
def test_autofix_bails_out_when_uuid_import_would_become_unused(tmp_path: Path, name: str, source: str) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "fixture"\n', encoding="utf-8")
    app = tmp_path / "app"
    app.mkdir()
    (app / "__init__.py").touch()
    (app / "ids.py").write_text(
        'from typing import NewType\nfrom uuid import UUID\n\nVisitId = NewType("VisitId", UUID)\n',
        encoding="utf-8",
    )
    target = app / name
    target.write_text(source, encoding="utf-8")
    findings = analyze([_RULE], [target])
    assert len(findings) == 1
    assert findings[0].fixes == ()
    assert fix_source(target, source, rule_ids=[_RULE]) == source


def test_project_analysis_fixes_non_subclassed_public_class_and_skips_subclassed(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "fixture"\nversion = "0.1.0"\n', encoding="utf-8")
    app = tmp_path / "app"
    app.mkdir()
    (app / "__init__.py").write_text("", encoding="utf-8")
    base_source = (
        'from typing import NewType\n\nDockId = NewType("DockId", str)\n\n\n'
        "class Subclassed:\n    def dock(self, dock_id: DockId) -> str:\n        return dock_id\n\n\n"
        "class Leaf:\n    def dock(self, dock_id: DockId) -> str:\n        return dock_id\n"
    )
    base_path = app / "base.py"
    child_path = app / "child.py"
    base_path.write_text(base_source, encoding="utf-8")
    child_path.write_text("from app.base import Subclassed\n\n\nclass Child(Subclassed):\n    pass\n", encoding="utf-8")
    findings = analyze([_RULE], [base_path, child_path])
    assert len(findings) == 2
    assert findings[0].fixes == ()
    assert len(findings[1].fixes) == 1
    assert "class Leaf:\n    def dock(self, dock_id: DockId) -> DockId:" in apply_fixes(base_source, findings[1].fixes)
