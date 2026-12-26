from __future__ import annotations

from pathlib import Path

import pytest

from sarj_python_lint.autofix import fix_source
from sarj_python_lint.rules import REGISTRY


_RULE = "prefer-walrus-comprehension-filter"
_PATH = Path("app/service.py")
_PATTERN = "import re\n_WORD = re.compile('[a-z]+')\n"


def _function(result: str, header: str = "def run(xs, other):") -> str:
    return f"{header}\n    return {result}\n"


def _fixed(source: str) -> str:
    return fix_source(_PATH, source, rule_ids=[_RULE])


def test_binds_the_first_call_and_reuses_the_name(subtests: pytest.Subtests) -> None:
    for case, before, after in (
        ("list", "[part.strip() for part in xs if part.strip()]", "[NAME for part in xs if (NAME := part.strip())]"),
        ("set", "{part.strip() for part in xs if part.strip()}", "{NAME for part in xs if (NAME := part.strip())}"),
        (
            "generator",
            "tuple(part.strip() for part in xs if part.strip())",
            "tuple(NAME for part in xs if (NAME := part.strip()))",
        ),
        (
            "dictionary",
            "{part.strip(): value for part, value in xs if part.strip()}",
            "{NAME: value for part, value in xs if (NAME := part.strip())}",
        ),
        (
            "compared",
            "[part.strip() for part in xs if part.strip() not in other]",
            "[NAME for part in xs if (NAME := part.strip()) not in other]",
        ),
        (
            "compared-from-the-right",
            "[part.strip() for part in xs if other != part.strip()]",
            "[NAME for part in xs if other != (NAME := part.strip())]",
        ),
        (
            "read-again-in-the-filter",
            "[part.strip() for part in xs if part.strip() and not part.strip().startswith('#')]",
            "[NAME for part in xs if (NAME := part.strip()) and not NAME.startswith('#')]",
        ),
        (
            "after-another-condition",
            "[part.strip() for part in xs if part and part.strip()]",
            "[NAME for part in xs if part and (NAME := part.strip())]",
        ),
        (
            "second-filter",
            "[part.strip() for part in xs if part if part.strip()]",
            "[NAME for part in xs if part if (NAME := part.strip())]",
        ),
        (
            "argument",
            "[part.strip(other) for part in xs if part.strip(other)]",
            "[NAME for part in xs if (NAME := part.strip(other))]",
        ),
        (
            "formatted",
            "[f'- {part.strip()!r:>9}' for part in xs if part.strip()]",
            "[f'- {NAME!r:>9}' for part in xs if (NAME := part.strip())]",
        ),
        (
            "formatted-non-ascii",
            "[f'é {part.strip()}' for part in xs if part.strip()]",
            "[f'é {NAME}' for part in xs if (NAME := part.strip())]",
        ),
        (
            "inside-another-result",
            "[[part.strip() for part in row if part.strip()] for row in xs]",
            "[[NAME for part in row if (NAME := part.strip())] for row in xs]",
        ),
    ):
        with subtests.test(case):
            fixed = _fixed(_function(before))
            assert fixed == _function(after.replace("NAME", "stripped_part"))
            assert _fixed(fixed) == fixed


def test_names_the_binding_after_the_call(subtests: pytest.Subtests) -> None:
    for call, target, name in (
        ("part.lower()", "part", "lowered_part"),
        ("part.removesuffix('.py')", "part", "trimmed_part"),
        ("x.strip()", "x", "stripped"),
        ("_part.strip()", "_part", "stripped_part"),
        ("_WORD.fullmatch(part)", "part", "matched"),
        ("_WORD.search(part)", "part", "matched"),
    ):
        with subtests.test(call):
            source = _PATTERN + _function(f"[{call} for {target} in xs if {call}]")
            assert _fixed(source) == _PATTERN + _function(f"[{name} for {target} in xs if ({name} := {call})]")


def test_leaves_calls_it_cannot_prove_alone(subtests: pytest.Subtests) -> None:
    for case, source in (
        ("function", _function("[parse(x) for x in xs if parse(x)]")),
        ("unknown-method", _function("[x.render() for x in xs if x.render()]")),
        ("title-of-unknown-value", _function("[x.title() for x in xs if x.title()]")),
        ("attribute-receiver", _function("[x.name.strip() for x in xs if x.name.strip()]")),
        ("attribute-argument", _function("[x.strip(other.edge) for x in xs if x.strip(other.edge)]")),
        ("keyword-argument", _function("[x.expandtabs(tabsize=2) for x in xs if x.expandtabs(tabsize=2)]")),
        ("outside-receiver", _function("[other.strip() for x in xs if other.strip()]")),
        ("unknown-pattern", _function("[other.match(x) for x in xs if other.match(x)]")),
        (
            "rebound-pattern",
            f"{_PATTERN}_WORD = custom\n" + _function("[_WORD.match(x) for x in xs if _WORD.match(x)]"),
        ),
        (
            "shadowed-pattern",
            _PATTERN + _function("[_WORD.match(x) for x in xs if _WORD.match(x)]", "def run(xs, _WORD):"),
        ),
        (
            "own-re",
            "from tools import re\n_WORD = re.compile('a')\n"
            + _function("[_WORD.match(x) for x in xs if _WORD.match(x)]"),
        ),
        (
            "matches-compared-by-identity",
            _PATTERN + _function("[_WORD.match(x) for x in xs if _WORD.match(x) != (other and _WORD.match(x))]"),
        ),
        ("length-that-narrows", _function("[(len(x), x[1]) for x in xs if len(x) == 2]")),
        ("receiver-is-not-the-loop-variable", _function("[other.strip(x) for x in xs if other.strip(x)]")),
    ):
        with subtests.test(case):
            assert _reports(source)
            assert _fixed(source) == source


def _reports(source: str) -> bool:
    return bool(REGISTRY[_RULE]().check(_PATH, source))


def test_leaves_places_where_a_binding_would_change_the_program_alone(subtests: pytest.Subtests) -> None:
    repeated = "[x.strip() for x in xs if x.strip()]"
    for case, source in (
        ("iterable-of-another-comprehension", _function(f"[y for y in {repeated}]")),
        ("lambda-in-an-iterable", _function(f"[y for y in map(lambda xs: {repeated}, xs)]")),
        ("negated-conjunction", _function("[x.strip() for x in xs if not (x and x.strip())]")),
        ("conjunction-before-or", _function("[x.strip() for x in xs if (x and x.strip()) or x.strip()]")),
        ("chained-comparison", _function("[x.strip() for x in xs if '' < x < x.strip()]")),
        ("other-condition-first", _function("[x.strip() for x in xs if (x or x.strip()) if x.strip()]")),
        ("conditional", _function("[x.strip() for x in xs if (x.strip() if x.strip() else other)]")),
        ("dictionary-order", _function("[x.strip() for x in xs if {x: x.strip(), x.strip(): 1}]")),
        ("generator-that-escapes", _function("(x.strip() for x in xs if x.strip())")),
        ("generator-given-away", _function("other(x.strip() for x in xs if x.strip())")),
        ("generator-given-to-a-method", _function("other.extend(x.strip() for x in xs if x.strip())")),
        ("generator-as-a-default", _function("next(other, (x.strip() for x in xs if x.strip()))")),
        ("generator-for-dictionary-keys", _function("dict((x.strip(), x) for x in xs if x.strip())")),
        (
            "stored-matches-lose-their-optional-type",
            f"{_PATTERN}def run(xs):\n    found = [_WORD.match(x) for x in xs if _WORD.match(x)]\n    return found\n",
        ),
        (
            "matches-stored-in-tuples",
            f"{_PATTERN}def run(xs):\n    found = [(x, _WORD.match(x)) for x in xs if _WORD.match(x)]\n    return found\n",
        ),
        (
            "matches-stored-through-a-call",
            f"{_PATTERN}def run(xs):\n    found = list(_WORD.match(x) for x in xs if _WORD.match(x))\n    return found\n",
        ),
        ("self-documenting-over-lines", _function('[f"""{x.strip()\n=}""" for x in xs if x.strip()]')),
        ("generator-given-to-own-list", _function("list(x.strip() for x in xs if x.strip())", "def run(xs, list):")),
        ("inside-an-escaping-generator", _function("([x.strip() for x in row if x.strip()] for row in xs)")),
        ("generic-class-header", f"def run(xs):\n    class A[T](key={repeated}):\n        pass\n"),
        (
            "type-checker-comment",
            _function(
                "[\n        x.strip()  # pyright: ignore[reportAny]\n        for x in xs\n        if x.strip()\n    ]"
            ),
        ),
        ("self-documenting-around", _function(f"f'{{dict(a={repeated})=}}'")),
        ("template-around", _function(f"t'{{{repeated}}}'")),
        ("self-documenting-filter", _function("[x.strip() for x in xs if f'{x.strip()=}']")),
        ("bound-already", _function("[(x.strip(), y) for x in xs if (y := x) and x.strip()]")),
        (
            "awaited-result",
            _function("[(x.strip(), await other) for x in xs if x.strip()]", "async def run(xs, other):"),
        ),
        ("self-documenting", _function("[f'{x.strip()=}' for x in xs if x.strip()]")),
        ("self-documenting-group", _function("[f'{(x.strip()) = }' for x in xs if x.strip()]")),
        ("self-documenting-part", _function("[f'{x.strip()[0]=}' for x in xs if x.strip()]")),
        ("template", _function("[t'{x.strip()}' for x in xs if x.strip()]")),
        ("joined-keyword", _function("[x.strip()for x in xs if x.strip()]")),
        ("comment-in-the-call", _function("[x.strip(  # both ends\n    ) for x in xs if x.strip()]")),
        ("locals", f"def run(xs):\n    parts = {repeated}\n    return locals()\n"),
        ("nested-eval", f"def run(xs):\n    parts = {repeated}\n    return lambda: eval('parts')\n"),
    ):
        with subtests.test(case):
            assert _reports(source)
            assert _fixed(source) == source


def test_keeps_comments_around_the_calls() -> None:
    source = "def run(xs):\n    return [\n        x.strip()  # text\n        for x in xs  # all\n        if x.strip()  # filled\n    ]\n"
    assert _fixed(source) == source.replace("x.strip()  # text", "stripped  # text").replace(
        "x.strip()  # filled", "(stripped := x.strip())  # filled"
    )


def test_gives_each_binding_of_one_function_its_own_name() -> None:
    result = "[(x.strip(), [y.strip() for y in ys if y.strip()], x.strip()) for x, ys in xs if x.strip()]"
    fixed = _fixed(_function(result))
    assert fixed == _function(
        "[(stripped_2, [stripped for y in ys if (stripped := y.strip())], stripped_2) for x, ys in xs if (stripped_2 := x.strip())]"
    )


def test_reuses_a_name_that_only_another_function_has() -> None:
    first = "def first(stripped):\n    return stripped\n"
    second = _function("[x.strip() for x in xs if x.strip()]")
    assert _fixed(first + second) == first + second.replace("[x.strip()", "[stripped").replace(
        "if x.strip()", "if (stripped := x.strip())"
    )
    assert "stripped_2 :=" in _fixed("stripped = 1\n" + second)
    assert "stripped_2 :=" in _fixed(second.replace("return", "stripped = 1\n    return stripped,"))


def test_leaves_the_same_call_in_a_nested_scope_alone() -> None:
    source = _function("[(x.strip(), lambda: x.strip()) for x in xs if x.strip()]")
    assert _fixed(source) == _function("[(stripped, lambda: x.strip()) for x in xs if (stripped := x.strip())]")


def test_avoids_a_name_that_a_nested_function_reads() -> None:
    nested = "    def show(stripped):\n        return stripped\n"
    assert "stripped_2 :=" in _fixed(f"def run(xs):\n{nested}    return [x.strip() for x in xs if x.strip()]\n")


def test_fixes_generators_that_are_consumed_on_the_spot(subtests: pytest.Subtests) -> None:
    generator = "(x.strip() for x in xs if x.strip())"
    bound = "(stripped for x in xs if (stripped := x.strip()))"
    for case, template in (
        ("builtin", "    return sorted{}\n"),
        ("join", "    return ' '.join{}\n"),
        ("loop", "    for part in {}:\n        print(part)\n"),
    ):
        with subtests.test(case):
            source = "def run(xs):\n" + template
            assert _fixed(source.format(generator)) == source.format(bound)


def test_fixes_calls_beside_an_ordinary_comment() -> None:
    source = _function("[x.strip() for x in xs if x.strip()]  # ignore blank lines")
    assert ":= x.strip()" in _fixed(source)


def test_fixes_stored_values_read_from_a_match() -> None:
    source = (
        f"{_PATTERN}def run(xs):\n    found = [_WORD.match(x)[0] for x in xs if _WORD.match(x)]\n    return found\n"
    )
    assert "[matched[0] for x in xs if (matched := _WORD.match(x))]" in _fixed(source)
