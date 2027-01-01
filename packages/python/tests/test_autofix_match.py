from __future__ import annotations

import ast
import json
from pathlib import Path
import random
from textwrap import dedent, indent

import pytest

from sarj_python_lint.autofix import fix_source


_PATH = Path("app/dispatch.py")
_VALUE = "prefer-match-value-dispatch"
_TYPE = "prefer-match-type-dispatch"
_LADDER = """\
def label(kind, other):
    if kind == "a":
        return 1
    elif kind == "b":
        return 2
    else:
        return 3
"""


def _fix(source: str, rule: str = _VALUE) -> str:
    fixed = fix_source(_PATH, source, rule_ids=[rule])
    assert fix_source(_PATH, fixed, rule_ids=[rule]) == fixed
    return fixed


def test_comments_blank_lines_and_strings_stay_as_written() -> None:
    source = dedent('''\
        def label(kind, conn):
            # Above the ladder.
            if kind == "a":  # first
                query = """
            select 1
              from t
        """

                return conn.run(query)
                # Still in the first branch.
            # Before the second.
            elif kind == "b":
                return 2
            elif kind == "c":
                return 3
            return 4
        ''')
    expected = dedent('''\
        def label(kind, conn):
            # Above the ladder.
            match kind:
                case "a":  # first
                    query = """
            select 1
              from t
        """

                    return conn.run(query)
                    # Still in the first branch.
                # Before the second.
                case "b":
                    return 2
                case "c":
                    return 3
                case _:
                    return 4
        ''')
    assert _fix(source) == expected


def test_multiline_f_string_keeps_its_text() -> None:
    source = _LADDER.replace("return 1", 'return f"""\n    {other}\n  end"""')
    fixed = _fix(source)
    assert 'case "a":\n            return f"""\n    {other}\n  end"""\n' in fixed


def test_fallback_after_the_siblings_moves_with_the_comment_above_it() -> None:
    source = dedent("""\
        def label(kind):
            if kind == "a":
                return 1
            if kind in ("b", "c"):
                return 2
            if kind == -1 and ready():
                return 3

            # Everything else.
            raise ValueError(
                kind,
            )
        """)
    assert _fix(source) == dedent("""\
        def label(kind):
            match kind:
                case "a":
                    return 1
                case "b" | "c":
                    return 2
                case -1 if ready():
                    return 3

                case _:
                    # Everything else.
                    raise ValueError(
                        kind,
                    )
        """)


def test_ladder_without_else_ends_with_an_empty_case_after_its_last_comment() -> None:
    source = dedent("""\
        def run(kind):
            if kind == "a":
                first()
            elif kind == "b":
                second()
            elif kind == "c":
                third()
                # Nothing more to do.
            # Outside.
            after()
        """)
    assert _fix(source) == dedent("""\
        def run(kind):
            match kind:
                case "a":
                    first()
                case "b":
                    second()
                case "c":
                    third()
                    # Nothing more to do.
                case _:
                    pass
            # Outside.
            after()
        """)


@pytest.mark.parametrize("ending", ["\n", "\r\n"], ids=["LF", "CRLF"])
def test_line_endings_and_a_missing_last_newline_are_kept(ending: str) -> None:
    source = _LADDER.rstrip("\n").replace("\n", ending)
    fixed = _fix(source)
    assert fixed == dedent("""\
        def label(kind, other):
            match kind:
                case "a":
                    return 1
                case "b":
                    return 2
                case _:
                    return 3""").replace("\n", ending)


def test_non_ascii_text_in_a_branch_line_is_kept() -> None:
    fixed = _fix(_LADDER.replace('"a":', '"نعم":  # ← مرحبا'))
    assert '        case "نعم":  # ← مرحبا\n            return 1\n' in fixed


@pytest.mark.parametrize(
    ("old", "new"),
    [
        pytest.param('kind == "a"', 'kind.name == "a"', id="attribute-subject"),
        pytest.param('kind == "a"', 'kind is "a"', id="identity"),
        pytest.param('kind == "a"', "kind == True", id="true-is-a-singleton-pattern"),
        pytest.param('kind == "a"', "kind == None", id="none-is-a-singleton-pattern"),
        pytest.param('kind == "a"', "kind == A", id="bare-name-would-capture"),
        pytest.param('kind == "a"', "kind == +1", id="unary-plus-is-no-pattern"),
        pytest.param('kind == "a"', 'kind == f"a"', id="f-string"),
        pytest.param('kind == "a"', 'kind == other("a").b', id="call"),
        pytest.param('kind == "a"', '(kind == "a")', id="parenthesized-test"),
        pytest.param('kind == "a"', 'kind == \\\n        "a"', id="test-over-two-lines"),
        pytest.param('kind == "a"', 'other == "a"', id="another-subject"),
        pytest.param('"a":', '"a":  # noqa: PLR2004', id="suppression-on-a-branch"),
        pytest.param("    if kind", "    # type: ignore\n    if kind", id="suppression-above"),
        pytest.param("return 1", "return 1  # fmt: skip", id="formatter-switch"),
        pytest.param("return 1", f"return {'1' * 70}  # noqa: X100", id="suppression-on-a-line-that-would-wrap"),
        pytest.param("        return 1", "      return 1", id="other-indentation"),
        pytest.param(
            "return 1",
            'def inner():\n            """One.\n\n            Two.\n            """\n        return inner',
            id="multi-line-docstring",
        ),
        pytest.param("def label", "import sys\nframe = sys._getframe\ndef label", id="frame-access"),
    ],
)
def test_ladders_that_cannot_be_moved_safely_are_left_alone(old: str, new: str) -> None:
    source = _LADDER.replace(old, new, 1)
    assert source != _LADDER
    ast.parse(source)
    assert _fix(source) == source


@pytest.mark.parametrize("first", ["flag", "value is None", "value in seen"])
@pytest.mark.parametrize("ending", ["", "    else:\n        out = 'other'\n"], ids=["no-else", "else"])
@pytest.mark.parametrize("rule", [_VALUE, _TYPE])
def test_a_ladder_that_starts_at_an_elif_stays_in_its_chain(first: str, ending: str, rule: str) -> None:
    tests = (
        ("isinstance(value, str)", "isinstance(value, bytes)", "isinstance(value, int)")
        if rule == _TYPE
        else ("value == 'a'", "value == 'b'", "value == 'c'")
    )
    branches = "".join(f"    elif {test}:\n        out = {index}\n" for index, test in enumerate(tests))
    source = f"def label(value, flag, seen):\n    out = None\n    if {first}:\n        out = 'first'\n{branches}{ending}    return out\n"
    assert _fix(source, rule) == source


def test_a_suppression_above_a_later_branch_is_left_alone() -> None:
    source = _LADDER.replace("    elif", "    # noqa: PLR2004\n    elif")
    assert _fix(source) == source


@pytest.mark.parametrize("branch", ["    if kind", "    elif kind"])
@pytest.mark.parametrize("between", ["", "\n", "    # seven is special\n", "\n    # seven is special\n\n"])
def test_a_suppression_anywhere_above_a_branch_is_left_alone(branch: str, between: str) -> None:
    source = _LADDER.replace(branch, f"    # ruff: ignore[PLR2004]\n{between}{branch}", 1)
    assert source != _LADDER
    assert _fix(source) == source


def test_a_suppression_that_ends_the_previous_branch_moves_with_it() -> None:
    lines = _LADDER.splitlines(keepends=True)
    last = next(number for number, line in enumerate(lines) if line.startswith("    elif")) - 1
    lines[last] = lines[last].replace("\n", "  # noqa: S307\n")
    fixed = _fix("".join(lines))
    assert "    match kind:\n" in fixed
    assert f"    {lines[last]}" in fixed


@pytest.mark.parametrize(
    "change", ["globals()['isinstance'] = print", "globals().update(isinstance=print)", "exec('isinstance = print')"]
)
def test_a_file_that_may_replace_isinstance_is_left_alone(change: str) -> None:
    ladder = dedent("""\
        def label(value):
            if isinstance(value, str):
                return 1
            elif isinstance(value, bytes):
                return 2
            else:
                return 3
        """)
    assert _fix(ladder, _TYPE) != ladder
    assert _fix(f"{change}\n{ladder}", _TYPE) == f"{change}\n{ladder}"


def test_a_generator_and_a_public_function_are_rewritten() -> None:
    source = dedent("""\
        def label(value):
            if isinstance(value, str):
                yield value
                return
            if isinstance(value, bytes):
                return
            yield "rest"
        """)
    fixed = _fix(source, _TYPE)
    assert "    match value:\n        case str():\n            yield value\n            return\n" in fixed
    assert fixed.endswith('        case _:\n            pass\n    yield "rest"\n')


def test_tabs_are_left_alone() -> None:
    source = _LADDER.replace("    ", "\t")
    assert _fix(source) == source


@pytest.mark.parametrize(
    ("declaration", "fixed"),
    [("kind: str", True), ("kind", False), ("kind: Kind", False), ("kind: str | None", False)],
)
def test_a_set_needs_a_subject_declared_as_text(declaration: str, *, fixed: bool) -> None:
    source = dedent(f"""\
        def label({declaration}):
            if kind in {{"a", "b"}}:
                return 1
            if kind == "c":
                return 2
            if kind == "d":
                return 3
            return 4
        """)
    assert ('case "a" | "b":' in _fix(source)) is fixed
    assert _fix(source.replace("):\n", "):\n    kind = kind or []\n", 1)).count("case") == 0


def test_a_rewrite_that_leaves_a_finding_is_not_made() -> None:
    source = dedent("""\
        from typing import Literal
        def label(kind: Literal["a", "b", "c", "d"]):
            if kind == "a":
                return 1
            if kind == "b":
                return 2
            if kind == "c":
                return 3
            return 4
        """)
    assert _fix(source) == source


@pytest.mark.parametrize(
    ("project", "fixed"),
    [("requires-python = '>=3.10'", True), ("name = 'x'", False), (None, False)],
    ids=["modern", "undeclared", "no-project"],
)
def test_the_project_has_to_support_match(tmp_path: Path, project: str | None, *, fixed: bool) -> None:
    if project is not None:
        (tmp_path / "pyproject.toml").write_text(f"[project]\n{project}\n", encoding="utf-8")
    path = tmp_path / "dispatch.py"
    assert (fix_source(path, _LADDER, rule_ids=[_VALUE]) != _LADDER) is fixed
    in_use = _LADDER + "match 1:\n    case _:\n        pass\n"
    assert fix_source(path, in_use, rule_ids=[_VALUE]) != in_use


@pytest.mark.parametrize(
    ("head", "fixed"),
    [
        ("def label(value):", True),
        ("def label(value: object):", True),
        ("def label(value: str | int | None):", True),
        ("def label(value: 'str | int'):", False),
        ("def label(value: 'str | bytes | int'):", True),
        ("def label(value: Union[str, int]):", False),
        ("def label(value: Alias):", False),
        ("def label(value: str | bool | int):", False),
        ("def label(other: str):\n    value = pick(other)", False),
        ("def label(values: list[str | int]):\n  for value in values:", False),
    ],
)
def test_a_type_ladder_without_an_else_needs_a_type_left_over(head: str, *, fixed: bool) -> None:
    source = (
        "from typing import Union\nfrom elsewhere import pick\ntype Alias = str | int\n"
        f"{head}\n    if isinstance(value, str):\n        print(1)\n    elif isinstance(value, int):\n        print(2)\n"
    )
    assert ("        case _:\n            pass\n" in _fix(source, _TYPE)) is fixed
    assert (_fix(source, _TYPE) != source) is fixed
    assert _fix(f"{source}    else:\n        print(3)\n", _TYPE).count("case") == (0 if "pick(" in head else 3)


@pytest.mark.parametrize(
    ("annotation", "fixed"),
    [
        ("Text | str | None", False),
        ("dict[str, int] | str | None", True),
        ("JsonValue", True),
        ("object", True),
    ],
)
def test_a_dict_case_needs_a_subject_that_cannot_be_a_typed_dict(annotation: str, *, fixed: bool) -> None:
    source = dedent(f"""\
        from pydantic import JsonValue
        from elsewhere import Text
        def label(value: {annotation}):
            if isinstance(value, str):
                return 1
            if isinstance(value, dict):
                return 2
            return 3
        """)
    assert (_fix(source, _TYPE) != source) is fixed


@pytest.mark.parametrize(
    ("test", "pattern"),
    [
        ("isinstance(value, (list, tuple))", "list() | tuple()"),
        ("isinstance(value, list | tuple)", "list() | tuple()"),
        ("isinstance(value, Custom)", None),
        ("isinstance(value, (list, Custom))", None),
        ("isinstance(value, ())", None),
    ],
)
def test_type_groups(test: str, pattern: str | None) -> None:
    source = dedent(f"""\
        Custom = (int, float)
        def label(value):
            if isinstance(value, dict):
                return 1
            if {test}:
                return 2
            if isinstance(value, str):
                return 3
            return 4
        """)
    fixed = _fix(source, _TYPE)
    assert fixed == source if pattern is None else f"        case {pattern}:\n" in fixed


@pytest.mark.parametrize(
    ("declaration", "fixed"),
    [
        ('kind: Literal["a", "b"]', False),
        ('kind: Literal["a", "b", "c"]', False),
        ("kind: str", True),
    ],
)
def test_a_closed_literal_needs_named_cases_and_is_left_alone(declaration: str, *, fixed: bool) -> None:
    source = "from typing import Literal\n" + _LADDER.replace("kind, other", declaration)
    assert (_fix(source) != source) is fixed


@pytest.mark.parametrize(("last", "fixed"), [("", False), ("    C = 3\n", True)], ids=["all-members", "one-left"])
def test_an_enum_with_a_case_for_every_member_is_left_alone(last: str, *, fixed: bool) -> None:
    ladder = _LADDER.replace('"a"', "Kind.A").replace('"b"', "Kind.B").replace("kind, other", "kind: Kind")
    source = f"from enum import Enum\nclass Kind(Enum):\n    A = 1\n    B = 2\n{last}{ladder}"
    assert (_fix(source) != source) is fixed


@pytest.mark.parametrize(
    ("statement", "fixed"),
    [
        ("assert_never(kind)", False),
        ("return assert_never(kind)", False),
        ("typing.assert_never(kind)", False),
        ("unreachable(kind)", False),
        ("print(kind)\n        assert_never(kind)", False),
        ("print(kind)", True),
        ("other" + ".a()" * 300, True),
    ],
)
@pytest.mark.parametrize("subject", ["kind", "kind: str"])
def test_a_fallback_that_asserts_never_is_left_alone(subject: str, statement: str, *, fixed: bool) -> None:
    ladder = _LADDER.replace("return 3", statement).replace("kind, other", subject)
    source = f"import typing\nfrom typing import assert_never, assert_never as unreachable\n{ladder}"
    assert (_fix(source) != source) is fixed


def test_a_type_ladder_that_asserts_never_is_left_alone() -> None:
    source = dedent("""\
        from typing import assert_never
        def label(item):
            value = item.value
            if isinstance(value, str):
                return 1
            elif isinstance(value, int):
                return 2
            else:
                assert_never(value)
        """)
    assert _fix(source, _TYPE) == source
    assert _fix(source.replace("assert_never(value)", "return 3"), _TYPE) != source


def test_an_assert_never_after_the_ladder_leaves_it_alone() -> None:
    source = dedent("""\
        from typing import assert_never
        def label(value: int | str | bytes):
            if isinstance(value, str):
                return 1
            elif isinstance(value, bytes):
                return 2
            print(value)
        """)
    assert _fix(source, _TYPE) != source
    asserted = source.replace("print(value)", "assert_never(value)")
    assert _fix(asserted, _TYPE) == asserted


@pytest.mark.parametrize(
    "ending",
    ["", "    else:\n        print(kind)\n", "    else:\n        raise ValueError(kind)\n"],
    ids=["no-else", "else-works", "else-raises"],
)
@pytest.mark.parametrize(
    ("head", "fixed"),
    [
        ("def label(kind):", True),
        ("def label(kind: str):", True),
        ("def label(kind: 'Kind | str'):", True),
        ("def label(kind: Any):", True),
        ("def outer(kind: str):\n  def label():", True),
        ("def label(kind: Kind):", False),
        ("def label(kind: 'Kind | None'):", False),
        ("def label(kind: str):\n    kind = flow.kind", False),
        ("def label(flow):\n    kind = flow.kind", False),
        ("def outer(kind: str):\n  def label():\n    kind = flow.kind", False),
        ("for kind in flow.kinds:", False),
    ],
)
def test_a_subject_that_may_be_a_closed_type_is_left_alone(head: str, ending: str, *, fixed: bool) -> None:
    ladder = "".join(
        f"    {'elif' if index else 'if'} kind == {value!r}:\n        print({index})\n"
        for index, value in enumerate("abc")
    )
    source = f"from typing import Any\nfrom elsewhere import Kind, flow\n{head}\n{ladder}{ending}"
    assert (_fix(source) != source) is fixed


@pytest.mark.parametrize(
    ("annotation", "fixed"), [("str | list[int]", False), ("str | list[int] | None", True), ("object", True)]
)
def test_a_union_with_a_case_for_every_type_is_left_alone(annotation: str, *, fixed: bool) -> None:
    source = dedent(f"""\
        def label(value: {annotation}):
            if isinstance(value, str):
                return 1
            if isinstance(value, list):
                return 2
            return 3
        """)
    assert (_fix(source, _TYPE) != source) is fixed


@pytest.mark.parametrize("name", [".basedpyright/baseline.json", "python/.basedpyright-baseline.json"])
def test_a_file_with_accepted_type_errors_is_left_alone(tmp_path: Path, name: str) -> None:
    (tmp_path / "pyproject.toml").write_text("[project]\nrequires-python = '>=3.14'\n", encoding="utf-8")
    path = tmp_path / "python/app/dispatch.py"
    baseline = tmp_path / name
    baseline.parent.mkdir(exist_ok=True)
    relative = path.relative_to(tmp_path / ("python" if name.startswith("python") else "")).as_posix()
    baseline.write_text(json.dumps({"files": {f"./{relative}": []}}), encoding="utf-8")
    assert fix_source(path, _LADDER, rule_ids=[_VALUE]) == _LADDER
    assert fix_source(path.with_name("other.py"), _LADDER, rule_ids=[_VALUE]) != _LADDER


def _random_ladder(rng: random.Random) -> str:
    literals = ['"a"', '"b"', '"c"', "0", "1.5", "-2", 'b"x"']
    values = rng.choice([rng.sample(literals, k=rng.randint(3, 5)), ["Kind.A", "Kind.B"]])
    siblings = rng.random() < 0.5
    lines: list[str] = []
    for index, value in enumerate(values):
        keyword = "if" if siblings or not index else "elif"
        lines += ["# note"] * (rng.random() < 0.2) if siblings else []
        lines.append(f"{keyword} kind == {value}:{'  # why' * (rng.random() < 0.3)}")
        body = [f"log.append({index})"] * rng.randint(0, 2) + [f'log.append("""x\n  y{index}\n""")'] * rng.randint(0, 1)
        body.append(f"return {index}" if siblings or rng.random() < 0.5 else f"log.append('end{index}')")
        lines += [line for part in body for line in _body_lines(part)]
        lines += [""] * rng.randint(0, 1)
    if siblings or rng.random() < 0.3:
        lines.append("return 'rest'")
    elif rng.random() < 0.7:
        lines += ["else:", "    log.append('else')"]
    return "\n".join(lines) + "\n"


def _body_lines(part: str) -> list[str]:
    first, *rest = part.split("\n")
    return [f"    {first}", *rest]


def _indented(ladder: str) -> str:
    inside = False
    lines: list[str] = []
    for line in ladder.split("\n"):
        lines.append(line if inside or not line else indent(line, "    "))
        inside ^= line.count('"""') % 2 == 1
    return "\n".join(lines)


def test_random_ladders_behave_the_same() -> None:
    rng = random.Random(29)
    rewritten = 0
    for _ in range(300):
        source = (
            "import enum\nclass Kind(enum.StrEnum):\n    A = 'a!'\n    B = 'b!'\n"
            "def label(kind, log):\n" + _indented(_random_ladder(rng))
        )
        fixed = _fix(source)
        rewritten += fixed != source
        assert _outcomes(fixed) == _outcomes(source), source
    assert rewritten > 150


def _outcomes(source: str) -> list[str]:
    namespace: dict[str, object] = {}
    exec(source, namespace)  # ruff: ignore[exec] -- runs generated ladders only.
    label = namespace["label"]
    assert callable(label)
    kinds: tuple[object, ...] = ("a", "b", "c", 0, False, 1.5, -2, b"x", "a!", "b!", None, object)
    outcomes: list[str] = []
    for kind in kinds:
        log: list[object] = []
        outcomes.append(f"{label(kind, log)!r} {log!r}")
    return outcomes
