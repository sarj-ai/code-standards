from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_examples

from sarj_standards.libs.linting import runner, text_paths
from sarj_standards.libs.linting.text_rules.wrangler_opennext_html_handling import WranglerOpennextHtmlHandling
from sarj_standards.libs.repository.rule_examples import selected
from sarj_standards.libs.rules import RuleSelector


def _lines(source: str, path: str = "apps/web/wrangler.jsonc") -> list[int]:
    findings = WranglerOpennextHtmlHandling().check(Path(path), source)
    assert all(finding.code == "SARJ360" for finding in findings)
    return [finding.line for finding in findings]


def test_documented_examples() -> None:
    rule = selected(RuleSelector.parse("text:wrangler-opennext-html-handling"))
    verify_examples(rule.spec.examples, rule.analyze)


@pytest.mark.parametrize("relpath", ["apps/web/wrangler.json", "apps/web/wrangler.jsonc", "apps/web/wrangler.toml"])
def test_wrangler_config_paths_route_to_textlint(tmp_path: Path, relpath: str) -> None:
    target = tmp_path / relpath
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("{}\n", encoding="utf-8")
    assert text_paths.is_text_path(target) is True
    assert str(target) in runner.group_paths([str(target)]).text


def test_flags_opennext_jsonc_missing_html_handling_with_boolean_run_worker_first() -> None:
    source = (
        "{\n"
        "  // comment\n"
        '  "name": "web",\n'
        '  "assets": {\n'
        '    "directory": ".open-next/assets",\n'
        '    "binding": "ASSETS",\n'
        '    "run_worker_first": true,\n'
        "  },\n"
        "}\n"
    )
    assert _lines(source) == [7]


def test_flags_strict_wrangler_json_and_escaped_or_windows_directories() -> None:
    strict_json = '{\n  "assets": {\n    "directory": ".open-next\\/assets",\n    "run_worker_first": true\n  }\n}\n'
    windows_dir = (
        '{\n  "assets": {\n    "directory": ".open-next\\\\assets",\n    "run_worker_first": ["/brands/*"]\n  }\n}\n'
    )
    assert _lines(strict_json, "apps/web/wrangler.json") == [4]
    assert _lines(windows_dir, "apps/web/wrangler.jsonc") == [4]


def test_flags_opennext_jsonc_missing_html_handling_with_pattern_list() -> None:
    source = (
        "{\n"
        '  "assets": {\n'
        '    "directory": "./.open-next/assets/",\n'
        '    "run_worker_first": ["/brands/*", "!/static/*"]\n'
        "  }\n"
        "}\n"
    )
    assert _lines(source) == [4]


@pytest.mark.parametrize("handling", ["auto-trailing-slash", "force-trailing-slash", "drop-trailing-slash"])
def test_flags_non_none_html_handling(handling: str) -> None:
    source = (
        "{\n"
        '  "assets": {\n'
        '    "directory": ".open-next/assets",\n'
        '    "run_worker_first": true,\n'
        f'    "html_handling": "{handling}"\n'
        "  }\n"
        "}\n"
    )
    assert _lines(source) == [5]


@pytest.mark.parametrize("not_found", ["single-page-application", "404-page"])
def test_flags_non_none_not_found_handling(not_found: str) -> None:
    source = (
        "{\n"
        '  "assets": {\n'
        '    "directory": ".open-next/assets",\n'
        '    "run_worker_first": true,\n'
        '    "html_handling": "none",\n'
        f'    "not_found_handling": "{not_found}"\n'
        "  }\n"
        "}\n"
    )
    assert _lines(source) == [6]


def test_flags_both_html_and_not_found_handling_simultaneously() -> None:
    source = (
        "{\n"
        '  "assets": {\n'
        '    "directory": ".open-next/assets",\n'
        '    "run_worker_first": true,\n'
        '    "html_handling": "auto-trailing-slash",\n'
        '    "not_found_handling": "single-page-application"\n'
        "  }\n"
        "}\n"
    )
    assert _lines(source) == [5, 6]


def test_ignores_commented_keys_and_distinguishes_env_vs_top_level_assets() -> None:
    source = (
        "{\n"
        '  // "run_worker_first": true,\n'
        '  "vars": { "staging": "false" },\n'
        '  "env": {\n'
        '    "staging": {\n'
        '      "assets": {\n'
        '        "directory": ".open-next/assets",\n'
        '        "run_worker_first": true,\n'
        '        "html_handling": "none"\n'
        "      }\n"
        "    }\n"
        "  },\n"
        '  "assets": {\n'
        '    "directory": ".open-next/assets",\n'
        '    "run_worker_first": true\n'
        "  }\n"
        "}\n"
    )
    assert _lines(source) == [15]


def test_flags_opennext_toml_named_env_inline_table_and_dotted_keys() -> None:
    named_env = (
        'name = "web"\n'
        "\n"
        '[env."staging".assets]\n'
        'directory = ".open-next/assets"\n'
        'binding = "ASSETS"\n'
        "run_worker_first = true\n"
    )
    inline_table = 'assets = { directory = ".open-next/assets", run_worker_first = true }\n'
    dotted = 'env.prod.assets.directory = ".open-next/assets"\nenv.prod.assets.run_worker_first = true\n'
    assert _lines(named_env, "apps/web/wrangler.toml") == [6]
    assert _lines(inline_table, "apps/web/wrangler.toml") == [1]
    assert _lines(dotted, "apps/web/wrangler.toml") == [2]


def test_malformed_unrelated_env_does_not_drop_top_level_finding() -> None:
    source = (
        "{\n"
        '  "env": { "broken": null },\n'
        '  "assets": {\n'
        '    "directory": ".open-next/assets",\n'
        '    "run_worker_first": true\n'
        "  }\n"
        "}\n"
    )
    assert _lines(source) == [5]


def test_accepts_explicit_none_html_handling_with_omitted_not_found_handling() -> None:
    source = (
        "{\n"
        '  "assets": {\n'
        '    "directory": ".open-next/assets",\n'
        '    "run_worker_first": true,\n'
        '    "html_handling": "none"\n'
        "  }\n"
        "}\n"
    )
    assert _lines(source) == []


@pytest.mark.parametrize("rwf", ["false", "[]", '["!/static/*", "!/images/*"]', '"true"', "1"])
def test_accepts_disabled_empty_negative_only_and_non_boolean_run_worker_first(rwf: str) -> None:
    source = f'{{\n  "assets": {{\n    "directory": ".open-next/assets",\n    "run_worker_first": {rwf}\n  }}\n}}\n'
    assert _lines(source) == []


def test_skips_non_opennext_static_assets_and_non_wrangler_files() -> None:
    docs_wrangler = (
        "{\n"
        '  "assets": {\n'
        '    "directory": "./dist",\n'
        '    "run_worker_first": true,\n'
        '    "html_handling": "force-trailing-slash"\n'
        "  }\n"
        "}\n"
    )
    assert _lines(docs_wrangler) == []
    assert _lines('{"assets": {"directory": ".open-next/assets", "run_worker_first": true}}', "package.json") == []


def test_suppression_honors_inline_preceding_and_toml_comments() -> None:
    inline_jsonc = (
        "{\n"
        '  "assets": {\n'
        '    "directory": ".open-next/assets",\n'
        '    "run_worker_first": true // sarj-noqa: SARJ360 -- custom redirect\n'
        "  }\n"
        "}\n"
    )
    preceding_jsonc = (
        "{\n"
        '  "assets": {\n'
        '    "directory": ".open-next/assets",\n'
        "    // sarj-noqa: SARJ360 -- custom redirect\n"
        '    "run_worker_first": true\n'
        "  }\n"
        "}\n"
    )
    toml_suppressed = (
        '[assets]\ndirectory = ".open-next/assets"\n# sarj-noqa: SARJ360 -- custom redirect\nrun_worker_first = true\n'
    )
    assert _lines(inline_jsonc) == []
    assert _lines(preceding_jsonc) == []
    assert _lines(toml_suppressed, "apps/web/wrangler.toml") == []


def test_suppression_blocks_inline_leakage_unjustified_block_and_string_literals() -> None:
    no_inline_leak = (
        "{\n"
        '  "assets": {\n'
        '    "directory": ".open-next/assets",\n'
        '    "run_worker_first": true,\n'
        '    "html_handling": "auto-trailing-slash", // sarj-noqa: SARJ360 -- intentional html\n'
        '    "not_found_handling": "single-page-application"\n'
        "  }\n"
        "}\n"
    )
    unjustified_block = (
        "{\n"
        '  "assets": {\n'
        '    "directory": ".open-next/assets",\n'
        '    "run_worker_first": true /* sarj-noqa: SARJ360 -- */\n'
        "  }\n"
        "}\n"
    )
    string_bypass = (
        "{\n"
        '  "vars": { "NOTE": "// sarj-noqa: SARJ360 -- fake" },\n'
        '  "assets": {\n'
        '    "directory": ".open-next/assets",\n'
        '    "run_worker_first": true\n'
        "  }\n"
        "}\n"
    )
    assert _lines(no_inline_leak) == [6]
    assert _lines(unjustified_block) == [4]
    assert _lines(string_bypass) == [5]


def test_skips_malformed_and_commented_strict_json_config() -> None:
    assert _lines('{"assets": {"directory": ".open-next/assets", "run_worker_first": true') == []
    commented_strict = '{\n  // comment\n  "assets": {"directory": ".open-next/assets", "run_worker_first": true}\n}\n'
    assert _lines(commented_strict, "apps/web/wrangler.json") == []
