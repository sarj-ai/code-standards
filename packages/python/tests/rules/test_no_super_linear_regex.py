from pathlib import Path
import time

import pytest

from sarj_python_lint.__main__ import analyze


_RULE = "no-super-linear-regex"


_PARTS = f"""\
import re

from app.words import COUNT, START, WORD, WORDS

SPACE = r"\\s*"
LOOP = LOOP + SPACE
UNIT = r"\\d+\\s*"
UNIT += "(?:kg|lb)"
SIGN = r"\\s*"
LONG = "{"a" * 3_000}"


def reset() -> None:
    global SIGN
    SIGN = "-"


"""


def _findings(tmp_path: Path, source: str, name: str = "app/patterns.py") -> list[str]:
    path = tmp_path / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source)
    return [item.message for item in analyze([_RULE], [path])]


def _call(pattern: str, call: str = "re.compile({})") -> str:
    return f"import re\n\n\nRESULT = {call.format(repr(pattern))}\n"


@pytest.mark.parametrize(
    "pattern",
    [
        pytest.param(r"code\s*:?\s*$", id="optional-literal-between"),
        pytest.param(r"code[ \t]*[:#]?[ \t]*$", id="optional-class-between"),
        pytest.param(r"code\s*:?\s*\Z", id="strict-end"),
        pytest.param(r"\{\{\s*([^}]+?)\s*\}\}", id="captured-text-between-spaces"),
        pytest.param(r"```\s*([\s\S]*?)```", id="lazy-repeat"),
        pytest.param(r"\{[^{}]*:([^{}]*)\}", id="required-character-fits-both"),
        pytest.param(r"^(\s*)(\s*)x", id="both-in-groups"),
        pytest.param(r"\s{2,}\s*x", id="counted-minimum"),
        pytest.param(r"(?:a|\s*b?\s*c)", id="inside-a-branch"),
        pytest.param(r"\s*(?:SAR)?\s*$", id="optional-group-between"),
        pytest.param(r"(?i:[a-z]*)[A-Z]*1", id="scoped-flag"),
        pytest.param(r"[]a]*[^]b]*]", id="bracket-in-class"),
        pytest.param(r"(?:a|b)*b*$", id="choice-between-characters"),
        pytest.param(r"(?<!\w(a))\s*:?\s*$", id="group-in-lookbehind"),
    ],
)
def test_two_repeats_of_the_same_character_are_reported(tmp_path: Path, pattern: str) -> None:
    [message] = _findings(tmp_path, _call(pattern))
    assert "at least the square" in message


@pytest.mark.parametrize(
    "pattern",
    [
        pytest.param(r"(?:\w+-?)+$", id="optional-separator"),
        pytest.param(r"(\s*\w*)*x", id="nothing-required"),
        pytest.param(r"(a+)+$", id="repeat-in-a-repeat"),
        pytest.param(r"(?:[^a]|b)*c", id="negated-class-stays-a-branch"),
        pytest.param(r"(?:.|\s)*x", id="branches-share-a-character"),
        pytest.param(r"'(?:\\.|[^'])*'", id="escape-also-fits-the-class"),
    ],
)
def test_a_group_with_two_ways_to_match_is_reported(tmp_path: Path, pattern: str) -> None:
    [message] = _findings(tmp_path, _call(pattern))
    assert "the time doubles" in message


@pytest.mark.parametrize(
    "pattern",
    [
        pytest.param(r"code\s*(?::\s*)?$", id="second-repeat-after-colon"),
        pytest.param(r"code\s*+:?\s*$", id="possessive"),
        pytest.param(r"(?:\s*\s*a)*+x", id="possessive-group"),
        pytest.param(r"(?>\s*):?\s*$", id="atomic"),
        pytest.param(r"\s*:\s*$", id="required-separator"),
        pytest.param(r"\s*\w+\s*$", id="disjoint-characters"),
        pytest.param(r"\s*:?\s*", id="cannot-fail-afterwards"),
        pytest.param(r"\s*.*", id="rest-takes-everything"),
        pytest.param(r"(.*)\s*$", id="first-repeat-reaches-the-end"),
        pytest.param(r"\s{0,8}:?\s*$", id="bounded"),
        pytest.param(r"\d+(?:,\d+)*$", id="separated-numbers"),
        pytest.param(r'"(?:[^"\\]|\\.)*"', id="string-literal"),
        pytest.param(r"(?:\s+(?:is|at))*$", id="required-word"),
        pytest.param(r"(?:[a-z]+-)+$", id="required-hyphen"),
        pytest.param(r"^(?=.{1,64}$)\s*:?\s*$", id="length-checked-first"),
        pytest.param(r"\s*\*:?\s*$", id="escaped-star"),
        pytest.param(r"(\d+)\.?(\d*)(%?)", id="optional-character-in-a-group"),
        pytest.param(r"([^,]+)\s*(?:,|$)", id="group-can-match-the-end"),
        pytest.param(r"(\d+)(\d*)(?:px|em|)", id="group-can-be-empty"),
        pytest.param(r"(?!.{65})\s*:?\s*$", id="length-refused-first"),
        pytest.param(r"(?:[a-z]|\w)*$", id="branches-become-one-class"),
        pytest.param(r"a*|a*$", id="different-branches"),
        pytest.param(r"\s+$", id="single-repeat"),
        pytest.param(r"(\s*", id="invalid-pattern"),
    ],
)
def test_linear_patterns_are_silent(tmp_path: Path, pattern: str) -> None:
    assert not _findings(tmp_path, _call(pattern))


@pytest.mark.parametrize(
    ("call", "reported"),
    [
        pytest.param("re.search({}, TEXT)", True, id="search"),
        pytest.param("re.sub({}, '', TEXT)", True, id="sub"),
        pytest.param("re.split(pattern={}, string=TEXT)", True, id="keyword"),
        pytest.param("re.compile({}, re.IGNORECASE | re.M)", True, id="known-flags"),
        pytest.param("re.compile({}, FLAGS)", False, id="unknown-flags"),
        pytest.param("regex.compile({})", False, id="other-package"),
        pytest.param("re.escape({})", False, id="not-a-pattern"),
    ],
)
def test_calls_that_read_a_pattern(tmp_path: Path, call: str, *, reported: bool) -> None:
    assert bool(_findings(tmp_path, _call(r"\s*:?\s*$", call))) is reported


@pytest.mark.parametrize(
    ("source", "count"),
    [
        pytest.param("from re import compile as build\n\nRESULT = build(r'\\s*:?\\s*$')\n", 1, id="imported-name"),
        pytest.param("import re\n\nLABEL = r'\\s*:?\\s*$'\nRESULT = re.compile(LABEL)\n", 1, id="named-pattern"),
        pytest.param("import re\n\nRESULT = re.fullmatch(r'\\s*:?\\s*', TEXT)\n", 1, id="fullmatch-can-fail"),
        pytest.param(
            "import re\n\nRESULT = re.compile(r'''\\s*  # before\n :? \\s* $''', re.VERBOSE)\n", 1, id="verbose"
        ),
        pytest.param(
            "import re\n\nRESULT = re.compile(r'''a+ b? # a+ a+ $\n''', re.VERBOSE)\n", 0, id="verbose-comment"
        ),
        pytest.param("import re\n\nRESULT = re.compile(rb'\\s*:?\\s*$')\n", 0, id="bytes"),
    ],
)
def test_how_the_pattern_is_written(tmp_path: Path, source: str, count: int) -> None:
    assert len(_findings(tmp_path, source)) == count


@pytest.mark.parametrize(
    ("pattern", "reported"),
    [
        pytest.param(r"rf'{START}\s*:?\s*$'", True, id="unread-start"),
        pytest.param(r"rf'{SPACE}:?{SPACE}$'", True, id="named-parts"),
        pytest.param(r"SPACE + ':?' + SPACE + '$'", True, id="joined-with-plus"),
        pytest.param(r"""rf'\s*:?\s*(?:{"|".join(WORDS)})'""", True, id="unread-words-after"),
        pytest.param(r"rf'\s*(?:{re.escape(WORD)})?\s*$'", True, id="unread-words-between"),
        pytest.param(r"rf'\s*{WORD}\s*$'", False, id="unread-text-separates"),
        pytest.param(r"rf'.*{WORD}.*$'", False, id="unread-text-fits-nothing-known"),
        pytest.param(r"rf'(?:{WORD}\s*)+$'", False, id="unread-text-in-each-round"),
        pytest.param(r"rf'[^{WORD}]*\s*$'", False, id="unread-class"),
        pytest.param(r"rf'\s*:?\s*[{WORD}]'", False, id="unread-class-after"),
        pytest.param(r"rf'\s*\s*a{{0,{COUNT}}}'", False, id="unread-count"),
        pytest.param(r"rf'(?P<{WORD}>\s*:?\s*)$'", False, id="unread-group-name"),
        pytest.param(r"rf'\s*:?{WORD!r}\s*$'", False, id="converted-part"),
        pytest.param(r"rb'\s*:?' + rb'\s*$'", False, id="joined-bytes"),
        pytest.param("WORD", False, id="unread-pattern"),
        pytest.param("UNIT + r'\\s*$'", False, id="name-extended-in-place"),
        pytest.param("rf'{SIGN}:?{SIGN}$'", False, id="name-rebound-as-a-global"),
        pytest.param("SPACE + ':?' + SPACE + '$' + '#' * 2 + LONG + LONG", False, id="too-long-when-joined"),
        pytest.param(r"rf'[{WORD}]\s*:?\s*$'", True, id="repeats-after-an-unread-class"),
        pytest.param(r"'[\ue000-\uf8ff\\s]*:?[\ue000-\uf8ff\\s]*$'", True, id="private-use-characters"),
        pytest.param("LOOP", False, id="name-made-from-itself"),
    ],
)
def test_patterns_put_together_from_parts(tmp_path: Path, pattern: str, *, reported: bool) -> None:
    source = f"{_PARTS}RESULT = re.compile({pattern})\n"
    assert bool(_findings(tmp_path, source)) is reported


def test_an_unread_part_is_shown_as_a_gap(tmp_path: Path) -> None:
    [message] = _findings(tmp_path, "import re\n\n\ndef build(word):\n    return re.compile(rf'(?:a+|{word})+$')\n")
    assert "`(?:a+|{...})+`" in message


def test_a_lazy_repeat_is_not_advised_to_be_possessive(tmp_path: Path) -> None:
    [lazy] = _findings(tmp_path, _call(r"<a.*?>.*?</a>"))
    [greedy] = _findings(tmp_path, _call(r"\s*:?\s*$"))
    assert "possessive" not in lazy
    assert "possessive" in greedy


def test_the_debug_flag_prints_nothing(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert _findings(tmp_path, _call(r"\s*:?\s*$", "re.compile({}, re.DEBUG)"))
    assert not capsys.readouterr().out


@pytest.mark.parametrize(
    "pattern",
    [pytest.param("a?b*" * 400, id="many-parts"), pytest.param("(" * 400 + "a*a*" + ")" * 400 + "x", id="deep-groups")],
)
def test_a_huge_pattern_does_not_stop_the_analysis(tmp_path: Path, pattern: str) -> None:
    started = time.process_time()
    _findings(tmp_path, _call(pattern))
    assert time.process_time() - started < 5


def test_tests_are_excluded(tmp_path: Path) -> None:
    assert not _findings(tmp_path, _call(r"\s*:?\s*$"), "tests/test_patterns.py")
