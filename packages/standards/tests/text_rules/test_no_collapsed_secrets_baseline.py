import itertools
from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_examples

from sarj_standards.libs.adoption import review
from sarj_standards.libs.linting import runner, textlint
from sarj_standards.libs.linting.text_rules.no_collapsed_secrets_baseline import NoCollapsedSecretsBaseline
from sarj_standards.libs.repository.rule_examples import selected
from sarj_standards.libs.rules import RuleSelector


_PATH = Path(".gitattributes")
_RULE_IDS = ("no-collapsed-secrets-baseline",)


@pytest.fixture
def rule() -> NoCollapsedSecretsBaseline:
    return NoCollapsedSecretsBaseline()


def test_documented_examples() -> None:
    selected_rule = selected(RuleSelector.parse("text:no-collapsed-secrets-baseline"))
    verify_examples(
        selected_rule.spec.examples,
        selected_rule.analyze,
        expected_code=selected_rule.spec.code,
        fix=selected_rule.fix,
    )


@pytest.mark.parametrize(
    "line",
    [
        ".secrets.baseline linguist-generated=true",
        ".secrets.baseline linguist-generated",
        "/.secrets.baseline linguist-vendored=true",
        "config/.secrets.baseline -diff",
        ".secrets.baseline binary",
        ".secrets.baseline pr-size-excluded",
        ".secrets.baseline size-excluded=true",
        ".secrets.* linguist-generated=true",
        "**/.secrets.baseline linguist-generated=true",
        "secrets-baseline.json linguist-generated=true pr-size-excluded",
        ".secrets-baseline.json text linguist-generated",
        "ci/secrets.baseline linguist-generated=true",
    ],
)
def test_flags_hidden_baseline(line: str, rule: NoCollapsedSecretsBaseline) -> None:
    [finding] = rule.check(_PATH, f"*.lock -diff\n{line}\n")
    assert finding.line == 2
    assert "secrets baseline" in finding.message


@pytest.mark.parametrize(
    "source",
    [
        ".secrets.baseline text\n",
        ".secrets.baseline linguist-generated=false\n",
        ".secrets.baseline -linguist-generated\n",
        ".secrets.baseline !linguist-generated\n",
        ".secrets.baseline linguist-generated=true\n.secrets.baseline -linguist-generated\n",
        ".secrets.baseline binary\n.secrets.baseline -binary\n",
        ".secrets.baseline -diff\n.secrets.baseline diff\n",
        ".secrets.baseline pr-size-excluded\n.secrets.baseline -pr-size-excluded\n",
        "markdownlint-baseline.json linguist-generated=true pr-size-excluded\n",
        "*.json linguist-generated\n",
        "**/tests/** linguist-generated=true\n",
        "secrets/** linguist-generated\n",
        "# .secrets.baseline linguist-generated\n",
        ".secrets.baseline\n",
        ".secrets.baseline -diff\n.secrets.baseline !diff\n",
        "docs/secret-baseline-guide.md linguist-generated\n",
    ],
)
def test_accepts_visible_or_unrelated(source: str, rule: NoCollapsedSecretsBaseline) -> None:
    assert rule.check(_PATH, source) == []


def test_reports_the_line_that_collapses_the_file(rule: NoCollapsedSecretsBaseline) -> None:
    source = ".secrets.baseline text\n\n# note\n.secrets.baseline linguist-generated\n"
    [finding] = rule.check(_PATH, source)
    assert finding.line == 4


def test_ignores_other_files(rule: NoCollapsedSecretsBaseline) -> None:
    assert rule.check(Path("README.md"), ".secrets.baseline linguist-generated\n") == []


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (".secrets.baseline linguist-generated=true\n", "\n"),
        (".secrets.baseline linguist-generated\n", "\n"),
        ("/.secrets.baseline linguist-vendored=true\n", "\n"),
        (".secrets.baseline pr-size-excluded\n", "\n"),
        (".secrets.baseline size-excluded=true\n", "\n"),
        ("secrets-baseline.json linguist-generated=true pr-size-excluded\n", "\n"),
        (".secrets.baseline linguist-generated=true", ""),
        (".secrets-baseline.json text linguist-generated\n", ".secrets-baseline.json text\n"),
        (".secrets.baseline linguist-generated=true text eol=lf\n", ".secrets.baseline text eol=lf\n"),
        (
            ".secrets.baseline text linguist-generated=true pr-size-excluded eol=lf\n",
            ".secrets.baseline text eol=lf\n",
        ),
        ("  .secrets.baseline\tlinguist-generated=true\ttext\teol=lf\n", "  .secrets.baseline\ttext\teol=lf\n"),
        (".secrets.baseline diff=json linguist-generated=true\n", ".secrets.baseline diff=json\n"),
        (
            ".secrets.baseline linguist-generated=true linguist-vendored=false\n",
            ".secrets.baseline linguist-vendored=false\n",
        ),
        (".secrets.baseline text linguist-generated=true   \n", ".secrets.baseline text\n"),
    ],
)
def test_autofix_repairs_safe_ui_only_entries_and_converges(
    source: str, expected: str, rule: NoCollapsedSecretsBaseline
) -> None:
    assert len(rule.check(_PATH, source)) == 1
    fixed = textlint.fix_source(_PATH, source, rule_ids=_RULE_IDS)
    assert fixed == expected
    assert rule.check(_PATH, fixed) == []
    assert textlint.fix_source(_PATH, fixed, rule_ids=_RULE_IDS) == fixed


@pytest.mark.parametrize("ending", ["\n", "\r\n", "\r"])
def test_autofix_preserves_multiline_context_and_line_endings(ending: str, rule: NoCollapsedSecretsBaseline) -> None:
    source = ending.join(
        (
            "# Keep lockfiles collapsed",
            "*.lock -diff",
            ".secrets.baseline linguist-generated=true",
            "ci/secrets.baseline text pr-size-excluded eol=lf",
            "dist/** linguist-generated=true",
            "",
        )
    )
    expected = ending.join(
        (
            "# Keep lockfiles collapsed",
            "*.lock -diff",
            "",
            "ci/secrets.baseline text eol=lf",
            "dist/** linguist-generated=true",
            "",
        )
    )
    assert [finding.line for finding in rule.check(_PATH, source)] == [3, 4]

    fixed = textlint.fix_source(_PATH, source, rule_ids=_RULE_IDS)

    assert fixed == expected
    assert rule.check(_PATH, fixed) == []
    assert textlint.fix_source(_PATH, fixed, rule_ids=_RULE_IDS) == fixed


def test_autofix_repairs_safe_entries_while_preserving_bailed_out_findings(rule: NoCollapsedSecretsBaseline) -> None:
    source = (
        "*.lock -diff\n"
        ".secrets.baseline linguist-generated=true\n"
        "ci/secrets.baseline binary\n"
        "config/.secrets.baseline text pr-size-excluded\n"
    )
    expected = "*.lock -diff\n\nci/secrets.baseline binary\nconfig/.secrets.baseline text\n"
    assert [finding.line for finding in rule.check(_PATH, source)] == [2, 3, 4]

    fixed = textlint.fix_source(_PATH, source, rule_ids=_RULE_IDS)

    assert fixed == expected
    [remaining] = rule.check(_PATH, fixed)
    assert remaining.line == 3
    assert "binary" in remaining.message
    assert textlint.fix_source(_PATH, fixed, rule_ids=_RULE_IDS) == fixed


@pytest.mark.parametrize(
    ("separator", "ending"),
    list(itertools.product(["\u2028", "\u2029", "\x85", "\f", "\v"], ["\n", "\r\n", "\r"])),
)
def test_autofix_respects_physical_lines_with_unicode_separators(
    separator: str, ending: str, rule: NoCollapsedSecretsBaseline
) -> None:
    comment_prefix = f"# note{separator}continued{ending}"
    source = comment_prefix + f".secrets.baseline linguist-generated=true{ending}*.lock -diff{ending}"
    expected = comment_prefix + f"{ending}*.lock -diff{ending}"

    [finding] = rule.check(_PATH, source)
    assert finding.line == 2

    fixed = textlint.fix_source(_PATH, source, rule_ids=_RULE_IDS)
    assert fixed == expected
    assert rule.check(_PATH, fixed) == []
    assert textlint.fix_source(_PATH, fixed, rule_ids=_RULE_IDS) == fixed

    comment_only = f"# note{separator}.secrets.baseline linguist-generated=true{ending}"
    assert rule.check(_PATH, comment_only) == []
    assert textlint.fix_source(_PATH, comment_only, rule_ids=_RULE_IDS) == comment_only


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(".secrets.baseline binary\n", id="binary"),
        pytest.param("config/.secrets.baseline -diff\n", id="minus-diff"),
        pytest.param(".secrets.baseline linguist-generated=true binary\n", id="mixed-binary"),
        pytest.param(".secrets.baseline linguist-generated=true -diff\n", id="mixed-minus-diff"),
        pytest.param(".secrets.* linguist-generated=true\n", id="glob-star"),
        pytest.param("**/.secrets.baseline linguist-generated=true\n", id="glob-doublestar"),
        pytest.param("config/?/.secrets.baseline linguist-generated=true\n", id="glob-question"),
        pytest.param("config/[a]/.secrets.baseline linguist-generated=true\n", id="glob-bracket"),
        pytest.param(
            ".secrets.baseline text\n.secrets.baseline linguist-generated=true\n",
            id="repeated-pattern-before",
        ),
        pytest.param(
            ".secrets.baseline linguist-generated=true\n.secrets.baseline eol=lf\n",
            id="repeated-pattern-after",
        ),
        pytest.param(
            "[attr]generated linguist-generated=true\n.secrets.baseline linguist-generated=true\n",
            id="attr-macro",
        ),
        pytest.param(
            f"{review.START}\ntest_*.py linguist-generated=true\n{review.END}\n"
            ".secrets.baseline linguist-generated=true\n",
            id="managed-review-defaults-block",
        ),
        pytest.param(".secrets.baseline text\\ linguist-generated=true\n", id="inline-backslash-escape"),
        pytest.param('.secrets.baseline linguist-generated="true"\n', id="inline-double-quote"),
        pytest.param(".secrets.baseline linguist-generated='true'\n", id="inline-single-quote"),
        pytest.param(".secrets.baseline linguist-generated=true # trailing note\n", id="trailing-hash"),
        pytest.param("\ufeff.secrets.baseline linguist-generated=true\n", id="inline-bom"),
        pytest.param(".secrets.baseline\u2028linguist-generated=true\n", id="inline-unicode-separator"),
        pytest.param("# sarj-noqa: SARJ320\n.secrets.baseline linguist-generated=true\n", id="sarj-noqa-bare"),
        pytest.param(
            "# sarj-noqa: SARJ320 -- intentionally collapsed fixture\n.secrets.baseline linguist-generated=true\n",
            id="sarj-noqa-justified",
        ),
    ],
)
def test_autofix_bails_out_on_unsafe_or_suppressed_entries(source: str, rule: NoCollapsedSecretsBaseline) -> None:
    findings = rule.check(_PATH, source)
    assert len(findings) == 1
    assert textlint.fix_source(_PATH, source, rule_ids=_RULE_IDS) == source


def test_autofix_respects_rule_selection_exclusion_and_filename(tmp_path: Path) -> None:
    source = ".secrets.baseline linguist-generated=true\n"
    path = tmp_path / ".gitattributes"
    path.write_text(source, encoding="utf-8")

    assert textlint.fix_source(path, source, rule_ids=[]) == source
    assert textlint.fix_source(tmp_path / "README.md", source, rule_ids=_RULE_IDS) == source

    (tmp_path / ".sarj-standards.toml").write_text('[text]\nexclude = [".gitattributes"]\n', encoding="utf-8")
    assert textlint.check_paths([str(path)], root=tmp_path, rule_ids=frozenset(_RULE_IDS)) == []
    assert textlint.fix_source(path, source, rule_ids=_RULE_IDS, root=tmp_path) == source


def test_runner_routes_gitattributes_to_text_engine(tmp_path: Path) -> None:
    attributes = tmp_path / ".gitattributes"
    attributes.write_text(".secrets.baseline linguist-generated=true\n", encoding="utf-8")

    assert str(attributes) in runner.group_paths([str(attributes)]).text
    assert str(attributes) in runner.group_paths([str(tmp_path)]).text
