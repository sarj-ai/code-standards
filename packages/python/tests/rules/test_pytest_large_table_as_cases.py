from typing import TYPE_CHECKING

import pytest

from sarj_python_lint._fixes import apply_fixes
from sarj_python_lint.rules.pytest_large_table_as_cases import PytestLargeTableAsCases


if TYPE_CHECKING:
    from pathlib import Path

    from sarj_python_lint.rule_base import Diagnostic


_ROWS = ", ".join(str(number) for number in range(8))
_PAIRS = ", ".join(f"({number}, 'v{number}')" for number in range(8))
_SIX_PAIRS = "(-1, False), (0, True), (+1.5, True), (2, True), (3, True), (4, False)"
_IDS = ", ".join(f"'n{number}'" for number in range(8))
_PARAMS = ", ".join(f"pytest.param({number}, id='n{number}')" for number in range(8))
_NAMED = "".join(f"        ('n{number}', {number}),\n" for number in range(8))
_CHECK = "def test_value(value):\n    assert check(value)\n"
_TABLE = f"@pytest.mark.parametrize('value', [{_ROWS}])\n"


def _diagnostics(tmp_path: Path, source: str, *, pytest_requirement: str = "pytest>=9.1") -> list[Diagnostic]:
    (tmp_path / "pyproject.toml").write_text(
        f'[project]\nname = "shop"\n\n[dependency-groups]\ndev = ["{pytest_requirement}", "not a requirement !"]\n',
        encoding="utf-8",
    )
    path = tmp_path / "tests" / "test_value.py"
    path.parent.mkdir(exist_ok=True)
    path.write_text(source, encoding="utf-8")
    return PytestLargeTableAsCases().check(path, source)


def _fixed(tmp_path: Path, body: str) -> str | None:
    source = f"import pytest\n\n{body}"
    (diagnostic,) = _diagnostics(tmp_path, source)
    if not diagnostic.fixes:
        return None
    result = apply_fixes(source, diagnostic.fixes)
    assert _diagnostics(tmp_path, result) == []
    return result.removeprefix("import pytest\n\n")


@pytest.mark.parametrize(
    ("body", "fixed"),
    [
        pytest.param(
            _TABLE + _CHECK,
            f"def test_value(subtests: pytest.Subtests):\n    for value in [{_ROWS}]:\n"
            "        with subtests.test(value=value):\n            assert check(value)\n",
            id="one-column",
        ),
        pytest.param(
            f"@pytest.mark.parametrize(('value', 'valid'), [{_SIX_PAIRS}])\n"
            "def test_value(value: float, valid: bool):\n    assert check(value) is valid\n",
            "def test_value(subtests: pytest.Subtests):\n"
            f"    for value, valid in [{_SIX_PAIRS}]:\n"
            "        with subtests.test(value=value, valid=valid):\n            assert check(value) is valid\n",
            id="single-assertion-on-six-literal-pairs",
        ),
        pytest.param(
            "@pytest.mark.parametrize('value', [0, 1, 2], ids=['zero', 'one', 'two'])\n" + _CHECK,
            "def test_value(subtests: pytest.Subtests):\n"
            "    for case, value in [\n        ('zero', 0),\n        ('one', 1),\n        ('two', 2),\n    ]:\n"
            "        with subtests.test(case):\n            assert check(value)\n",
            id="three-labeled-values",
        ),
        pytest.param(
            "@pytest.mark.parametrize(('n', 'ok'), [pytest.param(-1, False, id='negative'), "
            "pytest.param(0, True, id='zero'), pytest.param(1, True, id='positive')])\n"
            "def test_value(n: int, ok: bool):\n    assert check(n) is ok\n",
            "def test_value(subtests: pytest.Subtests):\n"
            "    for case, n, ok in [\n        ('negative', -1, False),\n        ('zero', 0, True),\n"
            "        ('positive', 1, True),\n    ]:\n"
            "        with subtests.test(case):\n            assert check(n) is ok\n",
            id="three-labeled-pairs",
        ),
        pytest.param(
            "@pytest.mark.parametrize('value', [0, 1, 2, 3])\n" + _CHECK,
            "def test_value(subtests: pytest.Subtests):\n    for value in [0, 1, 2, 3]:\n"
            "        with subtests.test(value=value):\n            assert check(value)\n",
            id="four-literal-values",
        ),
        pytest.param(
            "@pytest.mark.parametrize('value', [0, 1, 2, 3])\n"
            "def test_value(value):\n    read = parse(value)\n    assert read\n",
            "def test_value(subtests: pytest.Subtests):\n    for value in [0, 1, 2, 3]:\n"
            "        with subtests.test(value=value):\n            read = parse(value)\n            assert read\n",
            id="four-literal-rows-with-setup",
        ),
        pytest.param(
            "@pytest.mark.parametrize(('items', 'tags', 'meta'), ["
            "([1], {1}, {'a': 1}), ([2], {2}, {'a': 2}), ([3], {3}, {'a': 3}), ([4], {4}, {'a': -4})])\n"
            "def test_value(items, tags, meta):\n    assert check(items, tags, meta)\n",
            "def test_value(subtests: pytest.Subtests):\n"
            "    for items, tags, meta in ["
            "([1], {1}, {'a': 1}), ([2], {2}, {'a': 2}), ([3], {3}, {'a': 3}), ([4], {4}, {'a': -4})]:\n"
            "        with subtests.test(items=items, tags=tags, meta=meta):\n"
            "            assert check(items, tags, meta)\n",
            id="four-literal-container-rows",
        ),
        pytest.param(
            "@pytest.mark.parametrize('payload', ["
            + ", ".join(f"pytest.param({{'k': {number}}}, id='n{number}')" for number in range(4))
            + "])\ndef test_value(payload):\n    parsed = parse(payload)\n    assert parsed\n",
            "def test_value(subtests: pytest.Subtests):\n    for case, payload in [\n"
            + "".join(f"        ('n{number}', {{'k': {number}}}),\n" for number in range(4))
            + "    ]:\n        with subtests.test(case):\n            parsed = parse(payload)\n            assert parsed\n",
            id="four-named-dict-rows-with-setup",
        ),
        pytest.param(
            "@pytest.mark.parametrize('value', ["
            + ", ".join(f"pytest.param({number}, id='n{number}')" for number in range(5))
            + "])\ndef test_value(value):\n    with pytest.raises(ValueError):\n        parse(value)\n",
            "def test_value(subtests: pytest.Subtests):\n    for case, value in [\n"
            + "".join(f"        ('n{number}', {number}),\n" for number in range(5))
            + "    ]:\n        with subtests.test(case), pytest.raises(ValueError):\n            parse(value)\n",
            id="five-named-rejections",
        ),
        pytest.param(
            f"@pytest.mark.parametrize(('number', 'text'), [{_PAIRS}])\n"
            "def test_value(number: int, text: str) -> None:\n"
            '    """Reads the text."""\n'
            "    read = parse(text)\n\n    assert read == number\n",
            "def test_value(subtests: pytest.Subtests) -> None:\n"
            '    """Reads the text."""\n'
            f"    for number, text in [{_PAIRS}]:\n"
            "        with subtests.test(number=number, text=text):\n"
            "            read = parse(text)\n\n            assert read == number\n",
            id="columns-and-docstring",
        ),
        pytest.param(
            f"LAST = 9\n@pytest.mark.parametrize('value', [{_ROWS}, LAST])\n{_CHECK}def other():\n    LAST = 1\n",
            f"LAST = 9\ndef test_value(subtests: pytest.Subtests):\n    for value in [{_ROWS}, LAST]:\n"
            "        with subtests.test(value=value):\n            assert check(value)\ndef other():\n    LAST = 1\n",
            id="same-name-in-another-function",
        ),
        pytest.param(
            _TABLE + "def test_value(value):\n    with pytest.raises(ValueError, match='bad'):\n        parse(value)\n",
            f"def test_value(subtests: pytest.Subtests):\n    for value in [{_ROWS}]:\n"
            "        with subtests.test(value=value), pytest.raises(ValueError, match='bad'):\n"
            "            parse(value)\n",
            id="raises-joins-the-subtest",
        ),
        pytest.param(
            _TABLE + "def test_value(value):\n    with pytest.raises(ValueError):  # refused\n        parse(value)\n",
            f"def test_value(subtests: pytest.Subtests):\n    for value in [{_ROWS}]:\n"
            "        with subtests.test(value=value):\n            with pytest.raises(ValueError):  # refused\n"
            "                parse(value)\n",
            id="commented-raises-stays-nested",
        ),
        pytest.param(
            f"@pytest.mark.parametrize('value', [{_ROWS}], ids=[{_IDS}])\n{_CHECK}",
            f"def test_value(subtests: pytest.Subtests):\n    for case, value in [\n{_NAMED}    ]:\n"
            "        with subtests.test(case):\n            assert check(value)\n",
            id="literal-ids",
        ),
        pytest.param(
            f"@pytest.mark.parametrize('value', [{_PARAMS}])\n{_CHECK}",
            f"def test_value(subtests: pytest.Subtests):\n    for case, value in [\n{_NAMED}    ]:\n"
            "        with subtests.test(case):\n            assert check(value)\n",
            id="pytest-params",
        ),
        pytest.param(
            f"@pytest.mark.parametrize('value', [{_ROWS}, 9, (1, -2)])\n"
            "def test_value(value: int | tuple[int, int]) -> None:\n    assert check(value)\n",
            f"def test_value(subtests: pytest.Subtests) -> None:\n    for value in [{_ROWS}, 9, (1, -2)]:\n"
            "        with subtests.test(value=value):\n            assert check(value)\n",
            id="annotated-values",
        ),
        pytest.param(
            f"@pytest.mark.parametrize('value,', [{', '.join(f'({number},)' for number in range(8))}])\n{_CHECK}",
            f"def test_value(subtests: pytest.Subtests):\n"
            f"    for (value,) in [{', '.join(f'({number},)' for number in range(8))}]:\n"
            "        with subtests.test(value=value):\n            assert check(value)\n",
            id="trailing-comma-name-unpacks",
        ),
        pytest.param(
            _TABLE + "def test_value(value):\n    with (pytest.raises(ValueError)) as caught:\n        parse(value)\n",
            f"def test_value(subtests: pytest.Subtests):\n    for value in [{_ROWS}]:\n"
            "        with subtests.test(value=value):\n            with (pytest.raises(ValueError)) as caught:\n"
            "                parse(value)\n",
            id="parenthesized-raises-stays-nested",
        ),
        pytest.param(
            f"@pytest.mark.parametrize(['value'], [{', '.join(f'({number},)' for number in range(8))}])\n{_CHECK}",
            f"def test_value(subtests: pytest.Subtests):\n"
            f"    for (value,) in [{', '.join(f'({number},)' for number in range(8))}]:\n"
            "        with subtests.test(value=value):\n            assert check(value)\n",
            id="one-column-tuple-rows",
        ),
        pytest.param(
            "class TestValue:\n    @pytest.mark.parametrize('value', [\n        # small\n"
            f"        {_ROWS},\n    ])\n    def test_value(self, value):\n        assert check(value)  # exact\n",
            "class TestValue:\n    def test_value(self, subtests: pytest.Subtests):\n        for value in [\n"
            f"        # small\n        {_ROWS},\n    ]:\n            with subtests.test(value=value):\n"
            "                assert check(value)  # exact\n",
            id="method-with-comments",
        ),
    ],
)
def test_turns_rows_into_subtests(tmp_path: Path, body: str, fixed: str) -> None:
    assert _fixed(tmp_path, body) == fixed


def _declared(annotation: str, rows: str) -> str:
    return (
        f"def test_value(subtests: pytest.Subtests):\n    cases: {annotation} = {rows}\n"
        "    for value in cases:\n        with subtests.test(value=value):\n            assert check(value)\n"
    )


@pytest.mark.parametrize(
    ("table", "annotation", "fixed"),
    [
        pytest.param(f"[{_ROWS}, {{}}]", "object", _declared("list[object]", f"[{_ROWS}, {{}}]"), id="object"),
        pytest.param(
            "[[1], [-2], [True], []]", "list[int]", _declared("list[list[int]]", "[[1], [-2], [True], []]"), id="lists"
        ),
        pytest.param(
            "[{'a': 1.5}, {'a': None}, None, {}]",
            "dict[str, float | None] | None",
            _declared("list[dict[str, float | None] | None]", "[{'a': 1.5}, {'a': None}, None, {}]"),
            id="optional-dicts",
        ),
    ],
)
def test_declares_the_table_when_the_rows_do_not_show_the_column_type(
    tmp_path: Path, table: str, annotation: str, fixed: str
) -> None:
    body = (
        f"@pytest.mark.parametrize('value', {table})\ndef test_value(value: {annotation}):\n    assert check(value)\n"
    )
    assert _fixed(tmp_path, body) == fixed


@pytest.mark.parametrize(
    "decorator",
    [
        pytest.param("'state', [{'a': 1}, {'a': 2}, {}], ids=['one', 'two', 'none']", id="ids"),
        pytest.param(
            "'state', [pytest.param({'a': 1}, id='one'), pytest.param({'a': 2}, id='two'), pytest.param({}, id='none')]",
            id="params",
        ),
        pytest.param("['state'], [({'a': 1},), ({'a': 2},), ({},)], ids=['one', 'two', 'none']", id="tuple-rows"),
    ],
)
def test_declares_a_dictionary_when_the_rows_have_names(tmp_path: Path, decorator: str) -> None:
    body = (
        f"from pydantic import JsonValue\n@pytest.mark.parametrize({decorator})\ndef test_value(state: dict[str, JsonValue]) -> None:\n"
        "    with pytest.raises(ValueError):\n        parse(state)\n"
    )
    assert _fixed(tmp_path, body) == (
        "from pydantic import JsonValue\ndef test_value(subtests: pytest.Subtests) -> None:\n"
        "    cases: dict[str, dict[str, JsonValue]] = {\n"
        "        'one': {'a': 1},\n        'two': {'a': 2},\n        'none': {},\n    }\n"
        "    for case, state in cases.items():\n"
        "        with subtests.test(case), pytest.raises(ValueError):\n            parse(state)\n"
    )


@pytest.mark.parametrize(
    ("rows", "annotation"),
    [
        pytest.param("[{'a': 'x'}, {'a': False}, {}, {'b': 'y'}]", "dict[str, str]", id="bool-for-text"),
        pytest.param("[{'a': 'x'}, {'a': None}, {}, {'b': 'y'}]", "dict[str, str]", id="none-for-text"),
        pytest.param("[{1: 'x'}, {2: 'y'}, {3: 'z'}, {}]", "dict[str, str]", id="number-for-key"),
        pytest.param("[[1], [2.5], [3], [4]]", "list[int]", id="float-for-int"),
        pytest.param("[[1], [2], [3], None]", "list[int]", id="none-for-list"),
        pytest.param("[1, 2, 3, 4]", "Digit", id="named-type"),
        pytest.param("[1, 2, 3, 4]", "'Digit'", id="quoted-type"),
        pytest.param("['a', 'b', 'c', 'd']", "Literal['a', 'b']", id="literal-type"),
        pytest.param(f"[{_ROWS}, dict[str, str]()]", "JsonValue", id="built-dict-in-json"),
        pytest.param(f"[{_ROWS}, [dict[str, str]()]]", "list[JsonValue]", id="nested-built-dict-in-json"),
        pytest.param(f"[{_ROWS}, {{'a': (1, 2)}}]", "JsonValue", id="tuple-in-json"),
        pytest.param(f"[{_ROWS}, {{**BASE}}]", "dict[str, int]", id="unpacked-dict"),
        pytest.param(f"[{_ROWS}, {{}}, BASE]", "dict[str, object]", id="dict-by-name"),
        pytest.param("([1], [2], [3], [4])", "list[int]", id="table-is-a-tuple"),
        pytest.param(f"[{', '.join(['lambda n: n'] * 8)}]", "Callable[[int], int]", id="lambda-with-a-parameter"),
        pytest.param(f"[{', '.join(['re.match(text, text)'] * 8)}]", "re.Match[str]", id="call-that-may-return-none"),
        pytest.param(f"[{_ROWS}, Kind.A]", "str", id="enum-member-for-text"),
        pytest.param(f"[{_ROWS}, build()]", "Token", id="undeclared-helper"),
        pytest.param(f"[{', '.join(['Child()'] * 8)}]", "Base", id="instance-of-a-subclass"),
    ],
)
def test_keeps_the_table_when_a_row_may_not_fit_the_annotation(tmp_path: Path, rows: str, annotation: str) -> None:
    body = (
        f"from pydantic import JsonValue\n@pytest.mark.parametrize('value', {rows})\n"
        f"def test_value(value: {annotation}):\n    assert check(value)\n"
    )
    assert _fixed(tmp_path, body) is None


@pytest.mark.parametrize(
    ("row", "annotation", "fixed"),
    [
        ("LONG", "str", True),
        ("LONG.replace('a', 'b')", "str | None", True),
        ("LONG + '!' * 3", "str", True),
        ("json.dumps({'a': 1})", "str", True),
        ("LIMIT", "int", True),
        ("LIMIT", "Limit", False),
        ("KIND", "Kind", True),
        ("LOOP", "Kind", False),
        ("SELF", "tuple[int, ...]", False),
        ("(Kind.A, Kind.B)", "tuple[Kind, ...]", True),
        ("load('a')", "str", False),
        ("UNKNOWN", "str", False),
        ("frozenset[Kind]()", "frozenset[Kind]", True),
    ],
)
def test_annotated_rows_need_values_of_a_known_type(tmp_path: Path, row: str, annotation: str, *, fixed: bool) -> None:
    rows = ", ".join([row] * 8)
    body = (
        "import json\nfrom app import Kind, Limit, UNKNOWN, load\nLONG = 'aaa'\nLIMIT: int = load()\nKIND = Kind('a')\n"
        f"LOOP = BACK\nBACK = LOOP\nSELF = (\n    SELF,\n)\n@pytest.mark.parametrize('value', [{rows}])\n"
        f"def test_value(value: {annotation}):\n    assert check(value)\n"
    )
    assert (_fixed(tmp_path, body) is not None) is fixed


def test_keeps_annotated_list_rows_with_columns_of_several_types(tmp_path: Path) -> None:
    rows = ", ".join(f"[{number}, 'v{number}']" for number in range(8))
    table = f"@pytest.mark.parametrize(('n', 'text'), [{rows}])\n"
    check = "    assert check(n, text)\n"
    assert _fixed(tmp_path, f"{table}def test_value(n: int, text: str):\n{check}") is None
    assert _fixed(tmp_path, f"{table}def test_value(n, text):\n{check}") is not None


def test_keeps_the_table_when_json_value_is_another_type(tmp_path: Path) -> None:
    body = (
        "from shop.json import JsonValue\n@pytest.mark.parametrize('value', [{}, [], {'a': 1}, [2]])\n"
        "def test_value(value: JsonValue):\n    assert check(value)\n"
    )
    assert _fixed(tmp_path, body) is None


def test_keeps_the_table_when_a_column_hides_its_own_type(tmp_path: Path) -> None:
    body = (
        "import pydantic\n@pytest.mark.parametrize('pydantic', [{}, [], {'a': 1}, [2]])\n"
        "def test_value(pydantic: pydantic.JsonValue):\n    assert check(pydantic)\n"
    )
    assert _fixed(tmp_path, body) is None


def test_a_declared_table_keeps_the_only_use_of_an_import(tmp_path: Path) -> None:
    rows = "[{'a': 1}, {'a': 2}, {'a': 3}, {}]"
    body = (
        f"from collections.abc import Mapping\n@pytest.mark.parametrize('value', {rows})\n"
        "def test_value(value: Mapping[str, int]):\n    assert check(value)\n"
    )
    assert _fixed(tmp_path, body) == "from collections.abc import Mapping\n" + _declared(
        "list[Mapping[str, int]]", rows
    )


@pytest.mark.parametrize(
    "call",
    ["build(**options)", "build(name=label)", "@pytest.fixture\ndef other(): return build(name=label, **options)"],
    ids=["unpacked", "name", "in-a-fixture"],
)
def test_fixes_beside_a_call_that_makes_no_fixture(tmp_path: Path, call: str) -> None:
    fixed = _fixed(tmp_path, f"{call}\n\n{_TABLE}{_CHECK}")
    assert fixed is not None
    assert fixed.startswith(f"{call}\n\ndef test_value(subtests: pytest.Subtests):")


@pytest.mark.parametrize(
    "body",
    [
        pytest.param(f"@pytest.mark.parametrize('value', [{_ROWS}], ids=make_id)\n{_CHECK}", id="computed-ids"),
        pytest.param(
            f"@pytest.mark.parametrize('value', [0, 1, 2, 3, 4, 5], ids=['a', 'a', 'b', 'c', 'd', 'e'])\n{_CHECK}",
            id="repeated-ids",
        ),
        pytest.param(
            "class TestValue:\n    @pytest.mark.parametrize('value', [0, 1, 2, 3, 4, 5])\n"
            "    def test_value(self, value):\n        assert self.check(value)\n",
            id="uses-the-test-instance",
        ),
        pytest.param(
            "@pytest.mark.parametrize('value', [0, 1, 2, 3, 4, 5])\n"
            "def test_value(value):\n    assert check(**locals())\n",
            id="passes-the-local-namespace",
        ),
        pytest.param(f"{_TABLE}def test_value(value):\n    assert check(**vars())\n", id="passes-local-vars"),
        pytest.param(
            f"from builtins import locals as scope\n{_TABLE}def test_value(value):\n    assert check(**scope())\n",
            id="aliased-locals",
        ),
        pytest.param(
            "from builtins import locals as scope\ndef helper(scope): return scope\n"
            f"{_TABLE}def test_value(value):\n    assert check(**scope())\n",
            id="local-shadow-of-imported-locals",
        ),
        pytest.param(
            f"scope = locals\n{_TABLE}def test_value(value):\n    assert check(**scope())\n",
            id="assigned-locals",
        ),
        pytest.param(
            f"import inspect\n{_TABLE}def test_value(value):\n    assert check(**inspect.currentframe().f_locals)\n",
            id="frame-locals",
        ),
        pytest.param(
            f"FIXTURE = 'subtests'\n@pytest.fixture(name=FIXTURE)\ndef other(): return []\n\n{_TABLE}{_CHECK}",
            id="computed-fixture-name",
        ),
        pytest.param(
            f"KW = dict(name='sub' + 'tests')\n@pytest.fixture(**KW)\ndef other(): return []\n\n{_TABLE}{_CHECK}",
            id="unpacked-fixture-name",
        ),
        pytest.param(
            "opts = {'name': 'subtests'}\ndef make_cases(): return []\n"
            f"cases = pytest.fixture(make_cases, **opts)\n{_TABLE}{_CHECK}",
            id="unpacked-fixture-factory",
        ),
        pytest.param(
            "opts = {'name': 'subtests'}\nregister = pytest.fixture(**opts)\n"
            f"@register\ndef other(): return []\n\n{_TABLE}{_CHECK}",
            id="stored-fixture-decorator",
        ),
        pytest.param(
            f"@pytest.mark.parametrize('value', [0, 1, 2, 3, 4, 5])\n{_CHECK}\ndef test_max():\n    test_value(255)\n",
            id="called-directly",
        ),
        pytest.param(f"{_TABLE}{_CHECK}\ncheck_max = test_value\n", id="aliased-test"),
        pytest.param(
            f"class TestValue:\n    {_TABLE}    def test_value(self, value):\n        assert check(value)\n"
            "    def test_max(self):\n        self.test_value(255)\n",
            id="called-as-a-method",
        ),
        pytest.param(f"@pytest.fixture\ndef subtests(): return []\n\n{_TABLE}{_CHECK}", id="shadows-subtests"),
        pytest.param(
            f"@pytest.fixture(name='subtests')\ndef other(): return []\n\n{_TABLE}{_CHECK}",
            id="shadows-subtests-by-name",
        ),
        pytest.param(
            f"class TestValue:\n    @pytest.fixture\n    def subtests(self): return []\n\n    {_TABLE}"
            "    def test_value(self, value):\n        assert check(value)\n",
            id="class-fixture-shadows-subtests",
        ),
        pytest.param(f"@pytest.mark.parametrize('value', [{_ROWS}, value])\n{_CHECK}", id="table-reads-a-column-name"),
        pytest.param(
            f"@pytest.mark.parametrize('value', [{_ROWS}, seen])\n"
            "def test_value(value):\n    seen = check(value)\n    assert seen\n",
            id="table-reads-a-local-name",
        ),
        pytest.param(
            f"class TestValue:\n    LAST = 9\n    @pytest.mark.parametrize('value', [{_ROWS}, LAST])\n"
            "    def test_value(self, value):\n        assert check(value)\n",
            id="table-reads-a-class-name",
        ),
        pytest.param(f"{_TABLE[:-1]}  # digits only\n{_CHECK}", id="comment-after-the-table"),
        pytest.param(
            f"@pytest.mark.parametrize(\n    'value', [\n    {_ROWS},\n    ],  # keep in sync\n)\n{_CHECK}",
            id="comment-on-the-closing-line",
        ),
        pytest.param(
            f"class TestValue:\n    import os\n\n    @pytest.mark.parametrize('value', [{_ROWS}, os.sep])\n"
            "    def test_value(self, value):\n        assert check(value)\n",
            id="table-reads-a-class-import",
        ),
        pytest.param(
            f"{_TABLE}def test_value(value):\n    with suppress(ValueError):\n        read = parse(value)\n"
            "    assert read\n",
            id="value-kept-from-the-row-before",
        ),
        pytest.param(f"{_TABLE}# keep\n{_CHECK}", id="comment-outside-the-table"),
        pytest.param(f"{_TABLE}def test_value(value):\n    assert check(value, '''a\nb''')\n", id="multi-line-string"),
        pytest.param(f"{_TABLE}def test_value(value): assert check(value)\n", id="one-line-body"),
        pytest.param(
            f"{_TABLE}def test_value(value):\n    ok = value and (read := parse(value))\n    assert read\n",
            id="assignment-expression-may-be-skipped",
        ),
        pytest.param(
            f"LAST = 9\n@pytest.mark.parametrize('value', [{_ROWS}, LAST])\n{_CHECK}LAST = 10\n", id="name-bound-again"
        ),
        pytest.param(
            f"LAST = 9\n@pytest.mark.parametrize('value', [{_ROWS}, LAST])\n{_CHECK}del LAST\n", id="name-deleted"
        ),
        pytest.param(
            f"{_TABLE}def test_value(value):\n    with suppress(ValueError), Session(value) as session:\n"
            "        session.send()\n    assert session.closed\n",
            id="with-target-may-stay-unset",
        ),
        pytest.param(f"@pytest.mark.parametrize('value', [{_ROWS}, (last := 9)])\n{_CHECK}", id="table-assigns-a-name"),
        pytest.param(
            "from pytest import param\n@pytest.mark.parametrize('value', ["
            + ", ".join(f"param({number}, id='n{number}')" for number in range(5))
            + f"])\n{_CHECK}",
            id="keep-the-only-use-of-an-imported-param",
        ),
        pytest.param(
            "from collections.abc import Callable\n"
            f"@pytest.mark.parametrize('value', [{', '.join(f'lambda: {n}' for n in range(8))}])\n"
            "def test_value(value: Callable[[], int]) -> None:\n    assert check(value)\n",
            id="annotation-is-the-only-use-of-an-import",
        ),
        pytest.param(
            "@pytest.mark.parametrize(('value', 'read'), [(1, []), (2, []), (3, []), (4, [])])\n"
            "def test_value(value: int, read: list[int]) -> None:\n    assert check(value) == read\n",
            id="two-columns-need-a-declared-type",
        ),
        pytest.param(
            "@pytest.mark.parametrize(['value'], [([],), ([1],), ([2],), ([3],)])\n"
            "def test_value(value: list[int]) -> None:\n    assert check(value)\n",
            id="unnamed-tuple-rows-need-a-declared-type",
        ),
        pytest.param(
            "from pydantic import JsonValue\nclass TestValue:\n    def JsonValue(self): ...\n"
            "    @pytest.mark.parametrize('value', [{}, [], {'a': 1}, [2]])\n"
            "    def test_value(self, value: JsonValue) -> None:\n        assert check(value)\n",
            id="column-type-belongs-to-the-class",
        ),
        pytest.param(
            "from pydantic import JsonValue\n@pytest.mark.parametrize('value', [{}, [], {'a': 1}, [2]])\n"
            "def test_value(value: JsonValue) -> None:\n    JsonValue = check(value)\n    assert JsonValue\n",
            id="test-binds-the-name-of-the-column-type",
        ),
        pytest.param(
            "class TestValue:\n    class dict: ...\n"
            "    @pytest.mark.parametrize('value', [{}, {'b': 2}, {'a': 1}, {'c': 3}])\n"
            "    def test_value(self, value: dict[str, int]) -> None:\n        assert check(value)\n",
            id="class-hides-a-builtin-type",
        ),
        pytest.param(
            "@pytest.mark.parametrize('value', [{}, [], {'a': 1}, [2]])\n"
            "def test_value(value: object) -> None:\n    assert check(value, cases)\n",
            id="test-reads-the-name-of-the-declared-table",
        ),
        pytest.param(
            f"@pytest.mark.parametrize('value', [{_ROWS}, {{}}, cases])\n"
            "def test_value(value: object) -> None:\n    assert check(value)\n",
            id="table-reads-the-name-of-the-declared-table",
        ),
        pytest.param(
            "@pytest.mark.parametrize('cases', [{}, [], {'a': 1}, [2]])\n"
            "def test_value(cases: object) -> None:\n    assert check()\n",
            id="column-has-the-name-of-the-declared-table",
        ),
        pytest.param(
            "@pytest.mark.parametrize('value', [{'a': 1}, {}, {'b': 2}, {'c': 3}])\n"
            "def test_value(value: dict[str, object]) -> None:\n    value = {**value, 'k': []}\n    assert value\n",
            id="test-assigns-the-column-again",
        ),
        pytest.param(
            "import pydantic as cases\n@pytest.mark.parametrize('value', [{}, [], {'a': 1}, [2]])\n"
            "def test_value(value: cases.JsonValue) -> None:\n    assert check(value)\n",
            id="column-type-has-the-name-of-the-declared-table",
        ),
        pytest.param(
            "import pydantic as case\n@pytest.mark.parametrize('value', [{}, [], {'a': 1}, [2]], ids=['a', 'b', 'c', 'd'])\n"
            "def test_value(value: case.JsonValue) -> None:\n    assert check(value)\n",
            id="column-type-has-the-name-of-the-loop-label",
        ),
        pytest.param(
            "@pytest.mark.parametrize('list', [{}, [], {'a': 1}, [2]])\n"
            "def test_value(list: object) -> None:\n    assert check(list)\n",
            id="column-hides-the-type-of-the-declared-table",
        ),
        pytest.param(
            f"from pytest import fixture as make\n@make(**KW)\ndef other(): return []\n\n{_TABLE}{_CHECK}",
            id="unpacked-name-of-an-aliased-fixture",
        ),
        pytest.param(
            f"make = pytest.fixture\nother = make(produce, **KW)\n\n{_TABLE}{_CHECK}",
            id="unpacked-name-of-an-assigned-fixture",
        ),
        pytest.param(
            f"@fixture_union(**KW)\ndef other(): return []\n\n{_TABLE}{_CHECK}",
            id="unpacked-name-in-another-decorator",
        ),
        pytest.param(f"@ pytest.mark.parametrize('value', [{_ROWS}])\n{_CHECK}", id="space-after-at"),
        pytest.param(f"{_TABLE}{_CHECK}    # assert slow(value)\n\nOTHER = 1\n", id="comment-at-the-end-of-the-body"),
        pytest.param(
            f"LIMITS = {{'low': 1}}\n@pytest.mark.parametrize('value', [{_ROWS}, LIMITS['low']])\n{_CHECK}"
            "def test_first():\n    LIMITS['low'] = 2\n",
            id="item-of-a-changed-module-variable",
        ),
        pytest.param(
            f"LIMIT = 1\n@pytest.mark.parametrize('value', [{_ROWS}, LIMIT])\n{_CHECK}"
            "def configure():\n    global LIMIT\n    LIMIT = 2\n",
            id="name-declared-global",
        ),
        pytest.param(
            f"error = 1\n@pytest.mark.parametrize('value', [{_ROWS}, error])\n{_CHECK}"
            "try:\n    prepare()\nexcept ValueError as error:\n    pass\n",
            id="name-bound-by-a-later-except",
        ),
        pytest.param(f"@(pytest.mark.parametrize('value', [{_ROWS}]))\n{_CHECK}", id="parenthesised-decorator"),
        pytest.param(f"@pytest.mark.parametrize('msg', [{_ROWS}])\ndef test_value(msg):\n    assert msg\n", id="msg"),
        pytest.param(f"@pytest.mark.parametrize('value', [{_ROWS}, pytest.param(9)])\n{_CHECK}", id="mixed-rows"),
        pytest.param(
            "@pytest.mark.parametrize('value', [0, 1, 2, build()], ids=['a', 'b', 'c', 'd'])\n" + _CHECK,
            id="four-named-rows-with-construction-at-collection",
        ),
        pytest.param(
            "@pytest.mark.parametrize('value', ["
            + ", ".join(f"pytest.param(build({n}), id='n{n}')" for n in range(7))
            + f"])\n{_CHECK}",
            id="seven-named-parameters-with-construction-at-collection",
        ),
    ],
)
def test_reports_without_a_fix_when_the_rewrite_could_change_the_test(tmp_path: Path, body: str) -> None:
    assert _fixed(tmp_path, body) is None


@pytest.mark.parametrize(("returns", "fixed"), [(" -> Token", True), (" -> Token | None", False), ("", False)])
def test_a_helper_row_needs_the_declared_type(tmp_path: Path, returns: str, *, fixed: bool) -> None:
    rows = ", ".join(f"build({number})" for number in range(8))
    body = (
        f"from models import Token\ndef build(n){returns}:\n    return make(n)\n"
        f"@pytest.mark.parametrize('value', [{rows}])\ndef test_value(value: Token):\n    assert check(value)\n"
    )
    assert (_fixed(tmp_path, body) is not None) is fixed


def test_warning_only_table_preserves_an_annotation_import_for_a_sibling_fix(tmp_path: Path) -> None:
    source = (
        "import pytest\nfrom models import Token\n\n"
        f"@pytest.mark.parametrize('value', [{', '.join(f'Token({n})' for n in range(8))}])\n"
        "def test_long(value: Token) -> None:\n    assert check(value)\n\n"
        "@pytest.mark.parametrize('value', [Token(8), Token(9), Token(10), Token(11)], ids=['a', 'b', 'c', 'd'])\n"
        "def test_short(value: Token) -> None:\n    assert check(value)\n"
    )
    long, short = _diagnostics(tmp_path, source)
    assert long.fixes
    assert not short.fixes

    fixed = apply_fixes(source, long.fixes)
    (remaining,) = _diagnostics(tmp_path, fixed)
    assert remaining.message == short.message
    assert not remaining.fixes


def test_named_nonliteral_table_stays_quiet_when_rows_need_separate_items(
    tmp_path: Path, subtests: pytest.Subtests
) -> None:
    source = "import pytest\n@pytest.mark.parametrize('value', [0, 1, 2, build()], ids=['a', 'b', 'c', 'd'])\n" + _CHECK
    for name, filename, config in [
        ("teardown", "conftest.py", "def pytest_runtest_teardown(item):\n    reset()\n"),
        ("timeout setting", "pytest.ini", "[pytest]\ntimeout = 30\n"),
        ("timeout argument", "pytest.ini", "[pytest]\naddopts = --timeout=30\n"),
        ("timeout override", "pytest.ini", "[pytest]\naddopts = -o timeout=30\n"),
        ("required fixture", "pytest.ini", "[pytest]\nusefixtures = reset\n"),
        ("fixture override", "pytest.toml", '[pytest]\naddopts = ["-o", "usefixtures=reset"]\n'),
        ("long fixture override", "pytest.ini", "[pytest]\naddopts = --override-ini=usefixtures=reset\n"),
        ("plugin argument", "pytest.ini", "[pytest]\naddopts = -p reset_plugin\n"),
        ("required plugin", "pytest.toml", '[pytest]\nrequired_plugins = ["reset-plugin"]\n'),
        ("declared plugin", "conftest.py", 'pytest_plugins = ["reset_plugin"]\n'),
        (
            "registered plugin",
            "conftest.py",
            "def pytest_configure(config):\n    config.pluginmanager.register(Setup())\n",
        ),
    ]:
        with subtests.test(name):
            project = tmp_path / name
            project.mkdir()
            (project / filename).write_text(config, encoding="utf-8")
            assert _diagnostics(project, source) == []


def test_named_nonliteral_table_stays_quiet_with_a_conftest_above_pytest_config(tmp_path: Path) -> None:
    project = tmp_path / "nested"
    project.mkdir()
    (tmp_path / "conftest.py").write_text("def pytest_runtest_teardown(item):\n    reset()\n", encoding="utf-8")
    (project / "pytest.toml").write_text('[pytest]\ntestpaths = ["tests"]\n', encoding="utf-8")
    source = "import pytest\n@pytest.mark.parametrize('value', [0, 1, 2, build()], ids=['a', 'b', 'c', 'd'])\n" + _CHECK

    assert _diagnostics(project, source) == []


def test_named_nonliteral_table_stays_quiet_when_another_pytest_config_requires_fixtures(
    tmp_path: Path, subtests: pytest.Subtests
) -> None:
    source = "import pytest\n@pytest.mark.parametrize('value', [0, 1, 2, build()], ids=['a', 'b', 'c', 'd'])\n" + _CHECK
    for name, config_path, options in [
        ("root invocation", "../pyproject.toml", '[tool.pytest]\nusefixtures = ["reset"]\n'),
        ("explicit config", "tox.ini", "[pytest]\nusefixtures = reset\n"),
        ("commented ini section", "tox.ini", "[pytest] # see [fixtures]\nusefixtures = reset\n"),
    ]:
        with subtests.test(name):
            project = tmp_path / name / "nested"
            project.mkdir(parents=True)
            (project / "pytest.toml").write_text('[pytest]\ntestpaths = ["tests"]\n', encoding="utf-8")
            (project / config_path).write_text(options, encoding="utf-8")
            assert _diagnostics(project, source) == []


def test_a_class_fixture_only_exempts_its_own_table(tmp_path: Path) -> None:
    source = (
        "import pytest\n\n"
        "class TestClock:\n"
        "    @pytest.fixture(autouse=True)\n"
        "    def reset(self): reset_clock()\n\n"
        f"    {_TABLE}    def test_time(self, value):\n        assert check(value)\n\n"
        "class TestPrice:\n"
        f"    {_TABLE}    def test_price(self, value):\n        assert check(value)\n\n"
        f"{_TABLE}{_CHECK}"
    )
    findings = _diagnostics(tmp_path, source)
    assert [item.line for item in findings] == [13, 17]
    assert not any(item.fixes for item in findings)


@pytest.mark.parametrize(
    "body",
    [
        pytest.param(f"@pytest.mark.parametrize('value', [0, 1, 2])\n{_CHECK}", id="three-rows"),
        pytest.param("@pytest.mark.parametrize('value', [0, 1], ids=['a', 'b'])\n" + _CHECK, id="two-labeled"),
        pytest.param(
            "@pytest.mark.parametrize('value', [0, 1, 2], ids=['a', 'a', 'b'])\n" + _CHECK,
            id="three-repeated-labels",
        ),
        pytest.param(
            "@pytest.mark.parametrize('value', [0, 1, build()], ids=['a', 'b', 'c'])\n" + _CHECK,
            id="three-labeled-with-call",
        ),
        pytest.param(
            "@pytest.mark.parametrize('value', [0, 1, 2, build()], ids=['a', 'b', 'c', 'c'])\n" + _CHECK,
            id="nonliteral-rows-need-distinct-labels",
        ),
        pytest.param(f"@pytest.mark.parametrize('value', [0, 1, 2, -limit])\n{_CHECK}", id="negated-name"),
        pytest.param(
            "@pytest.mark.parametrize('value', [0, 1, 2, 3])\n"
            "def test_value(value):\n    a = step_one(value)\n    b = step_two(a)\n    c = step_three(b)\n    assert c\n",
            id="four-literal-rows-with-four-statements",
        ),
        pytest.param(
            "@pytest.mark.parametrize('value', [{'a': 1}, {'a': 2}, {'a': 3}, {**extra, 'a': 4}])\n" + _CHECK,
            id="four-rows-with-unpacked-dict",
        ),
        pytest.param(
            "@pytest.mark.parametrize('value', [[1], [2], [3], [4, *more]])\n" + _CHECK,
            id="four-rows-with-starred-list",
        ),
        pytest.param(
            "@pytest.mark.parametrize('value', [[1], [2], [3], [build()]])\n" + _CHECK,
            id="four-rows-with-call-in-list",
        ),
        pytest.param(
            "@pytest.mark.parametrize('value', [{'a': 1}, {'a': 2}, {'a': 3}, {'a': limit}])\n" + _CHECK,
            id="four-rows-with-name-in-dict",
        ),
        pytest.param(
            f"@pytest.mark.parametrize('value', [0, 1, 2, 3, pytest.param(build(), id='built')])\n{_CHECK}",
            id="named-call",
        ),
        pytest.param(
            f"@pytest.mark.parametrize('value', [0, 1, 2, 3, pytest.param(4, marks=pytest.mark.skip)])\n{_CHECK}",
            id="short-table-with-mark",
        ),
        pytest.param(
            f"@pytest.mark.parametrize('value', [0, 1, 2, 3, 4, 5, build()])\n{_CHECK}", id="seven-rows-with-a-call"
        ),
        pytest.param(f"@pytest.mark.parametrize('value', ROWS)\n{_CHECK}", id="table-by-name"),
        pytest.param(f"@pytest.mark.parametrize('value', [{_ROWS}, *MORE])\n{_CHECK}", id="starred-row"),
        pytest.param(f"{_TABLE}def test_value(value, client):\n    assert client.check(value)\n", id="fixture"),
        pytest.param(f"{_TABLE}async def test_value(value):\n    assert await check(value)\n", id="async"),
        pytest.param(f"@pytest.mark.slow\n{_TABLE}{_CHECK}", id="second-mark"),
        pytest.param(f"pytestmark = pytest.mark.usefixtures('clock')\n{_TABLE}{_CHECK}", id="module-mark"),
        pytest.param(
            f"@pytest.fixture(autouse=True)\ndef clean():\n    reset()\n\n\n{_TABLE}{_CHECK}", id="autouse-fixture"
        ),
        pytest.param(
            f"@pytest.mark.usefixtures('clock')\nclass TestValue:\n    @pytest.mark.parametrize('value', [{_ROWS}])\n"
            "    def test_value(self, value):\n        assert check(value)\n",
            id="marked-class",
        ),
        pytest.param(
            f"{_TABLE}def test_value(value):\n    import os.path\n    assert os.path.join(value)\n", id="import"
        ),
        pytest.param(f"def setup_function():\n    reset()\n\n\n{_TABLE}{_CHECK}", id="setup-function"),
        pytest.param(f"{_TABLE}def test_value(value):\n    store.last = value\n    assert store.read()\n", id="state"),
        pytest.param(f"{_TABLE}def test_value(value):\n    if value:\n        assert check(value)\n", id="branch"),
        pytest.param(
            f"@pytest.mark.parametrize('value', [{_ROWS}, pytest.param(9, marks=pytest.mark.xfail)])\n{_CHECK}",
            id="marked-row",
        ),
        pytest.param(f"@pytest.mark.parametrize('value', [{_ROWS}], indirect=True)\n{_CHECK}", id="indirect"),
        pytest.param(f"{_TABLE}def test_value(value):  # sarj-noqa: SARJ804 -- reset\n    assert value\n", id="noqa"),
    ],
)
def test_ignores_tables_whose_rows_need_their_own_case(tmp_path: Path, body: str) -> None:
    assert _diagnostics(tmp_path, f"import pytest\n\n{body}") == []


@pytest.mark.parametrize("requirement", ["pytest", "pytest>=8.4", "pytest>=9.0", "pytest-xdist>=9.0"])
def test_needs_a_pytest_with_the_subtests_fixture(tmp_path: Path, requirement: str) -> None:
    assert _diagnostics(tmp_path, f"import pytest\n\n{_TABLE}{_CHECK}", pytest_requirement=requirement) == []


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("tests/conftest.py", "import pytest\n\n@pytest.fixture(autouse=True)\ndef clean(): ...\n"),
        ("conftest.py", "import pytest\n\n@pytest.fixture(autouse=True)\ndef clean(): ...\n"),
        ("conftest.py", "def pytest_runtest_setup(item): ...\n"),
        ("conftest.py", "def pytest_pyfunc_call(pyfuncitem): ...\n"),
        ("tests/conftest.py", "import pytest\n\n@pytest.fixture\ndef subtests(): return []\n"),
        ("conftest.py", "import pytest\n\n@pytest.fixture(name='subtests')\ndef other(): return []\n"),
        ("conftest.py", "def broken(:\n"),
        ("pytest.ini", "[pytest]\nusefixtures = clean\n"),
    ],
)
def test_reports_without_a_fix_when_other_files_prepare_each_case(tmp_path: Path, name: str, text: str) -> None:
    (tmp_path / "tests").mkdir()
    (tmp_path / name).write_text(text, encoding="utf-8")
    assert _fixed(tmp_path, _TABLE + _CHECK) is None


@pytest.mark.filterwarnings("error::SyntaxWarning")
def test_fixes_beside_a_conftest_that_prepares_nothing(tmp_path: Path) -> None:
    (tmp_path / "conftest.py").write_text(
        "import pytest\n\nDIGITS = '\\d'\n\n@pytest.fixture\ndef clean(): ...\n", encoding="utf-8"
    )
    assert _fixed(tmp_path, _TABLE + _CHECK) is not None
