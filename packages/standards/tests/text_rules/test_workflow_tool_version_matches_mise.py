from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_examples

from sarj_standards.libs.linting.text_rules.workflow_tool_version_matches_mise import WorkflowToolVersionMatchesMise
from sarj_standards.libs.repository.rule_examples import selected
from sarj_standards.libs.rules import RuleSelector


_MISE = '[tools]\nnode = "26.14.0"\nterraform = "1.17.2"\nuv = "0.13.12"\npython = "3.15.2"\ndeno = "latest"\n'
_STEPS = """jobs:
  apply:
    runs-on: ubuntu-latest
    steps:
      - uses: hashicorp/setup-terraform@dfe3c3f87815947d99a8997f908cb6525fc44e9e # v4.0.1
        with:
          terraform_version: {terraform}
          terraform_wrapper: false
      - uses: actions/setup-node@8fccf151e3ba8038c300f83b40c8fd1e94f9c5ce # v7.2.0
        with:
          node-version: {node}
          check-latest: true
      - uses: astral-sh/setup-uv@36300bab3f61b84e19f32b6bd26b7897f3c7e951 # v10.4.2
        with:
          version: '{uv}'
      - uses: actions/setup-python@v6
        with:
          python-version: '3.11'
"""


def _repository(tmp_path: Path, workflow: str, *, mise_name: str = ".mise.toml") -> Path:
    (tmp_path / ".git").mkdir()
    (tmp_path / mise_name).write_text(_MISE)
    path = tmp_path / ".github" / "workflows" / "apply.yml"
    path.parent.mkdir(parents=True)
    path.write_text(workflow)
    return path


def _lines(path: Path) -> list[str]:
    findings = WorkflowToolVersionMatchesMise().check(path, path.read_text(encoding="utf-8"))
    return [f"{finding.line}: {finding.message}" for finding in findings]


def test_documented_examples() -> None:
    rule = selected(RuleSelector.parse("text:workflow-tool-version-matches-mise"))
    verify_examples(rule.spec.examples, rule.analyze)


def test_reports_each_conflicting_setup_input(tmp_path: Path) -> None:
    path = _repository(tmp_path, _STEPS.format(terraform="1.17.0", node="24", uv="0.13.12"))

    assert _lines(path) == [
        "7: terraform 1.17.0 conflicts with terraform 1.17.2 pinned in .mise.toml.",
        "11: node 24 conflicts with node 26.14.0 pinned in .mise.toml.",
    ]


@pytest.mark.parametrize(("terraform", "node"), [("1.17.2", "26"), ("v1.17", "26.14.0")])
def test_accepts_versions_sharing_every_common_component(tmp_path: Path, terraform: str, node: str) -> None:
    path = _repository(tmp_path, _STEPS.format(terraform=terraform, node=node, uv="0.13"), mise_name="mise.toml")

    assert _lines(path) == []


@pytest.mark.parametrize("version", ["${{ matrix.terraform }}", "latest", "~1.16", ">=1.16"])
def test_abstains_on_non_literal_versions(tmp_path: Path, version: str) -> None:
    path = _repository(tmp_path, _STEPS.format(terraform=f"'{version}'", node="26", uv="0.13.12"))

    assert _lines(path) == []


def test_reads_composite_action_steps(tmp_path: Path) -> None:
    action = "runs:\n  using: composite\n  steps:\n    - uses: astral-sh/setup-uv@v7\n      with:\n        version: 0.11.22\n"
    path = _repository(tmp_path, "")
    path.write_text(action)

    assert _lines(path) == ["6: uv 0.11.22 conflicts with uv 0.13.12 pinned in .mise.toml."]


def test_skips_generated_workflows_and_repositories_without_mise(tmp_path: Path) -> None:
    conflicting = _STEPS.format(terraform="1.16.0", node="24", uv="0.13.12")
    generated = _repository(tmp_path, "# Managed by code-standards; regenerate it.\n" + conflicting)
    assert _lines(generated) == []

    (tmp_path / ".mise.toml").unlink()
    generated.write_text(conflicting)
    assert _lines(generated) == []


def test_abstains_on_malformed_sources(tmp_path: Path) -> None:
    path = _repository(tmp_path, "jobs: [\n  uses: x\n")
    assert _lines(path) == []

    (tmp_path / ".mise.toml").write_text("[tools\n")
    path.write_text(_STEPS.format(terraform="1.16.0", node="24", uv="0.13.12"))
    assert _lines(path) == []
