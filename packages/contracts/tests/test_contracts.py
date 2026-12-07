from __future__ import annotations

from dataclasses import replace

import pytest

from sarj_rule_contracts import (
    DefaultLevel,
    ExpectedOutcome,
    Language,
    RuleCategory,
    RuleDocumentation,
    RuleEngine,
    RuleExample,
    RuleId,
    RuleSelector,
    RuleSpec,
    relative_path,
)


def _example(outcome: ExpectedOutcome, *, public: bool = False) -> RuleExample:
    return RuleExample(
        outcome=outcome,
        files={"app.py": "value = 1\n"},
        focus_path="app.py",
        expected_count=int(outcome is ExpectedOutcome.MATCH),
        title="An executable example",
        public=public,
    )


def _documentation(*examples: RuleExample) -> RuleDocumentation:
    return RuleDocumentation(
        summary="Detect an observable defect.",
        rationale="A concrete defect loses data.",
        remediation="Preserve the value.",
        category=RuleCategory.CORRECTNESS,
        default_level=DefaultLevel.WARNING,
        examples={example.outcome.value: example for example in examples},
    )


@pytest.mark.parametrize("path", ["/absolute.py", "../escape.py", "folder/../escape.py", "folder\\escape.py"])
def test_example_paths_cannot_escape_the_fixture(path: str) -> None:
    with pytest.raises(ValueError, match="safe relative paths"):
        relative_path(path)


def test_private_examples_do_not_require_a_public_pair() -> None:
    documentation = _documentation(_example(ExpectedOutcome.MATCH))

    assert documentation.examples["match"].public is False
    assert documentation.examples["match"].focus_source == "value = 1\n"


def test_public_scenarios_require_both_outcomes() -> None:
    accepted = _example(ExpectedOutcome.NO_MATCH, public=True)
    rejected = _example(ExpectedOutcome.MATCH, public=True)

    with pytest.raises(ValueError, match="both matching and non-matching"):
        _documentation(rejected)
    assert len(_documentation(accepted, rejected).examples) == 2


def test_catalog_spec_preserves_native_documentation_contract() -> None:
    documentation = _documentation(_example(ExpectedOutcome.MATCH), _example(ExpectedOutcome.NO_MATCH))
    spec = RuleSpec(
        engine=RuleEngine.PYTHON,
        rule_id=RuleId("observable-defect"),
        code="SARJ499",
        languages=frozenset({Language.PYTHON}),
        summary=documentation.summary,
        rationale=documentation.rationale,
        remediation=documentation.remediation,
        category=documentation.category,
        examples=documentation.examples,
        default_level=documentation.default_level,
    )

    assert spec.key == "python:observable-defect"
    assert spec.default_level is DefaultLevel.WARNING
    with pytest.raises(ValueError, match="historical"):
        replace(spec, aliases=("observable-defect",))
    with pytest.raises(ValueError, match="summary"):
        replace(spec, summary="")


def test_example_setup_keeps_empty_options_distinct_from_default_options() -> None:
    example = _example(ExpectedOutcome.NO_MATCH)
    assert example.rule_options_json is None
    assert replace(example, rule_options_json="[]").rule_options_json == "[]"


def test_eslint_engine_is_an_input_alias_for_oxlint() -> None:
    legacy = RuleSelector.parse("eslint:no-enum")

    assert RuleEngine("eslint") is RuleEngine.OXLINT
    assert legacy == RuleSelector.parse("oxlint:no-enum")
    assert str(legacy) == "oxlint:no-enum"
    assert legacy.native_rule_id == "@sarj/no-enum"
    assert "eslint" not in {engine.value for engine in RuleEngine}
