from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_examples

from sarj_standards.libs.linting.text_rules.no_collapsed_secrets_baseline import NoCollapsedSecretsBaseline
from sarj_standards.libs.repository.rule_examples import selected
from sarj_standards.libs.rules import RuleSelector


_PATH = Path(".gitattributes")


@pytest.fixture
def rule() -> NoCollapsedSecretsBaseline:
    return NoCollapsedSecretsBaseline()


def test_documented_examples() -> None:
    selected_rule = selected(RuleSelector.parse("text:no-collapsed-secrets-baseline"))
    verify_examples(selected_rule.spec.examples, selected_rule.analyze)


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
