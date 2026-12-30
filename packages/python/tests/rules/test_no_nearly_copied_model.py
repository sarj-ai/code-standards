from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Diagnostic, Severity
from sarj_python_lint.rules.no_nearly_copied_model import NoNearlyCopiedModel


_SHARED = ("title: str", "body: str", "team: str", "priority: int", "due_at: str | None", "is_private: bool = False")


def _check(source: str, path: str = "app/ticket.py") -> list[Diagnostic]:
    return NoNearlyCopiedModel().check(Path(path), source)


def _model(name: str, *fields: str, base: str = "BaseModel", first: str = "    model_config = ConfigDict()") -> str:
    return "\n".join((f"class {name}({base}):", first, *(f"    {field}" for field in fields), ""))


def _module(*classes: str) -> str:
    return "\n".join(("from pydantic import BaseModel, ConfigDict, Field", *classes))


def test_documented_examples() -> None:
    verify_native_rule(NoNearlyCopiedModel, analyze)


def test_reports_models_that_repeat_most_fields(subtests: pytest.Subtests) -> None:
    original = _model("NewTicket", *_SHARED)
    sources = {
        "three-added-fields": _module(original, _model("Ticket", "id: str", *_SHARED, "a: int", "b: int")),
        "three-missing-fields": _module(_model("Ticket", *_SHARED, "a: int", "b: int", "c: int"), original),
        "one-field-of-another-type": _module(
            _model("Ticket", *_SHARED, "secret: str"), _model("TicketRow", *_SHARED, "secret: bytes")
        ),
        "no-difference": _module(original, _model("OldTicket", *_SHARED)),
        "another-order": _module(original, _model("Ticket", *reversed(_SHARED), "id: str")),
        "another-config": _module(
            original, _model("Ticket", *_SHARED, "id: str", first="    model_config = ConfigDict(frozen=True)")
        ),
        "more-fields-with-other-defaults": _module(
            _model("Ticket", *_SHARED, *(f"{name}: bool = False" for name in "abcd")),
            _model("TicketRow", *_SHARED, *(f"{name}: bool" for name in "abcd")),
        ),
        "quoted-annotation": _module(original, _model("Ticket", "title: 'str'", *_SHARED[1:], "id: str")),
        "same-local-base": _module(
            _model("_Wire"),
            _model("Add", *_SHARED, base="_Wire"),
            _model("Replace", *_SHARED, "old: str", base="_Wire"),
        ),
        "qualified-base": "import pydantic\n"
        + _model("NewTicket", *_SHARED, base="pydantic.BaseModel")
        + _model("Ticket", *_SHARED, "id: str", base="pydantic.BaseModel"),
    }
    for name, source in sources.items():
        with subtests.test(name):
            assert [(item.code, item.severity) for item in _check(source)] == [("SARJ837", Severity.WARNING)]


def test_names_the_closest_earlier_model_and_what_differs() -> None:
    source = _module(
        _model("Draft", *_SHARED, "note: str"),
        _model("NewTicket", *_SHARED, "a: int", "b: int"),
        _model("Ticket", "id: str", *_SHARED, "a: int", "b: int"),
    )

    draft, ticket = _check(source)

    assert (draft.line, draft.col) == (12, 1)
    assert draft.message.startswith(
        "`NewTicket` declares 6 fields exactly as `Draft` does. The two differ in `a`, `b`, `note`."
    )
    assert ticket.message.startswith("`Ticket` declares 8 fields exactly as `NewTicket` does. The two differ in `id`.")


def test_stays_silent_on_near_misses(subtests: pytest.Subtests) -> None:
    original = _model("NewTicket", *_SHARED)
    sources = {
        "inherits": _module(original, _model("Ticket", "id: str", base="NewTicket")),
        "inherits-and-narrows": _module(original, _model("Ticket", *_SHARED, "id: str", base="NewTicket")),
        "five-shared-fields": _module(_model("NewTicket", *_SHARED[:5]), _model("Ticket", *_SHARED[:5], "id: str")),
        "fields-that-every-record-has": _module(
            _model("Industry", *_SHARED[:4], "id: str", "created_at: datetime", "updated_at: datetime"),
            _model(
                "Template", *_SHARED[:4], "id: str", "created_at: datetime", "updated_at: datetime", "industry: str"
            ),
        ),
        "four-different-fields": _module(original, _model("Ticket", *_SHARED, "a: int", "b: int", "c: int", "d: int")),
        "four-fields-of-another-type": _module(
            _model("NewTicket", *_SHARED, "a: int", "b: int", "c: int", "d: int"),
            _model("Ticket", *_SHARED, "a: str", "b: str", "c: str", "d: str"),
        ),
        "same-names-other-types": _module(
            original, _model("TicketFilter", *(f"{field.partition(':')[0]}: list[str]" for field in _SHARED))
        ),
        "other-defaults": _module(
            original, _model("TicketPatch", *(f"{field.partition(' = ')[0]} = Field(alias='x')" for field in _SHARED))
        ),
        "other-base": _module(_model("_Wire"), original, _model("Ticket", *_SHARED, "id: str", base="_Wire")),
        "class-variables": _module(
            _model("A", *(f"{field.partition(':')[0]}: ClassVar[str] = ''" for field in _SHARED)),
            _model("B", *(f"{field.partition(':')[0]}: ClassVar[str] = ''" for field in _SHARED)),
        ),
        "generic": _module(original, _model("Ticket[T]", *_SHARED, "id: T")),
        "not-a-model": _module(
            _model("NewTicket", *_SHARED, base="TypedDict"), _model("Ticket", *_SHARED, "id: str", base="TypedDict")
        ),
    }
    for name, source in sources.items():
        with subtests.test(name):
            assert _check(source) == []


def test_many_models_are_compared_quickly() -> None:
    classes = [
        _model(f"Model{number}", *(f"field_{number}_{index}: str" for index in range(8))) for number in range(300)
    ]

    assert _check(_module(*classes)) == []


def test_compares_a_union_that_is_deeper_than_the_recursion_limit() -> None:
    union = " | ".join(["str"] * 3000)
    original = _model("NewTicket", *_SHARED, f"value: {union} | None")

    (finding,) = _check(_module(original, _model("Ticket", *_SHARED, f"value: {union} | None", "id: str")))
    (other,) = _check(_module(original, _model("Ticket", *_SHARED, f"value: {union} | int")))

    assert "declares 7 fields" in finding.message
    assert "The two differ in `value`." in other.message


def test_tests_stay_silent() -> None:
    source = _module(_model("NewTicket", *_SHARED), _model("Ticket", *_SHARED, "id: str"))

    assert _check(source, "tests/test_ticket.py") == []


def test_suppression_applies() -> None:
    copy = _model("TicketV2", *_SHARED).replace(":", ":  # sarj-noqa: SARJ837 -- each wire version changes alone", 1)

    assert _check(_module(_model("TicketV1", *_SHARED), copy)) == []
