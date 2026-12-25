from __future__ import annotations

import ast
from typing import TYPE_CHECKING

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze, check_source
from sarj_python_lint._fixes import apply_fixes
from sarj_python_lint.autofix import fix_source
from sarj_python_lint.rule_base import AutofixPolicy
from sarj_python_lint.rules.duplicate_adjacent_exception_handler import DuplicateAdjacentExceptionHandler
from sarj_python_lint.rules.no_unused_suppression import NoUnusedSuppression


if TYPE_CHECKING:
    from pathlib import Path


_RULE = NoUnusedSuppression.id


@pytest.fixture
def module(tmp_path: Path) -> Path:
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'fixture'\nversion = '0.1.0'\n", encoding="utf-8")
    return tmp_path / "payload.py"


def test_documented_examples() -> None:
    verify_native_rule(NoUnusedSuppression, analyze)


@pytest.mark.parametrize(
    ("source", "expected_fixed", "expected_count"),
    [
        pytest.param(
            (
                "def first(values: dict[str, int]) -> int | None:\n"
                '    return values.get("a")  # sarj-noqa: SARJ521 -- the vendor payload has no schema\n'
            ),
            'def first(values: dict[str, int]) -> int | None:\n    return values.get("a")\n',
            1,
            id="trailing-single-unused",
        ),
        pytest.param(
            (
                "def first(values: dict[str, int]) -> int | None:\n"
                "    # sarj-noqa: SARJ521 -- stale standalone comment\n"
                '    return values.get("a")\n'
            ),
            'def first(values: dict[str, int]) -> int | None:\n\n    return values.get("a")\n',
            1,
            id="standalone-comment",
        ),
        pytest.param(
            (
                "def first(values: dict) -> object:\n"
                '    return values.get("a")  # sarj-noqa: SARJ522, SARJ521 -- keep used code\n'
            ),
            'def first(values: dict) -> object:\n    return values.get("a")  # sarj-noqa: SARJ521 -- keep used code\n',
            1,
            id="subset-first-unused",
        ),
        pytest.param(
            (
                "def first(values: dict) -> object:\n"
                '    return values.get("a")  # sarj-noqa: SARJ521, SARJ522 -- keep used code\n'
            ),
            'def first(values: dict) -> object:\n    return values.get("a")  # sarj-noqa: SARJ521 -- keep used code\n',
            1,
            id="subset-last-unused",
        ),
        pytest.param(
            (
                "def first(values: dict) -> object:\n"
                '    return values.get("a")  # sarj-noqa: sarj522, SARJ521, SARJ713 — keep used code\n'
            ),
            'def first(values: dict) -> object:\n    return values.get("a")  # sarj-noqa: SARJ521 — keep used code\n',
            2,
            id="subset-multiple-unused-and-case-insensitive",
        ),
        pytest.param(
            (
                "def first(values: dict[str, int]) -> int | None:\n"
                '    return values.get("a")  # sarj-noqa: SARJ521, SARJ522 -- both dead\n'
            ),
            'def first(values: dict[str, int]) -> int | None:\n    return values.get("a")\n',
            2,
            id="multiple-unused-all-removed-in-one-edit",
        ),
        pytest.param(
            (
                "def inspect(values: dict[str, int]) -> tuple[int | None, int | None]:\n"
                '    left = values.get("a")  # sarj-noqa: SARJ521 -- first dead\n'
                '    right = values.get("b")  # sarj-noqa: SARJ522 -- second dead\n'
                "    return (left, right)\n"
            ),
            (
                "def inspect(values: dict[str, int]) -> tuple[int | None, int | None]:\n"
                '    left = values.get("a")\n'
                '    right = values.get("b")\n'
                "    return (left, right)\n"
            ),
            2,
            id="multiple-lines-in-one-file",
        ),
        pytest.param(
            (
                "def label(values: dict[str, int]) -> tuple[str, int | None]:\r\n"
                '    return ("日本語", values.get("a"))  # sarj-noqa: SARJ521 -- unicode before comment\r\n'
            ),
            (
                "def label(values: dict[str, int]) -> tuple[str, int | None]:\r\n"
                '    return ("日本語", values.get("a"))\r\n'
            ),
            1,
            id="crlf-and-unicode-byte-columns",
        ),
        pytest.param(
            'VALUE = "ok"  # sarj-noqa: SARJ521',
            'VALUE = "ok"',
            1,
            id="eof-without-trailing-newline",
        ),
        pytest.param(
            'VALUE = "ok"  # sarj-noqa: SARJ054, SARJ521 -- keep protected code\n',
            'VALUE = "ok"  # sarj-noqa: SARJ054 -- keep protected code\n',
            1,
            id="preserves-protected-code-while-removing-unused",
        ),
    ],
)
def test_fixes_unused_suppressions_across_comment_shapes(
    module: Path, source: str, expected_fixed: str, expected_count: int
) -> None:
    module.write_bytes(source.encode("utf-8"))
    findings = analyze([_RULE], [module])
    assert len(findings) == expected_count
    assert all(finding.code == "SARJ709" for finding in findings)
    by_line: dict[int, int] = {}
    for finding in findings:
        by_line[finding.line] = by_line.get(finding.line, 0) + len(finding.fixes)
    assert all(fix_count == 1 for fix_count in by_line.values())
    fixed = fix_source(module, source, rule_ids=[_RULE])
    assert fixed == expected_fixed
    assert ast.dump(ast.parse(source), include_attributes=False) == ast.dump(ast.parse(fixed), include_attributes=False)
    assert fix_source(module, fixed, rule_ids=[_RULE]) == fixed
    assert fix_source(module, source, rule_ids=[]) == source
    module.write_bytes(fixed.encode("utf-8"))
    assert analyze([_RULE], [module]) == []


def test_selecting_only_sarj709_does_not_apply_other_fixable_rules(module: Path) -> None:
    source = (
        "import json\n"
        "from pydantic import BaseModel\n\n"
        "class Event(BaseModel):\n"
        "    event_id: str\n\n"
        "def parse(raw: str) -> Event:\n"
        "    return Event.model_validate(json.loads(raw))  # sarj-noqa: SARJ521 -- stale\n"
    )
    expected = (
        "import json\n"
        "from pydantic import BaseModel\n\n"
        "class Event(BaseModel):\n"
        "    event_id: str\n\n"
        "def parse(raw: str) -> Event:\n"
        "    return Event.model_validate(json.loads(raw))\n"
    )
    assert fix_source(module, source, rule_ids=[_RULE]) == expected


def test_project_rule_guard_blocks_single_file_fix(module: Path) -> None:
    source = (
        "def first(values: dict[str, int]) -> int | None:\n"
        '    return values.get("a")  # sarj-noqa: SARJ488 -- project rule\n'
    )
    single_file_diags = check_source([DuplicateAdjacentExceptionHandler(), NoUnusedSuppression()], module, source)
    assert len(single_file_diags) == 1
    assert single_file_diags[0].code == "SARJ709"
    assert single_file_diags[0].fixes == ()
    assert fix_source(module, source, rule_ids=[_RULE]) == source
    assert fix_source(module, source) == source

    mixed_source = (
        "def first(values: dict[str, int]) -> int | None:\n"
        '    return values.get("a")  # sarj-noqa: SARJ488, SARJ521 -- mixed\n'
    )
    mixed_expected = (
        'def first(values: dict[str, int]) -> int | None:\n    return values.get("a")  # sarj-noqa: SARJ488 -- mixed\n'
    )
    assert fix_source(module, mixed_source, rule_ids=[_RULE]) == mixed_expected
    assert fix_source(module, mixed_expected, rule_ids=[_RULE]) == mixed_expected


def test_project_rule_suppression_is_fixable_under_project_analysis(module: Path) -> None:
    source = (
        "def first(values: dict[str, int]) -> int | None:\n"
        '    return values.get("a")  # sarj-noqa: SARJ488 -- project rule\n'
    )
    module.write_text(source, encoding="utf-8")
    project_diags = analyze([_RULE], [module])
    assert len(project_diags) == 1
    assert len(project_diags[0].fixes) == 1
    assert project_diags[0].fixes[0].safety is AutofixPolicy.SAFE
    assert (
        apply_fixes(source, project_diags[0].fixes)
        == 'def first(values: dict[str, int]) -> int | None:\n    return values.get("a")\n'
    )


@pytest.mark.parametrize(
    "comment",
    [
        pytest.param("# keep this note  # sarj-noqa: SARJ521 -- stale", id="leading-prose"),
        pytest.param("# type: ignore[arg-type]  # sarj-noqa: SARJ521 -- stale", id="leading-type-ignore"),
        pytest.param("# sarj-noqa: SARJ521 -- stale  # noqa: E501", id="trailing-noqa"),
        pytest.param("# sarj-noqa: SARJ521 -- stale  # ruff: ignore[E501]", id="trailing-ruff"),
        pytest.param("# sarj-noqa: SARJ521 -- stale  # type: ignore[arg-type]", id="trailing-type-ignore"),
        pytest.param(
            "# sarj-noqa: SARJ521 -- stale  # pyright: ignore[reportUnknownMemberType]", id="trailing-pyright"
        ),
        pytest.param("# sarj-noqa: SARJ521 -- stale  # mypy: ignore-errors", id="trailing-mypy"),
        pytest.param("# sarj-noqa: SARJ521 -- stale  # fmt: skip", id="trailing-fmt"),
        pytest.param("# sarj-noqa: SARJ521 -- stale  # pragma: no cover", id="trailing-pragma"),
        pytest.param("# sarj-noqa: SARJ521 -- stale  # pylint: disable=too-many-locals", id="trailing-pylint"),
    ],
)
def test_bails_out_on_other_directives_and_leading_prose(module: Path, comment: str) -> None:
    source = f'def first(values: dict[str, int]) -> int | None:\n    return values.get("a")  {comment}\n'
    module.write_text(source, encoding="utf-8")
    findings = analyze([_RULE], [module])
    assert len(findings) == 1
    assert findings[0].code == "SARJ709"
    assert findings[0].fixes == ()
    assert fix_source(module, source, rule_ids=[_RULE]) == source


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            (
                "def first(values: dict) -> object:\n"
                '    return values.get("a")  # sarj-noqa: SARJ521 -- used suppression\n'
            ),
            id="used-suppression",
        ),
        pytest.param(
            (
                "def first(values: dict[str, int]) -> int | None:\n"
                '    return values.get("a")  # sarj-noqa: SARJ521, SARJ709 -- self suppressed\n'
            ),
            id="suppressed-by-sarj709",
        ),
        pytest.param(
            (
                'DATA = "a\u2028b"\n'
                "def first(values: dict[str, int]) -> int | None:\n"
                '    return values.get("a")  # sarj-noqa: SARJ521 -- unicode line separator in file\n'
            ),
            id="unicode-line-separator",
        ),
    ],
)
def test_preserves_used_suppressed_and_nonphysical_separator_sources(module: Path, source: str) -> None:
    assert fix_source(module, source, rule_ids=[_RULE]) == source
    assert fix_source(module, source, rule_ids=[]) == source


_VISIBLE_SARJ542 = (
    "class UnknownFlagError(LookupError):\n"
    "    def __init__(self, key: str) -> None:\n"
    "        self.key = key\n"
    "        super().__init__(f'feature flag {key} is not in this catalog')\n"
    "\n\n"
    "def entry(entries: dict[str, bool], key: str) -> bool:\n"
    "    try:\n"
    "        return entries[key]\n"
    "    except KeyError:\n"
    "        raise UnknownFlagError(key) from None\n"
)


@pytest.mark.parametrize(
    ("path", "source", "unused_lines"),
    [
        pytest.param(
            "tests/locks.py",
            "async def waits(conn):\n"
            "    await conn.execute('SELECT pg_backend_pid()')  # sarj-noqa: SARJ429 -- reads the server\n",
            [2],
            id="rule-accepts-the-line-after-asking",
        ),
        pytest.param(
            "tests/locks.py",
            "async def waits(conn):\n"
            "    await conn.execute('INSERT INTO jobs (id) VALUES (1)')  # sarj-noqa: SARJ429 -- seeds a row\n",
            [],
            id="rule-asks-and-would-report",
        ),
        pytest.param(
            "tests/locks.py",
            "async def waits(conn):\n"
            "    await conn.execute('SELECT pg_backend_pid()')  # sarj-noqa: SARJ429 -- reads the server\n"
            "    await conn.execute('INSERT INTO jobs (id) VALUES (1)')  # sarj-noqa: SARJ429 -- seeds a row\n",
            [2],
            id="one-dead-one-alive",
        ),
        pytest.param(
            "app/capacity.py",
            "def organization_caps(rows):\n"
            "    caps: dict[str, int] = {}\n"
            "    for key, row in rows:  # sarj-noqa: SARJ430 -- keep the loop\n"
            "        caps[key] = row.organization_cap\n"
            "    return caps\n",
            [],
            id="comment-itself-keeps-the-rule-quiet",
        ),
        pytest.param(
            "app/seeds.py",
            _VISIBLE_SARJ542 + "\n\nTOTAL = 3  # sarj-noqa: SARJ542 -- left over\n",
            [_VISIBLE_SARJ542.count("\n") + 3],
            id="dead-next-to-a-visible-finding-of-the-same-rule",
        ),
    ],
)
def test_judges_a_code_by_what_its_rule_reports_without_it(
    module: Path, path: str, source: str, unused_lines: list[int]
) -> None:
    target = module.parent / path
    target.parent.mkdir()
    target.write_text(source, encoding="utf-8")
    assert [finding.line for finding in analyze([_RULE], [target])] == unused_lines
