from dataclasses import replace
from pathlib import Path

import pytest

from sarj_python_lint._fixes import apply_fixes
from sarj_python_lint.autofix import fix_source
from sarj_python_lint.rule_base import AutofixPolicy, Fix
from sarj_python_lint.rules.prefer_named_literal_alias import PreferNamedLiteralAlias


_IMPORT = "from typing import Literal\n\n\n"


def _fixes(path: Path, source: str) -> tuple[Fix, ...]:
    return tuple(fix for finding in PreferNamedLiteralAlias().check(path, source) for fix in finding.fixes)


@pytest.mark.parametrize(
    ("before", "after"),
    [
        pytest.param(
            'def send(channel: Literal["sms", "email"]) -> None: ...\n\n\n'
            'def track(channel: Literal["sms", "email"] | None) -> None: ...\n',
            'Channel = Literal["sms", "email"]\n\n\n'
            "def send(channel: Channel) -> None: ...\n\n\n"
            "def track(channel: Channel | None) -> None: ...\n",
            id="parameters",
        ),
        pytest.param(
            'class Saved:\n    prompt_outcome: Literal["applied", "unchanged"]\n\n\n'
            'def _prompt_outcome() -> Literal["applied", "unchanged"]: ...\n',
            'PromptOutcome = Literal["applied", "unchanged"]\n\n\n'
            "class Saved:\n    prompt_outcome: PromptOutcome\n\n\n"
            "def _prompt_outcome() -> PromptOutcome: ...\n",
            id="class-field-and-private-function",
        ),
        pytest.param(
            '# Cursor problems.\n@final\nclass ScanCursor:\n    collection: Literal["calls", "batches"]\n\n\n'
            'class ScanLimit:\n    collection: Literal["calls", "batches"]\n',
            'ScanCollection = Literal["calls", "batches"]\n\n\n'
            "# Cursor problems.\n@final\nclass ScanCursor:\n    collection: ScanCollection\n\n\n"
            "class ScanLimit:\n    collection: ScanCollection\n",
            id="vague-name-takes-the-shared-owner-above-decorators",
        ),
        pytest.param(
            "class _FallbackError(RuntimeError):\n"
            '    def __init__(self, reason: Literal["down", "failed"]) -> None:\n'
            '        self.reason: Literal["down", "failed"] = reason\n',
            '_FallbackErrorReason = Literal["down", "failed"]\n\n\n'
            "class _FallbackError(RuntimeError):\n"
            "    def __init__(self, reason: _FallbackErrorReason) -> None:\n"
            "        self.reason: _FallbackErrorReason = reason\n",
            id="private-owner-and-attribute",
        ),
        pytest.param(
            "def speeds(\n    rates: list[Literal[1, -1]], /, *, limit: int\n) -> None: ...\n\n\n"
            "def other(rates: tuple[Literal[1, -1], ...]) -> None: ...\n",
            "Rates = Literal[1, -1]\n\n\n"
            "def speeds(\n    rates: list[Rates], /, *, limit: int\n) -> None: ...\n\n\n"
            "def other(rates: tuple[Rates, ...]) -> None: ...\n",
            id="nested-integers",
        ),
        pytest.param(
            '@router.get("/")\ndef page(sort_order: Literal["up", "down"]) -> None: ...\n\n\n'
            'def sort(sort_order: Literal["up", "down"]) -> None: ...\n',
            'SortOrder = Literal["up", "down"]\n\n\n'
            '@router.get("/")\ndef page(sort_order: SortOrder) -> None: ...\n\n\n'
            "def sort(sort_order: SortOrder) -> None: ...\n",
            id="decorated-function",
        ),
        pytest.param(
            "class Job:\n"
            '    def __init__(self, job_state: Literal["new", "done"]) -> None:\n'
            '        self.job_state: Literal["new", "done"] = job_state\n',
            'JobState = Literal["new", "done"]\n\n\n'
            "class Job:\n"
            "    def __init__(self, job_state: JobState) -> None:\n"
            "        self.job_state: JobState = job_state\n",
            id="constructor-is-not-a-private-owner",
        ),
        pytest.param(
            'USAGE = """\n# usage"""\ndef f(side: Literal["x", "y"]) -> None: ...\n\n\n'
            'def g(side: Literal["x", "y"]) -> None: ...\n',
            'USAGE = """\n# usage"""\nSide = Literal["x", "y"]\n\n\ndef f(side: Side) -> None: ...\n\n\n'
            "def g(side: Side) -> None: ...\n",
            id="string-line-is-not-a-comment",
        ),
    ],
)
def test_suggests_one_alias_for_every_repeat(tmp_path: Path, before: str, after: str) -> None:
    path = tmp_path / "report.py"
    source = _IMPORT + before

    (fix,) = _fixes(path, source)

    assert fix.safety is AutofixPolicy.SUGGESTION
    fixed = apply_fixes(source, [replace(fix, safety=AutofixPolicy.SAFE)])
    assert fixed == _IMPORT + after
    assert PreferNamedLiteralAlias().check(path, fixed) == []


def test_suggestion_keeps_crlf_line_endings(tmp_path: Path) -> None:
    source = f'{_IMPORT}def f(side: Literal["x", "y"]) -> None: ...\ndef g(side: Literal["x", "y"]) -> None: ...\n'
    source = source.replace("\n", "\r\n")

    (fix,) = _fixes(tmp_path / "report.py", source)

    fixed = apply_fixes(source, [replace(fix, safety=AutofixPolicy.SAFE)])
    assert "\n" not in fixed.replace("\r\n", "")


def test_two_sets_with_one_insertion_point_are_offered_in_turn(tmp_path: Path) -> None:
    path = tmp_path / "report.py"
    source = (
        f'{_IMPORT}def f(side: Literal["x", "y"], hue: Literal[1, 2]) -> None: ...\n\n\n'
        'def g(side: Literal["x", "y"], hue: Literal[1, 2]) -> None: ...\n'
    )
    for _ in range(2):
        (fix,) = _fixes(path, source)
        source = apply_fixes(source, [replace(fix, safety=AutofixPolicy.SAFE)])

    assert PreferNamedLiteralAlias().check(path, source) == []


def test_bulk_fix_leaves_the_suggestion_for_the_author(tmp_path: Path) -> None:
    source = f'{_IMPORT}def send(channel: Literal["a", "b"]) -> None: ...\ndef log(channel: Literal["a", "b"]) -> None: ...\n'

    assert fix_source(tmp_path / "report.py", source, rule_ids=(PreferNamedLiteralAlias.id,)) == source


@pytest.mark.parametrize(
    "source",
    [
        pytest.param('def f(a: Literal["x", "y"], b: Literal["x", "y"]) -> None: ...\n', id="different-names"),
        pytest.param('def decide() -> Literal["x", "y"]: ...\ndef f(side: Literal["x", "y"]) -> None: ...\n', id="return-of-another-name"),
        pytest.param('def f(mode: Literal["x", "y"]) -> None: ...\ndef g(mode: Literal["x", "y"]) -> None: ...\n', id="vague-name-without-shared-owner"),
        pytest.param('def f(side: Literal["x", "y"]) -> None: ...\ndef g(side: Literal["y", "x"]) -> None: ...\n', id="different-order"),
        pytest.param('def f(side: Literal["x", "y"]) -> None: ...\ndef g(side: "Literal[\'x\', \'y\']") -> None: ...\n', id="quoted-repeat"),
        pytest.param('class Side: ...\ndef f(side: Literal["x", "y"]) -> None: ...\ndef g(side: Literal["x", "y"]) -> None: ...\n', id="name-already-used"),
        pytest.param('def f(exception: Literal["x", "y"]) -> None: ...\ndef g(exception: Literal["x", "y"]) -> None: ...\n', id="builtin-name"),
        pytest.param('def f(side: Literal["x", "y"]) -> None: ...\ndef g(side: Literal[\n    "x",  # left\n    "y",\n]) -> None: ...\n', id="comment-inside"),
        pytest.param('def f(side: Literal["x", "y"]) -> None: ...\ndef g(side: Literal["x", "y"]) -> None: ...  # sarj-noqa: SARJ586 -- kept\n', id="suppressed-repeat"),
        pytest.param('def f(side: Literal["x", "y"]) -> None:\n    type Local = Literal["x", "y"]\ndef g(side: Literal["x", "y"]) -> None: ...\n', id="named-in-a-function"),
        pytest.param('import typing\ndef f(side: Literal["x", "y"]) -> None: ...\ndef g(side: Literal["x", "y"]) -> None: ...\nhints = typing.get_type_hints(f)\n', id="annotation-introspection"),
        pytest.param('def f(side: Literal["x", "y"]) -> None: ...\n', id="single-use"),
        pytest.param('@(\n    register\n)\ndef f(side: Literal["x", "y"]) -> None: ...\ndef g(side: Literal["x", "y"]) -> None: ...\n', id="decorator-below-its-at-sign"),
        pytest.param('def f(side: Literal\n["x", "y"]) -> None: ...\ndef g(side: Literal["x", "y"]) -> None: ...\n', id="line-break-before-members"),
        pytest.param('def f(side: Literal["x", "y"]if 1 else 2) -> None: ...\ndef g(side: Literal["x", "y"]) -> None: ...\n', id="keyword-touches-literal"),
        pytest.param('class \uff33ide: ...\ndef f(side: Literal["x", "y"]) -> None: ...\ndef g(side: Literal["x", "y"]) -> None: ...\n', id="name-used-in-another-unicode-form"),
        pytest.param('def f(side: Literal["x", "y"]) -> None: ...\ndef make():\n    from other import Literal\n    def g(side: Literal["x", "y"]) -> None: ...\n', id="nested-import-shadows-literal"),
        pytest.param('def f(side: Literal["x", "y"]) -> None: ...\nclass A:\n    from other import Literal\n    side: Literal["x", "y"]\n', id="class-import-shadows-literal"),
        pytest.param('def f(side: Literal["x", "y"]) -> None: ...\ndef g[Literal](side: Literal["x", "y"]) -> None: ...\n', id="type-parameter-shadows-literal"),
        pytest.param('@overload\ndef f(side: None) -> None: ...\n@overload\ndef f(side: Literal["x", "y"]) -> int: ...\ndef f(side: Literal["x", "y"] | None) -> int | None: ...\n', id="between-overloads"),
    ],
)  # fmt: skip
def test_gives_no_suggestion_without_one_clear_domain(tmp_path: Path, source: str) -> None:
    assert _fixes(tmp_path / "report.py", _IMPORT + source) == ()


def test_alias_needs_a_runtime_literal_import(tmp_path: Path) -> None:
    source = (
        "from typing import TYPE_CHECKING\n\nif TYPE_CHECKING:\n    from typing import Literal\n\n\n"
        'def f(side: Literal["x", "y"]) -> None: ...\n\n\ndef g(side: Literal["x", "y"]) -> None: ...\n'
    )

    assert _fixes(tmp_path / "report.py", source) == ()


def test_alias_that_would_copy_an_imported_domain_is_not_suggested(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "example"\n')
    app = tmp_path / "app"
    app.mkdir()
    (app / "__init__.py").touch()
    (app / "events.py").write_text(f'{_IMPORT}class Saved:\n    side: Literal["x", "y"]\n')
    source = (
        "from typing import Literal\n\nfrom app.events import Saved\n\n\n"
        'def f(saved: Saved, side: Literal["x", "y"]) -> None: ...\n\n\ndef g(side: Literal["x", "y"]) -> None: ...\n'
    )
    path = app / "report.py"
    path.write_text(source)

    findings = PreferNamedLiteralAlias().check(path, source)

    assert len(findings) == 2
    assert all(not finding.fixes for finding in findings)


@pytest.mark.parametrize("package", ["app", "web"])
def test_alias_that_a_test_module_already_declares_is_not_suggested(tmp_path: Path, package: str) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "example"\n')
    for name in (package, "tests"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "__init__.py").touch()
    (tmp_path / "tests" / "test_report.py").write_text(f'{_IMPORT}Side = Literal["x", "y"]\n')
    path = tmp_path / package / "report.py"
    source = f'{_IMPORT}def f(side: Literal["x", "y"]) -> None: ...\n\n\ndef g(side: Literal["x", "y"]) -> None: ...\n'
    path.write_text(source)

    findings = PreferNamedLiteralAlias().check(path, source)

    assert len(findings) == 2
    assert all(not finding.fixes for finding in findings)


@pytest.mark.parametrize("terms", [600, 2000])
def test_very_deep_expression_keeps_the_findings_without_a_suggestion(tmp_path: Path, terms: int) -> None:
    source = (
        f'{_IMPORT}def f(side: Literal["x", "y"]) -> None: ...\ndef g(side: Literal["x", "y"]) -> None: ...\n'
        f"total = {' + '.join(['1'] * terms)}\n"
    )

    findings = PreferNamedLiteralAlias().check(tmp_path / "report.py", source)

    assert len(findings) == 2
    assert all(not finding.fixes for finding in findings)


@pytest.mark.parametrize("member", ["+".join(["1"] * 400), f"+0x{'f' * 5000}"], ids=["long-sum", "huge-number"])
def test_unusual_member_elsewhere_keeps_the_findings(tmp_path: Path, member: str) -> None:
    source = (
        f'{_IMPORT}def f(side: Literal["x", "y"]) -> None: ...\ndef g(side: Literal["x", "y"]) -> None: ...\n'
        f'def h(a: Literal["q", {member}]) -> None: ...\n'
    )

    assert len(PreferNamedLiteralAlias().check(tmp_path / "report.py", source)) == 2
