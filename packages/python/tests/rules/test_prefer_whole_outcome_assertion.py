from dataclasses import replace
from typing import TYPE_CHECKING, Final

import pytest

from sarj_python_lint.__main__ import analyze
from sarj_python_lint._fixes import apply_fixes
from sarj_python_lint.rule_base import AutofixPolicy
from sarj_python_lint.rules.prefer_whole_outcome_assertion import PreferWholeOutcomeAssertion


if TYPE_CHECKING:
    from pathlib import Path

    from sarj_python_lint.rule_base import Diagnostic


_IMPORTS: Final = (
    "from dataclasses import InitVar, dataclass, field\n"
    "from enum import StrEnum\n"
    "from typing import Annotated, ClassVar, Generic, Literal, NamedTuple, TypeVar\n"
    "from pydantic import AfterValidator, BaseModel, ConfigDict, Field, PrivateAttr, StringConstraints, field_validator, model_validator\n"
)
_DATACLASS: Final = (
    "@dataclass(frozen=True, slots=True)\nclass Refused:\n    reason: str\n    seat: str | None = None\n"
)
_TWO_CHECKS: Final = (
    'result = book()\nassert isinstance(result, Refused)\nassert result.reason == "taken"\nassert result.seat == "4A"'
)


def _findings(root: Path, records: str, body: str, *, name: str = "tests/test_booking.py") -> list[Diagnostic]:
    indented = "".join(f"    {line}\n" for line in body.splitlines())
    sources = {
        "app/__init__.py": "from app.booking import Refused as Refused\n",
        "app/booking.py": _IMPORTS + records,
        "app/results.py": _IMPORTS + "Label = Annotated[str, AfterValidator(str.upper)]\n",
        name: f"import pytest\nfrom unittest.mock import ANY\nfrom app import Refused, Seat, book, desk\n\n\ndef test_refused():\n{indented}",
    }
    for path, source in sources.items():
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(source, encoding="utf-8")
    return analyze([PreferWholeOutcomeAssertion.id], [root / path for path in sources])


@pytest.mark.parametrize(
    "records",
    [
        _DATACLASS,
        "class Refused(BaseModel):\n    reason: str\n    seat: str\n",
        'class Refused(BaseModel):\n    kind: Literal["refused"] = "refused"\n    reason: str\n    seat: str\n',
        'class Refused(BaseModel, frozen=True, extra="forbid"):\n    reason: str = Field(min_length=1)\n    seat: str\n',
        (
            'CONFIG = ConfigDict(extra="forbid")\n'
            "class Refused(BaseModel):\n    model_config: ClassVar[ConfigDict] = CONFIG\n    reason: str\n    seat: str\n"
        ),
        "class Answer(BaseModel):\n    reason: str\nclass Refused(Answer):\n    seat: str\n",
        "Seat = Annotated[str, Field(min_length=1)]\nclass Refused(BaseModel):\n    reason: str\n    seat: Seat\n",
        'T = TypeVar("T")\n@dataclass\nclass Refused(Generic[T]):\n    limit: ClassVar[int] = 3\n    reason: T\n    seat: T\n',
        (
            "@dataclass\nclass Refused:\n    reason: str\n    seat: str = field(default='4A')\n"
            "    def says(self) -> str:\n        return self.reason\n"
        ),
    ],
)
def test_a_type_check_followed_by_every_field_is_reported(tmp_path: Path, records: str) -> None:
    [finding] = _findings(tmp_path, records, _TWO_CHECKS)

    assert (finding.line, finding.message) == (
        8,
        (
            "These assertions check the type and every field of `result`. "
            "Compare the whole value: `assert result == Refused(reason=..., seat=...)`."
        ),
    )


@pytest.mark.parametrize(
    "records",
    [
        "class Refused(NamedTuple):\n    reason: str\n    seat: str\n",
        "class Refused:\n    reason: str\n    seat: str\n",
        "@dataclass\nclass Refused:\n    reason: str\n    seat: str\n    row: int = 4\n",
        "@dataclass\nclass Refused:\n    reason: str\n    seat: str\n    kind: Literal['a', 'b'] = 'a'\n",
        "class Refused(BaseModel):\n    reason: str\n    seat: str\n    kind: Literal['refused']\n",
        "@dataclass(eq=False)\nclass Refused:\n    reason: str\n    seat: str\n",
        "@dataclass\nclass Refused:\n    reason: str\n    seat: str = field(compare=False)\n",
        "@dataclass\nclass Refused:\n    reason: str\n    seat: str = field(init=False)\n",
        "@dataclass\nclass Refused:\n    reason: str\n    seat: InitVar[str]\n",
        "@dataclass\nclass Refused:\n    reason: str\n    seat: str\n    def __eq__(self, other): return True\n",
        "class Refused(BaseModel):\n    reason: str\n    seat: str = Field(alias='place')\n",
        "class Refused(BaseModel):\n    reason: str\n    seat: Annotated[str, Field(alias='place')]\n",
        "class Refused(BaseModel):\n    reason: str\n    seat: str\n    _row = PrivateAttr(default=4)\n",
        "class Refused(BaseModel, extra='allow'):\n    reason: str\n    seat: str\n",
        "class Refused(BaseModel):\n    model_config = ConfigDict(extra='allow')\n    reason: str\n    seat: str\n",
        (
            "CONFIG = ConfigDict(extra='allow')\nclass Refused(BaseModel):\n"
            "    model_config = CONFIG\n    reason: str\n    seat: str\n"
        ),
        "@dataclass\nclass Refused:\n    reason: str\n    seat: str\n    def __post_init__(self): self.seat += '!'\n",
        "@dataclass\nclass Refused:\n    reason: str\n    seat: str\n    __eq__ = object.__eq__\n",
        "class Refused(BaseModel):\n    reason: str\n    seat: str\n    def model_post_init(self, context): self.seat += '!'\n",
        "class Refused(BaseModel):\n    reason: str\n    seat: str\n    @field_validator('seat')\n    def _seat(cls, value): return value * 2\n",
        "class Checked(BaseModel):\n    @model_validator(mode='before')\n    def _migrate(cls, data): return data\nclass Refused(Checked):\n    reason: str\n    seat: str\n",
        "class Refused(BaseModel):\n    reason: str\n    seat: Annotated[str, AfterValidator(str.upper)]\n",
        "Seat = Annotated[str, AfterValidator(str.upper)]\nclass Refused(BaseModel):\n    reason: str\n    seat: Seat\n",
        "Seat = Annotated[str, AfterValidator(str.upper)]\nclass Refused(BaseModel):\n    reason: str\n    seat: Seat | None\n",
        "type Seat = Annotated[str, AfterValidator(str.upper)]\nclass Refused(BaseModel):\n    reason: str\n    seat: Seat\n",
        "from app.results import Label\nclass Refused(BaseModel):\n    reason: str\n    seat: Label\n",
        "class Refused(BaseModel):\n    reason: str\n    seat: Annotated[str, StringConstraints(to_lower=True)]\n",
        "class Refused(BaseModel):\n    model_config = ConfigDict(str_strip_whitespace=True)\n    reason: str\n    seat: str\n",
        "class Refused(BaseModel, str_to_lower=True):\n    reason: str\n    seat: str\n",
        "from app.wire import trimmed\nclass Refused(BaseModel):\n    reason: str\n    seat: Annotated[str, trimmed(str)]\n",
        "from vendor import Base\nclass Refused(Base):\n    reason: str\n    seat: str\n",
        "class Open(BaseModel, extra='allow'):\n    reason: str\nclass Refused(Open):\n    seat: str\n",
    ],
)
def test_a_record_whose_equality_says_more_or_less_is_silent(tmp_path: Path, records: str) -> None:
    assert _findings(tmp_path, records, _TWO_CHECKS) == []


@pytest.mark.parametrize(
    "body",
    [
        _TWO_CHECKS + "\nassert len(result.reason) == 5",
        _TWO_CHECKS + "\nprint(result)",
        _TWO_CHECKS + '\nassert result.seat == "4B"',
        _TWO_CHECKS.replace('== "taken"', "== pytest.approx(1)"),
        _TWO_CHECKS.replace('== "taken"', "== ANY"),
        _TWO_CHECKS.replace('== "taken"', "!= 'free'"),
        _TWO_CHECKS.replace('== "taken"', "is expected"),
        _TWO_CHECKS.replace('== "taken"', "is Seat.AISLE"),
        _TWO_CHECKS.replace('== "taken"', "== (text := 'taken')"),
        _TWO_CHECKS.replace('"taken"', '"taken", "why it matters"'),
        _TWO_CHECKS.replace('== "taken"', "== (yield)"),
        "Refused = desk.record_type\n" + _TWO_CHECKS,
        _TWO_CHECKS.replace("assert result.reason ==", "assert result.reason.lower() =="),
        _TWO_CHECKS.replace("assert result.reason", "desk.close()\nassert result.reason"),
        _TWO_CHECKS.replace("isinstance(result, Refused)", "isinstance(result, (Refused, Seat))"),
        _TWO_CHECKS.replace(' == "taken"', ""),
        'assert isinstance(book(), Refused)\nassert book().reason == "taken"\nassert book().seat == "4A"',
    ],
)
def test_other_assertions_are_silent(tmp_path: Path, body: str) -> None:
    assert _findings(tmp_path, _DATACLASS, body) == []


def test_production_code_is_silent(tmp_path: Path) -> None:
    assert _findings(tmp_path, _DATACLASS, _TWO_CHECKS, name="app/checks.py") == []


@pytest.mark.parametrize(
    ("fields", "checks", "expected"),
    [
        ("reason: str", 'assert x.reason == "taken"', 'reason="taken"'),
        ("reason: str", 'assert x.reason == (\n    "ta"\n    "ken"\n)', 'reason="ta"\n        "ken"'),
        ("reason: str", 'assert x.reason == ("ä" if desk else "b")', 'reason="ä" if desk else "b"'),
        ("seat: Seat | None", "assert x.seat is None", "seat=None"),
        ("seat: Seat", "assert x.seat == Seat.AISLE", "seat=Seat.AISLE"),
        ("final: bool", "assert x.final", "final=True"),
        ("final: bool\n    paid: bool", "assert not x.final\nassert x.paid is True", "final=False, paid=True"),
    ],
)
@pytest.mark.parametrize("value", ["result", "desk.answer"])
def test_the_suggestion_builds_the_expected_record(
    tmp_path: Path, fields: str, checks: str, expected: str, value: str
) -> None:
    records = f"class Seat(StrEnum):\n    AISLE = 'aisle'\n@dataclass\nclass Refused:\n    {fields}\n"
    body = f"assert isinstance({value}, Refused)\n{checks.replace('x.', f'{value}.')}\nassert desk.open"
    [finding] = _findings(tmp_path, records, body)
    source = finding.path.read_text(encoding="utf-8")

    fixed = apply_fixes(source, [replace(fix, safety=AutofixPolicy.SAFE) for fix in finding.fixes])
    finding.path.write_text(fixed, encoding="utf-8")

    assert [fix.safety for fix in finding.fixes] == [AutofixPolicy.SUGGESTION]
    assert fixed.endswith(f"def test_refused():\n    assert {value} == Refused({expected})\n    assert desk.open\n")
    assert analyze([PreferWholeOutcomeAssertion.id], [finding.path, tmp_path / "app/booking.py"]) == []


def test_a_comment_between_the_assertions_withholds_the_suggestion(tmp_path: Path) -> None:
    body = _TWO_CHECKS.replace("assert result.seat", "# the seat was free\nassert result.seat")

    [finding] = _findings(tmp_path, _DATACLASS, body)

    assert finding.fixes == ()
