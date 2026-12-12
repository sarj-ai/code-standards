from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_examples

from sarj_standards.libs.linting import runner, textlint
from sarj_standards.libs.linting.analysis import analyze
from sarj_standards.libs.linting.read_tracking import tracked_reads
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
        ("alwaysStrict", "false"),
        ("noImplicitAny", "false"),
        ("noImplicitThis", "false"),
        ("strictBindCallApply", "false"),
        ("strictBuiltinIteratorReturn", "false"),
        ("strictFunctionTypes", "false"),
        ("strictNullChecks", "false"),
        ("strictPropertyInitialization", "false"),
        ("useUnknownInCatchVariables", "false"),
        ("noUncheckedIndexedAccess", "false"),
        ("noUncheckedSideEffectImports", "false"),
        ("exactOptionalPropertyTypes", "false"),
        ("noImplicitOverride", "false"),
        ("noImplicitReturns", "false"),
        ("noFallthroughCasesInSwitch", "false"),
        ("noPropertyAccessFromIndexSignature", "false"),
        ("erasableSyntaxOnly", "false"),
        ("skipLibCheck", "true"),
        ("allowUnreachableCode", "true"),
        ("allowUnusedLabels", "true"),
    ],
)
def test_flags_each_strictness_relaxation_override(rule: NoTsconfigStrictnessRelaxation, flag: str, value: str) -> None:
    source = (
        f'{{\n  "extends": "@sarj/tsconfig/react.json",\n  "compilerOptions": {{\n    "{flag}": {value}\n  }}\n}}\n'
    )

    findings = rule.check(_TSCONFIG, source)
    assert [(finding.line, finding.code) for finding in findings] == [(4, "SARJ332")]
    assert flag in findings[0].message


def test_allows_non_strictness_emit_and_project_overrides(rule: NoTsconfigStrictnessRelaxation) -> None:
    source = (
        '{\n  "extends": "@sarj/tsconfig/react.json",\n  "compilerOptions": {\n'
        '    "isolatedDeclarations": false,\n'
        '    "declaration": false,\n'
        '    "declarationMap": false,\n'
        '    "sourceMap": false,\n'
        '    "noEmit": true,\n'
        '    "noUnusedLocals": false,\n'
        '    "noUnusedParameters": false,\n'
        '    "allowJs": true,\n'
        '    "paths": { "@/*": ["./src/*"] }\n'
        "  }\n}\n"
    )
    assert rule.check(_TSCONFIG, source) == []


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


def test_transitive_local_extends_chain_and_read_tracking(rule: NoTsconfigStrictnessRelaxation, tmp_path: Path) -> None:
    base = tmp_path / "tsconfig.base.json"
    base.write_text('{"extends": "@sarj/tsconfig/strict.json"}\n', encoding="utf-8")
    app_dir = tmp_path / "apps" / "web"
    app_dir.mkdir(parents=True)
    mid = app_dir / "tsconfig.mid.json"
    mid.write_text('{"extends": "../../tsconfig.base"}\n', encoding="utf-8")
    child = app_dir / "tsconfig.app.json"
    source = '{\n  "extends": "./tsconfig.mid",\n  "compilerOptions": {\n    "strictNullChecks": false\n  }\n}\n'
    child.write_text(source, encoding="utf-8")

    with tracked_reads() as reads:
        findings = rule.check(child, source)

    assert [(finding.line, finding.code) for finding in findings] == [(4, "SARJ332")]
    assert mid in reads
    assert base in reads


def test_transitive_extends_handles_cycles_missing_malformed_and_parent_relaxations(
    rule: NoTsconfigStrictnessRelaxation, tmp_path: Path
) -> None:
    cycle_a = tmp_path / "tsconfig.a.json"
    cycle_b = tmp_path / "tsconfig.b.json"
    cycle_a.write_text(
        '{"extends": "./tsconfig.b.json", "compilerOptions": {"strict": false}}\n',
        encoding="utf-8",
    )
    cycle_b.write_text('{"extends": "./tsconfig.a.json"}\n', encoding="utf-8")
    assert rule.check(cycle_a, cycle_a.read_text(encoding="utf-8")) == []

    broken_parent = tmp_path / "tsconfig.broken.json"
    broken_parent.write_text("{not valid jsonc", encoding="utf-8")
    broken_child = tmp_path / "tsconfig.child.json"
    broken_source = (
        '{"extends": ["./tsconfig.missing.json", "./tsconfig.broken.json"], "compilerOptions": {"strict": false}}\n'
    )
    assert rule.check(broken_child, broken_source) == []

    managed_parent = tmp_path / "tsconfig.parent.json"
    managed_parent.write_text(
        '{"extends": "@sarj/tsconfig/strict.json", "compilerOptions": {"strictNullChecks": false}}\n',
        encoding="utf-8",
    )
    clean_child = tmp_path / "tsconfig.clean.json"
    clean_source = '{"extends": "./tsconfig.parent.json", "compilerOptions": {"noEmit": true}}\n'
    assert rule.check(clean_child, clean_source) == []


def test_line_attribution_handles_comments_nesting_duplicates_and_invalid_siblings(
    rule: NoTsconfigStrictnessRelaxation,
) -> None:
    source = (
        "{\n"
        '  // "compilerOptions": { "strictNullChecks": false }\n'
        '  "extends": "@sarj/tsconfig/react.json",\n'
        '  "compilerOptions": {\n'
        '    // "strictNullChecks": false\n'
        "    /*\n"
        '      "strict": false\n'
        "    */\n"
        '    "plugins": [{ "strict": "x" }],\n'
        '    "paths": { "strict": ["./a"] },\n'
        '    "strict": true,\n'
        '    "strict": false,\n'
        '    "noImplicitAny": "invalid",\n'
        '    "strictNullChecks": false,\n'
        '    "\\u0073kipLibCheck": true\n'
        "  }\n"
        "}\n"
    )

    findings = rule.check(_TSCONFIG, source)
    assert [(finding.line, finding.code) for finding in findings] == [
        (12, "SARJ332"),
        (14, "SARJ332"),
        (15, "SARJ332"),
    ]


def test_duplicate_key_restoring_strictness_is_not_flagged(rule: NoTsconfigStrictnessRelaxation) -> None:
    source = (
        '{\n  "extends": "@sarj/tsconfig/react.json",\n  "compilerOptions": {\n'
        '    "strict": false,\n    "strict": true\n  }\n}\n'
    )
    assert rule.check(_TSCONFIG, source) == []


def test_justified_inline_and_preceding_suppressions(rule: NoTsconfigStrictnessRelaxation) -> None:
    source = (
        "{\n"
        '  "extends": "@sarj/tsconfig/react.json",\n'
        '  "compilerOptions": {\n'
        '    "skipLibCheck": true, // sarj-noqa: SARJ332 -- temporary third-party d.ts bug\n'
        "    // sarj-noqa: SARJ331, SARJ332 -- temporary migration\n"
        '    "strictNullChecks": false,\n'
        '    "noImplicitAny": false, // sarj-noqa: SARJ332\n'
        "    // sarj-noqa: SARJ331 -- wrong code\n"
        '    "noImplicitReturns": false,\n'
        '    "paths": { "fake": ["// sarj-noqa: SARJ332 -- inside string"] },\n'
        '    "allowUnreachableCode": true\n'
        "  }\n"
        "}\n"
    )

    findings = rule.check(_TSCONFIG, source)
    assert [(finding.line, finding.code) for finding in findings] == [
        (7, "SARJ332"),
        (9, "SARJ332"),
        (11, "SARJ332"),
    ]


def test_textlint_and_runner_route_tsconfig_files(tmp_path: Path) -> None:
    root_tsconfig = tmp_path / "tsconfig.json"
    root_tsconfig.write_text('{"extends": "@sarj/tsconfig/strict.json"}\n', encoding="utf-8")
    app_dir = tmp_path / "apps" / "web"
    app_dir.mkdir(parents=True)
    app_tsconfig = app_dir / "tsconfig.app.json"
    app_tsconfig.write_text('{"extends": "../../tsconfig.json"}\n', encoding="utf-8")
    pkg_json = tmp_path / "package.json"
    pkg_json.write_text('{"name": "demo"}\n', encoding="utf-8")

    assert textlint.is_text_path(root_tsconfig)
    assert textlint.is_text_path(app_tsconfig)
    assert not textlint.is_text_path(pkg_json)

    grouped_root = runner.group_paths([str(tmp_path)])
    assert set(grouped_root.text) == {str(root_tsconfig), str(app_tsconfig)}
    assert runner.group_paths([str(root_tsconfig)]).text == [str(root_tsconfig)]


def test_analyze_reports_sarj332_for_direct_and_transitive_tsconfigs(tmp_path: Path) -> None:
    root_tsconfig = tmp_path / "tsconfig.json"
    root_tsconfig.write_text(
        '{\n  "extends": "@sarj/tsconfig/strict.json",\n  "compilerOptions": {\n    "strictNullChecks": false\n  }\n}\n',
        encoding="utf-8",
    )
    app_dir = tmp_path / "apps" / "web"
    app_dir.mkdir(parents=True)
    app_tsconfig = app_dir / "tsconfig.app.json"
    app_tsconfig.write_text(
        '{\n  "extends": "../../tsconfig.json",\n  "compilerOptions": {\n    "allowUnreachableCode": true\n  }\n}\n',
        encoding="utf-8",
    )

    result = analyze([str(tmp_path)], root=tmp_path)
    sarj332 = [
        (
            Path(diag.location.path).name,
            diag.location.position.line if diag.location.position is not None else None,
            diag.code,
        )
        for tool in result.tools
        if tool.name == "sarj-text-lint"
        for diag in tool.diagnostics
        if diag.code == "SARJ332"
    ]
    assert sorted(sarj332) == [
        ("tsconfig.app.json", 3, "SARJ332"),
        ("tsconfig.json", 3, "SARJ332"),
    ]
