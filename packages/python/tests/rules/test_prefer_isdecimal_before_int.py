from pathlib import Path
from typing import Final

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rules.prefer_isdecimal_before_int import PreferIsdecimalBeforeInt


def _reported(source: str, path: Path = Path("numbers_read.py")) -> int:
    return len(PreferIsdecimalBeforeInt().check(path, source))


def _body(body: str, *, parameters: str = "raw: str") -> str:
    lines = "".join(f"    {line}\n" for line in body.splitlines())
    return f"from contextlib import suppress\nfrom decimal import Decimal, InvalidOperation\ndef read({parameters}):\n{lines}"


def test_documented_examples() -> None:
    verify_native_rule(PreferIsdecimalBeforeInt, analyze)


_REPORTED: Final = {
    "conditional-expression": "return int(raw) if raw.isdigit() else None",
    "negated-conditional-expression": "return None if not raw.isdigit() else int(raw)",
    "isnumeric": "return int(raw) if raw.isnumeric() else None",
    "float": "return float(raw) if raw.isdigit() else None",
    "decimal": "return Decimal(raw) if raw.isdigit() else None",
    "base": "return int(raw, 16) if raw.isdigit() else None",
    "base-by-name": "return int(raw, base=8) if raw.isdigit() else None",
    "if": "if raw.isdigit():\n    return int(raw)\nreturn None",
    "if-else": "if not raw.isdigit():\n    value = None\nelse:\n    value = int(raw)\nreturn value",
    "elif": "if not raw:\n    return 0\nelif raw.isdigit():\n    return int(raw)\nreturn None",
    "and": "return raw.isdigit() and int(raw) > 0",
    "second-operand-of-comparison": "return raw.isdigit() and 0 < int(raw)",
    "or": "return not raw.isdigit() or int(raw) < 1",
    "or-around-and": "return raw == 'all' or (raw.isdigit() and int(raw) > 0)",
    "comparison-between": "return raw.isdigit() and raw != '000' and int(raw) > 0",
    "parenthesized-and": "return (raw.isdigit() and raw != '000') and int(raw) > 0",
    "negated-conjunction": "if not (raw.isdigit() and raw != '000'):\n    return None\nreturn int(raw)",
    "raise-guard": "if not raw.isdigit() or raw == '000':\n    raise TypeError\nlimit = 3\nreturn int(raw) + limit",
    "return-guard": "if not raw.isdigit():\n    return None\nreturn int(raw)",
    "continue-guard": (
        "found = []\nfor word in raw.split():\n    if not word.isdigit():\n        continue\n"
        "    found.append(int(word))\nreturn found"
    ),
    "assigned-to-itself": "if raw.isdigit():\n    raw = int(raw)\nreturn raw",
    "comprehension": "return [int(digit) for digit in raw if digit.isdigit()]",
    "comprehension-with-more-filters": "return [int(digit) for digit in raw if digit.isdigit() if digit != '0']",
    "filter-and-compare": "return [digit for digit in raw if digit.isdigit() and int(digit) > 1]",
    "walrus-in-filter": "return [int(digit) for part in [raw] if (digit := part.removeprefix('-')).isnumeric()]",
    "words": "return sum(int(word) for word in raw.split() if word.isdigit())",
    "match-guard": "match 1:\n    case _ if raw.isdigit():\n        return int(raw)\n    case _:\n        return None",
    "method-call": "return int(raw.strip()) if raw.strip().isdigit() else None",
    "stripped-in-check": "return int(raw) if raw.strip().isdigit() else None",
    "stripped-in-conversion": "return int(raw.strip()) if raw.isdigit() else None",
    "walrus": "return int(digits) if (digits := raw.strip()).isdigit() else None",
    "part": "parts = raw.split('-')\nreturn int(parts[0]) if parts[0].isdigit() else None",
}


@pytest.mark.parametrize("body", _REPORTED.values(), ids=_REPORTED.keys())
def test_isdecimal_changes_only_text_that_failed_in_the_conversion(body: str) -> None:
    source = _body(body)
    assert _reported(source) == 1
    fixed = source.replace("isdigit", "isdecimal").replace("isnumeric", "isdecimal")
    assert _reported(fixed) == 0
    changed = 0
    for raw in ("", "0", "7", "42", "000", "934", "12345", "-5", "1.5", "all", "a1", "1 2", " 7 ", "٣", "²", "9²"):
        before = _outcome(source, raw)
        after = _outcome(fixed, raw)
        assert before == after or (before in {"ValueError", "InvalidOperation"} and raw.endswith("²"))
        changed += before != after
    assert changed


def _outcome(source: str, raw: str) -> object:
    namespace: dict[str, object] = {"raw": raw}
    try:
        exec(f"{source}result = read(raw)\n", namespace)  # ruff: ignore[exec] -- runs the test source
    except (ArithmeticError, TypeError, ValueError) as error:
        return type(error).__name__
    return namespace["result"]


_ALSO_REPORTED: Final = {
    "unknown-type": _body("return int(raw) if raw.isdigit() else None", parameters="raw"),
    "nested-function": _body("if raw.isdigit():\n    def later():\n        return int(raw)\n    return later"),
    "conversion-in-lambda": _body("if raw.isdigit():\n    return lambda: int(raw)"),
    "case-may-not-hold-text": _body("match raw:\n    case [digits] if digits.isdigit():\n        return int(digits)"),
    "while": _body("while raw.isdigit():\n    total += int(raw)\n    raw = raw[1:]"),
    "call-between": _body("return raw.isdigit() and len(raw) < 4 and int(raw) > 0"),
    "decoded": _body("raw = line.decode()\nreturn int(raw) if raw.isdigit() else None", parameters="line: bytes"),
    "yield-first": _body("if raw.isdigit():\n    yield 'number'\n    yield int(raw)"),
    "yielded-value-first": _body("if raw.isdigit():\n    sent = yield raw\n    yield int(raw)"),
    "call-first": _body("if raw.isdigit():\n    refuse(raw)\n    return int(raw)"),
    "assigned-call-first": _body("if raw.isdigit():\n    size = refuse(raw)\n    return int(raw)"),
    "call-in-the-same-statement": _body("return (refuse(raw), int(raw)) if raw.isdigit() else None"),
    "loop-first": _body("if raw.isdigit():\n    for row in rows:\n        return row\n    return int(raw)"),
    "slice": _body("return int(raw[:2]) if raw.isdigit() else None"),
    "conversion-only-sometimes": _body("if raw.isdigit():\n    if exact:\n        return int(raw)\n    return raw"),
    "left-before-conversion": _body("if raw.isdigit():\n    if short:\n        return raw\n    return int(raw)"),
    "later-operand": _body("if raw.isdigit():\n    return short or int(raw)"),
    "later-comparison": _body("return raw.isdigit() and 0 < low < int(raw)"),
    "one-branch": _body("if raw.isdigit():\n    return raw if short else int(raw)"),
    "maybe-empty-loop": _body("if raw.isdigit():\n    for row in rows:\n        use(row, int(raw))"),
    "while-body": _body("if raw.isdigit():\n    while rows:\n        use(int(raw))"),
    "filtered-again": _body("if raw.isdigit():\n    return [int(raw) for row in rows]"),
    "branch-of-match": _body("if raw.isdigit():\n    match kind:\n        case 1:\n            return int(raw)"),
    "operand-with-effect": _body("return raw.isdigit() and not save(raw) and int(raw) > 0"),
    "operand-value-returned": _body("return raw.isdigit() and limit and int(raw) > limit"),
    "may-raise-first": _body("if raw.isdigit():\n    with lock:\n        assert short\n        return int(raw)"),
    "other-error-handled": _body(
        "if raw.isdigit():\n    try:\n        return int(raw)\n    except KeyError:\n        return 0"
    ),
}


def test_a_check_is_reported_when_the_conversion_may_run(subtests: pytest.Subtests) -> None:
    for case, source in _ALSO_REPORTED.items():
        with subtests.test(case):
            assert _reported(source) == 1


_BYTES_ORIGINS: Final = {
    "literal": ("", "b'12'"),
    "annotation": ("raw: bytes", "raw"),
    "union": ("raw: str | bytes", "raw"),
    "bytearray": ("raw: bytearray", "raw"),
    "encoded": ("raw: str", "raw.encode()"),
    "file": ("path", "path.read_bytes().strip()"),
    "separator": ("line", "line.split(b',')[0]"),
    "regular-expression": ("line", "re.match(rb'(.+)', line).group(1)"),
    "named-group": ("line", "re.match(rb'(?P<size>.+)', line).group('size')"),
    "process-output": ("", "subprocess.run(['id'], capture_output=True).stdout.strip()"),
    "attribute": ("row: Row", "row.raw"),
    "typed-function": ("", "load()"),
    "collection": ("rows: list[bytes]", "rows[0]"),
    "through-names": ("path", "path.read_bytes()\n    first = value.strip()\n    value = first"),
    "one-of-two": ("raw", "raw or b'0'"),
    "one-branch": ("raw", "raw if short else b'0'"),
    "declared-variable": ("raw", "0\n    value: bytearray = raw"),
}


def test_bytes_are_accepted(subtests: pytest.Subtests) -> None:
    for case, (parameters, value) in _BYTES_ORIGINS.items():
        with subtests.test(case):
            source = (
                "import re, subprocess\nclass Row:\n    raw: bytes\ndef load() -> bytes: ...\n"
                f"def read({parameters}):\n    value = {value}\n    return int(value) if value.isdigit() else None\n"
            )
            assert _reported(source) == 0


def test_bytes_bound_by_other_statements_are_accepted(subtests: pytest.Subtests) -> None:
    for binding in (
        "for value in path.read_bytes().split():",
        "for _, value in path.read_bytes().split():",
        "if value := path.read_bytes():",
    ):
        with subtests.test(binding):
            source = f"async def read(path):\n    {binding}\n        return int(value) if value.isdigit() else None\n"
            assert _reported(source) == 0


_ACCEPTED: Final = {
    "isdecimal": "return int(raw) if raw.isdecimal() else None",
    "isascii-first": "return int(raw) if raw.isascii() and raw.isdigit() else None",
    "isascii-last": "return int(raw) if raw.isdigit() and raw.isascii() else None",
    "isascii-in-guard": "if not raw.isascii() or not raw.isdigit():\n    return None\nreturn int(raw)",
    "isascii-in-outer-guard": "if not raw.isascii():\n    return None\nif raw.isdigit():\n    return int(raw)",
    "isdecimal-too": "return int(raw) if raw.isdigit() and raw.isdecimal() else None",
    "isascii-with-walrus": "return (digits := raw[1:]).isascii() and digits.isdigit() and int(digits) > 0",
    "other-value": "return int(other) if raw.isdigit() else None",
    "changed-value": "return int(raw.replace('x', '')) if raw.isdigit() else None",
    "stripped-characters": "return int(raw) if raw.strip('-').isdigit() else None",
    "no-conversion": "return raw if raw.isdigit() else None",
    "other-branch": "return raw if raw.isdigit() else int(raw, 16)",
    "other-branch-after-guard": "if raw.isdigit():\n    return raw\nreturn int(raw, 16)",
    "either-check": "return int(raw) if raw.isdigit() or known else None",
    "rejected-only-with-more": "if not raw.isdigit() and strict:\n    return None\nreturn int(raw)",
    "disjunction": "return raw.isdigit() or int(raw) > 0",
    "guard-falls-through": "if not raw.isdigit():\n    log(raw)\nreturn int(raw)",
    "guard-may-fall-through": "if not raw.isdigit():\n    if strict:\n        return None\nreturn int(raw)",
    "after-if": "if raw.isdigit():\n    log(raw)\nreturn int(raw)",
    "after-while": "while raw.isdigit():\n    raw = raw[1:]\nreturn int(raw)",
    "later-case": "match raw:\n    case _ if raw.isdigit():\n        return None\n    case _:\n        return int(raw)",
    "negated-case": "match raw:\n    case _ if not raw.isdigit():\n        return int(raw, 16)",
    "negated-filter": "return [int(digit, 16) for digit in raw if not digit.isdigit()]",
    "stored-check": "ready = raw.isdigit()\nreturn int(raw) if ready else None",
    "rebound": "if raw.isdigit():\n    raw = ask()\n    return int(raw)",
    "rebound-after-guard": "if not raw.isdigit():\n    return None\nraw = clean(raw)\nreturn int(raw) if raw else None",
    "rebound-by-walrus": "return raw.isdigit() and (raw := ask()) and int(raw)",
    "rebound-by-loop": "if raw.isdigit():\n    for raw in rows:\n        use(int(raw))",
    "rebound-in-comprehension": "return raw.isdigit() and [int(raw) for raw in rows]",
    "rebound-part": "if parts[0].isdigit():\n    parts[0] = ask()\n    return int(parts[0])",
    "moved-part": "if parts[0].isdigit():\n    parts.pop(0)\n    return int(parts[0])",
    "moved-in-the-same-statement": "if parts[0].isdigit():\n    both = parts.pop(0), int(parts[0])\n    return both",
    "method-may-change-field": "if not raw.text.isdigit():\n    return 0\nraw.advance()\nreturn int(raw.text)",
    "rebound-field": "if row.raw.isdigit():\n    row.raw = ask()\n    return int(row.raw)",
    "rebound-owner": "if row.raw.isdigit():\n    row = ask()\n    return int(row.raw)",
    "changing-value": "return int(next(rows)) if next(rows).isdigit() else None",
    "changing-queue": "return int(rows.get()) if rows.get().isdigit() else None",
    "error-handled": "try:\n    return int(raw) if raw.isdigit() else None\nexcept ValueError:\n    return None",
    "error-handled-inside": "if raw.isdigit():\n    try:\n        return int(raw)\n    except (KeyError, ValueError):\n        return None",
    "broad-error-handled": "try:\n    return int(raw) if raw.isdigit() else None\nexcept Exception:\n    return None",
    "every-error-handled": "try:\n    return int(raw) if raw.isdigit() else None\nexcept:\n    return None",
    "named-errors-handled": "errors = (KeyError, ValueError)\ntry:\n    return int(raw) if raw.isdigit() else None\nexcept errors:\n    return None",
    "constant-errors-handled": "errors: Final = (KeyError, ValueError)\ntry:\n    return int(raw) if raw.isdigit() else None\nexcept errors:\n    return None",
    "error-expected-by-unittest": "with self.assertRaises(ValueError):\n    return int(raw) if raw.isdigit() else None",
    "error-group-handled": "try:\n    size = int(raw) if raw.isdigit() else None\nexcept* ValueError:\n    size = None\nreturn size",
    "error-expected": "with pytest.raises(ValueError):\n    return int(raw) if raw.isdigit() else None",
    "deleted-part": "if parts[0].isdigit():\n    del parts[0]\n    return int(parts[0])",
    "error-suppressed": "if raw.isdigit():\n    with suppress(OSError, ValueError):\n        return int(raw)",
    "decimal-error-handled": "try:\n    return Decimal(raw) if raw.isdigit() else None\nexcept InvalidOperation:\n    return None",
    "not-text-method": "return int(raw) if raw.isdigit('x') else None",
    "rebound-by-function": "if raw.isdigit():\n    def raw(): ...\n    return int(raw)",
    "suppressed": "return int(raw) if raw.isdigit() else None  # sarj-noqa: SARJ874 -- superscripts are an error here",
}


def test_other_code_is_accepted(subtests: pytest.Subtests) -> None:
    for case, body in _ACCEPTED.items():
        with subtests.test(case):
            source = _body(body)
            assert _reported(source) == 0


_UNPROTECTED: Final = (
    "try:\n    return int(raw) if raw.isdigit() else None\nexcept KeyError:\n    return None",
    "try:\n    size()\nexcept ValueError:\n    return int(raw) if raw.isdigit() else None",
    "with suppress(OSError):\n    return int(raw) if raw.isdigit() else None",
    "with retry(ValueError):\n    return int(raw) if raw.isdigit() else None",
    "if raw.isascii() or short:\n    return int(raw) if raw.isdigit() else None",
    "if other.isascii() and raw.isdigit():\n    return int(raw)",
    "parts = raw.split()\nif parts[0].isdigit():\n    other[0] = 1\n    other.pop()\n    return int(parts[0])",
)


def test_an_unrelated_protection_does_not_accept_the_check(subtests: pytest.Subtests) -> None:
    for body in _UNPROTECTED:
        with subtests.test(body):
            assert _reported(_body(body)) == 1


@pytest.mark.parametrize("name", ["int", "float", "Decimal"])
@pytest.mark.parametrize("arguments", ["raw", "raw, 10"])
def test_shadowed_conversions_are_accepted(name: str, arguments: str) -> None:
    source = (
        f"def {name}(value, *_): ...\ndef read(raw: str):\n    return {name}({arguments}) if raw.isdigit() else None\n"
    )
    assert _reported(source) == 0


def test_generated_files_are_accepted() -> None:
    source = '"""Code generated by a tool. DO NOT EDIT."""\n' + _body("return int(raw) if raw.isdigit() else None")
    assert _reported(source) == 0


def test_a_guard_may_leave_through_sys_exit() -> None:
    source = "import sys\n" + _body("if not raw.isdigit():\n    sys.exit(2)\nreturn int(raw)")
    assert _reported(source) == 1


def test_a_class_with_its_own_isdigit_is_accepted() -> None:
    source = "class Token:\n    def isdigit(self) -> bool: ...\n" + _body(
        "return int(raw) if raw.isdigit() else None", parameters="raw: Token"
    )
    assert _reported(source) == 0


def test_a_helper_that_returns_does_not_end_the_guard() -> None:
    source = "def fail() -> None: ...\n" + _body("if not raw.isdigit():\n    fail()\nreturn int(raw)")
    assert _reported(source) == 0


def test_the_report_points_at_the_method() -> None:
    source = _body("if (\n    raw\n    .isdigit()\n):\n    return int(raw)")
    [finding] = PreferIsdecimalBeforeInt().check(Path("numbers_read.py"), source)
    assert (finding.line, finding.col) == (6, 10)
    assert "int(raw)" in finding.message
