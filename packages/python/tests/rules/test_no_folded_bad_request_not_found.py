from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rules.no_folded_bad_request_not_found import NoFoldedBadRequestNotFound


def _lines(source: str, path: str = "client.py") -> list[int]:
    return [finding.line for finding in NoFoldedBadRequestNotFound().check(Path(path), source)]


def test_documented_examples() -> None:
    verify_native_rule(NoFoldedBadRequestNotFound, analyze)


@pytest.mark.parametrize(
    "condition",
    [
        pytest.param("status in (400, 404)", id="tuple"),
        pytest.param("status in [404, 400, 500]", id="list-with-extra"),
        pytest.param("status in {HTTPStatus.BAD_REQUEST, HTTPStatus.NOT_FOUND}", id="http-status"),
        pytest.param("status in (status.HTTP_400_BAD_REQUEST, status.HTTP_404_NOT_FOUND)", id="starlette"),
        pytest.param("status in {httpx.codes.BAD_REQUEST, httpx.codes.NOT_FOUND}", id="httpx"),
        pytest.param("status in (requests.codes.bad_request, requests.codes.not_found)", id="requests"),
        pytest.param("status in {http.HTTPStatus.BAD_REQUEST, http.HTTPStatus.NOT_FOUND}", id="qualified-owner"),
        pytest.param("status in frozenset({400, 404})", id="inline-frozenset"),
        pytest.param("code == 400 or code == 404", id="equality-chain"),
        pytest.param("(code := response.status_code) == 400 or code == 404", id="walrus-chain"),
        pytest.param("ready and (code == 404 or code == 400)", id="nested-chain"),
    ],
)
def test_reports_folded_conditions(condition: str) -> None:
    assert _lines(f"if {condition}:\n    pass\n") == [1]


def test_reports_match_or_pattern() -> None:
    source = "match status:\n    case 400 | 404:\n        pass\n"
    assert _lines(source) == [2]


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            "if r.status_code in {400, 403, 404}:\n"
            "    call_id = None\n"
            "    msg = f'rejected ({r.status_code.value})'\n"
            "    raise RunError(msg)\n",
            id="message-variable",
        ),
        pytest.param("if (code := r.status) in (400, 404):\n    raise RunError(code)\n", id="walrus"),
        pytest.param("if ready and (code == 400 or code == 404):\n    raise RunError(code)\n", id="nested-chain"),
        pytest.param("match r.status:\n    case 400 | 404:\n        raise RunError(r.status)\n", id="match"),
    ],
)
def test_allows_a_rejection_that_reports_its_status(source: str) -> None:
    assert _lines(source) == []


@pytest.mark.parametrize(
    "source",
    [
        pytest.param("if code in (400, 404):\n    raise RunError('failed')\n", id="status-dropped"),
        pytest.param("if code in (400, 404):\n    raise RecordNotFoundError(code)\n", id="not-found-error"),
        pytest.param("if code in (400, 404):\n    raise HTTPException(404, detail=str(code))\n", id="not-found-status"),
        pytest.param("if code in (400, 404):\n    log(code)\n    return None\n", id="logged-only"),
        pytest.param("if not (code in (400, 404)):\n    raise RunError(code)\n", id="negated"),
        pytest.param("if code in (400, 404):\n    if strict:\n        raise RunError(code)\n", id="conditional-raise"),
        pytest.param(
            "if code in (400, 404):\n    if optional:\n        return None\n    raise RunError(code)\n",
            id="early-return",
        ),
        pytest.param(
            "if code in (400, 404):\n    msg = f'record not found: {code}'\n    raise RunError(msg)\n",
            id="not-found-message",
        ),
        pytest.param(
            "if code in (400, 404):\n    code = None\n    raise RunError('failed')\n", id="status-overwritten"
        ),
        pytest.param("if code in (400, 404):\n    pass\nelse:\n    raise RunError(code)\n", id="else-raises"),
    ],
)
def test_reports_a_branch_that_hides_the_rejection(source: str) -> None:
    assert _lines(source) == [1]


def test_one_finding_per_condition() -> None:
    assert _lines("if status in (400, 404) or code == 400 or code == 404:\n    pass\n") == [1]


@pytest.mark.parametrize(
    "source",
    [
        pytest.param("if status == 404:\n    pass\nelif status == 400:\n    raise ValueError\n", id="separate"),
        pytest.param("if status in (401, 404):\n    pass\n", id="other-pair"),
        pytest.param("if a == 400 or b == 404:\n    pass\n", id="different-subjects"),
        pytest.param("if status in ('400', '404'):\n    pass\n", id="string-codes"),
        pytest.param("if status in CODES:\n    pass\n", id="named-collection"),
        pytest.param("if status in (Other.BAD_REQUEST, Other.NOT_FOUND):\n    pass\n", id="unknown-owner"),
        pytest.param("if status == 400 and retry == 404:\n    pass\n", id="and-chain"),
        pytest.param("if status in (400,\n", id="syntax-error"),
    ],
)
def test_allows_separate_or_unrelated_statuses(source: str) -> None:
    assert _lines(source) == []


def test_skips_test_modules() -> None:
    assert _lines("CASES = [s for s in (1,) if s in (400, 404)]\n", path="tests/test_client.py") == []
