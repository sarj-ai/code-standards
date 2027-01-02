from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_examples

from sarj_standards.libs.linting.text_rules.shell_wait_without_limit import ShellWaitWithoutLimit
from sarj_standards.libs.repository.rule_examples import selected
from sarj_standards.libs.rules import RuleSelector


_URL = "http://127.0.0.1:8080/health"


def _lines(source: str, path: str = "wait.sh") -> list[int]:
    return [finding.line for finding in ShellWaitWithoutLimit().check(Path(path), source)]


def test_documented_examples() -> None:
    rule = selected(RuleSelector.parse("text:shell-wait-without-limit"))
    verify_examples(rule.spec.examples, rule.analyze)


@pytest.mark.parametrize(
    "loop",
    [
        "until pg_isready -h db; do sleep 1; done",
        f"until curl -sf {_URL} >/dev/null 2>&1; do sleep 2; done",
        f"while ! curl -sf {_URL}; do echo waiting; sleep 2; done",
        f"while ! curl -sf {_URL} | grep -q ok; do sleep 2; done",
        f"until timeout 5 curl -sf {_URL}; do sleep 2; done",
        f"until curl -sf {_URL} && pg_isready; do sleep 2; done",
        f'until [ "$(curl -s {_URL})" = ok ]; do printf .; sleep 2; done',
        'while [[ $(docker inspect -f "{{.State.Status}}" db) != running ]]; do sleep 1; done',
        'until "${kubectl[@]}" exec deploy/db -- pg_isready -q; do sleep 1; done',
        "until sudo docker info; do sleep 1; done",
        f'while [ "$(curl -s {_URL})" != ok ]; do date; sleep 2; done',
        f'until [ -n "$(curl -s {_URL})" ]; do echo "waited ${{SECONDS}}s"; sleep 2; done',
        f'until curl -sf {_URL}; do echo "$(date) port $((PORT + 1))"; sleep 2; done',
        "until echo ping | redis-cli; do sleep 1; done",
        "up() { docker compose up & until pg_isready; do sleep 1; done; }; up",
        "start() { until pg_isready; do sleep 1; done; }; npm start & start",
        "start() { until psql -c 'SELECT 1'; do sleep 1; done; }",
        'if [ -n "$WAIT" ]; then until redis-cli ping; do sleep 1; done; fi',
    ],
)
def test_reports_a_wait_that_only_a_ready_service_ends(loop: str) -> None:
    assert _lines(f"#!/usr/bin/env bash\n{loop}\n") == [2]


@pytest.mark.parametrize(
    "loop",
    [
        "until pg_isready; do ((++tries < 30)) || exit 1; sleep 1; done",
        "until pg_isready; do tries=$((tries + 1)); [ $tries -lt 30 ] || exit 1; sleep 1; done",
        "until pg_isready || ((SECONDS > 60)); do sleep 1; done",
        "until pg_isready || ! kill -0 $server; do sleep 1; done",
        "until pg_isready || [ $SECONDS -gt 60 ]; do sleep 1; done",
        f"while ! curl -sf {_URL} && [ $SECONDS -lt 60 ]; do sleep 1; done",
        f"while ! curl -sf {_URL} && ((n++ < 30)); do sleep 1; done",
        f"while curl -sf {_URL}; do sleep 30; done",
        "for _ in $(seq 30); do pg_isready && break; sleep 1; done",
        "while true; do sync_once; sleep 5; done",
        "until [ -f ready ]; do sleep 1; done",
        "until pg_isready; do restart_database; sleep 1; done",
        "until pg_isready; do :; done",
        f"{{ until curl -sf {_URL}; do sleep 1; done; open {_URL}; }} &",
        f"open_when_up() {{ until curl -sf {_URL}; do sleep 1; done; open {_URL}; }}; open_when_up &",
        "up() { until pg_isready; do sleep 1; done; }; up && open page &",
        "up() { until pg_isready; do sleep 1; done; }; all() { up; open page; }; all &",
        'up() { until pg_isready; do sleep 1; done; }; log() { "$@"; }; log up &',
        'while [ "$(docker inspect -f "{{.State.Running}}" job)" = true ]; do sleep 1; done',
        'until [ -z "$(docker ps -q)" ]; do sleep 1; done',
        "while [[ -n $(kubectl get pods) ]]; do sleep 1; done",
        "until [[ $(curl -s host) == ok || -f stop ]]; do sleep 1; done",
        "until ! kubectl get namespace old; do sleep 1; done",
        "until command -v redis-cli; do sleep 1; done",
        "timeout 60 bash -c 'until pg_isready; do sleep 1; done'",
        "until ready; do sleep 1; done",
        "# until pg_isready; do sleep 1; done",
        "cat <<'EOF'\nuntil pg_isready; do sleep 1; done\nEOF",
    ],
)
def test_accepts_a_wait_that_ends_or_is_no_wait(loop: str) -> None:
    assert _lines(f"#!/usr/bin/env bash\n{loop}\n") == []


def test_reads_only_shell_scripts() -> None:
    assert _lines("until pg_isready; do sleep 1; done\n", "notes.md") == []
