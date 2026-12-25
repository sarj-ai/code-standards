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


def test_reports_unchecked_responses(subtests: pytest.Subtests) -> None:
    for source in [
        'curl -sL "https://github.com/prometheus/node_exporter/releases/download/v1.8.2/node_exporter.tar.gz" -o /tmp/node_exporter.tar.gz',
        'zone=$(curl -s -H "Metadata-Flavor: Google" http://169.254.169.254/computeMetadata/v1/instance/zone | sed "s|.*/||")',
        'name=$(curl -s -H "Metadata-Flavor: Google" "$url" 2>/dev/null || echo "")\n[ -n "$name" ]',
        'curl -sS -m 30 "${webserver}/v1/tasks/start-batch-calls" >/dev/null',
        "curl -so-f https://example.test/data",
        'ip=$(curl -s https://example.test/ip)\ngrep -q "$ip" /etc/hosts',
        'ip=$(curl -s https://example.test/ip)\necho "$ip" | tee address',
        'ip=$(curl -s https://example.test/ip)\nssh "$ip" uptime | grep up',
        'token=$(curl -s https://example.test/token)\ncurl -fsS -H "A: $token" https://example.test/me | jq .id',
        'name=$(curl -s https://example.test/name)\ngrep ok log >"/tmp/$name"',
    ]:
        with subtests.test(source=source):
            assert _lines(source) == [2]


def test_accepts_checked_or_unknown_responses(subtests: pytest.Subtests) -> None:
    for source in [
        "curl -fsSL https://example.test/install.sh -o install.sh",
        "curl --fail-with-body https://example.test/data",
        "code=$(curl -s -o /dev/null -w '%{http_code}' https://example.test/health)",
        "curl --config - <<<'fail'",
        'curl "${curl_options[@]}" https://example.test/data -o data',
        "curl $CURL_FLAGS https://example.test/data",
        "curl -sI https://example.test/data",
        "body=$(curl -s -m 10 http://127.0.0.1:8010/api/state || true)\n[[ $body == *'\"problem\":null'* ]]",
        'api=$(curl --silent http://127.0.0.1/health || true)\njq -r .healthy <<<"$api"',
        'reply=$(curl -s https://example.test/act)\nprintf "%s" "$reply" | grep -q \'"ok":true\'',
        'reply=$(curl -s https://example.test/act)\nprintf "%s" "$reply" | tr -d " " | jq -e .ok',
        'reply=$(curl -s https://example.test/act)\ngrep -q ok <<<"$reply"',
        'reply=$(curl -s https://example.test/act)\ncase "$reply" in *ok*) ;; *) exit 1 ;; esac',
        "echo curl https://example.test",
    ]:
        with subtests.test(source=source):
            assert _lines(source) == []


def test_option_values_are_not_flags() -> None:
    assert _lines("curl -H -f -o out https://example.test/data") == [2]


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("cat >startup.sh <<'EOF'\n#!/bin/bash\nset -e\ncurl -sSO https://example.test/add-repo.sh\nEOF", [5]),
        ("cat >startup.sh <<-'EOF'\n\t#!/usr/bin/env bash\n\tcurl -s https://example.test/data\n\tEOF", [4]),
        ("cat >startup.sh <<'EOF'\n#!/bin/sh\ncurl -fsS https://example.test/data\nEOF", []),
        ("cat >startup.sh <<'EOF'\n#!/bin/sh\nif curl -s https://example.test/data\nEOF", []),
        ("cat >notes.txt <<'EOF'\ncurl -s https://example.test/data\nEOF", []),
        ("cat >client.py <<'EOF'\n#!/usr/bin/env python3\ncurl = 1\nEOF", []),
        ('cat >startup.sh <<EOF\n#!/bin/sh\ncurl -s "$url"\nEOF', []),
    ],
)
def test_reads_scripts_written_through_a_heredoc(source: str, expected: list[int]) -> None:
    assert _lines(source) == expected


def test_skips_other_files() -> None:
    assert CurlWithoutFail().check(Path("Makefile"), "fetch:\n\tcurl -s https://example.test\n") == []
