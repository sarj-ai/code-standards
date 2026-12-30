from pathlib import Path

import pytest

from sarj_python_lint.autofix import fix_source
from sarj_python_lint.rules.prefer_module_level_constant import PreferModuleLevelConstant


_HEADER = "import re\n\n\n"


def _fix(source: str) -> str:
    path = Path("app/service.py")
    fixed = fix_source(path, source, rule_ids=(PreferModuleLevelConstant.id,))
    assert fix_source(path, fixed, rule_ids=(PreferModuleLevelConstant.id,)) == fixed
    return fixed


def _loop(expression: str, *, header: str = _HEADER) -> str:
    return f"{header}def scan(rows):\n    return [{expression} for row in rows]\n"


@pytest.mark.filterwarnings("ignore:'count' is passed as positional argument:DeprecationWarning")
@pytest.mark.parametrize(
    ("before", "constant", "after"),
    [
        pytest.param(
            're.fullmatch(r"[a-z]+", row) is None',
            '_ROW_PATTERN = re.compile(r"[a-z]+")',
            "_ROW_PATTERN.fullmatch(row) is None",
            id="fullmatch",
        ),
        pytest.param(
            're.sub(r"\\s+", "-", row, 1)',
            '_WHITESPACE_PATTERN = re.compile(r"\\s+")',
            '_WHITESPACE_PATTERN.sub("-", row, 1)',
            id="positional-count",
        ),
        pytest.param(
            're.sub(r"A", "-", row, 1, re.I | re.M)',
            '_ROW_PATTERN = re.compile(r"A", re.I | re.M)',
            '_ROW_PATTERN.sub("-", row, 1)',
            id="positional-flags",
        ),
        pytest.param(
            're.split("A", string=row, maxsplit=1, flags=re.IGNORECASE)',
            '_ROW_PATTERN = re.compile("A", re.IGNORECASE)',
            "_ROW_PATTERN.split(string=row, maxsplit=1)",
            id="keyword-flags",
        ),
        pytest.param(
            're.findall("a", row, flags=(re.I),)',
            '_ROW_PATTERN = re.compile("a", re.I)',
            "_ROW_PATTERN.findall(row,)",
            id="parenthesized-flags",
        ),
        pytest.param(
            're.findall("a" "b", (row).strip())',
            '_ROW_PATTERN = re.compile("a" "b")',
            "_ROW_PATTERN.findall((row).strip())",
            id="concatenated-literal",
        ),
        pytest.param(
            '(re.search("é", row) or [""])[0] + "é"',
            '_ROW_PATTERN = re.compile("é")',
            '(_ROW_PATTERN.search(row) or [""])[0] + "é"',
            id="non-ascii-source",
        ),
    ],
)
def test_moves_the_pattern_and_keeps_the_results(before: str, constant: str, after: str) -> None:
    source = _loop(before)
    fixed = _fix(source)
    rows = ["abc", "a b c", "xAyAz", "", "ABab", "é"]
    assert fixed == _loop(after, header=f"{_HEADER}{constant}\n\n\n")
    assert _results(fixed, rows) == _results(source, rows)


def _results(source: str, rows: list[str]) -> str:
    namespace: dict[str, object] = {}
    exec(source, namespace)  # ruff: ignore[exec] -- compare the results of the original and fixed programs.
    scan = namespace["scan"]
    assert callable(scan)
    return repr(scan(rows))


def test_multiline_call_and_pattern_keep_every_argument() -> None:
    call = 're.sub(\n        r"a"\n        r"b",\n        "",\n        row,\n        flags=re.I,\n    )'
    fixed = _fix(_loop(call))
    assert '_ROW_PATTERN = re.compile(\n    r"a"\n        r"b", re.I\n)\n' in fixed
    assert _results(fixed, ["xABx", "b"]) == "['xx', 'b']"


def test_constants_follow_the_imports_in_call_order() -> None:
    source = (
        "import re\nfrom typing import TYPE_CHECKING\n\n\nif TYPE_CHECKING:\n    from pathlib import Path\n\n\n"
        "class Reader:\n    def read(self, rows):\n        for name, size in rows:\n"
        '            if re.match("a", name) and re.match("b", size) and re.search("a", size):\n'
        "                yield name\n"
    )
    assert _fix(source) == source.replace(
        "import Path\n",
        'import Path\n\n\n_NAME_PATTERN = re.compile("a")\n_SIZE_PATTERN = re.compile("b")\n',
    ).replace(
        're.match("a", name) and re.match("b", size) and re.search("a", size)',
        "_NAME_PATTERN.match(name) and _SIZE_PATTERN.match(size) and _NAME_PATTERN.search(size)",
    )


def test_new_constant_joins_the_constants_after_the_imports() -> None:
    source = _loop('re.match("a", row)', header=f"{_HEADER}LIMIT = 3\n\n\n")
    assert _fix(source).startswith(f'{_HEADER}_ROW_PATTERN = re.compile("a")\nLIMIT = 3\n\n\ndef scan')


@pytest.mark.parametrize(
    ("statement", "is_reused"),
    [
        ('_LETTER = re.compile("a")', True),
        ('LIMIT = 3\n_LETTER: re.Pattern[str] = re.compile("a")', True),
        ('_LETTER = re.compile("a", re.I)', False),
        ('_LETTER = re.compile(b"a")', False),
        ('_LETTER = re.compile("a")\n_LETTER = None', False),
        ('if LIMIT:\n    _LETTER = re.compile("a")', False),
    ],
)
def test_reuses_only_an_identical_constant(statement: str, is_reused: bool) -> None:
    fixed = _fix(_loop('re.match("a", row)', header=f"{_HEADER}{statement}\n\n\n"))
    assert ("[_LETTER.match(row) for" in fixed) is is_reused
    assert ("_ROW_PATTERN.match(row)" in fixed) is not is_reused


def test_ignores_an_identical_constant_that_a_parameter_shadows() -> None:
    source = f'{_HEADER}_LETTER = re.compile("a")\n\n\ndef scan(rows, _LETTER):\n    return [re.match("a", row) for row in rows]\n'
    assert "_ROW_PATTERN.match(row)" in _fix(source)


@pytest.mark.parametrize(
    ("expression", "name"),
    [
        ('re.match("a", row.sourceSha)', "_SOURCE_SHA_PATTERN"),
        ('re.match("a", row["build-id"])', "_BUILD_ID_PATTERN"),
        ('re.match("a", str(row.digest).strip())', "_DIGEST_PATTERN"),
        ('re.match("a", row[index])', "_ROW_PATTERN"),
        ('re.match("a", row.value)', "_SCAN_VALUE_PATTERN"),
        ('re.match("a", row + "!")', "_SCAN_PATTERN"),
        ('re.match("a", t[row:])', "_SCAN_PATTERN"),
    ],
)
def test_names_the_constant_after_the_matched_value(expression: str, name: str) -> None:
    assert f'{name} = re.compile("a")' in _fix(_loop(expression))


def test_shares_one_constant_named_after_a_common_pattern() -> None:
    source = _loop('re.fullmatch("[0-9a-f]{64}", row.first) and re.fullmatch("[0-9a-f]{64}", row.second)')
    assert _fix(source) == _loop(
        "_SHA256_PATTERN.fullmatch(row.first) and _SHA256_PATTERN.fullmatch(row.second)",
        header=f'{_HEADER}_SHA256_PATTERN = re.compile("[0-9a-f]{{64}}")\n\n\n',
    )


def test_two_patterns_on_short_names_both_move() -> None:
    fixed = _fix(_loop('re.match("a", x) or re.match("b", y)'))
    assert "[_SCAN_PATTERN.match(x) or _SCAN_Y_PATTERN.match(y) for" in fixed


def test_does_not_reuse_a_name_that_a_class_would_mangle() -> None:
    source = (
        f'{_HEADER}__LETTER = re.compile("a")\n\n\nclass Reader:\n    def read(self, rows):\n'
        '        return [re.match("a", row) for row in rows]\n'
    )
    assert "[_ROW_PATTERN.match(row) for" in _fix(source)


def test_names_are_compared_after_unicode_normalization() -> None:
    source = _loop('re.match("a", row)', header=f"{_HEADER}_\N{FULLWIDTH LATIN CAPITAL LETTER R}OW_PATTERN = 5\n\n\n")
    assert "[_SCAN_ROW_PATTERN.match(row) for" in _fix(source)


def test_does_not_reuse_a_name_that_a_type_parameter_shadows() -> None:
    source = _loop('re.match("a", row)', header=f'{_HEADER}_LETTER = re.compile("a")\n\n\n')
    assert "[_ROW_PATTERN.match(row) for" in _fix(source.replace("scan(", "scan[_LETTER]("))


def test_a_comment_above_the_constants_keeps_its_place() -> None:
    source = _loop('re.match("a", row)', header="import re\n\n# Batch limits.\n\nLIMIT = 3\n\n\n")
    assert _fix(source).startswith(
        'import re\n\n\n_ROW_PATTERN = re.compile("a")\n\n# Batch limits.\n\nLIMIT = 3\n\n\ndef scan'
    )


@pytest.mark.parametrize("module", ["re", "regex"])
def test_stops_adding_constants_before_the_pass_budget(module: str) -> None:
    header = _HEADER + "".join(f'_WORD_{index} = re.compile("w{index}")\n' for index in range(63))
    source = header + "".join(
        f'\n\ndef scan_{index}(rows):\n    return [re.match("a{index}", row) for row in rows]\n' for index in range(2)
    )
    source = source.replace("import re\n", f"import re as {module}\n").replace("re.", f"{module}.")
    fixed = _fix(source)
    assert f'_ROW_PATTERN = {module}.compile("a0")' in fixed
    assert f'[{module}.match("a1", row) for' in fixed


def test_taken_names_are_never_rebound() -> None:
    source = _loop('re.match("a", row)', header=f"{_HEADER}_ROW_PATTERN = 1\n_SCAN_ROW_PATTERN = 2\n\n\n")
    assert '_SCAN_PATTERN = re.compile("a")' in _fix(source)
    assert _fix(source + "\n\n_SCAN_PATTERN = 3\n") == source + "\n\n_SCAN_PATTERN = 3\n"


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(_loop('re.match("(", row)'), id="invalid-pattern"),
        pytest.param(_loop('re.match("[[a]", row)'), id="pattern-warning"),
        pytest.param(_loop('re.match(b"(?L)a", row)'), id="locale"),
        pytest.param(_loop('re.match("a", row, 2)'), id="numeric-flags"),
        pytest.param(_loop('re.match("a", flags=re.I, string=row)'), id="flags-before-subject"),
        pytest.param(_loop('re.match("a", (row), re.I)'), id="parenthesized-argument-before-flags"),
        pytest.param(_loop('re.match(("a"), row)'), id="parenthesized-pattern"),
        pytest.param(_loop('re.match(pattern="a", string=row)'), id="keyword-pattern"),
        pytest.param(_loop('re.match("a", row, pos=1)'), id="unknown-keyword"),
        pytest.param(_loop('re.match("a")'), id="missing-subject"),
        pytest.param(_loop('re.match("a", row)').replace("rows]", "rows]  # codespell:ignore"), id="comment"),
        pytest.param(
            _loop('re.match("a", row)').replace("    return", "    # only the letter a\n    return"),
            id="comment-above-statement",
        ),
        pytest.param(_loop('match("a", row)', header="from re import match\n\n\n"), id="imported-function"),
        pytest.param(_loop('re.match("a", row)', header="LIMIT = 1\nimport re\n\n\n"), id="late-import"),
        pytest.param(_loop('re.match("a", row)', header="import re; LIMIT = 1\n\n\n"), id="shared-line"),
        pytest.param(_loop('re.match("a", row)') + "\n\nNAMES = tuple(globals())\n", id="namespace-read"),
        pytest.param(_loop('re.match("a", row)').replace("\n", "\r\n"), id="carriage-returns"),
        pytest.param(_loop('re.match("a", row)') + "\n\nNAMES = dir()\n", id="module-listing"),
        pytest.param(
            _loop('re.match("a", row)', header='import re\n_WORD = re.compile("z") \\\n\n'), id="continued-line"
        ),
        pytest.param(_loop("f\"{re.match('a', row)=}\""), id="f-string"),
        pytest.param(_loop("t\"{re.match('a', row)}\""), id="t-string"),
        pytest.param(_loop('re.match("a", row)').replace("scan(", "scan[re]("), id="type-parameter"),
        pytest.param(_loop('re.match("a", row)', header="import re\n# needed by scan\n\n\n"), id="import-comment"),
        pytest.param(
            _loop(
                're.match("a", row)',
                header="import re\nif TYPE_CHECKING:\n    from pathlib import Path\n\n    # from os import PathLike\n\n\n",
            ),
            id="block-comment",
        ),
    ],
)
def test_refuses_calls_it_cannot_move_exactly(source: str) -> None:
    assert _fix(source) == source


def test_renamed_module_import_is_kept() -> None:
    fixed = _fix(_loop('regex.match("a", row, regex.I)', header="import re as regex\n\n\n"))
    assert '_ROW_PATTERN = regex.compile("a", regex.I)' in fixed
    assert "[_ROW_PATTERN.match(row) for" in fixed
