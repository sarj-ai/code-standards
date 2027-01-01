from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_examples

from sarj_standards.libs.linting.text_rules.require_download_retry import RequireDownloadRetry
from sarj_standards.libs.repository.rule_examples import selected
from sarj_standards.libs.rules import RuleSelector


_RELEASE = "https://github.com/example/tool/releases/download/v1/tool"
_ARCHIVE = "https://example.test/tool-1.4.0.tar.gz"


def _lines(source: str, path: str = "setup.sh") -> list[int]:
    return [finding.line for finding in RequireDownloadRetry().check(Path(path), source)]


def test_documented_examples() -> None:
    rule = selected(RuleSelector.parse("text:require-download-retry"))
    verify_examples(rule.spec.examples, rule.analyze)


@pytest.mark.parametrize(
    "command",
    [
        f"curl -fsSL {_RELEASE} -o tool",
        f"curl -fsSLo tool {_RELEASE}",
        f"curl -fsSLO {_ARCHIVE}",
        f"curl --fail --location --remote-name {_ARCHIVE}",
        f"curl --fail --location --output=tool.tar.gz {_ARCHIVE}",
        f"sudo curl -fsSL {_ARCHIVE} -o tool.tar.gz",
        f"/usr/bin/curl -fsSL {_ARCHIVE} -o tool.tar.gz",
        'curl -fsSL "https://github.com/example/tool/releases/download/v${VERSION}/tool" -o "$out"',
        f"if ! curl -fsSL -o tool {_RELEASE}; then exit 1; fi",
        f'for name in a b; do curl -fsSL {_RELEASE} -o "$name"; done',
        f"curl -fsSL --connect-timeout 5 --max-time 60 {_RELEASE} -o tool",
        f'for name in a b; do curl -fsSL {_RELEASE} -o "$name" || exit 1; done',
        f'for name in a b; do curl -fsSL {_RELEASE} -o "$name" || {{ echo failed; return 1; }}; done',
        f'while read -r name; do curl -fsSL {_RELEASE} -o "$name"; done <names',
        f"while [ $# -gt 0 ]; do curl -fsSLo tool {_RELEASE}; shift; done",
        f"curl -fsSL -C - -o tool {_RELEASE}",
        f"curl -fsSL -o $HOME/tool {_RELEASE}",
    ],
)
def test_reports_a_download_that_is_tried_once(command: str) -> None:
    assert _lines(f"#!/usr/bin/env bash\n{command}\n") == [2]


@pytest.mark.parametrize(
    "command",
    [
        f"curl -fsSL --retry 5 --retry-all-errors {_RELEASE} -o tool",
        f"curl -fsSL --retry=3 {_RELEASE} -o tool",
        f"curl -fsSL -K download.conf {_RELEASE} -o tool",
        f'curl "${{options[@]}}" {_RELEASE} -o tool',
        f"curl $OPTIONS {_RELEASE} -o tool",
        f"curl -fsSL {_ARCHIVE} | tar -xz",
        f"curl -fsSIL {_RELEASE} -o headers",
        f"curl --fail --head {_ARCHIVE} --output headers",
        f"curl -fsSL -o /dev/null {_RELEASE}",
        "curl -fsS https://example.test/health -o /dev/null",
        "curl -fsSL http://127.0.0.1:8080/tool.tar.gz -o tool.tar.gz",
        f"wget {_ARCHIVE}",
        f"curl -fsSL {_ARCHIVE} -o - | tar -xz",
        f"curl -fsSLo- {_ARCHIVE} | tar -xz",
        f"curl -fsSL --output /dev/stdout {_ARCHIVE} | tar -xz",
        f"curl -fsS -T tool.zip -o reply.json {_ARCHIVE}",
        f"curl -fsS --request DELETE -o reply.json {_ARCHIVE}",
        f"curl -4sI {_ARCHIVE} -o headers",
        f"curl -isSI {_ARCHIVE} -o headers",
        f"fetch() {{ for i in 1 2 3; do curl -fsSLo tool {_RELEASE} && return 0; done; }}",
        f'echo "curl -fsSLo tool {_RELEASE}"',
        f"until curl -fsSLo tool {_RELEASE}; do sleep 2; done",
        f"for attempt in 1 2 3; do curl -fsSLo tool {_RELEASE} && break; done",
        f"with_retry fetch_tool\nfetch_tool() {{ curl -fsSLo tool {_RELEASE}; }}",
        f"with_retries fetch_tool\nfetch_tool() {{ curl -fsSLo tool {_RELEASE}; }}",
        f"while read -r name; do until curl -fsSLo tool {_RELEASE}; do sleep 2; done; done <names",
        f"while true; do curl -fsSLo tool {_RELEASE} && exit 0; done",
        f"# curl -fsSLo tool {_RELEASE}",
        f"if curl -fsSLo tool {_RELEASE}",
    ],
)
def test_accepts_retried_and_other_requests(command: str) -> None:
    assert _lines(f"#!/usr/bin/env bash\n{command}\n") == []


@pytest.mark.parametrize(
    ("path", "source", "expected"),
    [
        ("Dockerfile", f"FROM alpine\nRUN set -eux; \\\n  curl -fsSLo tool {_RELEASE}\n", [2]),
        (
            ".github/workflows/ci.yml",
            (
                "on: push\njobs:\n  build:\n    runs-on: ubuntu-24.04\n    timeout-minutes: 5\n    steps:\n"
                f"      - run: |\n          mkdir tools\n          curl -fsSLo tool {_RELEASE}\n"
            ),
            [9],
        ),
        (
            ".github/actions/setup/action.yml",
            (
                "runs:\n  using: composite\n  steps:\n    - shell: bash\n"
                f"      run: |\n        curl -fsSLo tool {_RELEASE}\n"
            ),
            [6],
        ),
        (
            ".github/workflows/ci.yml",
            (
                "on: push\njobs:\n  build:\n    runs-on: ubuntu-24.04\n    timeout-minutes: 5\n    steps:\n"
                f"      - run: curl ${{{{ env.CURL_OPTIONS }}}} -fsSLo tool {_RELEASE}\n"
            ),
            [],
        ),
        (
            ".github/workflows/ci.yml",
            (
                "on: push\njobs:\n  build:\n    runs-on: ubuntu-24.04\n    timeout-minutes: 5\n    steps:\n"
                f"      - run: curl -fsSL -o ${{{{ runner.temp }}}}/tool {_RELEASE}\n"
            ),
            [7],
        ),
        ("Makefile", f"tool:\n\tcurl -fsSLo tool {_RELEASE}\n", [2]),
        ("Makefile", f"include common.mk\ntool:\n\tcurl $(CURL_FLAGS) -fsSLo tool {_RELEASE}\n", []),
        ("notes.md", f"curl -fsSLo tool {_RELEASE}\n", []),
    ],
)
def test_reads_scripts_in_build_and_workflow_files(path: str, source: str, expected: list[int]) -> None:
    assert _lines(source, path) == expected
