from pathlib import Path

import pytest

from sarj_python_lint.__main__ import analyze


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
    assert "keep writing the `has_route` key and accept it in old data" in finding.message
    assert "computed_field" not in finding.message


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


@pytest.mark.parametrize(
    ("flag_annotation", "sibling_annotation", "predicate", "literal"),
    [
        pytest.param(
            "bool",
            "str | None = None",
            "reason is not None",
            "available=True, unavailable_reason=reason",
            id="presence",
        ),
        pytest.param(
            "bool", "str | None = None", "reason is None", "available=False, unavailable_reason=reason", id="absence"
        ),
        pytest.param(
            "bool", "str | None = None", "bool(reason)", "available=True, unavailable_reason=reason", id="truthiness"
        ),
        pytest.param(
            "bool = True", "str | None = None", "reason is not None", "unavailable_reason=reason", id="flag-default"
        ),
        pytest.param("bool", "str | None", "reason is None", "available=True", id="required-sibling"),
        pytest.param(
            "bool", "str | None = factory()", "reason is not None", "available=True", id="unevaluated-default"
        ),
        pytest.param(
            "bool",
            "str | None = None",
            "reason is not None",
            "available=True, unavailable_reason=reason.value",
            id="attribute",
        ),
        pytest.param(
            "bool", "str | None = None", "reason is not None", "available=True, unavailable_reason=reason()", id="call"
        ),
        pytest.param(
            "bool",
            "list[str] | None = None",
            "bool(reason)",
            "available=True, unavailable_reason=[*items]",
            id="unpacked-list",
        ),
        pytest.param(
            "bool",
            "dict[str, str] | None = None",
            "bool(reason)",
            "available=True, unavailable_reason={**items}",
            id="unpacked-dict",
        ),
    ],
)
def test_literal_build_requires_evidence(
    project: Path, flag_annotation: str, sibling_annotation: str, predicate: str, literal: str
) -> None:
    record = _SNAPSHOT.replace("available: bool", f"available: {flag_annotation}").replace(
        "unavailable_reason: str | None = None", f"unavailable_reason: {sibling_annotation}"
    )
    callers = (
        f"    MethodSnapshot(method_id=a, available={predicate}, unavailable_reason=reason)\n"
        f"    MethodSnapshot(method_id=a, {literal})\n"
    )
    assert _check(project, record, callers) == []


@pytest.mark.parametrize(
    ("predicate", "flag", "payload", "prelude", "expected"),
    [
        pytest.param("reason is not None", "True", "[*items]", "", 1, id="unpacked-list-is-present"),
        pytest.param("bool(reason)", "True", "[*items, a]", "", 1, id="list-with-fixed-element"),
        pytest.param("bool(reason)", "True", "{**items, 'key': a}", "", 1, id="dict-with-fixed-key"),
        pytest.param("bool(reason)", "False", "list()", "", 1, id="empty-builtin"),
        pytest.param("bool(reason)", "False", "list()", "    list = lambda: ['present']\n", 0, id="shadowed-builtin"),
        pytest.param(
            "bool(reason)", "False", "list()", "    from other import collection as list\n", 0, id="local-import"
        ),
    ],
)
def test_collection_evidence(
    project: Path, *, predicate: str, flag: str, payload: str, prelude: str, expected: int
) -> None:
    record = _write(project, "app/records.py", _SNAPSHOT)
    _write(
        project,
        "app/build.py",
        "from app.records import MethodSnapshot\n\n"
        "def build(a, reason, items):\n"
        f"{prelude}"
        f"    MethodSnapshot(method_id=a, available={predicate}, unavailable_reason=reason)\n"
        f"    MethodSnapshot(method_id=a, available={flag}, unavailable_reason={payload})\n",
    )
    assert len(analyze([_RULE], [record])) == expected


@pytest.mark.parametrize(
    ("annotation", "predicate", "expected"),
    [
        pytest.param("bool", "None is not reason", 1, id="reversed-presence"),
        pytest.param("bool", "None is reason", 1, id="reversed-absence"),
        pytest.param("bool", "None == reason", 0, id="equality"),
        pytest.param("'bool'", "reason is not None", 1, id="quoted-bool"),
        pytest.param("'bool | None'", "reason is not None", 0, id="quoted-nullable-bool"),
    ],
)
def test_direct_mirror_syntax(project: Path, annotation: str, predicate: str, expected: int) -> None:
    record = _SNAPSHOT.replace("available: bool", f"available: {annotation}")
    callers = f"    MethodSnapshot(method_id=a, available={predicate}, unavailable_reason=reason)\n"
    assert len(_check(project, record, callers)) == expected


_ENUM_SNAPSHOT = (
    "from dataclasses import dataclass\n"
    "from enum import StrEnum\n\n"
    "class Reason(StrEnum):\n"
    "    MISSING = ''\n\n"
    "@dataclass(frozen=True)\n"
    "class Snapshot:\n"
    "    available: bool\n"
    "    reason: Reason | None = None\n"
)


@pytest.mark.parametrize(
    ("separate_caller", "parameter", "parameter_body", "member_body", "predicate", "flag", "expected"),
    [
        pytest.param(False, "Reason", "", "", "reason is None", "False", 1, id="local-enum"),
        pytest.param(True, "Reason", "", "", "reason is None", "False", 1, id="imported-enum"),
        pytest.param(True, "Reason | None", "", "", "reason is None", "False", 0, id="nullable-parameter"),
        pytest.param(True, "Reason | None = None", "", "", "reason is None", "False", 0, id="defaulted-parameter"),
        pytest.param(True, "Reason", "    reason = None\n", "", "reason is None", "False", 0, id="rebound-parameter"),
        pytest.param(
            True,
            "Reason",
            "",
            "    from other import Reason\n",
            "reason is None",
            "False",
            0,
            id="rebound-member-owner",
        ),
        pytest.param(True, "Reason", "", "", "bool(reason)", "True", 0, id="enum-truthiness"),
    ],
)
def test_enum_presence_evidence(
    project: Path,
    *,
    separate_caller: bool,
    parameter: str,
    parameter_body: str,
    member_body: str,
    predicate: str,
    flag: str,
    expected: int,
) -> None:
    calls = (
        f"\ndef build(reason: {parameter}):\n"
        f"{parameter_body}"
        f"    return Snapshot(available={flag}, reason=reason)\n"
        "\ndef build_member():\n"
        f"{member_body}"
        f"    return Snapshot(available={flag}, reason=Reason.MISSING)\n"
        "\ndef mirror(reason: Reason | None):\n"
        f"    return Snapshot(available={predicate}, reason=reason)\n"
    )
    declared = _write(project, "app/records.py", _ENUM_SNAPSHOT if separate_caller else _ENUM_SNAPSHOT + calls)
    callers = f"from app.records import Reason, Snapshot\n{calls}" if separate_caller else ""
    _write(project, "app/build.py", callers)
    assert len(analyze([_RULE], [declared])) == expected


def test_same_terminal_name_in_another_module_still_counts_as_a_construction(project: Path) -> None:
    record = _write(
        project,
        "app/records.py",
        _SNAPSHOT
        + "\ndef build(reason):\n    return MethodSnapshot(method_id='x', available=reason is None, unavailable_reason=reason)\n",
    )
    _write(project, "app/other.py", "def other():\n    return other_module.MethodSnapshot('x', False)\n")
    assert analyze([_RULE], [record]) == []


def test_handles_builtins_bool_stringified_annotated_and_field_defaults(project: Path) -> None:
    record = (
        "import builtins\n"
        "from dataclasses import dataclass, field\n"
        "from typing import Annotated\n"
        "from pydantic import BaseModel, Field\n\n"
        "@dataclass(frozen=True)\n"
        "class DcRow:\n"
        "    has_err: builtins.bool = field(default=False)\n"
        "    err: str | None = None\n\n"
        "class ModelRow(BaseModel):\n"
        "    has_err: 'Annotated[builtins.bool, \"meta\"]' = Field(False)\n"
        "    err: str | None = None\n"
    )
    callers = (
        "    DcRow(err=None)\n"
        "    DcRow(has_err=builtins.bool(err), err=err)\n"
        "    ModelRow(err=None)\n"
        "    ModelRow(has_err=err is not None, err=err)\n"
    )
    record_path = _write(project, "app/records.py", record)
    _write(
        project,
        "app/build.py",
        f"import builtins\nfrom app.records import DcRow, ModelRow\ndef build(err: str | None):\n{callers}",
    )
    assert sorted(d.line for d in analyze([_RULE], [record_path])) == [8, 12]


def test_tells_a_model_how_to_keep_the_key_even_through_an_imported_base(project: Path) -> None:
    _write(project, "app/base.py", "from pydantic import BaseModel\n\n\nclass Strict(BaseModel): ...\n")
    record = _SNAPSHOT.replace("from pydantic import BaseModel", "from app.base import Strict").replace(
        "(BaseModel)", "(Strict)"
    )
    callers = "    MethodSnapshot(method_id=a, available=reason is None, unavailable_reason=reason)\n"
    [message] = _check(project, record, callers)
    assert "To keep `available` in its JSON, use `@computed_field`; if the model forbids extra keys" in message
    assert "one model per `available: Literal[...]`, each narrowing `unavailable_reason`" in message


@pytest.mark.parametrize(
    ("binding", "arguments", "expected"),
    [
        pytest.param("found = []", "ok=not found, found=tuple(found)", 1, id="empty-tuple-copy"),
        pytest.param("found = [x for x in a]", "ok=bool(found), found=list(found)", 1, id="bool-list-copy"),
        pytest.param("found: 'set[str]' = b()", "ok=len(found) > 0, found=frozenset(found)", 1, id="length"),
        pytest.param("found = dict(a)", "ok=len(found) == 0, found=[*found]", 1, id="zero-length-unpacked-list"),
        pytest.param("found = (a,)", "found=(*found,), ok=len(found) != 0", 1, id="copy-before-flag"),
        pytest.param("found = []", "ok=not found, found=found", 1, id="same-list"),
        pytest.param("found = []\n    found += a", "ok=not found, found=tuple(found)", 1, id="extended-in-place"),
        pytest.param("found = []", "ok=not found, other=a.b, found=tuple(found)", 1, id="read-between"),
        pytest.param("found = iter(a)", "ok=bool(found), found=tuple(found)", 0, id="iterator"),
        pytest.param("found: Iterator[str] = a", "ok=bool(found), found=tuple(found)", 0, id="annotated-iterator"),
        pytest.param("found = []\n    found = a", "ok=not found, found=tuple(found)", 0, id="rebound"),
        pytest.param("found += a", "ok=not found, found=tuple(found)", 0, id="only-extended"),
        pytest.param("found = a", "ok=not found, found=found", 0, id="unproven-negation"),
        pytest.param("found = a", "ok=len(found) > 0, found=found", 0, id="unproven-length"),
        pytest.param("found = []", "ok=found is not None, found=tuple(found)", 0, id="identity-test-of-a-copy"),
        pytest.param("found = []", "ok=not found, found=tuple(a)", 0, id="copy-of-another-name"),
        pytest.param("found = []", "ok=not found, found=(*found, a)", 0, id="copy-with-more"),
        pytest.param("found = []", "ok=not found, found=sorted(found, key=a)", 0, id="other-call"),
        pytest.param("found = []", "ok=not found, other=found.pop(), found=tuple(found)", 0, id="call-between"),
        pytest.param("found = []", "ok=not found, other=await a, found=tuple(found)", 0, id="await-between"),
        pytest.param("found = []", "ok=not found, other=(yield), found=tuple(found)", 0, id="yield-between"),
        pytest.param("found = []", "ok=not found, other=(found := [a]), found=tuple(found)", 0, id="walrus-between"),
        pytest.param("found = []", "found=tuple(found), other=found.pop(), ok=not found", 0, id="call-before-flag"),
        pytest.param("found = []", "ok=not found, found=enumerate(found)", 0, id="lazy-view"),
        pytest.param("found = a", "ok=bool(found), other=b(), found=found", 1, id="call-between-unproven-value"),
        pytest.param("found = []", "ok=not found, other=found.pop(), found=found", 0, id="call-before-same-list"),
        pytest.param("found = []", "ok=not found, other=[x async for x in a], found=(*found,)", 0, id="async-comp"),
        pytest.param("tuple = a; found = []", "ok=not found, found=tuple(found)", 0, id="shadowed-copy"),
        pytest.param("len = a; found = []", "ok=len(found) > 0, found=found", 0, id="shadowed-length"),
        pytest.param("list = a; found = list()", "ok=not found, found=found", 0, id="shadowed-constructor"),
    ],
)
def test_follows_a_local_collection_into_its_copy(
    project: Path, *, binding: str, arguments: str, expected: int
) -> None:
    record = _write(
        project,
        "app/records.py",
        "from dataclasses import dataclass\n\n\n@dataclass\nclass Report:\n"
        "    ok: bool\n    found: object\n    other: object = None\n",
    )
    _write(
        project,
        "app/build.py",
        f"from app.records import Report\n\n\nasync def build(a, b):\n    {binding}\n    Report({arguments})\n",
    )
    assert len(analyze([_RULE], [record])) == expected


@pytest.mark.parametrize(
    ("parameter", "between", "expected"),
    [
        pytest.param("found: list[str]", "None", 1, id="list"),
        pytest.param("found: list[str] | None", "None", 0, id="nullable"),
        pytest.param("found: Sequence[str]", "None", 0, id="protocol"),
        pytest.param("found", "None", 0, id="untyped"),
        pytest.param("found: list[str]", "(yield from found)", 0, id="delegation-between"),
    ],
)
def test_reads_a_parameter_annotation(project: Path, *, parameter: str, between: str, expected: int) -> None:
    source = (
        "from dataclasses import dataclass\n\n\n@dataclass\nclass Report:\n    ok: bool\n    found: object\n"
        "    other: object = None\n\n\n"
        f"def build({parameter}):\n    return Report(ok=not found, other={between}, found=tuple(found))\n"
    )
    assert len(analyze([_RULE], [_write(project, "app/records.py", source)])) == expected


@pytest.mark.parametrize("test", ["not found", "len(found) == 0"])
@pytest.mark.parametrize(
    ("literal", "expected"),
    [("ok=True, found=()", 1), ("ok=False, found=('x',)", 1), ("ok=False, found=()", 0), ("ok=True, found=('x',)", 0)],
)
def test_compares_literals_with_a_negated_collection(project: Path, *, test: str, literal: str, expected: int) -> None:
    source = (
        "from dataclasses import dataclass\n\n\n@dataclass\nclass Report:\n    ok: bool\n    found: object\n\n\n"
        "def build(found: list[str]):\n"
        f"    Report({literal})\n    return Report(ok={test}, found=tuple(found))\n"
    )
    assert len(analyze([_RULE], [_write(project, "app/records.py", source)])) == expected


_REPORT = (
    "from dataclasses import dataclass\n\n\n@dataclass\nclass Report:\n    ok: bool\n    found: list[str]\n"
    "    other: object = None\n"
)
_CHECK = "\n\ndef check(found: list[str]):\n    return Report(ok=not found, found=list(found))\n"


@pytest.mark.parametrize(
    ("caller", "expected"),
    [
        pytest.param("def run(a):\n    report = check(a)\n    report.ok = False\n", 0, id="flag-written"),
        pytest.param("def run(report: Report):\n    del report.found[0]\n", 0, id="sibling-item-deleted"),
        pytest.param("def run(a):\n    check(a).found.append('x')\n", 0, id="sibling-mutated"),
        pytest.param("def run(a):\n    check(a).found += a\n", 0, id="sibling-extended"),
        pytest.param("def run(a):\n    check(a).found.count('x')\n", 1, id="sibling-read"),
        pytest.param("def run(a):\n    check(a).other = a\n", 1, id="other-field-written"),
        pytest.param("def run(job):\n    job.ok = False\n", 1, id="unrelated-file"),
        pytest.param("class Job:\n    def run(self, a):\n        self.ok = check(a).ok\n", 1, id="own-attribute"),
        pytest.param("def run(a):\n    object.__setattr__(a, 'ok', False)\n", 0, id="setattr"),
        pytest.param("def run(a):\n    setattr(a, 'other', 'ok' in a)\n", 1, id="setattr-of-another-field"),
        pytest.param("from app.records import Report as R\n\nR(ok=False, found=[])\n", 0, id="import-alias"),
        pytest.param("class Meta:\n    dataclass = Report\n", 1, id="class-reference"),
        pytest.param("def run(a):\n    return replace(a, ok=False)\n", 0, id="replaced-flag"),
        pytest.param("class Timed(Report): ...\n\n\nTimed(ok=False, found=[])\n", 0, id="subclass"),
        pytest.param("failed = partial(Report, ok=False)\n", 0, id="partial"),
        pytest.param("answer = parse(text, response_format=Report)\n", 0, id="keyword-argument"),
        pytest.param("adapter = TypeAdapter(list[Report])\n", 0, id="type-argument"),
        pytest.param("print(Report.__name__, render(label=Report.title))\n", 1, id="class-attribute"),
        pytest.param("def run(a):\n    return Report.model_validate(a)\n", 0, id="validated-data"),
        pytest.param("def run(a):\n    return isinstance(a, Report)\n", 1, id="class-check"),
    ],
)
def test_stays_silent_when_the_record_can_change_or_be_built_elsewhere(
    project: Path, caller: str, expected: int
) -> None:
    record = _write(project, "app/records.py", _REPORT + _CHECK)
    _write(project, "app/use.py", caller)
    assert len(analyze([_RULE], [record])) == expected


@pytest.mark.parametrize(
    ("record", "expected"),
    [
        pytest.param(f"{_REPORT}\n    def stop(self):\n        self.ok = False\n", 0, id="method-writes-flag"),
        pytest.param(f"{_REPORT}\n    def stop(self):\n        self.other = 1\n", 1, id="method-writes-another-field"),
        pytest.param(f"{_REPORT}\n    def __post_init__(self): ...\n", 0, id="post-init"),
        pytest.param(f"{_REPORT}\n    @field_validator('found')\n    def clean(self, v): ...\n", 0, id="validator"),
        pytest.param(f"{_REPORT}\n    @validates\n    def clean(self, v): ...\n", 1, id="other-decorator"),
        pytest.param(_REPORT.replace("class Report", "class Report(Model, table=True)"), 0, id="table"),
        pytest.param(f"from helpers import *\n{_REPORT}", 0, id="wildcard-import"),
        pytest.param(
            _REPORT.replace("import dataclass\n", "import dataclass\nfrom typing import TypedDict\n").replace(
                "@dataclass\nclass Report", "class Report(TypedDict)"
            ),
            0,
            id="typed-dict",
        ),
        pytest.param(
            _REPORT.replace("@dataclass\nclass Report", "class Result:\n    ok: bool\n\n\nclass Report(Result)"),
            0,
            id="base-declares-flag",
        ),
        pytest.param(
            _REPORT.replace("@dataclass\nclass Report", "class Result:\n    at: int\n\n\nclass Report(Result)"),
            1,
            id="base-without-flag",
        ),
    ],
)
def test_skips_records_whose_declaration_breaks_the_mirror(project: Path, record: str, expected: int) -> None:
    assert len(analyze([_RULE], [_write(project, "app/records.py", record + _CHECK)])) == expected


def test_ignores_sibling_changes_after_an_identity_test(project: Path) -> None:
    source = _REPORT + "\n\ndef check(found):\n    return Report(ok=found is None, found=found)\n"
    record = _write(project, "app/records.py", f"{source}\n\ndef add(r):\n    r.found.append('x')\n")
    assert len(analyze([_RULE], [record])) == 1
