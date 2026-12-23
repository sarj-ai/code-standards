import tokenize

import pytest

from sarj_python_lint.rules._comments import (
    STOPWORDS,
    all_comments,
    code_tokens,
    comment_runs,
    content_tokens,
    has_external_reference,
    has_legal_notice,
    is_protected,
    nested_comment_lines,
    restates,
    split_identifier,
    standalone_comments,
    stem,
    trailing_comments,
)


@pytest.mark.parametrize(
    ("signal", "body"),
    [
        ("ref", "see https://example.com/issue"),
        ("ref-ticket", "EN-only for now — AR needs audio (PROJ-249)"),
        ("ref-issue", "works around #1234 in the parser"),
        ("version", "only on ruff >= 0.14"),
        ("units", "retry after 250 ms"),
        ("units-status", "the API answers 429 under load"),
        ("causal", "hoisted because the lock must already be held"),
        ("negation", "NOT a typo"),
        ("upstream", "workaround for the vendored parser"),
        ("upstream-required", "helper required by the vendor contract"),
        ("invariant", "must run before any worker starts"),
        ("delivery-at-most-once", "writes stay at-most-once"),
        ("delivery-at-least-once", "the broker delivers at least once"),
        ("delivery-exactly-once", "the transfer is exactly-once"),
        ("security", "compared in constant-time to avoid a timing attack"),
        ("vendor", "Twilio rejects a body over 1600 characters"),
    ],
)
def test_each_protected_signal_exempts_a_comment(signal: str, body: str) -> None:
    assert is_protected(body), signal


@pytest.mark.parametrize(
    "body",
    [
        "increment the counter",
        "set the value",
        "Create the prompt for Gemini",
        "encoded as UTF-8",
        "hashed with SHA-256",
    ],
)
def test_the_floor_does_not_protect_a_pure_narration(body: str) -> None:
    assert not is_protected(body)


@pytest.mark.parametrize(
    "body",
    [
        "Copyright 2026 Example Authors.",
        "SPDX-License-Identifier: MIT",
        "Licensed under the Apache license.",
        "Permission is hereby granted to use this software.",
        "All rights reserved.",
        'THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND.',
        'THE SOFTWARE IS PROVIDED "AS IS", WITHOUT\nWARRANTY OF ANY KIND.',
        "Distributed WITHOUT ANY WARRANTY; without even the implied warranty of merchantability.",
        "The authors disclaim all warranties regarding this software.",
        "Redistribution and use in source and binary forms, with or without modification, are permitted.",
        "© 2026 Example Authors.",
    ],
)
def test_legal_notice_signals_are_shared_with_docstring_autofix(body: str) -> None:
    assert has_legal_notice(body)


@pytest.mark.parametrize("body", ["Read the warranty_state field.", "Redistribute cached keys.", "Software helpers."])
def test_ordinary_code_vocabulary_is_not_a_legal_notice(body: str) -> None:
    assert not has_legal_notice(body)


@pytest.mark.parametrize(
    ("body", "referenced"),
    [
        pytest.param("blocked on PROJ-249", True, id="ticket"),
        pytest.param("see https://example.com", True, id="url"),
        pytest.param("hacky, fix later", False, id="unowned"),
    ],
)
def test_the_external_reference_signal_is_available_on_its_own(body: str, *, referenced: bool) -> None:
    # SARJ051 needs S1 alone: a note with an owner is not an unowned admission.
    assert has_external_reference(body) is referenced


@pytest.mark.parametrize(
    ("identifier", "words"),
    [
        pytest.param("get_user_id", ["get", "user", "id"], id="snake-case"),
        pytest.param("getUserID", ["get", "user", "id"], id="camel-case"),
        pytest.param("HTTPResponse", ["http", "response"], id="acronym"),
    ],
)
def test_identifier_splitting_covers_the_three_casings(identifier: str, words: list[str]) -> None:
    assert split_identifier(identifier) == words


def test_stemming_is_symmetric_across_the_e_forms() -> None:
    assert stem("creates") == stem("creating") == stem("create")
    assert stem("updated") == stem("updates") == stem("update")
    assert stem("retries") == stem("retry")


def test_a_short_word_is_left_alone() -> None:
    # Below the minimum stem length the inflection strip would eat the word.
    assert stem("is") == "is"
    assert stem("ads") == "ads"


def test_restating_requires_an_exact_or_stemmed_match_not_a_prefix() -> None:
    assert restates(content_tokens("updating the widgets"), code_tokens("def update_widget(): ..."))
    assert not restates(["loc"], code_tokens("location = 1"))


def test_stopwords_are_dropped_from_a_comment_but_not_invented() -> None:
    assert content_tokens("this is the widget") == ["widget"]
    assert "the" in STOPWORDS
    assert "widget" not in STOPWORDS


_SOURCE = """\
# leading note
import os  # trailing note

VALUES = [
    # inside a bracket
    1,
]
"""


def test_standalone_and_trailing_comments_are_separated() -> None:
    scan = standalone_comments(_SOURCE)
    assert [body for _line, _col, body in scan.comments] == ["leading note", "inside a bracket"]
    assert [body for _line, _col, body in trailing_comments(_SOURCE)] == ["trailing note"]
    assert scan.first_code_line == 2


def test_a_comment_inside_brackets_is_reported_as_nested() -> None:
    assert nested_comment_lines(_SOURCE) == {5}


def test_consecutive_standalone_comments_group_into_one_run() -> None:
    standalone, _ = standalone_comments("# one\n# two\n\n# far\nx = 1\n")
    assert [[body for _line, _col, body in run] for run in comment_runs(standalone)] == [["one", "two"], ["far"]]


def test_the_suppression_view_shares_the_same_pass() -> None:
    scan = all_comments(_SOURCE)
    assert [(body, standalone) for _line, _col, body, standalone in scan.comments] == [
        ("leading note", True),
        ("trailing note", False),
        ("inside a bracket", True),
    ]
    assert scan.first_code_line == 2


def test_a_file_the_tokenizer_rejects_raises_rather_than_reading_as_comment_free() -> None:
    # A malformed file must raise; treating it as comment-free would suppress its parsing failure.
    with pytest.raises((tokenize.TokenError, SyntaxError)):
        standalone_comments("def f(:\n")
