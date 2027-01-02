from __future__ import annotations

import json
import time
from typing import TYPE_CHECKING

import pytest
from typer.testing import CliRunner

from sarj_standards.cli.main import build_app, cmd_squash_message
from sarj_standards.libs.repository.squash_message import MAXIMUM_MESSAGE_BYTES, PullRequestText, squash_message


if TYPE_CHECKING:
    from collections.abc import Sequence


_CLAUDE = "Co-Authored-By: Claude Code <noreply@example.invalid>"
_SESSION_URL = "https://claude.ai/code/session_Example123"
_SESSION = f"Claude-Session: {_SESSION_URL}"


def _message(body: str, commit_bodies: Sequence[str] = (), *, commit_author: str = "octo") -> str:
    author = {"login": commit_author, "name": "Commit Author", "email": f"{commit_author}@example.invalid"}
    return squash_message(
        PullRequestText.model_validate(
            {
                "author": {"login": "octo"},
                "body": body,
                "commits": [{"messageBody": text, "authors": [author]} for text in commit_bodies],
            }
        )
    )


def test_keeps_the_reason_risk_and_proof_and_drops_what_only_reviewers_need() -> None:
    body = """<!-- Keep the three sections. -->
## What & why

<!-- State the problem. -->
A null name was read out as "None".

![before](https://example.invalid/a.png)

## Scope accounting
| File | Reason |
|---|---|
| a.py | required |

## Risk and rollback
Low. Revert to roll back.

## Promotion prerequisites
None

## Test evidence

| | Before | After |
|---|---|---|
| "Hello None" | 1 | 0 |

🤖 Generated with [Claude Code](https://claude.com/claude-code)

<!-- codesmith:footer -->
---
<sup>Open in codesmith</sup>
<!-- /codesmith:footer -->
"""

    assert (
        _message(body)
        == """A null name was read out as "None".

Risk and rollback:
Low. Revert to roll back.

Test evidence:
| | Before | After |
|---|---|---|
| "Hello None" | 1 | 0 |
"""
    )


@pytest.mark.parametrize(
    "card",
    [
        pytest.param(
            "## Merge Risk\n\n**Merge risk: low**\n\n**Alignment:** good ✅  \n**Error detection:** N/A ✅", id="bold"
        ),
        pytest.param(
            "## Merge Risk\n\n**Merge risk** low\n\n- **Impact** medium 👀\n- **Verification** good ✅", id="list"
        ),
        pytest.param("Merge Risk: Low  \nAlignment: decent 👀\nImpact: Small ✅", id="no-heading"),
        pytest.param(
            "## Merge Risk\nMerge Risk: low\nAlignment: good ✅\nError detection: decent 👀\n<!-- hidden footer -->",
            id="hidden-footer",
        ),
    ],
)
def test_a_card_of_one_word_ratings_is_dropped(card: str) -> None:
    assert _message(f"Reason.\n\n{card}\n\n## Test evidence\nRan it.") == "Reason.\n\nTest evidence:\nRan it.\n"
    assert _message(f"Reason.\n\n{card}\n") == "Reason.\n"


_MORE_RATINGS = "**Merge risk:** Low\n**Collisions:** good ✅\n**Coverage:** good ✅\n**Operational risk:** good ✅"
_RATING_TABLE = "| Category | Verdict |\n| --- | --- |\n| Impact | medium 👀 |\n| Rollback cost | low ✅ |"


@pytest.mark.parametrize(
    "card",
    [
        pytest.param(f"{_MORE_RATINGS}\n**Promotion prerequisites:** None.", id="more-categories"),
        pytest.param("- Goal / scope: PASS\n- Correctness: PASS\n- Rollback: PASS", id="passes"),
        pytest.param("- Overall: low\n- Alignment: good ✅\n- Impact: small ✅", id="overall-in-a-list"),
        pytest.param(_RATING_TABLE, id="table-without-overall"),
    ],
)
def test_the_risk_section_is_dropped_when_every_line_is_a_rating(card: str) -> None:
    assert _message(f"Reason.\n\n## Merge Risk\n{card}\n\n## Test evidence\nRan it.") == (
        "Reason.\n\nTest evidence:\nRan it.\n"
    )
    for said in (
        "Scope: PASS pending Linux checks",
        "Operational risk: partial ⚠️",
        "Downtime: none",
        "Confidence: low",
        "No rollback once the columns are gone: PASS",
    ):
        assert _message(f"## Merge Risk\n{card}\n{said}") == f"Merge Risk:\n{card}\n{said}\n"


def test_the_risk_title_stays_with_risk_and_not_with_a_table_of_results() -> None:
    results = "| Findings | Before | After |\n|---|---:|---:|\n| Platform | 4 | 2 |"
    card = "**Merge risk: low**\n\n**Alignment:** good ✅"
    risks = "| Risk | Plan |\n|---|---|\n| Slow query | revert |"

    message = _message(f"Reason.\n\n## Merge Risk\n{card}\n\n{results}")
    assert message == f"Reason.\n\n{results}\n"
    assert _message(message) == message
    outages = "| Risk | Before | After |\n|---|---|---|\n| Redis is down | none | calls fail |"
    for text in (risks, outages, f"Watch retries.\n\n{results}", f"{results}\n\nWatch retries."):
        assert _message(f"## Merge Risk\n{text}") == f"Merge Risk:\n{text}\n"
    assert _message(f"## Test evidence\n{results}") == f"Test evidence:\n{results}\n"


@pytest.mark.parametrize("line", ["Coverage went from 40% to 60%.", "Collisions: two lanes edit this file."])
def test_prose_about_a_newer_category_does_not_keep_the_card(line: str) -> None:
    assert _message(f"Reason.\n\n**Merge risk:** low\n\n{line}") == f"Reason.\n\n{line}\n"


@pytest.mark.parametrize("overall", ["**low**\n\n", ""])
def test_only_a_complete_rating_table_in_the_risk_section_is_dropped(overall: str) -> None:
    header = "| Category | Verdict |\n| --- | --- |\n"
    score = "" if overall else "| Overall | low |\n"
    rows = "| Alignment | good ✅ |\n| Impact | small ✅ |\n| Error detection | decent 👀 |"
    card = f"{overall}{header}{score}{rows}"

    assert _message(f"Reason.\n\n## Merge Risk\n{card}") == "Reason.\n"
    assert _message(card) == f"{card}\n"
    high = card.replace("low", "high")
    explained = card.replace("small", "small for now")
    assert _message(f"## Merge Risk\n{high}") == f"Merge Risk:\n{high}\n"
    assert _message(f"## Merge Risk\n{explained}") == f"Merge Risk:\n{explained}\n"
    assert _message(f"## Merge Risk\n{card}\nWatch retries.") == f"Merge Risk:\n{card}\nWatch retries.\n"


@pytest.mark.parametrize("rows", ["**Alignment:** good ✅\nImpact: high", "- **Impact** small for now"])
def test_keeps_the_overall_rating_when_a_separate_category_warns_or_explains(rows: str) -> None:
    card = f"Merge risk: low\n\n{rows}"

    assert _message(card) == f"{card}\n"


def test_a_hidden_comment_does_not_split_an_explanation_or_shorten_a_trailer() -> None:
    risk = "Merge risk: low"
    reason = "because the flag is off."
    trailer = "BREAKING CHANGE: the next line is required"

    assert _message(f"## Merge Risk\n{risk}\n<!-- hidden -->\n{reason}") == f"Merge Risk:\n{risk}\n\n{reason}\n"
    assert _message("Reason.", (f"{trailer}\n{risk}\n<!-- hidden -->",)) == f"Reason.\n\n{trailer}\n{risk}\n"


def test_each_trailer_appears_once_after_the_text() -> None:
    commits = (
        f"First.\n\nBREAKING CHANGE: the old key is gone\nRefs: ABC-1\n{_CLAUDE}",
        f"Second.\n\nCo-authored-by: Claude Opus <NOREPLY@example.invalid>\nRefs: ABC-1\n{_CLAUDE}",
    )

    assert _message("Reason.", commits) == (
        f"Reason.\n\nBREAKING CHANGE: the old key is gone\nRefs: ABC-1\n{_CLAUDE}\n"
    )


def test_a_duplicate_session_link_costs_no_prose_or_trailer_space() -> None:
    reason = "x" * (MAXIMUM_MESSAGE_BYTES - len(_SESSION) - 10)
    body = f"{reason}\n\n{_SESSION_URL}"
    message = _message(body, (_SESSION,))

    assert message == f"{reason}\n\n{_SESSION}\n"
    assert _message(message, (_SESSION,)) == message
    assert _message(f"Reason.\n\n{_SESSION_URL}\n\n{_SESSION}\n{_CLAUDE}") == f"Reason.\n\n{_SESSION}\n{_CLAUDE}\n"
    assert _message(f"Reason.\n\n{_SESSION_URL}") == f"Reason.\n\n{_SESSION_URL}\n"


def test_keeps_session_links_used_in_the_explanation(subtests: pytest.Subtests) -> None:
    for body in [
        f"Reason.\n\n{_SESSION_URL}x",
        f"See {_SESSION_URL}",
        f"Reason.\n\n{_SESSION_URL}\n\nMore.",
        f"Reason.\n\n```text\n\n{_SESSION_URL}",
        f"Evidence:\n\n{_SESSION_URL}",
        f"**Evidence:**\n\n{_SESSION_URL}",
        f"Reason.  \n\n{_SESSION_URL}",
        f"Reason.\n\n---\n\n{_SESSION_URL}",
        f"N/A\n\n{_SESSION_URL}",
        f"Reason.\n\nCloses ABC-1\n\n{_SESSION_URL}",
        f"Reason.\n\n{_SESSION_URL}\n\n{_SESSION_URL}",
    ]:
        with subtests.test(body=body):
            assert _message(body, (_SESSION,)) == f"{body}\n\n{_SESSION}\n"


def test_distinct_session_links_stay_together_on_rerun() -> None:
    body = f"Reason.\n\n{_SESSION_URL}x\n\n{_SESSION_URL}"
    trailers = f"{_SESSION}x\n{_SESSION}"
    message = _message(body, (trailers,))

    assert message == f"{body}\n\n{trailers}\n"
    assert _message(message) == message


def test_credits_a_commit_author_who_did_not_open_the_pull_request() -> None:
    assert _message("Reason.", ("",), commit_author="hubot") == (
        "Reason.\n\nCo-authored-by: Commit Author <hubot@example.invalid>\n"
    )


@pytest.mark.parametrize(
    "body",
    [
        pytest.param("```sh\n# not a heading\n<!-- kept -->\n```", id="fence"),
        pytest.param("```sh\n# unclosed", id="unclosed-fence"),
        pytest.param("Strip `<!--` markers.\n\nThis stays.", id="comment-marker-in-code"),
        pytest.param("```\nReason.\n\nCo-authored-by: Example <e@example.invalid>\n```", id="trailer-in-fence"),
        pytest.param("Fixes #12 by checking for a null name first.", id="ticket-in-a-sentence"),
        pytest.param("Fixes UTF-8 decoding of names.", id="number-that-is-no-ticket"),
        pytest.param("The parser\nfixes: the null name.", id="trailer-word-in-a-sentence"),
        pytest.param("Merge risk: high\nImpact: medium", id="high-risk"),
        pytest.param("Merge risk: low, the flag is off.", id="rating-with-a-reason"),
        pytest.param("Merge risk: low\nbecause the flag is off.", id="rating-with-a-reason-below"),
        pytest.param("Merge risk: low\nError detection: poor", id="poor-rating-in-a-card"),
        pytest.param("We call the merge risk: low", id="rating-in-a-sentence"),
        pytest.param("Impact: small\nVerification: good", id="ratings-outside-a-card"),
        pytest.param("```\nMerge risk: low\n```", id="card-in-fence"),
        pytest.param("Tests: the answer and its header,\neach refusal.", id="prose-that-looks-like-a-trailer"),
    ],
)
def test_text_that_only_looks_like_markup_stays(body: str) -> None:
    assert _message(body) == f"{body}\n"


def test_a_long_text_ends_after_a_whole_paragraph_and_keeps_its_trailers() -> None:
    paragraph = "ع" * 700

    message = _message("\n\n".join([paragraph] * 4), (_CLAUDE,))

    assert message == f"{paragraph}\n\n{paragraph}\n\n(Shortened: the pull request has the rest.)\n\n{_CLAUDE}\n"
    assert len(message.encode()) < MAXIMUM_MESSAGE_BYTES


def test_footers_survive_a_dropped_section_and_keep_their_second_line() -> None:
    footer = (
        "BREAKING CHANGE: /v1 is gone\n  and callers must move\nCloses #12\nCo-authored-by: Mona <mona@example.invalid>"
    )

    assert _message(f"Reason.\n\n## Checklist\n- [x] read\n\n{footer}") == f"Reason.\n\n{footer}\n"


def test_breaking_change_in_an_earlier_commit_survives() -> None:
    commit = f"Text.\n\nBREAKING CHANGE: the key is gone\nand callers must move.\n\nFixes #12\n{_CLAUDE}"

    assert _message("Reason.", (commit, "Fixes: typo")) == (
        f"Reason.\n\nBREAKING CHANGE: the key is gone\nand callers must move.\nFixes #12\n{_CLAUDE}\nFixes: typo\n"
    )


@pytest.mark.parametrize(
    "text",
    [
        pytest.param(
            f"Text.\n\n{{}}\n\n🤖 Generated with [Claude Code](https://claude.com)\n\n{_CLAUDE}", id="generated-line"
        ),
        pytest.param(f"{{}}\n\nMore detail.\n\n\n{_CLAUDE}", id="prose-after-it"),
        pytest.param(f"Text.\n{{}}\n{_CLAUDE}", id="no-blank-line"),
    ],
)
def test_a_footer_survives_wherever_it_stands(text: str) -> None:
    footer = "BREAKING CHANGE: /v1 is gone\nRefs: ABC-1"
    expected = f"Reason.\n\n{footer}\n{_CLAUDE}\n"

    assert _message("Reason.", (text.format(footer),)) == expected
    assert _message("Reason.\n\n## Checklist\n- [x] read\n\n" + text.format(footer)) == expected


def test_a_footer_in_the_part_that_is_cut_survives() -> None:
    paragraphs = "\n\n".join(["word " * 180] * 5)

    message = _message(f"{paragraphs}\n\nBREAKING CHANGE: /v1 is gone\n\nLast line.")

    assert message.endswith("(Shortened: the pull request has the rest.)\n\nBREAKING CHANGE: /v1 is gone\n")


def test_a_ticket_is_not_mistaken_for_a_longer_one() -> None:
    assert _message("Reason.\n\n## Links\nCloses #12\n\n## Risk\nLow", ("Text.\n\nCloses #1",)) == (
        "Reason.\n\nLinks:\nCloses #12\n\nRisk:\nLow\n\nCloses #1\n"
    )


def test_one_paragraph_over_the_limit_is_cut_between_words() -> None:
    message = _message("word " * 1_000)

    assert message.endswith("word word\n\n(Shortened: the pull request has the rest.)\n")


@pytest.mark.parametrize(
    ("sections", "named"),
    [
        pytest.param(f"## Risk\nLow.\n\n## Tests\n{'word ' * 500}", ", including Tests", id="only-what-is-cut"),
        pytest.param(
            f"## Tests\nPassed.\n\n{'word ' * 500}\n\n## Risk\nLow.", ", including Tests; Risk", id="part-and-whole"
        ),
        pytest.param(f"## Tests\n{'word ' * 500}\n\n## Tests\nPassed.", ", including Tests", id="same-title-twice"),
        pytest.param(f"## Checklist\n- [x] read\n\n{'word ' * 500}", "", id="section-nobody-gets"),
        pytest.param(f"## Summary\n{'word ' * 500}", "", id="lead-has-no-title"),
        pytest.param(
            f"## Tests\n{'word ' * 500}\n\n## {'Long ' * 30}\nText.\n\n## Risk\nLow.",
            ", including Tests; Risk",
            id="title-too-long",
        ),
    ],
)
def test_a_shortened_message_names_the_sections_it_cut(sections: str, named: str) -> None:
    message = _message(f"{'Reason. ' * 200}\n\n{sections}\n\n## Summary\n{'word ' * 500}", (_CLAUDE,))

    assert message.endswith(f"\n\n(Shortened: the pull request has the rest{named}.)\n\n{_CLAUDE}\n")
    assert _message(message) == message


def test_the_notice_fits_inside_the_limit() -> None:
    sections = "\n\n".join(f"## Section {number}\n{'x' * 80}" for number in range(100))

    message = _message(sections)

    assert ", including Section " in message
    assert len(message.removesuffix("\n").encode()) <= MAXIMUM_MESSAGE_BYTES
    assert _message(message) == message


def test_hostile_text_takes_linear_time() -> None:
    body = (
        "Reason.\n"
        + "![" * 30_000
        + "\n# a"
        + " " * 30_000
        + "b\n"
        + "<!--" * 15_000
        + "\n"
        + "Merge risk: low\n\n" * 15_000
        + "Merge risk: low"
        + " " * 30_000
        + "x\n## Merge Risk\nimpact"
        + "*" * 30_000
        + "!"
    )
    started = time.process_time()

    _message(body)

    assert time.process_time() - started < 5


@pytest.mark.parametrize("body", ["", "<!-- State the problem. -->\n## Summary\n\n## Risk\nN/A", _CLAUDE])
def test_a_pull_request_that_explains_nothing_has_no_message(body: str) -> None:
    assert not _message(body)


@pytest.mark.parametrize(
    ("body", "status", "output", "error"),
    [
        pytest.param("## Summary\nReason.", 0, "Reason.\n", "", id="explained"),
        pytest.param(
            "",
            1,
            "",
            "error: the pull request text explains nothing; say there what changed and why\n",
            id="unexplained",
        ),
    ],
)
def test_command_reads_the_answer_of_gh(body: str, status: int, output: str, error: str) -> None:
    answer = json.dumps({"author": {"login": "octo", "is_bot": False}, "body": body, "commits": []})
    statuses: list[int] = []

    result = CliRunner().invoke(
        build_app(lambda _: statuses.append(cmd_squash_message()) or 0), ["squash-message"], input=answer
    )

    assert (statuses, result.stdout, result.stderr) == ([status], output, error)
