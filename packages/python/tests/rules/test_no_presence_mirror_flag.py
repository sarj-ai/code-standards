from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rules.no_presence_mirror_flag import NoPresenceMirrorFlag


_RULE = "no-presence-mirror-flag"
_RECORD = (
    "from dataclasses import dataclass\n\n\n"
    "@dataclass(frozen=True)\n"
    "class Candidate:\n"
    "    phone_number: str | None\n"
    "    has_route: bool\n"
    "    route_id: str | None = None\n"
)
_SNAPSHOT = (
    "from pydantic import BaseModel\n\n\n"
    "class MethodSnapshot(BaseModel):\n"
    "    method_id: str\n"
    "    available: bool\n"
    "    unavailable_reason: str | None = None\n"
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


def _check(project: Path, record: str, callers: str) -> list[str]:
    path = _write(project, "app/records.py", record)
    _write(project, "app/build.py", f"from app.records import *\n\n\ndef build(a, b, reason, items):\n{callers}")
    return [finding.message for finding in analyze([_RULE], [path])]


def test_documented_examples() -> None:
    verify_native_rule(NoPresenceMirrorFlag, analyze)


def test_reports_the_flag_field_built_from_a_sibling_in_another_module(project: Path) -> None:
    record = _write(project, "app/records.py", _RECORD)
    _write(
        project,
        "app/build.py",
        "from app.records import Candidate\n\n\n"
        "def build(detail):\n"
        "    return Candidate(phone_number=detail.phone_number, has_route=detail.route_id is not None,"
        " route_id=detail.route_id)\n",
    )
    [finding] = analyze([_RULE], [record])
    assert (finding.line, finding.col) == (7, 5)
    assert "`has_route` set from `route_id`" in finding.message
    assert "`route_id is not None`" in finding.message


@pytest.mark.parametrize(
    "callers",
    [
        pytest.param(
            "    MethodSnapshot(method_id=a, available=reason is None, unavailable_reason=reason)\n",
            id="single-mirror",
        ),
        pytest.param(
            (
                "    MethodSnapshot(method_id=a, available=reason is None, unavailable_reason=reason)\n"
                "    MethodSnapshot(method_id=a, available=False, unavailable_reason='gone')\n"
                "    MethodSnapshot(method_id=a, available=True)\n"
            ),
            id="agreeing-literals",
        ),
        pytest.param(
            (
                "    MethodSnapshot(method_id=a, available=bool(reason), unavailable_reason=reason)\n"
                "    MethodSnapshot(method_id=a, available=False, unavailable_reason='')\n"
            ),
            id="truthy-mirror-with-empty-string",
        ),
    ],
)
def test_reports_mirrors_with_agreeing_literal_constructions(project: Path, callers: str) -> None:
    assert len(_check(project, _SNAPSHOT, callers)) == 1


def test_takes_an_omitted_flag_from_its_literal_default(project: Path) -> None:
    record = _SNAPSHOT.replace("available: bool", "available: bool = Field(default=True)").replace(
        "import BaseModel", "import BaseModel, Field"
    )
    mirror = "    MethodSnapshot(method_id=a, available=reason is None, unavailable_reason=reason)\n"
    assert len(_check(project, record, f"{mirror}    MethodSnapshot(method_id=a)\n")) == 1
    assert _check(project, record, f"{mirror}    MethodSnapshot(method_id=a, unavailable_reason='gone')\n") == []


@pytest.mark.parametrize(
    "callers",
    [
        pytest.param(
            (
                "    MethodSnapshot(method_id=a, available=reason is None, unavailable_reason=reason)\n"
                "    MethodSnapshot(method_id=a, available=False)\n"
            ),
            id="disagreeing-literal",
        ),
        pytest.param(
            (
                "    MethodSnapshot(method_id=a, available=bool(items), unavailable_reason=items)\n"
                "    MethodSnapshot(method_id=a, available=True, unavailable_reason=[])\n"
            ),
            id="empty-list-is-falsy",
        ),
        pytest.param(
            (
                "    MethodSnapshot(method_id=a, available=reason is None, unavailable_reason=reason)\n"
                "    MethodSnapshot(method_id=a, available=b, unavailable_reason=reason)\n"
            ),
            id="computed-flag",
        ),
        pytest.param(
            "    MethodSnapshot(method_id=a, available=reason is None)\n",
            id="tested-value-not-passed",
        ),
        pytest.param(
            (
                "    MethodSnapshot(method_id=a, available=reason is None, unavailable_reason=reason)\n"
                "    MethodSnapshot(method_id=a, available=a is not None, unavailable_reason=b)\n"
            ),
            id="different-siblings",
        ),
        pytest.param(
            (
                "    MethodSnapshot(method_id=a, available=reason is None, unavailable_reason=reason)\n"
                "    MethodSnapshot(a, True)\n"
            ),
            id="positional",
        ),
        pytest.param(
            (
                "    MethodSnapshot(method_id=a, available=reason is None, unavailable_reason=reason)\n"
                "    MethodSnapshot(**b)\n"
            ),
            id="double-star",
        ),
        pytest.param(
            (
                "    MethodSnapshot(method_id=a, available=reason is None, unavailable_reason=reason)\n"
                "    b.model_copy(update={'available': False})\n"
            ),
            id="copy-rewrites-flag",
        ),
        pytest.param(
            "    MethodSnapshot(method_id=a, available=False, unavailable_reason='gone')\n",
            id="only-literals",
        ),
    ],
)
def test_stays_silent_unless_every_construction_mirrors_the_sibling(project: Path, callers: str) -> None:
    assert _check(project, _SNAPSHOT, callers) == []


def test_needs_a_required_flag_in_every_construction(project: Path) -> None:
    callers = (
        "    MethodSnapshot(method_id=a, available=reason is None, unavailable_reason=reason)\n"
        "    MethodSnapshot(method_id=a, unavailable_reason=reason)\n"
    )
    assert _check(project, _SNAPSHOT, callers) == []


@pytest.mark.parametrize(
    "record",
    [
        pytest.param(
            _SNAPSHOT.replace("    unavailable_reason", "    def __init__(self, **kw): ...\n    unavailable_reason"),
            id="own-init",
        ),
        pytest.param(
            f"{_SNAPSHOT}\n    @classmethod\n    def gone(cls):\n        return cls(method_id='x', available=True)\n",
            id="builds-itself",
        ),
        pytest.param(_SNAPSHOT.replace("available: bool", "available: int"), id="not-bool"),
        pytest.param(_SNAPSHOT.replace("available: bool", "available: ClassVar[bool]"), id="class-var"),
    ],
)
def test_skips_records_it_cannot_bind(project: Path, record: str) -> None:
    callers = "    MethodSnapshot(method_id=a, available=reason is None, unavailable_reason=reason)\n"
    assert _check(project, record, callers) == []


def test_ignores_test_constructions(project: Path) -> None:
    record = _write(project, "app/records.py", _SNAPSHOT)
    _write(
        project,
        "app/build.py",
        "from app.records import MethodSnapshot\n\n\ndef build(r):\n"
        "    return MethodSnapshot(method_id='m', available=r is None, unavailable_reason=r)\n",
    )
    _write(
        project,
        "tests/test_build.py",
        "from app.records import MethodSnapshot\n\n\ndef test_build():\n"
        "    MethodSnapshot(method_id='m', available=True, unavailable_reason='illegal')\n",
    )
    assert len(analyze([_RULE], [record])) == 1


def test_skips_test_records(project: Path) -> None:
    record = _write(project, "tests/records.py", _SNAPSHOT)
    _write(
        project,
        "app/build.py",
        "def build(r):\n    MethodSnapshot(method_id='m', available=r is None, unavailable_reason=r)\n",
    )
    assert analyze([_RULE], [record]) == []
