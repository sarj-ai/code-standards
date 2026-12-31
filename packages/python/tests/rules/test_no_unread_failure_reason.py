from typing import TYPE_CHECKING, Final

import pytest

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rules.no_unread_failure_reason import NoUnreadFailureReason


if TYPE_CHECKING:
    from pathlib import Path


_IMPORTS: Final = (
    "from dataclasses import dataclass, field\n"
    "from typing import Annotated, ClassVar, Literal, NamedTuple, Optional\n"
    "from pydantic import BaseModel, Field\n"
)
_REFUSED: Final = _IMPORTS + "@dataclass(frozen=True)\nclass Refused:\n    reason: str\n"
_TEST: Final = "from app.booking import Refused, book, desk\n"
_CHECK: Final = _TEST + "def test_refused():\n    assert isinstance(book(), Refused)\n"


def _lines(root: Path, records: str, test: str, name: str = "tests/test_booking.py", results: str = "") -> list[int]:
    sources = {"app/__init__.py": "", "app/booking.py": records, "app/results.py": results, name: test}
    for path, source in sources.items():
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(source, encoding="utf-8")
    return [finding.line for finding in analyze([NoUnreadFailureReason.id], [root / path for path in sources])]


@pytest.mark.parametrize(
    "body",
    [
        "assert isinstance(book(), Refused)",
        "assert isinstance(desk.book(), Refused)",
        'assert isinstance(book(), Refused), "the seat is taken"',
        "result = book(); assert isinstance(result, Refused)",
        "result = book(); assert isinstance(result.answer, Refused); assert result.count == 1",
        "assert isinstance(book(), Refused); assert isinstance(book(1), Refused) is False",
        "for seat in 'ab': assert isinstance(book(seat), Refused)",
        "if desk: assert isinstance(book(), Refused)",
        "assert isinstance(book(desk), Refused); assert desk.count == 1",
        "seat = book(); assert isinstance(seat, str); assert isinstance(desk.cancel(seat), Refused)",
        "assert isinstance(book(error), Refused); assert isinstance(error, ValueError)",
    ],
)
def test_a_refusal_checked_only_by_its_type_is_reported(tmp_path: Path, body: str) -> None:
    found = _lines(tmp_path, _REFUSED, f"{_TEST}def test_refused():\n    " + body.replace("; ", "\n    ") + "\n")

    assert len(found) == 1


def test_awaited_results_methods_and_case_tables_are_reported(tmp_path: Path) -> None:
    test = (
        "import pytest\n" + _TEST + "class TestBooking:\n"
        '    @pytest.mark.parametrize("seat", ["4A", "4B"])\n'
        "    async def test_refused(self, seat):\n"
        "        assert isinstance(await book(seat), Refused)\n"
    )

    assert _lines(tmp_path, _REFUSED, test) == [6]


@pytest.mark.parametrize(
    "body",
    [
        'assert book() == Refused("the seat is taken")',
        "result = book(); assert isinstance(result, Refused); assert result.reason == 'the seat is taken'",
        "result = book(); assert isinstance(result, Refused); assert 'taken' in str(result)",
        "result = book(); assert isinstance(result.answer, Refused); assert result.answer.reason == 'taken'",
        "result = book(); assert isinstance(result.answer, Refused); assert result == desk",
        "assert isinstance(book(), Refused); assert book().reason == 'taken'",
        "error = desk(); assert isinstance(error, ValueError); assert isinstance(book(error), Refused)",
        "error = desk(); assert isinstance(error, ValueError); assert isinstance(book(error=error), Refused)",
        "assert not isinstance(book(), Refused)",
        "assert isinstance(book(), Refused) is False",
        "assert isinstance(book(), Refused) or desk",
        "assert isinstance(book(), (Refused, str))",
        "assert isinstance(book(), Refused | str)",
        "assert isinstance(book()[0], Refused)",
        "isinstance(book(), Refused)",
        "check = lambda: isinstance(book(), Refused)",
        "def refused(): assert isinstance(book(), Refused)",
    ],
)
def test_a_test_that_reads_the_result_or_asks_something_else_is_silent(tmp_path: Path, body: str) -> None:
    test = f"{_TEST}def test_refused():\n    " + body.replace("; ", "\n    ") + "\n"

    assert _lines(tmp_path, _REFUSED, test) == []


@pytest.mark.parametrize(
    "record",
    [
        "@dataclass\nclass Refused:\n    reason: str\n",
        "class Refused(BaseModel):\n    type: Literal['refused'] = 'refused'\n    reason: str\n",
        "class Refused(BaseModel):\n    reason: str = Field(max_length=80)\n",
        "class Refused(BaseModel):\n    reason: str = ...\n",
        "class Refused(BaseModel):\n    reason: str = Field(..., max_length=80)\n",
        "class Refused(BaseModel):\n    reason: 'str'\n",
        "class Refused(BaseModel):\n    reason: Literal['taken', 'closed']\n",
        "class Answer(BaseModel):\n    pass\nclass Refused(Answer):\n    error: str\n",
        "class Refused(NamedTuple):\n    error_type: str\n",
        "class Refused[E](BaseModel):\n    error: E\n",
        "@dataclass\nclass Refused:\n    warning_message: str\n",
        "@dataclass\nclass Refused:\n    failure_reason: str = field(repr=False)\n",
        "@dataclass\nclass Refused:\n    reason: str | None\n    error: str\n",
    ],
)
def test_every_record_that_must_say_why_counts(tmp_path: Path, record: str) -> None:
    assert _lines(tmp_path, _IMPORTS + record, _CHECK) == [3]


@pytest.mark.parametrize(
    "record",
    [
        "@dataclass\nclass Refused:\n    pass\n",
        "@dataclass\nclass Refused:\n    seat: str\n",
        "@dataclass\nclass Refused:\n    reasonable: str\n",
        "@dataclass\nclass Refused:\n    reason: str = 'refused'\n",
        "@dataclass\nclass Refused:\n    reason: str = field(default='refused')\n",
        "class Refused(BaseModel):\n    reason: str = Field('refused')\n",
        "class Refused(BaseModel):\n    reason: str = Field(default_factory=str)\n",
        "class Refused(BaseModel):\n    reason: str = make()\n",
        "class Refused(BaseModel):\n    reason: str = Field(**options)\n",
        "@dataclass\nclass Refused:\n    reason: str | None\n",
        "@dataclass\nclass Refused:\n    reason: Optional[str]\n",
        "@dataclass\nclass Refused:\n    reason: ClassVar[str]\n",
        "@dataclass\nclass Refused:\n    reason: Literal['taken']\n",
        "@dataclass\nclass Refused:\n    reason: Literal[Why.TAKEN]\n",
        "@dataclass\nclass Refused:\n    reason: 'str | None'\n",
        "@dataclass\nclass Refused:\n    reason: 'str |'\n",
        "class Refused(BaseModel):\n    reason: Annotated[str, Field(default='refused')]\n",
        "class Refused:\n    reason: str\n",
        "class Refused(Exception):\n    reason: str\n",
        "if options:\n    @dataclass\n    class Refused:\n        reason: str\n",
        "@dataclass\nclass Refused:\n    reason: str\n@dataclass\nclass Refused:\n    seat: str\n",
    ],
)
def test_a_record_that_need_not_say_why_is_silent(tmp_path: Path, record: str) -> None:
    assert _lines(tmp_path, _IMPORTS + record, _CHECK) == []


def test_a_reexported_record_is_followed_to_its_module(tmp_path: Path) -> None:
    assert _lines(tmp_path, "from app.results import Refused\n", _CHECK, results=_REFUSED) == [3]


def test_a_record_declared_in_the_test_module_counts(tmp_path: Path) -> None:
    test = _REFUSED + "def test_refused(book):\n    assert isinstance(book(), Refused)\n"

    assert _lines(tmp_path, "", test) == [8]


def test_a_record_of_a_library_is_unknown(tmp_path: Path) -> None:
    test = "from booking_sdk import Refused\ndef test_refused(book):\n    assert isinstance(book(), Refused)\n"

    assert _lines(tmp_path, "", test) == []


@pytest.mark.parametrize(
    "header",
    [
        "def check_refused():",
        "@given(seats)\ndef test_refused():",
        "def isinstance(*_): ...\ndef test_refused():",
    ],
)
def test_helpers_property_tests_and_a_shadowed_isinstance_are_silent(tmp_path: Path, header: str) -> None:
    test = f"from hypothesis import given\n{_TEST}{header}\n    assert isinstance(book(), Refused)\n"

    assert _lines(tmp_path, _REFUSED, test) == []


def test_production_code_is_silent(tmp_path: Path) -> None:
    assert _lines(tmp_path, _REFUSED, _CHECK, name="app/checks.py") == []


def test_the_message_names_the_record_and_its_field(tmp_path: Path) -> None:
    path = tmp_path / "test_booking.py"
    path.write_text(_REFUSED + "def test_refused(book):\n    assert isinstance(book(), Refused)\n", encoding="utf-8")

    [finding] = analyze([NoUnreadFailureReason.id], [path])

    assert finding.message == (
        "`Refused` says why in `reason`, but this test never reads it, so another failure passes too. "
        "Compare the value: `assert ... == Refused(reason=...)`."
    )
