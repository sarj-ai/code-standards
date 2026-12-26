from __future__ import annotations

from typing import TYPE_CHECKING

from sarj_rule_contracts.headings import heading_words, is_plain_heading


if TYPE_CHECKING:
    import pytest


def test_a_heading_is_plain_only_when_the_code_already_shows_its_words(subtests: pytest.Subtests) -> None:
    code_words = heading_words("CREATE TABLE audit_logs (note TEXT); DO NOT")
    for heading, plain in [
        ("==== Audit log tables ====", True),
        ("==========", True),
        ("==== Irreversible ====", False),
        ("==== Do not drop ====", False),
        ("==== Audit and log and note ====", False),
    ]:
        with subtests.test(heading=heading):
            assert is_plain_heading(heading, code_words) is plain
