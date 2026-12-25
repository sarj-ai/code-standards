from typing import TYPE_CHECKING

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint._fixes import apply_fixes
from sarj_python_lint.rules.pytest_large_table_as_cases import PytestLargeTableAsCases


if TYPE_CHECKING:
    from pathlib import Path

    from sarj_python_lint.rule_base import Diagnostic


_ROWS = ", ".join(str(number) for number in range(8))
_PAIRS = ", ".join(f"({number}, 'v{number}')" for number in range(8))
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


def test_documented_examples() -> None:
    verify_native_rule(PytestLargeTableAsCases, analyze)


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
            f"@pytest.mark.parametrize('value', [{_ROWS}, Digit.NINE, (1, -2)])\n"
            "def test_value(value: int | tuple[int, int]) -> None:\n    assert check(value)\n",
            f"def test_value(subtests: pytest.Subtests) -> None:\n    for value in [{_ROWS}, Digit.NINE, (1, -2)]:\n"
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


@pytest.mark.parametrize(
    "body",
    [
        pytest.param(f"@pytest.mark.parametrize('value', [{_ROWS}], ids=make_id)\n{_CHECK}", id="computed-ids"),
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
        pytest.param(f"{_TABLE}def test_value(value: Digit) -> None:\n    assert check(value)\n", id="named-type"),
        pytest.param(
            f"@pytest.mark.parametrize('value', [{_ROWS}, {{}}])\n"
            "def test_value(value: object) -> None:\n    assert check(value)\n",
            id="annotated-dict-row",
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
            f"@pytest.mark.parametrize('value', [{_ROWS}, dict(a=0)])\n"
            "def test_value(value: dict[str, object]) -> None:\n    assert check(value)\n",
            id="constructor-call-infers-a-narrower-type",
        ),
        pytest.param(
            f"{_TABLE}def test_value(value):\n    with suppress(ValueError), Session(value) as session:\n"
            "        session.send()\n    assert session.closed\n",
            id="with-target-may-stay-unset",
        ),
        pytest.param(f"@pytest.mark.parametrize('value', [{_ROWS}, (last := 9)])\n{_CHECK}", id="table-assigns-a-name"),
        pytest.param(
            f"@pytest.mark.parametrize('value', [{_ROWS}, [0] * 3])\n"
            "def test_value(value: list[float]) -> None:\n    assert check(value)\n",
            id="repeated-list-infers-a-narrower-type",
        ),
        pytest.param(f"{_TABLE}def test_value(value: 'Digit') -> None:\n    assert check(value)\n", id="quoted-type"),
        pytest.param(
            "from collections.abc import Callable\n"
            f"@pytest.mark.parametrize('value', [{', '.join(f'lambda: {n}' for n in range(8))}])\n"
            "def test_value(value: Callable[[], int]) -> None:\n    assert check(value)\n",
            id="annotation-is-the-only-use-of-an-import",
        ),
        pytest.param(f"@ pytest.mark.parametrize('value', [{_ROWS}])\n{_CHECK}", id="space-after-at"),
        pytest.param(f"@(pytest.mark.parametrize('value', [{_ROWS}]))\n{_CHECK}", id="parenthesised-decorator"),
        pytest.param(f"@pytest.mark.parametrize('msg', [{_ROWS}])\ndef test_value(msg):\n    assert msg\n", id="msg"),
        pytest.param(f"@pytest.mark.parametrize('value', [{_ROWS}, pytest.param(9)])\n{_CHECK}", id="mixed-rows"),
    ],
)
def test_reports_without_a_fix_when_the_rewrite_could_change_the_test(tmp_path: Path, body: str) -> None:
    assert _fixed(tmp_path, body) is None


@pytest.mark.parametrize(
    "body",
    [
        pytest.param(f"@pytest.mark.parametrize('value', [{_ROWS[:-3]}])\n{_CHECK}", id="seven-rows"),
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
