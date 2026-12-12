from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_examples

from sarj_standards.libs.linting.text_rules.no_tsconfig_strictness_relaxation import NoTsconfigStrictnessRelaxation
from sarj_standards.libs.repository.rule_examples import selected
from sarj_standards.libs.rules import RuleSelector


_TSCONFIG = Path("tsconfig.app.json")


@pytest.fixture
def rule() -> NoTsconfigStrictnessRelaxation:
    return NoTsconfigStrictnessRelaxation()


def test_documented_examples() -> None:
    rule = selected(RuleSelector.parse("text:no-tsconfig-strictness-relaxation"))
    verify_examples(rule.spec.examples, rule.analyze)


@pytest.mark.parametrize(
    ("flag", "value"),
    [
        ("strict", "false"),
        ("strictNullChecks", "false"),
        ("noUncheckedIndexedAccess", "false"),
        ("exactOptionalPropertyTypes", "false"),
        ("noImplicitAny", "false"),
        ("erasableSyntaxOnly", "false"),
        ("skipLibCheck", "true"),
    ],
)
def test_flags_each_strictness_relaxation_override(rule: NoTsconfigStrictnessRelaxation, flag: str, value: str) -> None:
    source = (
        f'{{\n  "extends": "@sarj/tsconfig/react.json",\n  "compilerOptions": {{\n    "{flag}": {value}\n  }}\n}}\n'
    )

    findings = rule.check(_TSCONFIG, source)
    assert [(finding.line, finding.code) for finding in findings] == [(4, "SARJ332")]
    assert flag in findings[0].message


def test_supports_array_extends_and_jsonc_comments(rule: NoTsconfigStrictnessRelaxation) -> None:
    source = (
        "{\n  // frontend preset\n"
        '  "extends": ["./tsconfig.paths.json", "@sarj/tsconfig/next.json"],\n'
        '  "compilerOptions": {\n    "skipLibCheck": true,\n  }\n}\n'
    )

    findings = rule.check(Path("tsconfig.json"), source)
    assert [(finding.line, finding.code) for finding in findings] == [(5, "SARJ332")]


def test_ignores_configs_not_extending_managed_tsconfig(rule: NoTsconfigStrictnessRelaxation) -> None:
    source = '{"extends": "./base.json", "compilerOptions": {"skipLibCheck": true, "strict": false}}\n'
    assert rule.check(_TSCONFIG, source) == []


def test_ignores_non_tsconfig_json_and_invalid_jsonc(rule: NoTsconfigStrictnessRelaxation) -> None:
    assert rule.check(Path("package.json"), '{"extends": "@sarj/tsconfig/strict.json"}') == []
    assert rule.check(_TSCONFIG, '{"extends": "@sarj/tsconfig/strict.json",') == []
