from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_examples

from sarj_standards.libs.linting.text_rules.baseline_gate_regeneration_command import BaselineGateRegenerationCommand
from sarj_standards.libs.repository.rule_examples import selected
from sarj_standards.libs.rules import RuleSelector


@pytest.fixture
def rule() -> BaselineGateRegenerationCommand:
    return BaselineGateRegenerationCommand()


def test_documented_examples() -> None:
    selected_rule = selected(RuleSelector.parse("text:baseline-gate-regeneration-command"))
    verify_examples(selected_rule.spec.examples, selected_rule.analyze)


@pytest.mark.parametrize(
    "warning",
    [
        "baseline may only shrink",
        "Baseline can ONLY SHRINK.",
        "shrink-only baseline gate failed",
        "the allowlist may only ever shrink",
        "baseline entries can only be shrunk",
    ],
)
def test_flags_warning_without_command(warning: str, rule: BaselineGateRegenerationCommand) -> None:
    [finding] = rule.check(Path("gate.py"), f"x = 1\nprint({warning!r})\ny = 2\n")
    assert finding.line == 2


@pytest.mark.parametrize(
    "command",
    [
        "make update-baseline",
        "uv run tools/ratchet.py --update",
        "python -m tools.ratchet",
        "python3 scripts/ratchet.py",
        "yarn ratchet:update",
        "npm run baseline:write",
        "node scripts/ratchet.mjs",
        "./scripts/regen.sh",
        "pre-commit run ratchet --all-files",
        "rerun with --regenerate",
    ],
)
def test_accepts_command_nearby(command: str, rule: BaselineGateRegenerationCommand) -> None:
    source = f"# the baseline may only shrink\n\n\n# regenerate with: {command}\n"
    assert rule.check(Path("gate.sh"), source) == []


def test_command_before_the_warning_counts(rule: BaselineGateRegenerationCommand) -> None:
    source = 'echo "run make baseline"\necho "baseline may only shrink"\n'
    assert rule.check(Path("gate.sh"), source) == []


def test_command_beyond_the_window_does_not_count(rule: BaselineGateRegenerationCommand) -> None:
    source = "# baseline may only shrink\n" + "x\n" * 12 + "# make baseline\n"
    assert [finding.line for finding in rule.check(Path("gate.sh"), source)] == [1]


def test_each_uncovered_warning_is_reported(rule: BaselineGateRegenerationCommand) -> None:
    source = "# baseline may only shrink\n" + "x\n" * 30 + "# baseline may only shrink\n"
    assert [finding.line for finding in rule.check(Path("gate.sh"), source)] == [1, 32]


@pytest.mark.parametrize(
    ("name", "source"),
    [
        ("README.md", "The baseline may only shrink.\n"),
        ("gate.py", "# the cache may only shrink\n"),
        ("gate.py", "# the baseline holds entries\n"),
    ],
)
def test_out_of_scope(name: str, source: str, rule: BaselineGateRegenerationCommand) -> None:
    assert rule.check(Path(name), source) == []


def test_python_docstrings_describe_rather_than_warn(rule: BaselineGateRegenerationCommand) -> None:
    documented = 'class Gate:\n    """The baseline may only shrink."""\n\n\ndef f():\n    """Allowlist: shrink-only.\n\n    More.\n    """\n'
    assert rule.check(Path("gate.py"), documented) == []
    message = 'def f():\n    return "baseline may only shrink"\n'
    assert [finding.line for finding in rule.check(Path("gate.py"), message)] == [2]
    assert [finding.line for finding in rule.check(Path("gate.py"), "# baseline may only shrink\nx = (\n")] == [1]


@pytest.mark.parametrize(
    ("name", "line"),
    [
        ("config.toml", 'reason = "the baseline can only shrink"'),
        ("config.yaml", "  - description: the baseline can only shrink"),
    ],
)
def test_config_reason_and_description_describe_rather_than_warn(
    name: str, line: str, rule: BaselineGateRegenerationCommand
) -> None:
    assert rule.check(Path(name), f"{line}\n") == []
    assert len(rule.check(Path(name), 'message = "the baseline can only shrink"\n')) == 1


def test_update_flag_anywhere_in_the_file_documents_regeneration(rule: BaselineGateRegenerationCommand) -> None:
    source = 'HELP = "baseline ceilings that may only shrink"\n' + "x = 1\n" * 40 + 'OPT = "--update"\n'
    assert rule.check(Path("cli.py"), source) == []
    assert len(rule.check(Path("cli.py"), source.replace("--update", "--verbose"))) == 1


@pytest.mark.parametrize("option", ["update_baseline", "--update-baseline", "write-baseline", "--rebaseline"])
def test_update_option_names_document_regeneration(option: str, rule: BaselineGateRegenerationCommand) -> None:
    source = f'HELP = "baseline may only shrink"\n{"x = 1\n" * 40}{option} = 1\n'
    assert rule.check(Path("cli.py"), source) == []


def test_baseline_word_must_share_the_line(rule: BaselineGateRegenerationCommand) -> None:
    source = 'css = {alignItems: "baseline"}\n// the cache may only shrink\n'
    assert rule.check(Path("a.ts"), source) == []


@pytest.mark.parametrize(
    "prose", ["make sure to look", "just delete the entries", "make it smaller", "just remove them"]
)
def test_prose_make_and_just_are_not_commands(prose: str, rule: BaselineGateRegenerationCommand) -> None:
    source = f"# baseline may only shrink, {prose}\n"
    assert len(rule.check(Path("gate.sh"), source)) == 1


def test_just_recipe_still_counts(rule: BaselineGateRegenerationCommand) -> None:
    assert rule.check(Path("gate.sh"), "# baseline may only shrink: just update-baseline\n") == []
