from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_examples

from sarj_standards.libs.linting.text_rules.curl_without_fail import CurlWithoutFail
from sarj_standards.libs.repository.rule_examples import selected
from sarj_standards.libs.rules import RuleSelector


def _lines(source: str) -> list[int]:
    return [finding.line for finding in CurlWithoutFail().check(Path("setup.sh"), f"#!/usr/bin/env bash\n{source}\n")]


def test_documented_examples() -> None:
    rule = selected(RuleSelector.parse("text:curl-without-fail"))
    verify_examples(rule.spec.examples, rule.analyze)


@pytest.mark.parametrize(
    "source",
    [
        'curl -sL "https://github.com/prometheus/node_exporter/releases/download/v1.8.2/node_exporter.tar.gz" -o /tmp/node_exporter.tar.gz',
        'zone=$(curl -s -H "Metadata-Flavor: Google" http://169.254.169.254/computeMetadata/v1/instance/zone | sed "s|.*/||")',
        'name=$(curl -s -H "Metadata-Flavor: Google" "$url" 2>/dev/null || echo "")\n[ -n "$name" ]',
        'curl -sS -m 30 "${webserver}/v1/tasks/start-batch-calls" >/dev/null',
        "curl -so-f https://example.test/data",
    ],
)
def test_reports_unchecked_responses(source: str) -> None:
    assert _lines(source) == [2]


@pytest.mark.parametrize(
    "source",
    [
        "curl -fsSL https://example.test/install.sh -o install.sh",
        "curl --fail-with-body https://example.test/data",
        "code=$(curl -s -o /dev/null -w '%{http_code}' https://example.test/health)",
        "curl --config - <<<'fail'",
        'curl "${curl_options[@]}" https://example.test/data -o data',
        "curl $CURL_FLAGS https://example.test/data",
        "curl -sI https://example.test/data",
        "body=$(curl -s -m 10 http://127.0.0.1:8010/api/state || true)\n[[ $body == *'\"problem\":null'* ]]",
        'api=$(curl --silent http://127.0.0.1/health || true)\njq -r .healthy <<<"$api"',
        "echo curl https://example.test",
    ],
)
def test_accepts_checked_or_unknown_responses(source: str) -> None:
    assert _lines(source) == []


def test_option_values_are_not_flags() -> None:
    assert _lines("curl -H -f -o out https://example.test/data") == [2]


def test_skips_other_files() -> None:
    assert CurlWithoutFail().check(Path("Makefile"), "fetch:\n\tcurl -s https://example.test\n") == []
