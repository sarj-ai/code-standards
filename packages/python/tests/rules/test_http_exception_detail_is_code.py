from __future__ import annotations

from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.http_exception_detail_is_code import HttpExceptionDetailIsCode


_PATH = Path("app/tickets.py")
_HEADER = "from fastapi import HTTPException, status\n"


def _check(source: str, path: Path = _PATH) -> list[int]:
    return [issue.line for issue in HttpExceptionDetailIsCode().check(path, _HEADER + source)]


@pytest.mark.parametrize(
    "source",
    [
        pytest.param("raise HTTPException(status_code=400, detail='Ticket is closed')\n", id="sentence"),
        pytest.param("raise HTTPException(400, 'Ticket is closed')\n", id="positional-detail"),
        pytest.param("raise HTTPException(status_code=409, detail='Closed')\n", id="capitalised-word"),
        pytest.param("raise HTTPException(status_code=400, detail=f'Ticket {ticket_id} closed')\n", id="f-string"),
        pytest.param("raise HTTPException(status_code=400, detail='Ticket %s closed' % ticket_id)\n", id="percent"),
        pytest.param("raise HTTPException(status_code=400, detail='Ticket ' + ticket_id)\n", id="concatenation"),
        pytest.param(
            "raise HTTPException(status_code=400, detail='Ticket ' + ticket_id + code)\n",
            id="multi-term-concatenation",
        ),
        pytest.param(
            "raise HTTPException(status_code=400, detail='Ticket is closed' if closed else ErrorCode.LOCKED)\n",
            id="conditional-prose-body",
        ),
        pytest.param(
            "raise HTTPException(status_code=400, detail=ErrorCode.LOCKED if locked else 'Ticket is closed')\n",
            id="conditional-prose-orelse",
        ),
        pytest.param(
            "raise HTTPException(status_code=400, detail=f'{Code.CLOSED}; try again')\n", id="code-plus-prose"
        ),
        pytest.param(
            "raise HTTPException(status_code=400, detail='Ticket {} closed'.format(ticket_id))\n", id="format"
        ),
        pytest.param("raise HTTPException(status_code=400, detail='not found.')\n", id="sentence-punctuation"),
        pytest.param("raise HTTPException(status_code=403)\n", id="403-without-detail"),
        pytest.param("raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR)\n", id="500-constant"),
        pytest.param("raise HTTPException(500)\n", id="500-positional"),
        pytest.param("raise HTTPException(status_code=403, detail='Forbidden')\n", id="403-sentence"),
    ],
)
def test_reports(source: str) -> None:
    assert _check(source) == [2]


@pytest.mark.parametrize(
    "source",
    [
        pytest.param("raise HTTPException(status_code=400, detail=TicketError.CLOSED)\n", id="enum-member"),
        pytest.param("raise HTTPException(status_code=400, detail=error_code)\n", id="variable"),
        pytest.param("raise HTTPException(status_code=400, detail=f'{Code.CLOSED}')\n", id="f-string-of-code"),
        pytest.param(
            "raise HTTPException(status_code=400, detail=f'ticket_{kind}_closed')\n", id="f-string-code-parts"
        ),
        pytest.param("raise HTTPException(status_code=400, detail='ticket_%s' % kind)\n", id="percent-code"),
        pytest.param("raise HTTPException(status_code=400, detail=prefix + code)\n", id="concatenated-names"),
        pytest.param(
            "raise HTTPException(status_code=400, detail='ticket_' + kind + '_closed')\n",
            id="multi-term-concat-code",
        ),
        pytest.param(
            "raise HTTPException(status_code=400, detail='ticket_closed' if closed else 'ticket_locked')\n",
            id="conditional-literal-codes",
        ),
        pytest.param("raise HTTPException(status_code=400, detail={'code': 'ticket_closed'})\n", id="structured"),
        pytest.param("raise HTTPException(status_code=400, detail=build_detail())\n", id="call"),
        pytest.param("raise HTTPException(status_code=409, detail='ticket_closed')\n", id="snake-case-code"),
        pytest.param("raise HTTPException(status_code=409, detail='ticket.closed')\n", id="dotted-code"),
        pytest.param("raise HTTPException(status_code=403, detail=Code.DENIED)\n", id="403-with-code"),
        pytest.param("raise HTTPException(status_code=500, detail='internal_error')\n", id="500-literal-code"),
        pytest.param("raise HTTPException(status_code=400)\n", id="400-without-detail"),
        pytest.param("raise HTTPException(status_code=404)\n", id="404-owned-elsewhere"),
        pytest.param("raise HTTPException(status_code=code)\n", id="unknown-status"),
        pytest.param("raise HTTPException(**kwargs)\n", id="unpacked-keywords"),
        pytest.param("raise HTTPException(403, *rest)\n", id="unpacked-positional"),
        pytest.param("raise HTTPException(status_code=403, **details)\n", id="403-unpacked"),
        pytest.param("raise HTTPException(403)  # sarj-noqa: SARJ692 -- legacy\n", id="suppressed"),
    ],
)
def test_near_misses(source: str) -> None:
    assert not _check(source)


def test_diagnostic_metadata() -> None:
    diagnostics = HttpExceptionDetailIsCode().check(
        _PATH, _HEADER + "raise HTTPException(status_code=400, detail='Ticket is closed')\n"
    )

    assert diagnostics[0].severity is Severity.ERROR
    assert not diagnostics[0].fixes


@pytest.mark.parametrize(("path", "prefix"), [("tests/test_tickets.py", ""), ("app/tickets.py", "# @generated\n")])
def test_file_exclusions(path: str, prefix: str) -> None:
    source = prefix + _HEADER + "raise HTTPException(status_code=403)\n"

    assert not HttpExceptionDetailIsCode().check(Path(path), source)


@pytest.mark.parametrize(
    "detail",
    [
        pytest.param("'TICKET_CLOSED'", id="upper-snake"),
        pytest.param("'ticketClosed'", id="camel-case"),
        pytest.param("'tickets/closed'", id="path-like"),
        pytest.param("'tickets.closed'", id="dotted"),
    ],
)
def test_whitespace_free_codes_are_accepted(detail: str) -> None:
    assert not _check(f"raise HTTPException(status_code=400, detail={detail})\n")


def test_single_capitalized_word_is_prose() -> None:
    assert _check("raise HTTPException(status_code=400, detail='Forbidden')\n")


def test_detail_none_counts_as_missing() -> None:
    assert _check("raise HTTPException(status_code=403, detail=None)\n")
    assert not _check("raise HTTPException(status_code=400, detail=None)\n")


def test_status_is_resolved_through_imports() -> None:
    source = "from http import HTTPStatus as H\nraise HTTPException(status_code=H.FORBIDDEN)\n"

    assert _check(source)


def test_exception_text_in_500_is_left_to_the_500_detail_rule() -> None:
    source = (
        "try:\n    work()\nexcept ValueError as exc:\n"
        "    raise HTTPException(status_code=500, detail=f'Failed: {exc}') from exc\n"
    )

    assert not _check(source)


def test_service_modules_are_left_to_the_services_rule() -> None:
    source = "raise HTTPException(status_code=400, detail='Ticket is closed')\n"

    assert not _check(source, Path("app/services/tickets.py"))
    assert _check(source)


def test_documented_examples() -> None:
    verify_native_rule(HttpExceptionDetailIsCode, analyze)
