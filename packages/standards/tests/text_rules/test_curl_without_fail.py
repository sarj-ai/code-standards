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
        'curl -s "$url" -o data',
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


def test_reports_unchecked_calls_behind_a_command_prefix(subtests: pytest.Subtests) -> None:
    for source in [
        "sudo curl -LO https://example.test/data",
        "sudo -u app curl -s https://example.test/data",
        'sudo -u "$user" curl -s "$url" -o data',
        "sudo -E -- curl -s https://example.test/data",
        "sudo -u -f curl -s https://example.test/data",
        "env -i LANG=C curl -s https://example.test/data",
        'timeout "$limit" curl -s https://example.test/data',
        "sudo timeout -k 5 30 curl -s https://example.test/data",
        "command curl -s https://example.test/data",
        'ip=$(sudo curl -s https://example.test/ip)\necho "$ip" | tee address',
        'ip=$(curl -s https://example.test/ip)\necho "$ip" | sudo tee address',
    ]:
        with subtests.test(source=source):
            assert _lines(source) == [2]


def test_accepts_other_or_checked_commands_behind_a_prefix(subtests: pytest.Subtests) -> None:
    for source in [
        "sudo apt-get install -y curl",
        "sudo which curl",
        "command -v curl",
        "sudo command -v curl",
        "command -p -v curl",
        "sudo -u curl id",
        "sudo -n -l curl",
        "sudo curl -fsSL https://example.test/data",
        "sudo -u app curl -sSL https://example.test/data --fail",
        'sudo curl "${options[@]}" https://example.test/data',
        "sudo $SUDO_FLAGS curl -s https://example.test/data",
        'sudo "$flag" app curl -s https://example.test/data',
        "env -S 'curl --fail' curl -s https://example.test/data",
        "$SUDO curl -s https://example.test/data",
        'curl() { command curl --fail "$@"; }',
        "body=$(sudo curl -s https://example.test/state)\n[[ $body == *ok* ]]",
        'body=$(sudo curl -s https://example.test/state)\nsudo jq -e .ok <<<"$body"',
        'body=$(curl -s https://example.test/state)\necho "$body" | sudo grep ok',
        'body=$(curl -s https://example.test/state)\ncommand printf %s "$body" | jq .',
        "curl",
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


@pytest.fixture
def rule() -> CurlWithoutFail:
    return CurlWithoutFail()


@pytest.mark.parametrize(
    "name", [".github/workflows/get.yml", "repo/.github/workflows/get.yaml", ".github/workflows/Dockerfile.yml"]
)
def test_workflow_download_locations(rule: CurlWithoutFail, name: str) -> None:
    source = """on: push
jobs:
  fetch:
    runs-on: ubuntu-24.04
    steps:
      - run: |
          set -euo pipefail
          curl -sL https://example.test/config.json -o config.json
          curl -fsSL https://example.test/checked
          curl --url="http://example.test/$lang/data" && curl https://example.test/next
      - run: >-
          curl -s
          https://example.test/data
      - run: >
          curl -s https://example.test/data
          --fail-with-body
      - run: curl -s 'https://example.test/unterminated
      - run: curl https://example.test/data
"""
    assert [finding.line for finding in rule.check(Path(name), source)] == [8, 10, 11, 18]


def test_workflow_container_and_login_shell(rule: CurlWithoutFail) -> None:
    source = """jobs:
  fetch:
    runs-on: ${{ matrix.os }}
    container: example.test/tools
    steps:
      - run: |-

          curl -sS https://example.test/data.json -o data.json
          curl -sS https://example.test/metadata.json -o metadata.json
      - shell: bash -l -e {0}
        run: curl -sS https://example.test/config
"""
    path = Path(".github/workflows/get.yml")
    assert [finding.line for finding in rule.check(path, source)] == [8, 9, 11]
    assert rule.check(path, source.replace("-sS", "-fsS")) == []


def test_workflow_alias_is_local_to_the_step(rule: CurlWithoutFail, subtests: pytest.Subtests) -> None:
    path = Path(".github/workflows/get.yml")
    for definition in ("alias", "builtin alias", "command alias", "command -- alias", "command -p alias"):
        with subtests.test(definition=definition):
            source = f"""jobs:
  fetch:
    runs-on: ubuntu-latest
    steps:
      - run: |
          shopt -s expand_aliases
          {definition} curl='curl --fail'
          curl -sS https://example.test/data
      - run: |
          {definition} fetch='curl --fail'
          echo {definition} curl='curl --fail'
          curl -sS https://example.test/data
"""
            assert [finding.line for finding in rule.check(path, source)] == [12]


def test_skips_workflow_aliases_with_dynamic_arguments(rule: CurlWithoutFail) -> None:
    source = """jobs:
  fetch:
    runs-on: ubuntu-latest
    steps:
      - run: |
          shopt -s expand_aliases
          flags=--fail
          alias 'curl'="curl $flags"
          curl -sS https://example.test/data
      - run: |
          shopt -s expand_aliases
          tool=curl
          alias "$tool=curl --fail"
          curl -sS https://example.test/data
"""
    assert rule.check(Path(".github/workflows/get.yml"), source) == []


@pytest.mark.parametrize("invalid", ["run: [invalid", "run: [curl]", "run: one\n        run: two"])
def test_skips_malformed_workflows(rule: CurlWithoutFail, invalid: str) -> None:
    source = f"""jobs:
  fetch:
    runs-on: ubuntu-latest
    steps:
      - run: curl https://example.test/data
      - {invalid}
"""
    assert rule.check(Path(".github/workflows/get.yml"), source) == []


def test_workflow_shell_selection(rule: CurlWithoutFail) -> None:
    source = """defaults:
  run:
    shell: pwsh
jobs:
  windows:
    runs-on: windows-latest
    steps:
      - run: curl https://example.test/data
      - shell: bash --noprofile --norc -eo pipefail {0}
        run: curl https://example.test/data
  mac:
    runs-on: macos-latest
    defaults:
      run:
        shell: sh
    steps:
      - run: curl https://example.test/data
      - shell: python
        run: curl https://example.test/data
      - shell: ${{ inputs.shell }}
        run: curl https://example.test/data
      - shell: bash -c 'echo {0}'
        run: curl https://example.test/data
"""
    assert [finding.line for finding in rule.check(Path(".github/workflows/get.yml"), source)] == [10, 17]


@pytest.mark.parametrize("runner", ["windows-latest", "self-hosted", "${{ matrix.os }}"])
def test_skips_unknown_or_non_shell_workflow_defaults(rule: CurlWithoutFail, runner: str) -> None:
    source = f"""jobs:
  fetch:
    runs-on: {runner}
    steps:
      - run: curl https://example.test/data
      - shell: bash
        run: curl https://example.test/data
"""
    assert [finding.line for finding in rule.check(Path(".github/workflows/get.yml"), source)] == [7]


def test_skips_workflow_data_and_checked_or_uncertain_calls(rule: CurlWithoutFail) -> None:
    source = """jobs:
  fetch:
    runs-on: ubuntu-latest
    steps:
      - uses: example/action@v1
        with:
          run: curl https://example.test/data
      - run: |
          # curl https://example.test/data
          echo 'curl https://example.test/data'
          cat <<'EOF'
          curl https://example.test/data
          EOF
          curl --write-out '%{http_code}' https://example.test/data
          curl --proxy http://example.test/proxy file:///tmp/data
          curl "$FLAGS" https://example.test/data
          curl -s "$url"
      - run: curl '${{ inputs.flags }}' https://example.test/data
      - run: |
          curl() { echo "$1"; }
          curl https://example.test/data
"""
    assert rule.check(Path(".github/workflows/get.yml"), source) == []


@pytest.mark.parametrize("name", ["ci.yml", ".github/workflows/sub/get.yml", ".github/workflows/get.json"])
def test_skips_workflows_outside_scope(rule: CurlWithoutFail, name: str) -> None:
    source = "jobs:\n  fetch:\n    runs-on: ubuntu-latest\n    steps:\n      - run: curl https://example.test/data\n"
    assert rule.check(Path(name), source) == []


@pytest.mark.parametrize("name", ["Dockerfile", "build/Dockerfile.dev", "tools.Dockerfile"])
def test_reports_once_per_unchecked_docker_run(rule: CurlWithoutFail, name: str) -> None:
    source = """FROM example.test/tools
RUN curl -sL https://example.test/config.json -o /tmp/config.json
  run --mount=type=cache,target=/tmp set -e && \\
    curl -sO https://example.test/first && \\
    curl -sO https://example.test/second
RUN body=$(curl -s https://example.test/data)
RUN echo "$body" | jq .id
"""
    assert [finding.line for finding in rule.check(Path(name), source)] == [2, 3, 6]


def test_recognizes_docker_http_downloads(rule: CurlWithoutFail, subtests: pytest.Subtests) -> None:
    for command in [
        'curl -sL "https://example.test/$archive" -o /tmp/config',
        "curl -sL http://$host/config",
        "curl --url=https://example.test/config",
        'curl --url="https://example.test/config"',
        'curl --url="https://example.test/$lang/config"',
        "curl --user-agent -f --location https://example.test/data",
        "curl --output --fail --url https://example.test/data",
        "curl --doh-url https://example.test/dns-query https://example.test/data",
        "curl -- 'https://example.test/config'",
        "printf '%s' '<<defaults>>' && curl -sL https://example.test/data",
        "set -eu && \\\n    # Used <<EOF here\n    curl -sL https://example.test/data",
    ]:
        with subtests.test(command=command):
            source = f"FROM scratch\nRUN {command}\n"
            assert [finding.line for finding in rule.check(Path("Dockerfile"), source)] == [2]


def test_reads_past_a_docker_command_that_only_looks_like_json(rule: CurlWithoutFail) -> None:
    source = "FROM scratch\nRUN [invalid\nRUN curl -s https://example.test/data\n"

    assert [finding.line for finding in rule.check(Path("Dockerfile"), source)] == [3]


def test_skips_checked_or_unsupported_docker_instructions(rule: CurlWithoutFail, subtests: pytest.Subtests) -> None:
    for instruction in [
        "RUN curl -fsSL https://example.test/config.json -o /tmp/config.json",
        "RUN curl -sL https://example.test/data \\\n    --fail-with-body",
        "RUN curl -sL --write-out '%{http_code}' https://example.test/data",
        "RUN curl $FLAGS https://example.test/data",
        'ARG OPT=--fail\nRUN curl "$OPT" https://example.test/data',
        'RUN curl -fsSLo"$DEST" https://example.test/data',
        'RUN curl -sSfA"${SOURCE}" https://example.test/info -o /tmp/info',
        'RUN curl "-fsSLo$DEST" https://example.test/data',
        "RUN curl -sS file:///usr/share/config -o /etc/config",
        "RUN curl file:///local && curl -fsSL https://example.test/data",
        "RUN curl -e https://example.test/ ftp://example.test/data",
        "RUN curl --referer https://example.test/ file:///local",
        "RUN curl --proxy http://example.test/ file:///local",
        "RUN curl --doh-url https://example.test/dns-query ftp://example.test/data",
        'RUN curl --fail --url="https://example.test/$lang/config"',
        'RUN curl -s "$url" -o data',
        'RUN curl() { echo "$1"; }; curl https://example.test/data',
        'RUN body=$(curl -s https://example.test/data) && echo "$body" | jq .id',
        "RUN echo 'curl -s https://example.test/data'",
        'RUN ["curl", "-s", "https://example.test/data"]',
        'SHELL ["python3", "-c"]\nRUN curl -s https://example.test/data',
        "HEALTHCHECK CMD curl -s https://example.test/data",
        "ENTRYPOINT curl -s https://example.test/data",
        "CMD curl -s https://example.test/data",
        "ONBUILD RUN curl -s https://example.test/data",
        "RUN <<'EOF' cat\ncurl -s https://example.test/data\nEOF",
        "RUN <<'EOF'\n#!/usr/bin/env python3\ncurl = 1\nEOF",
        "SHELL [invalid\nRUN curl -s https://example.test/data",
        "RUN curl -s 'https://example.test/unterminated",
    ]:
        with subtests.test(instruction=instruction):
            assert rule.check(Path("Dockerfile"), f"FROM scratch\n{instruction}\n") == []


def test_wrapped_calls_keep_the_docker_and_workflow_boundaries(
    rule: CurlWithoutFail, subtests: pytest.Subtests
) -> None:
    for command, docker, workflow in [
        ("sudo curl -s https://example.test/data", [2], [6]),
        ("sudo -u app curl -s https://example.test/data", [2], [6]),
        ("sudo -p https://example.test/ curl -s file:///data", [], []),
        ("sudo curl $FLAGS https://example.test/data", [], []),
        ('sudo curl -s "$url" # https://example.test/data', [], []),
        ("curl() { :; }; sudo curl -s https://example.test/data", [], []),
        ("alias curl='curl --fail'; command curl -s https://example.test/data", [2], []),
    ]:
        with subtests.test(command=command):
            step = f"jobs:\n  a:\n    runs-on: ubuntu-24.04\n    steps:\n      - run: |\n          {command}\n"
            assert [
                finding.line for finding in rule.check(Path("Dockerfile"), f"FROM scratch\nRUN {command}\n")
            ] == docker
            assert [finding.line for finding in rule.check(Path(".github/workflows/get.yml"), step)] == workflow


def test_docker_continuation_boundaries(rule: CurlWithoutFail, subtests: pytest.Subtests) -> None:
    for escape in ("\\", "`"):
        for before, after, expected in [
            ("curl https://example.test/data --fa", "\nil -o /tmp/data", [6]),
            ("curl https://example.test/data ", "   \n    --fail-with-body -o /tmp/data", [6]),
            ("set -e &&", "\n    curl https://example.test/data", [3, 6]),
        ]:
            with subtests.test(escape=escape, before=before):
                source = f"""# escape={escape}
FROM scratch
RUN {before}{escape}{after}
RUN apt-get install curl
RUN curl https://example.test/config
"""
                assert [finding.line for finding in rule.check(Path("Dockerfile"), source)] == expected


def test_docker_heredoc_data_does_not_hide_the_next_run(rule: CurlWithoutFail, subtests: pytest.Subtests) -> None:
    for directive, delimiter in [
        ("COPY", "EOF"),
        ("ADD", "EOF"),
        ("COPY", "END-DOC"),
        ("ADD", "recipe.txt"),
        ("RUN cat", "123"),
    ]:
        with subtests.test(directive=directive, delimiter=delimiter):
            source = f"""FROM scratch
{directive} <<'{delimiter}' /instructions
RUN curl -s https://example.test/data
{delimiter}
RUN curl -s https://example.test/config
"""
            assert [finding.line for finding in rule.check(Path("Dockerfile"), source)] == [5]


def test_resumes_after_invalid_shell_and_in_a_new_docker_stage(rule: CurlWithoutFail) -> None:
    source = """FROM scratch AS base
SHELL ["python3", "-c"]
FROM base
RUN curl = 1
FROM scratch
RUN curl -s 'https://example.test/unterminated
RUN curl -s https://example.test/data
"""
    assert [finding.line for finding in rule.check(Path("Dockerfile"), source)] == [7]


@pytest.mark.parametrize(
    ("path", "source"),
    [
        ("Makefile", "fetch:\n\tcurl -s https://example.test\n"),
        ("Dockerfile.build.dockerignore", "RUN curl -s https://example.test/data\n"),
        ("notes.md", "RUN curl -s https://example.test/data\n"),
    ],
)
def test_skips_other_files(rule: CurlWithoutFail, path: str, source: str) -> None:
    assert rule.check(Path(path), source) == []
