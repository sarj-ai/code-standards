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


def test_skips_workflows_from_the_standards_generator(tmp_path: Path) -> None:
    conflicting = _STEPS.format(terraform="1.16.0", node="24", uv="0.13.12")
    path = _repository(tmp_path, f"# Managed by code-standards; regenerate it.\n{conflicting}")

    assert _lines(path) == []


def test_reads_a_workflow_the_repository_patches_itself(tmp_path: Path) -> None:
    conflicting = _STEPS.format(terraform="1.17.2", node="24", uv="0.13.12")
    path = _repository(tmp_path, f"# Managed by sarj-standards; regenerate with `make standards-sync`.\n{conflicting}")

    assert _lines(path) == ["12: node 24 conflicts with node 26.14.0 pinned in .mise.toml."]


def test_abstains_without_a_mise_file(tmp_path: Path) -> None:
    path = _repository(tmp_path, _STEPS.format(terraform="1.16.0", node="24", uv="0.13.12"))
    (tmp_path / ".mise.toml").unlink()

    assert _lines(path) == []


def test_abstains_on_malformed_sources(tmp_path: Path) -> None:
    path = _repository(tmp_path, "jobs: [\n  uses: x\n")
    assert _lines(path) == []

    (tmp_path / ".mise.toml").write_text("[tools\n")
    path.write_text(_STEPS.format(terraform="1.16.0", node="24", uv="0.13.12"))
    assert _lines(path) == []


_WEB_JOB = """jobs:
  web:
    runs-on: ubuntu-latest
    defaults:
      run:
        working-directory: {directory}
    steps:
      - uses: actions/setup-node@v7
        with:
          node-version: {node}
"""
_ROOT_CONFLICT = "10: node 24.3.0 conflicts with node 26.14.0 pinned in .mise.toml."


@pytest.mark.parametrize(
    ("directory", "node", "expected"),
    [
        ("apps/web", "24.3.0", []),
        ("./apps/web/", "24.3.0", []),
        ("apps/web/src", "24.3.0", []),
        ("apps/web", "26.14.0", ["10: node 26.14.0 conflicts with node 24.3.0 pinned in apps/web/mise.toml."]),
        ("apps/api", "24.3.0", [_ROOT_CONFLICT]),
        ("apps", "24.3.0", [_ROOT_CONFLICT]),
        ("${{ inputs.directory }}", "24.3.0", [_ROOT_CONFLICT]),
        ("/apps/web", "24.3.0", [_ROOT_CONFLICT]),
        ("../apps/web", "24.3.0", [_ROOT_CONFLICT]),
        ("apps/broken", "24.3.0", [_ROOT_CONFLICT]),
    ],
)
def test_compares_with_the_nearest_pin_of_the_job_directory(
    tmp_path: Path, directory: str, node: str, expected: list[str]
) -> None:
    path = _repository(tmp_path, _WEB_JOB.format(directory=directory, node=node))
    for name, tools in (("web", 'node = "24.3.0"'), ("api", 'helm = "4.3.3"'), ("broken", "node =")):
        (tmp_path / "apps" / name).mkdir(parents=True)
        (tmp_path / "apps" / name / "mise.toml").write_text(f"[tools]\n{tools}\n")

    assert _lines(path) == expected


def test_abstains_when_the_job_directory_leaves_the_tool_unpinned(tmp_path: Path) -> None:
    path = _repository(tmp_path, _WEB_JOB.format(directory="web", node="24.3.0"))
    (tmp_path / "web").mkdir()
    (tmp_path / "web" / "mise.toml").write_text('[tools]\nnode = "lts"\n')

    assert _lines(path) == []


@pytest.mark.parametrize(
    ("job_defaults", "expected"),
    [
        ("", []),
        (
            "    defaults:\n      run:\n        working-directory: ${{ matrix.app }}\n",
            ["13: node 24.3.0 conflicts with node 26.14.0 pinned in .mise.toml."],
        ),
    ],
)
def test_a_job_directory_replaces_the_workflow_directory(
    tmp_path: Path, job_defaults: str, expected: list[str]
) -> None:
    steps = "    steps:\n      - uses: actions/setup-node@v7\n        with:\n          node-version: 24.3.0\n"
    workflow = f"defaults:\n  run:\n    working-directory: web\njobs:\n  web:\n    runs-on: ubuntu-latest\n{job_defaults}{steps}"
    path = _repository(tmp_path, workflow)
    (tmp_path / "web").mkdir()
    (tmp_path / "web" / "mise.toml").write_text('[tools]\nnode = "24.3.0"\n')

    assert _lines(path) == expected


def test_the_hidden_mise_file_wins_over_the_one_beside_it(tmp_path: Path) -> None:
    path = _repository(tmp_path, _STEPS.format(terraform="1.17.0", node="26.14.0", uv="0.13.12"))
    (tmp_path / "mise.toml").write_text('[tools]\nnode = "24.3.0"\n')

    assert _lines(path) == ["7: terraform 1.17.0 conflicts with terraform 1.17.2 pinned in .mise.toml."]
