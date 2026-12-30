from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_examples

from sarj_standards.libs.linting.text_rules.repeated_instruction_text import RepeatedInstructionText
from sarj_standards.libs.repository.rule_examples import selected
from sarj_standards.libs.rules import RuleSelector


_LONG = "Always run the focused test suite for the changed package before asking anyone for a review."


@pytest.fixture
def rule() -> RepeatedInstructionText:
    return RepeatedInstructionText()


def test_documented_examples() -> None:
    selected_rule = selected(RuleSelector.parse("text:repeated-instruction-text"))
    verify_examples(selected_rule.spec.examples, selected_rule.analyze)


def test_flags_repeated_paragraph_once(rule: RepeatedInstructionText) -> None:
    source = f"{_LONG} It keeps reviews short and focused.\n\n## Next\n\n{_LONG} It keeps reviews short and focused.\n"
    [finding] = rule.check(Path("AGENTS.md"), source)
    assert (finding.line, "paragraph") == (5, "paragraph")
    assert "line 1" in finding.message


def test_flags_repeated_sentence_inside_different_paragraphs(rule: RepeatedInstructionText) -> None:
    source = f"First. {_LONG}\nOther text here.\n\nSecond paragraph.\n{_LONG}\n"
    [finding] = rule.check(Path("a.md"), source)
    assert finding.line == 5
    assert "sentence" in finding.message


def test_ignores_case_markup_and_punctuation(rule: RepeatedInstructionText) -> None:
    other = "**ALWAYS** run the `focused` test suite for the changed package before asking anyone for a review!"
    assert len(rule.check(Path("a.md"), f"{_LONG}\n\n{other}\n")) == 1


def test_list_items_are_compared_individually(rule: RepeatedInstructionText) -> None:
    source = f"- {_LONG}\n- Something else entirely different here.\n- {_LONG}\n"
    assert [finding.line for finding in rule.check(Path("a.md"), source)] == [3]


def test_numbered_and_bulleted_copies_match(rule: RepeatedInstructionText) -> None:
    assert [finding.line for finding in rule.check(Path("a.md"), f"1. {_LONG}\n\n* {_LONG}\n")] == [3]


@pytest.mark.parametrize(
    "source",
    [
        f"```\n{_LONG}\n```\n\n```\n{_LONG}\n```\n",
        f"~~~\n{_LONG}\n~~~\n\n{_LONG}\n",
        f"| {_LONG} |\n\n| {_LONG} |\n",
        f"# {_LONG}\n\n# {_LONG}\n",
        f"<!--\n{_LONG}\n-->\n\n{_LONG}\n",
        f"---\ndescription: {_LONG}\n---\n\n{_LONG}\n",
        "Short repeated line here.\n\nShort repeated line here.\n",
        f"{_LONG}\n\nDifferent text follows here with enough words to count as a sentence on its own.\n",
    ],
)
def test_accepts_skipped_or_distinct_text(source: str, rule: RepeatedInstructionText) -> None:
    assert rule.check(Path("a.md"), source) == []


def test_fence_with_longer_marker_closes_correctly(rule: RepeatedInstructionText) -> None:
    source = f"````\n```\n{_LONG}\n```\n````\n\n{_LONG}\n"
    assert rule.check(Path("a.md"), source) == []


def test_prompt_templates_only_under_a_prompts_directory(rule: RepeatedInstructionText) -> None:
    source = f"{_LONG}\n\n{_LONG}\n"
    assert len(rule.check(Path("prompts/system.txt"), source)) == 1
    assert len(rule.check(Path("agent.prompt"), source)) == 1
    assert rule.check(Path("notes/system.txt"), source) == []
    assert rule.check(Path("module.py"), source) == []


@pytest.mark.parametrize(
    "source",
    [
        f"{_LONG}\n\n    {_LONG}\n",
        f"{_LONG}\n\n> {_LONG}\n",
        f"{_LONG}\n\n> ```\n> {_LONG}\n> ```\n",
        f"{_LONG}\n\n```\n    {_LONG}\n```\n",
    ],
)
def test_indented_code_and_blockquotes_are_skipped(source: str, rule: RepeatedInstructionText) -> None:
    assert rule.check(Path("a.md"), source) == []


def test_indented_list_continuation_is_still_checked(rule: RepeatedInstructionText) -> None:
    source = f"- {_LONG}\n- other text that is long enough to count as one whole list item here.\n  - {_LONG}\n"
    assert len(rule.check(Path("a.md"), source)) == 1


@pytest.mark.parametrize("name", ["CHANGELOG.md", "history.md", "docs/changelog/v1.md"])
def test_changelogs_repeat_by_design(name: str, rule: RepeatedInstructionText) -> None:
    assert rule.check(Path(name), f"- {_LONG}\n- {_LONG}\n") == []


def test_a_sentence_is_not_a_repeat_of_its_own_paragraph(rule: RepeatedInstructionText) -> None:
    assert rule.check(Path("a.md"), f"(\n{_LONG}\n") == []


def test_singular_prompt_directory_is_checked(rule: RepeatedInstructionText) -> None:
    assert len(rule.check(Path("prompt/sys.txt"), f"{_LONG}\n\n{_LONG}\n")) == 1


def test_jinja_branches_are_not_compared(rule: RepeatedInstructionText) -> None:
    branches = f"{{% if a %}}\n{_LONG}\n{{% else %}}\n{_LONG}\n{{% endif %}}\n"
    assert rule.check(Path("prompts/a.j2"), branches) == []
    assert len(rule.check(Path("prompts/a.j2"), f"{_LONG}\n\n{_LONG}\n{{% if a %}}\nx\n{{% endif %}}\n")) == 1


def test_an_empty_list_item_ends_the_item_before_it(rule: RepeatedInstructionText) -> None:
    assert [finding.line for finding in rule.check(Path("a.md"), f"- {_LONG}\n-\n- {_LONG}\n- \n")] == [3]
