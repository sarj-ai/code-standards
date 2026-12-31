from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_examples

from sarj_standards.libs.linting import textlint
from sarj_standards.libs.linting.text_rules.worker_logpush_enabled import WorkerLogpushEnabled
from sarj_standards.libs.repository.rule_examples import selected
from sarj_standards.libs.rules import DefaultLevel, RuleSelector


_JSONC = Path("apps/api/wrangler.jsonc")
_TOML = Path("apps/api/wrangler.toml")


@pytest.fixture
def rule() -> WorkerLogpushEnabled:
    return WorkerLogpushEnabled()


def test_documented_examples() -> None:
    rule = selected(RuleSelector.parse("text:worker-logpush-enabled"))
    assert rule.spec.default_level is DefaultLevel.WARNING
    verify_examples(rule.spec.examples, rule.analyze)


@pytest.mark.parametrize(
    ("path", "source", "line"),
    [
        pytest.param(_JSONC, '{\n  "name": "api",\n  "main": "src/index.ts",\n}\n', 3, id="omitted"),
        pytest.param(_JSONC, '{\n  "main": "src/index.ts",\n  "logpush": false\n}\n', 3, id="disabled"),
        pytest.param(_JSONC, '{\n  "main": "src/index.ts",\n  "logpush": "true"\n}\n', 3, id="string-value"),
        pytest.param(_JSONC, '{\n  "main": "src/index.ts"\n  // "logpush": true\n}\n', 2, id="commented-out"),
        pytest.param(_JSONC, '{"name": "api", "main": "src/index.ts"}\n', 1, id="single-line"),
        pytest.param(
            _JSONC,
            '{\n  "main": "src/index.ts",\n  "logpush": true,\n  "env": {\n    "prod": {\n      "logpush": false\n    }\n  }\n}\n',
            6,
            id="environment-turns-off",
        ),
        pytest.param(
            _JSONC,
            '{\n  "main": "src/index.ts",\n  "env": {\n    "dev": { "logpush": true },\n    "prod": {}\n  }\n}\n',
            2,
            id="one-environment-omits",
        ),
        pytest.param(
            _JSONC,
            '{\n  "assets": { "directory": "dist" },\n  "env": {\n    "prod": {\n      "main": "src/index.ts"\n    }\n  }\n}\n',
            5,
            id="environment-entrypoint",
        ),
        pytest.param(
            _JSONC,
            '{\n  "main": "src/index.ts",\n  "env": { "dev": { "logpush": true }, "prod": { "logpush": true } }\n}\n',
            2,
            id="only-environments-enabled",
        ),
        pytest.param(_TOML, 'name = "api"\nmain = "src/index.ts"\n', 2, id="toml-omitted"),
        pytest.param(
            _TOML,
            'main = "src/index.ts"\nlogpush = true\n\n[env.prod]\nlogpush = false\n',
            5,
            id="toml-environment-turns-off",
        ),
        pytest.param(_TOML, 'main = "src/index.ts"\ncompatibility_date = 2026-12-01\n', 1, id="toml-native-date"),
        pytest.param(
            _TOML,
            'main = "src/index.ts"\n\n[observability]\nenabled = true\nlogpush = true\n',
            1,
            id="toml-wrong-table",
        ),
    ],
)
def test_reports_worker_without_logpush(rule: WorkerLogpushEnabled, path: Path, source: str, line: int) -> None:
    findings = rule.check(path, source)
    assert [(finding.line, finding.code) for finding in findings] == [(line, "SARJ341")]


@pytest.mark.parametrize(
    ("path", "source"),
    [
        pytest.param(_JSONC, '{\n  "main": "src/index.ts",\n  "logpush": true,\n}\n', id="enabled"),
        pytest.param(
            _JSONC, '{"main": "src/index.ts", "logpush": true, "env": {"prod": {"vars": {}}}}\n', id="inherited"
        ),
        pytest.param(
            _JSONC,
            '{"env": {"dev": {"main": "src/index.ts", "logpush": true}}}\n',
            id="environment-only-entrypoint-enabled",
        ),
        pytest.param(_JSONC, '{"name": "site", "assets": {"directory": "main"}}\n', id="assets-only"),
        pytest.param(_JSONC, '{"main": "src/index.ts", "pages_build_output_dir": "dist"}\n', id="pages"),
        pytest.param(_JSONC, '{"main": \n', id="malformed-jsonc"),
        pytest.param(_JSONC, '["main"]\n', id="not-an-object"),
        pytest.param(_TOML, 'main = "src/index.ts"\nlogpush = true\n', id="toml-enabled"),
        pytest.param(_TOML, 'main = "src/index.ts\n', id="malformed-toml"),
        pytest.param(Path("package.jsonc"), '{"main": "src/index.ts"}\n', id="other-file"),
        pytest.param(Path("wrangler.local.jsonc"), '{"main": "src/index.ts"}\n', id="local-variant"),
    ],
)
def test_accepts_enabled_and_out_of_scope_configs(rule: WorkerLogpushEnabled, path: Path, source: str) -> None:
    assert rule.check(path, source) == []


def test_warning_reaches_the_text_check_without_blocking(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    Path("wrangler.toml").write_text('main = "src/index.ts"\n', encoding="utf-8")

    assert textlint.run(["wrangler.toml"], rule_ids=frozenset({WorkerLogpushEnabled.id})) == 0
    assert "wrangler.toml:1:1: SARJ341 warning:" in capsys.readouterr().out
