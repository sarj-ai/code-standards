from pathlib import Path

import pytest

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.require_total_enum_mapping import RequireTotalEnumMapping


_STATES = "from enum import StrEnum\nclass Status(StrEnum):\n    OPEN = 'open'\n    CLOSED = 'closed'\n"
_TABLE = "TABLE: dict[Status, str] = {Status.OPEN: 'open'}\n"


def test_imported_invite_enum_and_literal_narrowing(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'example'\nversion = '0.1.0'\n")
    states = tmp_path / "states.py"
    states.write_text(_STATES + _TABLE + "from typing import Literal\ntype Automatic = Literal[Status.OPEN]\n")
    path = tmp_path / "service.py"
    path.write_text(
        "from states import Status as InviteStatus, Automatic, TABLE as SUPPORTED\n"
        "import states as source\n"
        "from typing import Final\n"
        "TABLE: Final[dict[InviteStatus, str]] = {source.Status.OPEN: 'added'}\n"
        "NARROW: Final[dict[Automatic, str]] = {InviteStatus.OPEN: 'add'}\n"
        "def lookup(status: InviteStatus) -> str:\n    return TABLE[status]\n"
        "def supported():\n    return SUPPORTED.items()\n"
    )
    [finding] = analyze([RequireTotalEnumMapping.id], [path, states])

    assert (finding.path, finding.line, finding.col, finding.severity) == (path, 4, 8, Severity.ERROR)
    assert "CLOSED" in finding.message
    assert "subscript read" in finding.message


@pytest.mark.parametrize(
    ("table", "indexed"),
    [
        pytest.param(
            "from types import MappingProxyType as freeze\n"
            "from collections.abc import Mapping as Lookup\n"
            "REFUSALS: Lookup[Status, str] = freeze({Status.OPEN: 'wait'})\n"
            "def refuse(reason: Status) -> str:\n    return REFUSALS[reason]\n",
            True,
            id="callback-refusal",
        ),
        pytest.param(
            "from typing import Final, Mapping\n"
            "MODEL_ORDER: Final[Mapping[Status, Mapping[str, tuple[str, ...]]]] = {Status.OPEN: {'fast': ('one',)}}\n"
            "def models(job: Status) -> tuple[str, ...]:\n    return MODEL_ORDER[job]['fast']\n",
            True,
            id="nested-model-order",
        ),
        pytest.param(
            "from collections.abc import Mapping\n"
            "COVERAGE: Mapping[Status, str] = {Status.OPEN: 'routine'}\n"
            "def labels(plan: list[Status]) -> list[str]:\n    return [COVERAGE[item] for item in plan]\n",
            True,
            id="coverage-comprehension-read",
        ),
        pytest.param(
            "from typing import Final\n"
            "ROLES: Final[dict[Status, str]] = {Status.OPEN: 'development'}\n"
            "class Service:\n"
            "    def __init__(self, environment: Status):\n"
            "        if environment not in ROLES:\n            raise ValueError('unsupported environment')\n"
            "        self.environment = environment\n"
            "    def role(self) -> str:\n        return ROLES[self.environment]\n",
            True,
            id="role-selection",
        ),
        pytest.param(
            "from collections import OrderedDict\n"
            "class Registry:\n    TABLE: OrderedDict[Status, str] = {Status.OPEN: 'open'}\n",
            False,
            id="class-table-without-local-read",
        ),
        pytest.param(
            "from typing import Literal\ntype Mode = Literal['open', 'CLOSED']\n"
            "TABLE: dict[Mode, str] = {'open': 'start'}\n",
            False,
            id="literal-alias",
        ),
    ],
)
def test_missing_declared_key(table: str, indexed: bool) -> None:
    [finding] = RequireTotalEnumMapping().check(Path("dispatch.py"), _STATES + table)

    assert "CLOSED" in finding.message
    assert ("subscript read" in finding.message) is indexed


@pytest.mark.parametrize(
    "table",
    [
        pytest.param("def build():\n    " + _TABLE, id="local-client-builder"),
        pytest.param(
            "def payload(force: bool):\n    carried: dict[Status, object | None] = {Status.OPEN: force}\n",
            id="local-partial-payload",
        ),
        pytest.param("TABLE: dict[Status, str | None] = {Status.OPEN: 'open', Status.CLOSED: None}\n", id="total"),
        pytest.param("TABLE: dict[Status, str] = {**other, Status.OPEN: 'open'}\n", id="spread"),
        pytest.param("TABLE: dict[Status, str] = {member: member.value for member in Status}\n", id="comprehension"),
        pytest.param("TABLE: dict[Status, str] = {Status('open'): 'open'}\n", id="computed-key"),
        pytest.param(
            "from collections import defaultdict\nTABLE: defaultdict[Status, str] = {Status.OPEN: 'open'}\n",
            id="defaultdict",
        ),
        pytest.param("dict = CustomMapping\n" + _TABLE, id="shadowed-mapping"),
        pytest.param("from elsewhere import Status\n" + _TABLE, id="rebound-enum"),
        pytest.param(
            _TABLE + "def lookup(rows: list[Status]):\n"
            "    for row in rows:\n        if row in TABLE:\n            emit(TABLE[row])\n",
            id="same-table-membership-body",
        ),
        pytest.param(
            _TABLE + "def lookup(key: Status) -> str:\n    return TABLE[key] if key in TABLE else 'other'\n",
            id="same-table-conditional-expression",
        ),
        pytest.param(
            _TABLE + "def lookup(key: Status) -> bool:\n    return key in TABLE and TABLE[key] == 'open'\n",
            id="same-table-and-operand",
        ),
        pytest.param(
            _TABLE + "def lookup(job):\n"
            "    if job.status not in TABLE:\n        return None\n"
            "    return TABLE[job.status]\n",
            id="same-table-exiting-not-in",
        ),
        pytest.param(
            _TABLE + "def lookup(key: Status):\n"
            "    if key not in {Status.OPEN}:\n        raise ValueError('unsupported')\n"
            "    return TABLE[key]\n",
            id="guarded-membership",
        ),
        pytest.param(
            _TABLE + "def lookup(key: Status):\n"
            "    match key:\n        case Status.OPEN:\n            return TABLE[key]\n"
            "        case Status.CLOSED:\n            return 'closed'\n",
            id="narrowed-match-case",
        ),
        pytest.param(_TABLE + "alias = TABLE\nalias.update({Status.CLOSED: 'closed'})\n", id="escaping-mutable-table"),
        pytest.param(
            "class Registry:\n    " + _TABLE + "Registry.TABLE[Status.CLOSED] = 'closed'\n", id="class-table-write"
        ),
        pytest.param("TABLE: dict[Status, str = {}\n", id="malformed"),
    ],
)
def test_tables_without_a_proven_total_contract(table: str) -> None:
    assert not RequireTotalEnumMapping().check(Path("dispatch.py"), _STATES + table)


@pytest.mark.parametrize(
    "mutation",
    [
        "TABLE[Status.CLOSED] = 'closed'",
        "TABLE.update({Status.CLOSED: 'closed'})",
        "TABLE.setdefault(Status.CLOSED, 'closed')",
        "TABLE |= {Status.CLOSED: 'closed'}",
        "TABLE.pop(Status.OPEN)",
        "del TABLE[Status.OPEN]",
    ],
)
def test_mutated_table(mutation: str) -> None:
    assert not RequireTotalEnumMapping().check(Path("dispatch.py"), _STATES + _TABLE + f"{mutation}\n")


@pytest.mark.parametrize(
    ("enum", "missing"),
    [
        pytest.param("Enum):\n    OPEN = auto()\n    CLOSED = auto()\n", True, id="auto-members"),
        pytest.param("IntEnum):\n    OPEN = 1\n    CLOSED = 1\n", False, id="member-alias"),
        pytest.param("Flag):\n    OPEN = 1\n    CLOSED = 2\n", False, id="flag"),
    ],
)
def test_enum_member_identity(enum: str, missing: bool) -> None:
    source = f"from enum import Enum, IntEnum, Flag, auto\nclass Status({enum}{_TABLE}"
    assert bool(RequireTotalEnumMapping().check(Path("dispatch.py"), source)) is missing


def test_native_suppression(tmp_path: Path) -> None:
    path = tmp_path / "dispatch.py"
    path.write_text(_STATES + _TABLE.rstrip() + "  # sarj-noqa: SARJ600 -- intentionally partial\n")

    assert not analyze([RequireTotalEnumMapping.id], [path])


@pytest.mark.parametrize(
    "lookup",
    [
        pytest.param(
            "def lookup(key: Status, other: Status):\n    if other in TABLE:\n        return TABLE[key]\n",
            id="other-key",
        ),
        pytest.param("def lookup(key: Status):\n    if key in OTHER:\n        return TABLE[key]\n", id="other-table"),
        pytest.param(
            "def lookup(key: Status):\n    if key in TABLE:\n        pass\n    return TABLE[key]\n",
            id="after-non-exiting-if",
        ),
        pytest.param(
            "def lookup(key: Status):\n    return TABLE[key] if key not in TABLE else 'x'\n", id="inverted-conditional"
        ),
    ],
)
def test_membership_guard_must_dominate_the_same_lookup(lookup: str) -> None:
    [finding] = RequireTotalEnumMapping().check(Path("dispatch.py"), _STATES + "OTHER = {}\n" + _TABLE + lookup)

    assert "subscript read" in finding.message


def test_errors_on_sparse_enum_mapping_read_via_get() -> None:
    source = _STATES + _TABLE + "def lookup(key: Status) -> str:\n    return TABLE.get(key, 'fallback')\n"
    [finding] = RequireTotalEnumMapping().check(Path("dispatch.py"), source)

    assert finding.severity is Severity.ERROR
    assert "CLOSED" in finding.message
    assert "`.get()`" in finding.message
    assert "Literal" in finding.message


def test_errors_on_redundant_get_against_total_enum_mapping() -> None:
    source = (
        _STATES
        + "from typing import Final\n"
        + "TABLE: Final[dict[Status, str]] = {Status.OPEN: 'open', Status.CLOSED: 'closed'}\n"
        + "def lookup(key: Status) -> str:\n    return TABLE.get(key, 'fallback')\n"
    )
    [finding] = RequireTotalEnumMapping().check(Path("dispatch.py"), source)

    assert finding.severity is Severity.ERROR
    assert finding.line == 8
    assert "TABLE[...]" in finding.message


@pytest.mark.parametrize(
    "signature",
    [
        "def lookup(key: Status | None) -> str:",
        "def lookup(key: str) -> str:",
        "def lookup(key) -> str:",
    ],
    ids=["optional", "str", "untyped"],
)
def test_allows_get_on_total_enum_mapping_when_key_is_not_strictly_enum(signature: str) -> None:
    source = (
        _STATES
        + "from typing import Final\n"
        + "TABLE: Final[dict[Status, str]] = {Status.OPEN: 'open', Status.CLOSED: 'closed'}\n"
        + f"{signature}\n    return TABLE.get(key, 'fallback')\n"
    )
    assert not RequireTotalEnumMapping().check(Path("dispatch.py"), source)


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        pytest.param(
            "from enum import StrEnum\nfrom typing import Final, Literal\n"
            "class Status(StrEnum):\n    OPEN = 'open'\n    CLOSED = 'closed'\n    PAUSED = 'paused'\n"
            "type Subset = Literal[Status.OPEN, Status.CLOSED]\n"
            "TABLE: Final[dict[Subset, str]] = {Status.OPEN: 'open'}\n",
            1,
            id="incomplete-enum-literal-alias",
        ),
        pytest.param(
            "from enum import StrEnum\nfrom typing import Final, Literal\n"
            "class Status(StrEnum):\n    OPEN = 'open'\n    CLOSED = 'closed'\n    PAUSED = 'paused'\n"
            "type Subset = Literal[Status.OPEN, Status.CLOSED]\n"
            "TABLE: Final[dict[Subset, str]] = {Status.OPEN: 'open', Status.CLOSED: 'closed'}\n",
            0,
            id="complete-enum-literal-alias",
        ),
        pytest.param(
            "from typing import Final, Literal\nTABLE: Final[dict[Literal[-1, 0, 1], str]] = {-1: 'neg', 0: 'zero'}\n",
            1,
            id="incomplete-int-literal",
        ),
        pytest.param(
            "from typing import Final, Literal\n"
            "TABLE: Final[dict[Literal[-1, 0, 1], str]] = {-1: 'neg', 0: 'zero', 1: 'pos'}\n",
            0,
            id="complete-int-literal",
        ),
        pytest.param(
            "from enum import Enum, unique\nfrom typing import Final, final\n"
            "@final\n@unique\nclass Status(str, Enum):\n"
            "    OPEN = 'open'\n    CLOSED = 'closed'\n"
            "    @property\n    def label(self) -> str:\n        return self.value.title()\n"
            "TABLE: Final[dict[Status, str]] = {Status.OPEN: 'open'}\n",
            1,
            id="decorated-mixin-enum-with-property",
        ),
        pytest.param(
            "from enum import IntEnum\nfrom typing import Annotated, Final\n"
            "class Code(IntEnum):\n    FAIL = -1\n    OK = 0\n"
            "TABLE: Final[dict[Annotated[Code, 'meta'], str]] = {Code.OK: 'ok'}\n",
            1,
            id="negative-int-enum-and-annotated-key",
        ),
        pytest.param(
            "from enum import StrEnum\nfrom typing import Annotated, Final\n"
            "class Status(StrEnum):\n    OPEN = 'open'\n    CLOSED = 'closed'\n"
            "TABLE: Final[dict[Status, str]] = {Status.OPEN: 'open', Status.CLOSED: 'closed'}\n"
            "def lookup(key: Annotated[Status, 'tag']) -> str:\n    return TABLE.get(key, 'x')\n",
            1,
            id="redundant-get-with-annotated-enum-param",
        ),
        pytest.param(
            "from enum import StrEnum\nfrom typing import Final\n"
            "class Status(StrEnum):\n    OPEN = 'open'\n    CLOSED = 'closed'\n"
            "TABLE: Final[dict[Status, str]] = {Status.OPEN: 'open', Status.CLOSED: 'closed'}\n"
            "def lookup() -> str:\n    return TABLE.get(Status.OPEN, 'x')\n",
            1,
            id="redundant-get-with-enum-member-literal",
        ),
        pytest.param(
            "from enum import StrEnum\nfrom typing import Final\n"
            "class Status(StrEnum):\n    OPEN = 'open'\n    CLOSED = 'closed'\n"
            "TABLE: Final[dict[Status, str]] = {Status.OPEN: 'open', Status.CLOSED: 'closed'}\n"
            "def lookup(key: Status) -> list[str]:\n    return [TABLE.get(key, 'x') for _ in range(2)]\n",
            1,
            id="redundant-get-in-comprehension",
        ),
        pytest.param(
            "from enum import StrEnum\nfrom typing import Final\n"
            "class Status(StrEnum):\n    OPEN = 'open'\n    CLOSED = 'closed'\n"
            "TABLE: Final[dict[Status, str]] = {Status.OPEN: 'open'}\n"
            "def lookup(items: list[Status]) -> list[str]:\n"
            "    out: list[str] = []\n"
            "    for item in items:\n"
            "        if item not in TABLE:\n            continue\n"
            "        out.append(TABLE[item])\n"
            "    return out\n",
            0,
            id="loop-continue-guards-lookup",
        ),
        pytest.param(
            "from enum import StrEnum\nfrom typing import Final\n"
            "class Status(StrEnum):\n    OPEN = 'open'\n    CLOSED = 'closed'\n"
            "TABLE: Final[dict[Status, str]] = {Status.OPEN: 'open'}\n"
            "def lookup(key: Status) -> str:\n"
            "    return 'other' if key not in TABLE else TABLE[key]\n",
            0,
            id="not-in-else-branch-guards-lookup",
        ),
        pytest.param(
            "from typing import Final, Literal\n"
            "TABLE: Final[dict[Literal[-1, 0, 1], str]] = {-1: 'neg', 0: 'zero'}\n"
            "def lookup() -> str:\n    return TABLE[-1]\n",
            0,
            id="covered-int-literal-key-guards-lookup",
        ),
    ],
)
def test_enum_literals_int_literals_decorators_and_annotated_keys(source: str, expected: int) -> None:
    assert len(RequireTotalEnumMapping().check(Path("dispatch.py"), source)) == expected


_TAGS = (
    "from collections.abc import Mapping, Sequence\n"
    "from dataclasses import dataclass\n"
    "from typing import Annotated, Final, Literal\n"
    "type Reason = Literal['closed', 'full']\n"
    "@dataclass\nclass Closed:\n    code: Literal['closed']\n"
    "@dataclass\nclass Full:\n    code: Literal['full']\n    note: str\n"
    "@dataclass\nclass Moved:\n    code: Literal['moved'] = 'moved'\n"
    "@dataclass\nclass Visit:\n    reason: Reason\n    note: str\n"
    "type Refusal = Annotated[Closed | Full | Moved, 'code']\n"
)
_STR_TABLE = "_TEXTS: Final[Mapping[str, str]] = {'closed': 'Closed today', 'full': 'No seats'}\n"


@pytest.mark.parametrize(
    "lookup",
    [
        pytest.param("def text(visit: Visit) -> str:\n    return _TEXTS[visit.reason]\n", id="field-of-a-parameter"),
        pytest.param("def text(reason: Reason) -> str:\n    return _TEXTS[reason]\n", id="parameter"),
        pytest.param(
            "def text(refusal: Refusal) -> str:\n"
            "    match refusal:\n"
            "        case Moved():\n            return 'Moved'\n"
            "        case Closed() | Full():\n            return _TEXTS[refusal.code]\n",
            id="tag-of-a-narrowed-union",
        ),
        pytest.param(
            "def texts(visits: Sequence[Visit]) -> list[str]:\n"
            "    found: list[str] = []\n"
            "    for visit in visits:\n        found.append(_TEXTS[visit.reason])\n"
            "    return found\n",
            id="loop-value",
        ),
        pytest.param(
            "def texts(visits: Sequence[Visit]) -> list[str]:\n    return [_TEXTS[visit.reason] for visit in visits]\n",
            id="comprehension-value",
        ),
    ],
)
def test_warns_on_str_keys_read_with_a_literal(lookup: str) -> None:
    [finding] = RequireTotalEnumMapping().check(Path("texts.py"), _TAGS + _STR_TABLE + lookup)

    assert finding.severity is Severity.WARNING
    assert finding.line == (_TAGS + _STR_TABLE).count("\n")
    assert "'_TEXTS'" in finding.message


_ALLOWED_STR_TABLES = (
    (
        "already-keyed-by-the-literal",
        "_TEXTS: Final[Mapping[Reason, str]] = {'closed': 'Closed today', 'full': 'No seats'}\n",
        "def text(visit: Visit) -> str:\n    return _TEXTS[visit.reason]\n",
    ),
    (
        "field-is-any-string",
        _STR_TABLE,
        "def text(visit: Visit) -> str:\n    return _TEXTS[visit.note]\n",
    ),
    (
        "any-string",
        _STR_TABLE,
        "def text(reason: str) -> str:\n    return _TEXTS[reason]\n",
    ),
    (
        "one-read-takes-any-string",
        _STR_TABLE,
        "def text(visit: Visit, other: str) -> str:\n    return _TEXTS[visit.reason] + _TEXTS[other]\n",
    ),
    (
        "get-with-a-fallback",
        _STR_TABLE,
        "def text(visit: Visit) -> str:\n    return _TEXTS.get(visit.reason, 'Unknown')\n",
    ),
    (
        "guarded-lookup",
        _STR_TABLE,
        "def text(visit: Visit) -> str:\n    return _TEXTS[visit.reason] if visit.reason in _TEXTS else 'Unknown'\n",
    ),
    (
        "another-read-gets-any-string",
        _STR_TABLE,
        "def text(visit: Visit, other: str) -> str:\n    return _TEXTS[visit.reason] + _TEXTS.get(other, '')\n",
    ),
    (
        "another-read-guards-any-string",
        _STR_TABLE,
        "def text(visit: Visit, other: str) -> str:\n    return _TEXTS[visit.reason] + (_TEXTS[other] if other in _TEXTS else '')\n",
    ),
    (
        "class-of-another-module",
        _STR_TABLE,
        "from elsewhere import Guest\ndef text(guest: Guest) -> str:\n    return _TEXTS[guest.reason]\n",
    ),
    (
        "value-without-a-type",
        _STR_TABLE,
        "def text(visit) -> str:\n    return _TEXTS[visit.reason]\n",
    ),
    (
        "key-outside-the-literal",
        "_TEXTS: Final[Mapping[str, str]] = {'closed': 'Closed today', 'late': 'Too late'}\n",
        "def text(visit: Visit) -> str:\n    return _TEXTS[visit.reason]\n",
    ),
    (
        "table-passed-on",
        _STR_TABLE,
        "def text(visit: Visit) -> str:\n    return _TEXTS[visit.reason]\ndef send(client) -> None:\n    client.send(_TEXTS)\n",
    ),
    (
        "public-table",
        _STR_TABLE.replace("_TEXTS", "TEXTS"),
        "def text(visit: Visit) -> str:\n    return TEXTS[visit.reason]\n",
    ),
    (
        "loop-over-an-untyped-list",
        _STR_TABLE,
        "def texts(rows) -> list[str]:\n    return [_TEXTS[row.reason] for row in rows]\n",
    ),
    (
        "loop-over-its-own-name",
        _STR_TABLE,
        "def texts() -> None:\n    for row in row:\n        _TEXTS[row.reason]\n    [_TEXTS[item.reason] for item in item]\n",
    ),
    (
        "rebound-parameter",
        _STR_TABLE,
        "def text(reason: Reason, raw: str) -> str:\n    reason = raw\n    return _TEXTS[reason]\n",
    ),
)


def test_allows_str_keys_without_a_proven_literal_read(subtests: pytest.Subtests) -> None:
    for case, table, lookup in _ALLOWED_STR_TABLES:
        with subtests.test(case):
            assert not RequireTotalEnumMapping().check(Path("texts.py"), _TAGS + table + lookup)


def test_warns_on_a_literal_alias_of_another_module(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'example'\nversion = '0.1.0'\n")
    reasons = tmp_path / "reasons.py"
    reasons.write_text("from typing import Literal\ntype Reason = Literal['closed', 'full']\n")
    texts = tmp_path / "texts.py"
    texts.write_text(
        "from collections.abc import Mapping\nfrom typing import Final\nfrom reasons import Reason\n"
        + _STR_TABLE
        + "def text(reason: Reason) -> str:\n    return _TEXTS[reason]\n"
    )
    [finding] = analyze([RequireTotalEnumMapping.id], [reasons, texts])

    assert (finding.path, finding.severity) == (texts, Severity.WARNING)


@pytest.mark.parametrize(
    ("lookup", "reports"),
    [
        ("_SHOWN_AS.get(status, status)", False),
        ("_SHOWN_AS.get(visit.status, visit.status)", False),
        ("_SHOWN_AS.get(status, visit.status)", True),
        ("_SHOWN_AS.get(status, Status.OPEN)", True),
        ("_SHOWN_AS.get(status)", True),
        ("_SHOWN_AS.get(read(), read())", True),
        ("(_SHOWN_AS.get(status, status), _SHOWN_AS.get(status))", True),
        ("(_SHOWN_AS.get(status, status), _SHOWN_AS[status])", True),
    ],
)
def test_skips_sparse_override_that_falls_back_to_its_key(tmp_path: Path, lookup: str, *, reports: bool) -> None:
    source = f"""\
from enum import StrEnum

class Status(StrEnum):
    OPEN = "open"
    HELD = "held"
    CLOSED = "closed"

_SHOWN_AS: dict[Status, Status] = {{Status.HELD: Status.OPEN}}

def shown(status: Status, visit: Visit) -> object:
    return {lookup}
"""
    path = tmp_path / "status.py"
    path.write_text(source, encoding="utf-8")
    assert bool(analyze(["require-total-enum-mapping"], [path])) is reports


def test_reports_label_table_that_falls_back_to_the_raw_member(tmp_path: Path) -> None:
    source = """\
from enum import StrEnum

class Status(StrEnum):
    OPEN = "open"
    HELD = "held"

class Badge(StrEnum):
    AMBER = "amber"

_LABELS: dict[Status, str] = {Status.HELD: Badge.AMBER}

def label(status: Status) -> str:
    return _LABELS.get(status, status)
"""
    path = tmp_path / "status.py"
    path.write_text(source, encoding="utf-8")
    [finding] = analyze(["require-total-enum-mapping"], [path])
    assert "omits declared keys OPEN" in finding.message
