from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_examples

from sarj_standards.libs.linting.shell_ast import ShellSyntaxError
from sarj_standards.libs.linting.text_rules.subshell_masked_pipeline_failure import SubshellMaskedPipelineFailure
from sarj_standards.libs.repository.rule_examples import selected
from sarj_standards.libs.rules import RuleSelector


_SOURCE = """#!/usr/bin/env bash
set -euo pipefail
assemble_worker() {
  printf '%s\\n' 'worker:module'
  return 42
}
(
  set +o pipefail
  assemble_worker | tee worker.manifest
)
"""


@pytest.fixture
def rule() -> SubshellMaskedPipelineFailure:
    return SubshellMaskedPipelineFailure()


def test_documented_examples() -> None:
    selected_rule = selected(RuleSelector.parse("text:subshell-masked-pipeline-failure"))
    verify_examples(selected_rule.spec.examples, selected_rule.analyze)


@pytest.mark.parametrize("setup", ["set -euo pipefail", "set -o errexit\nset -o pipefail", "set -e"])
def test_pinpoints_pipeline_under_effective_errexit(setup: str, rule: SubshellMaskedPipelineFailure) -> None:
    source = _SOURCE.replace("set -euo pipefail", setup)
    path = Path("worker.sh")
    [finding] = rule.check(path, source)
    assert finding.path == path
    assert finding.line == 9 + setup.count("\n")
    assert "exit status 42" in finding.message


@pytest.mark.parametrize(
    ("before", "after"),
    [
        pytest.param("set +o pipefail", "set -o pipefail", id="scoped-pipefail"),
        pytest.param("set -euo pipefail", "set -euo pipefail\nset +e", id="errexit-disabled"),
        pytest.param("set -euo pipefail", 'set -euo pipefail\nset "$@"', id="unknown-options"),
        pytest.param("set -euo pipefail", "set -euo pipefail\n. ./build-env.sh", id="sourced-options"),
        pytest.param("#!/usr/bin/env bash", "# shellcheck shell=bash", id="library"),
        pytest.param("#!/usr/bin/env bash", "#!/bin/sh", id="posix"),
        pytest.param("\n(\n", "\nmanifest=$(\n", id="substitution"),
        pytest.param("tee worker.manifest", "head -n 1", id="early-exiting-consumer"),
        pytest.param("tee worker.manifest", "tee --help", id="tee-help"),
        pytest.param("\n(\n", "\ntee() { head -n 1; }\n(\n", id="shadowed-consumer"),
        pytest.param("\n(\n", "\nassemble_worker() { printf '%s\\n' ready; }\n(\n", id="rebound-producer"),
        pytest.param("return 42", "return 0", id="successful-producer"),
        pytest.param("tee worker.manifest", "tee worker.manifest || exit 2", id="conditional-pipeline"),
        pytest.param(
            "tee worker.manifest",
            'tee worker.manifest\n  status="${PIPESTATUS[0]}"\n  exit "$status"',
            id="local-status-check",
        ),
    ],
)
def test_abstains_when_exit_handling_or_binding_can_differ(
    before: str, after: str, rule: SubshellMaskedPipelineFailure
) -> None:
    assert rule.check(Path("worker.sh"), _SOURCE.replace(before, after)) == []


def test_malformed_candidate_preserves_native_parser_error(rule: SubshellMaskedPipelineFailure) -> None:
    with pytest.raises(ShellSyntaxError):
        rule.check(Path("worker.sh"), _SOURCE.removesuffix(")\n"))
