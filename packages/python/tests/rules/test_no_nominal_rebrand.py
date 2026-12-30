from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.autofix import fix_source
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_nominal_rebrand import NoNominalRebrand


if TYPE_CHECKING:
    from sarj_python_lint.rule_base import RuleExample


_DECLARATIONS = 'from typing import NewType\nUserId = NewType("UserId", str)\nOrgId = NewType("OrgId", str)\n'
_REBRAND = "def rebrand(organization: OrgId) -> UserId:\n    return UserId(organization)\n"


def test_source_proven_rebrands(subtests: pytest.Subtests) -> None:
    for declarations, source, expected in [
        (_DECLARATIONS, _REBRAND, 1),
        (_DECLARATIONS.replace("from typing", "from typing_extensions"), _REBRAND, 1),
        (
            _DECLARATIONS.replace("import NewType", "import NewType as Brand").replace("= NewType(", "= Brand("),
            _REBRAND,
            1,
        ),
        (_DECLARATIONS, 'def rebrand():\n    organization: OrgId = OrgId("org")\n    return UserId(organization)\n', 1),
        (
            _DECLARATIONS,
            "class Record:\n    organization: OrgId\n\ndef rebrand(record: Record):\n    return UserId(record.organization)\n",
            1,
        ),
        (
            _DECLARATIONS,
            "class Record:\n    organization: OrgId\n\n    def rebrand(self):\n        return UserId(self.organization)\n",
            1,
        ),
        (
            _DECLARATIONS,
            "class Record:\n    organization: OrgId\n\n    @property\n    def rebrand(self) -> UserId:\n        return UserId(self.organization)\n",
            1,
        ),
        (
            _DECLARATIONS,
            "from typing import override\nclass Record:\n    organization: OrgId\n\n    @override\n    def rebrand(self) -> UserId:\n        return UserId(self.organization)\n",
            1,
        ),
        (
            _DECLARATIONS,
            "class Record:\n    organization: OrgId\n\ndef rebrand(record: Record | None):\n    return UserId(record.organization) if record else None\n",
            1,
        ),
        ("class Carrier: pass\n" + _DECLARATIONS.replace(", str)", ", Carrier)"), _REBRAND, 1),
        (_DECLARATIONS, _REBRAND.replace("OrgId)", "str)"), 0),
        (_DECLARATIONS, _REBRAND.replace("(organization: OrgId)", "(*organization: OrgId)"), 0),
        (_DECLARATIONS, _REBRAND.replace("(organization: OrgId)", "(**organization: OrgId)"), 0),
        (_DECLARATIONS, _REBRAND.replace("OrgId)", "UserId)"), 1),
        (_DECLARATIONS.replace('OrgId", str', 'OrgId", bytes'), _REBRAND, 0),
        (_DECLARATIONS, _REBRAND + "UserId = alternate\n", 0),
        (_DECLARATIONS, _REBRAND.replace("    return", "    UserId = alternate\n    return"), 0),
        (_DECLARATIONS, _REBRAND.replace("    return", '    organization = "validated"\n    return'), 0),
        (_DECLARATIONS.replace('UserId = NewType("UserId", str)', "class UserId(str): pass"), _REBRAND, 0),
        (_DECLARATIONS.replace("from typing", "from unavailable"), _REBRAND, 0),
        (
            _DECLARATIONS,
            _REBRAND.replace(
                "UserId(organization)",
                "UserId(organization)  # sarj-noqa: " + NoNominalRebrand.code + " -- explicit fixture",
            ),
            0,
        ),
        ("# @generated\n" + _DECLARATIONS, _REBRAND, 0),
        (_DECLARATIONS, "def invalid(", 0),
    ]:
        with subtests.test(declarations=declarations, source=source, expected=expected):
            findings = NoNominalRebrand().check(Path("app/work.py"), declarations + source)
            assert len(findings) == expected
            assert all(
                finding.code == NoNominalRebrand.code and finding.severity is Severity.ERROR for finding in findings
            )


@pytest.mark.parametrize(
    ("imports", "annotation", "constructor", "expected"),
    [
        ("from app.ids import OrgId as Organization, UserId", "Organization", "UserId", 1),
        ("from app.ids import OrgId as Organization, UserId as User", "Organization", "User", 1),
        ("import app.ids as ids", "ids.OrgId", "ids.UserId", 1),
        ("from .ids import OrgId, UserId", "OrgId", "UserId", 1),
        ("try:\n    load_ids()\nexcept ImportError:\n    from .ids import OrgId, UserId", "OrgId", "UserId", 1),
        ("from app.ids import OrgId\nfrom elsewhere import UserId", "OrgId", "UserId", 0),
        ("from app.ids import UserId as Origin, UserId as Target", "Origin", "Target", 1),
    ],
)
def test_first_party_nominal_identity(
    tmp_path: Path, imports: str, annotation: str, constructor: str, expected: int
) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "fixture"\n', encoding="utf-8")
    package = tmp_path / "src" / "app"
    package.mkdir(parents=True)
    (package / "__init__.py").touch()
    (package / "ids.py").write_text(_DECLARATIONS, encoding="utf-8")
    target = package / "consumer.py"
    target.write_text(
        f"{imports}\ndef rebrand(organization: {annotation}):\n    return {constructor}(organization)\n",
        encoding="utf-8",
    )
    findings = analyze([NoNominalRebrand.id], [target])
    assert [(finding.code, finding.line) for finding in findings] == [
        (NoNominalRebrand.code, len(imports.splitlines()) + 2)
    ] * expected


def test_first_party_module_at_distribution_root(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "fixture"\n', encoding="utf-8")
    (tmp_path / "ids.py").write_text(_DECLARATIONS, encoding="utf-8")
    consumer = tmp_path / "consumer.py"
    consumer.write_text("from ids import OrgId, UserId\n" + _REBRAND, encoding="utf-8")
    assert [finding.code for finding in analyze([NoNominalRebrand.id], [consumer])] == [NoNominalRebrand.code]


def test_ordinary_module_can_make_a_nominal_provider_ambiguous(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "fixture"\n', encoding="utf-8")
    (tmp_path / "ids.py").write_text(_DECLARATIONS, encoding="utf-8")
    (tmp_path / "ids").mkdir()
    (tmp_path / "ids" / "__init__.py").write_text('version = "1"\n', encoding="utf-8")
    consumer = tmp_path / "consumer.py"
    consumer.write_text("from ids import OrgId, UserId\n" + _REBRAND, encoding="utf-8")

    assert analyze([NoNominalRebrand.id], [consumer]) == []


def test_next_scan_observes_new_codegen_marker(tmp_path: Path) -> None:
    client = tmp_path / "sdk" / "models" / "client.py"
    client.parent.mkdir(parents=True)
    client.write_text(_DECLARATIONS + _REBRAND, encoding="utf-8")
    assert [finding.code for finding in analyze([NoNominalRebrand.id], [client])] == [NoNominalRebrand.code]

    (tmp_path / "sdk" / "codegen.yml").touch()
    assert analyze([NoNominalRebrand.id], [client]) == []


_RECORDS = """from dataclasses import dataclass

from .ids import OrgId, UserId

@dataclass
class Record:
    org: OrgId
    user: UserId
    optional_org: OrgId | None
    optional_user: UserId | None
    raw: str

def load_org() -> OrgId: ...
def load_user() -> UserId: ...
def find_user() -> UserId | None: ...
async def fetch_org() -> OrgId: ...
async def fetch_user() -> UserId: ...
"""
_CONSUMER = """from .ids import OrgId, UserId
from .records import Record, fetch_org, fetch_user, find_user, load_org, load_user

async def read(record: Record):
    return """


def _consumer(tmp_path: Path, expression: str) -> Path:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "fixture"\n', encoding="utf-8")
    package = tmp_path / "src" / "app"
    package.mkdir(parents=True)
    (package / "__init__.py").touch()
    (package / "ids.py").write_text(_DECLARATIONS, encoding="utf-8")
    (package / "records.py").write_text(_RECORDS, encoding="utf-8")
    consumer = package / "consumer.py"
    consumer.write_text(f"{_CONSUMER}{expression}\n", encoding="utf-8")
    return consumer


@pytest.mark.parametrize(
    ("expression", "expected"),
    [
        ("UserId(record.org)", 1),
        ("UserId(record.optional_org)", 1),
        ("UserId(load_org())", 1),
        ("UserId(await fetch_org())", 1),
        ('UserId(OrgId("org"))', 1),
        ("UserId(str(record.org))", 1),
        ("UserId(record.raw)", 0),
        ("UserId(str(record.raw))", 0),
        ("UserId(str(record.user))", 0),
        ("UserId(repr(record.org))", 0),
        ("UserId(record.optional_user)", 0),
        ("UserId(find_user())", 0),
        ('UserId("user")', 0),
    ],
)
def test_first_party_source_types(tmp_path: Path, expression: str, expected: int) -> None:
    findings = analyze([NoNominalRebrand.id], [_consumer(tmp_path, expression)])
    assert ["would relabel a `OrgId`" in finding.message for finding in findings] == [True] * expected
    assert all(not finding.fixes for finding in findings)


@pytest.mark.parametrize(
    ("expression", "fixed"),
    [
        ("UserId(record.user)", "record.user"),
        ("UserId((record.user)).upper()", "record.user.upper()"),
        ('("é", UserId(record.user))  # kept', '("é", record.user)  # kept'),
        ("UserId(load_user())", "load_user()"),
        ("UserId(await fetch_user()).upper()", "(await fetch_user()).upper()"),
        ('UserId(UserId(UserId("user")))', 'UserId("user")'),
        ("UserId(\n        record.user\n    )", "record.user"),
        ("UserId(  # keep\n        record.user\n    )", None),
        ("UserId(record.user)if record.user else None", None),
        ("1 if record.raw else(UserId)(record.user)", None),
        ('f"{UserId(record.user)=}"', None),
        ("UserId(record.org)", None),
    ],
)
def test_rewrap_fix(tmp_path: Path, expression: str, fixed: str | None) -> None:
    prefix = f"{_RECORDS}async def read(record: Record):\n    return "
    source = f"{prefix}{expression}\n"
    module = _consumer(tmp_path, "None").with_name("local.py")
    module.write_text(source, encoding="utf-8")
    result = fix_source(module, source, rule_ids=[NoNominalRebrand.id])
    assert result == (source if fixed is None else f"{prefix}{fixed}\n")
    assert fix_source(module, result, rule_ids=[NoNominalRebrand.id]) == result


def test_rewrap_fix_never_joins_the_preceding_keyword() -> None:
    source = f"{_DECLARATIONS}def read(user: UserId):\n    return(UserId)(user)\n"
    assert len(NoNominalRebrand().check(Path("app/work.py"), source)) == 1
    assert fix_source(Path("app/work.py"), source, rule_ids=[NoNominalRebrand.id]) == source


def test_wrap_of_a_type_declared_elsewhere_is_reported_but_not_rewritten(tmp_path: Path) -> None:
    consumer = _consumer(tmp_path, "UserId(record.user)")
    source = consumer.read_text(encoding="utf-8")
    assert len(analyze([NoNominalRebrand.id], [consumer])) == 1
    assert fix_source(consumer, source, rule_ids=[NoNominalRebrand.id]) == source


@pytest.mark.parametrize("example", tuple(NoNominalRebrand.public_examples().values()))
def test_public_examples(example: RuleExample) -> None:
    assert len(NoNominalRebrand().check(Path(example.focus_path), example.focus_source)) == example.expected_count
