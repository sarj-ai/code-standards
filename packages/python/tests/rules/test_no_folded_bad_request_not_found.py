from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rules.no_folded_bad_request_not_found import NoFoldedBadRequestNotFound


def _lines(source: str, path: str = "client.py") -> list[int]:
    return [finding.line for finding in NoFoldedBadRequestNotFound().check(Path(path), source)]


def test_documented_examples() -> None:
    verify_native_rule(NoFoldedBadRequestNotFound, analyze)


def test_reports_folded_conditions(subtests: pytest.Subtests) -> None:
    for case, condition in [
        ("tuple", "status in (400, 404)"),
        ("list-with-extra", "status in [404, 400, 500]"),
        ("http-status", "status in {HTTPStatus.BAD_REQUEST, HTTPStatus.NOT_FOUND}"),
        ("starlette", "status in (status.HTTP_400_BAD_REQUEST, status.HTTP_404_NOT_FOUND)"),
        ("httpx", "status in {httpx.codes.BAD_REQUEST, httpx.codes.NOT_FOUND}"),
        ("requests", "status in (requests.codes.bad_request, requests.codes.not_found)"),
        ("qualified-owner", "status in {http.HTTPStatus.BAD_REQUEST, http.HTTPStatus.NOT_FOUND}"),
        ("inline-frozenset", "status in frozenset({400, 404})"),
        ("equality-chain", "code == 400 or code == 404"),
        ("walrus-chain", "(code := response.status_code) == 400 or code == 404"),
        ("nested-chain", "ready and (code == 404 or code == 400)"),
        ("mixed-chain", "code == 400 or code in (404, 410)"),
        ("nested-mixed-chain", "code in (400, 422) or (code == 404 or code == 410)"),
        ("membership-in-chain", "ready or code in (400, 404)"),
        ("with-success", "code in (200, 204, 400, 404)"),
        ("success-without-failure", "deleting and code in (200, 400, 404)"),
        ("success-with-other-equality", "method == 'DELETE' and code in (200, 400, 404)"),
        ("failure-without-success", "outcome == 'FAILURE' and code in (400, 404)"),
        ("failure-in-chain", "outcome == 'FAILURE' or code in (200, 400, 404)"),
        ("not-failure", "outcome != 'FAILURE' and code in (200, 400, 404)"),
        ("not-found-outcome", "outcome == 'NOT_FOUND_FAILURE' and code in (200, 400, 404)"),
        ("no-error", "error == 'NO_ERROR' and code in (200, 400, 404)"),
        ("second-subject", "outcome == 'FAILURE' and (a in (200, 400, 404) or b in (400, 404))"),
    ]:
        with subtests.test(case):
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


def test_reports_a_branch_that_hides_the_rejection(subtests: pytest.Subtests) -> None:
    for case, source in [
        ("status-dropped", "if code in (400, 404):\n    raise RunError('failed')\n"),
        ("not-found-error", "if code in (400, 404):\n    raise RecordNotFoundError(code)\n"),
        ("not-found-status", "if code in (400, 404):\n    raise HTTPException(404, detail=str(code))\n"),
        ("logged-only", "if code in (400, 404):\n    log(code)\n    return None\n"),
        ("negated", "if not (code in (400, 404)):\n    raise RunError(code)\n"),
        ("conditional-raise", "if code in (400, 404):\n    if strict:\n        raise RunError(code)\n"),
        ("early-return", "if code in (400, 404):\n    if optional:\n        return None\n    raise RunError(code)\n"),
        (
            "not-found-message",
            "if code in (400, 404):\n    msg = f'record not found: {code}'\n    raise RunError(msg)\n",
        ),
        ("status-overwritten", "if code in (400, 404):\n    code = None\n    raise RunError('failed')\n"),
        ("second-subject-dropped", "if a in (400, 404) or b in (400, 404):\n    raise RunError(a)\n"),
        ("else-raises", "if code in (400, 404):\n    pass\nelse:\n    raise RunError(code)\n"),
    ]:
        with subtests.test(case):
            assert _lines(source) == [1]


@pytest.mark.parametrize(
    "condition",
    [
        pytest.param("reply.Status == 'FAILURE' and status in {200, 400, 401, 404}", id="string"),
        pytest.param("status in {200, 400, 404} and reply.outcome == Outcome.REJECTED", id="enum-member"),
        pytest.param("outcome == 'failed' and status in {HTTPStatus.CREATED, 400, 404}", id="named-success"),
        pytest.param("outcome == 'declined' and (status == 200 or status in {400, 404})", id="mixed-chain"),
    ],
)
def test_allows_a_reply_that_says_it_failed_whatever_its_status(condition: str) -> None:
    assert _lines(f"declined = {condition}\n") == []


@pytest.mark.parametrize(
    "condition",
    [
        pytest.param("status in (400, 404) or code == 400 or code == 404", id="two-subjects"),
        pytest.param("status == 410 or status in (400, 404)", id="membership-last"),
        pytest.param("ready or (status in (400, 404) or status == 410)", id="nested"),
    ],
)
def test_one_finding_per_condition(condition: str) -> None:
    assert _lines(f"if {condition}:\n    pass\n") == [1]


def test_allows_separate_or_unrelated_statuses(subtests: pytest.Subtests) -> None:
    for case, source in [
        ("separate", "if status == 404:\n    pass\nelif status == 400:\n    raise ValueError\n"),
        ("other-pair", "if status in (401, 404):\n    pass\n"),
        ("different-subjects", "if a == 400 or b == 404:\n    pass\n"),
        ("string-codes", "if status in ('400', '404'):\n    pass\n"),
        ("named-collection", "if status in CODES:\n    pass\n"),
        ("unknown-owner", "if status in (Other.BAD_REQUEST, Other.NOT_FOUND):\n    pass\n"),
        ("and-chain", "if status == 400 and retry == 404:\n    pass\n"),
        ("different-subjects-mixed", "if a == 400 or b in (404, 410):\n    pass\n"),
        ("syntax-error", "if status in (400,\n"),
    ]:
        with subtests.test(case):
            assert _lines(source) == []


def test_skips_test_modules() -> None:
    assert _lines("CASES = [s for s in (1,) if s in (400, 404)]\n", path="tests/test_client.py") == []
