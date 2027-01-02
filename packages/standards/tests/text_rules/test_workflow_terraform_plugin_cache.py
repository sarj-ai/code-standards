from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_examples

from sarj_standards.libs.linting.text_rules.workflow_terraform_plugin_cache import WorkflowTerraformPluginCache
from sarj_standards.libs.repository.rule_examples import selected
from sarj_standards.libs.rules import RuleSelector


_WORKFLOW = Path(".github/workflows/iac.yml")
_ACTION = Path(".github/actions/validate/action.yml")
_RULE = WorkflowTerraformPluginCache()


def test_documented_examples_verify() -> None:
    rule = selected(RuleSelector.parse("text:workflow-terraform-plugin-cache"))
    verify_examples(rule.spec.examples, rule.analyze)


def test_reports_two_uncached_terraform_init_steps() -> None:
    source = (
        "on: push\n"
        "jobs:\n"
        "  iac:\n"
        "    runs-on: ubuntu-24.04\n"
        "    steps:\n"
        "      - run: terraform -chdir=iac/a init -backend=false\n"
        "      - run: terraform -chdir=iac/b init -backend=false\n"
    )
    [finding] = _RULE.check(_WORKFLOW, source)
    assert finding.code == "SARJ359"
    assert finding.line == 6


def test_reports_two_uncached_inits_in_one_step() -> None:
    source = (
        "on: push\n"
        "jobs:\n"
        "  iac:\n"
        "    runs-on: ubuntu-24.04\n"
        "    steps:\n"
        "      - run: |\n"
        "          terraform -chdir=a init -backend=false\n"
        "          tofu -chdir=b init -backend=false\n"
    )
    [finding] = _RULE.check(_WORKFLOW, source)
    assert finding.line == 6


def test_reports_terraform_init_inside_shell_loop() -> None:
    source = (
        "on: push\n"
        "jobs:\n"
        "  iac:\n"
        "    runs-on: ubuntu-24.04\n"
        "    steps:\n"
        "      - run: |\n"
        "          for dir in iac/*; do\n"
        '            terraform -chdir="$dir" init -backend=false\n'
        "          done\n"
    )
    [finding] = _RULE.check(_WORKFLOW, source)
    assert finding.line == 6


def test_reports_terraform_init_via_xargs_and_find_execdir() -> None:
    xargs_source = (
        "on: push\n"
        "jobs:\n"
        "  iac:\n"
        "    runs-on: ubuntu-24.04\n"
        "    steps:\n"
        "      - run: printf 'a\\nb\\n' | xargs -I{} terraform -chdir={} init -backend=false\n"
    )
    assert len(_RULE.check(_WORKFLOW, xargs_source)) == 1

    find_source = (
        "on: push\n"
        "jobs:\n"
        "  iac:\n"
        "    runs-on: ubuntu-24.04\n"
        "    steps:\n"
        "      - run: find iac -name main.tf -execdir terraform init -backend=false \\;\n"
    )
    assert len(_RULE.check(_WORKFLOW, find_source)) == 1

    unrelated_find = (
        "on: push\n"
        "jobs:\n"
        "  iac:\n"
        "    runs-on: ubuntu-24.04\n"
        "    steps:\n"
        "      - run: find . -name '*.tmp' -exec rm {} \\; && terraform init -backend=false\n"
    )
    assert _RULE.check(_WORKFLOW, unrelated_find) == []


def test_reports_composite_action_with_repeated_inits() -> None:
    source = (
        "name: Validate stacks\n"
        "runs:\n"
        "  using: composite\n"
        "  steps:\n"
        "    - shell: bash\n"
        "      run: terraform -chdir=a init -backend=false\n"
        "    - shell: bash\n"
        "      run: terraform -chdir=b init -backend=false\n"
    )
    [finding] = _RULE.check(_ACTION, source)
    assert finding.line == 6


def test_allows_single_terraform_init_in_job() -> None:
    source = (
        "on: push\njobs:\n  iac:\n    runs-on: ubuntu-24.04\n    steps:\n      - run: terraform init -backend=false\n"
    )
    assert _RULE.check(_WORKFLOW, source) == []


def test_allows_workflow_and_expression_tf_plugin_cache_dir() -> None:
    source = (
        "on: push\n"
        "env:\n"
        "  TF_PLUGIN_CACHE_DIR: ${{ runner.temp }}/tf-cache\n"
        "jobs:\n"
        "  iac:\n"
        "    runs-on: ubuntu-24.04\n"
        "    steps:\n"
        "      - run: terraform -chdir=a init -backend=false\n"
        "      - run: terraform -chdir=b init -backend=false\n"
    )
    assert _RULE.check(_WORKFLOW, source) == []


def test_allows_job_level_tf_cli_config_file() -> None:
    source = (
        "on: push\n"
        "jobs:\n"
        "  iac:\n"
        "    runs-on: ubuntu-24.04\n"
        "    env:\n"
        "      TF_CLI_CONFIG_FILE: /tmp/terraform.rc\n"
        "    steps:\n"
        "      - run: terraform -chdir=a init -backend=false\n"
        "      - run: terraform -chdir=b init -backend=false\n"
    )
    assert _RULE.check(_WORKFLOW, source) == []


def test_allows_github_env_export_before_inits_but_flags_same_step_inits() -> None:
    across_steps = (
        "on: push\n"
        "jobs:\n"
        "  iac:\n"
        "    runs-on: ubuntu-24.04\n"
        "    steps:\n"
        "      - run: |\n"
        '          mkdir -p "$RUNNER_TEMP/tf-cache"\n'
        '          echo "TF_PLUGIN_CACHE_DIR=$RUNNER_TEMP/tf-cache" >> "$GITHUB_ENV"\n'
        "      - run: terraform -chdir=a init -backend=false\n"
        "      - run: terraform -chdir=b init -backend=false\n"
    )
    assert _RULE.check(_WORKFLOW, across_steps) == []

    same_step = (
        "on: push\n"
        "jobs:\n"
        "  iac:\n"
        "    runs-on: ubuntu-24.04\n"
        "    steps:\n"
        "      - run: |\n"
        '          echo "TF_PLUGIN_CACHE_DIR=$RUNNER_TEMP/tf-cache" >> "$GITHUB_ENV"\n'
        "          terraform -chdir=a init -backend=false\n"
        "          terraform -chdir=b init -backend=false\n"
    )
    assert len(_RULE.check(_WORKFLOW, same_step)) == 1


def test_allows_github_env_heredoc_and_rc_heredocs() -> None:
    gh_env = (
        "on: push\n"
        "jobs:\n"
        "  iac:\n"
        "    runs-on: ubuntu-24.04\n"
        "    steps:\n"
        "      - run: |\n"
        '          cat <<EOF >> "$GITHUB_ENV"\n'
        "          TF_PLUGIN_CACHE_DIR=/tmp/tf-cache\n"
        "          EOF\n"
        "      - run: terraform -chdir=a init -backend=false\n"
        "      - run: terraform -chdir=b init -backend=false\n"
    )
    assert _RULE.check(_WORKFLOW, gh_env) == []

    tofurc = (
        "on: push\n"
        "jobs:\n"
        "  iac:\n"
        "    runs-on: ubuntu-24.04\n"
        "    steps:\n"
        "      - run: |\n"
        "          cat <<'EOF' > ~/.tofurc\n"
        '          plugin_cache_dir = "/tmp/tf-cache"\n'
        "          EOF\n"
        "      - run: tofu -chdir=a init -backend=false\n"
        "      - run: tofu -chdir=b init -backend=false\n"
    )
    assert _RULE.check(_WORKFLOW, tofurc) == []


def test_allows_step_level_env_inline_prefix_and_same_line_export() -> None:
    source = (
        "on: push\n"
        "jobs:\n"
        "  iac:\n"
        "    runs-on: ubuntu-24.04\n"
        "    steps:\n"
        "      - env:\n"
        "          TF_PLUGIN_CACHE_DIR: /tmp/tf-cache\n"
        "        run: terraform -chdir=a init -backend=false\n"
        "      - run: TF_PLUGIN_CACHE_DIR=/tmp/tf-cache terraform -chdir=b init -backend=false\n"
        '      - run: export TF_PLUGIN_CACHE_DIR="$RUNNER_TEMP/tf-cache" && terraform -chdir=c init && terraform -chdir=d init\n'
    )
    assert _RULE.check(_WORKFLOW, source) == []


def test_allows_export_inside_single_step_before_loop() -> None:
    source = (
        "on: push\n"
        "jobs:\n"
        "  iac:\n"
        "    runs-on: ubuntu-24.04\n"
        "    steps:\n"
        "      - run: |\n"
        '          export TF_PLUGIN_CACHE_DIR="$RUNNER_TEMP/tf-cache"\n'
        "          for dir in iac/*; do\n"
        '            terraform -chdir="$dir" init -backend=false\n'
        "          done\n"
    )
    assert _RULE.check(_WORKFLOW, source) == []


def test_allows_powershell_env_before_inits() -> None:
    source = (
        "on: push\n"
        "jobs:\n"
        "  iac:\n"
        "    runs-on: windows-2025\n"
        "    steps:\n"
        "      - run: |\n"
        '          $env:TF_PLUGIN_CACHE_DIR = "$env:RUNNER_TEMP\\tf-cache"\n'
        "          terraform.exe -chdir=a init -backend=false\n"
        "          terraform.exe -chdir=b init -backend=false\n"
    )
    assert _RULE.check(_WORKFLOW, source) == []


@pytest.mark.parametrize("raw_val", ['""', "null", "~"])
def test_reports_empty_and_null_env_values_and_late_github_env(raw_val: str) -> None:
    source = (
        "on: push\n"
        "jobs:\n"
        "  iac:\n"
        "    runs-on: ubuntu-24.04\n"
        "    env:\n"
        f"      TF_PLUGIN_CACHE_DIR: {raw_val}\n"
        "    steps:\n"
        "      - run: terraform -chdir=a init -backend=false\n"
        "      - run: terraform -chdir=b init -backend=false\n"
        '      - run: echo "TF_PLUGIN_CACHE_DIR=/tmp/tf-cache" >> "$GITHUB_ENV"\n'
    )
    [finding] = _RULE.check(_WORKFLOW, source)
    assert finding.line == 8


def test_handles_dashed_heredoc_and_inline_comments_and_quotes() -> None:
    dashed_heredoc = (
        "on: push\n"
        "jobs:\n"
        "  iac:\n"
        "    runs-on: ubuntu-24.04\n"
        "    steps:\n"
        "      - run: |\n"
        "          cat <<'END-DOC'\n"
        "          note\n"
        "          END-DOC\n"
        "          terraform -chdir=a init -backend=false # see -help\n"
        "          terraform -chdir=b init -backend=false\n"
    )
    assert len(_RULE.check(_WORKFLOW, dashed_heredoc)) == 1

    quoted_and_comments = (
        "on: push\n"
        "jobs:\n"
        "  iac:\n"
        "    runs-on: ubuntu-24.04\n"
        "    steps:\n"
        "      - run: |\n"
        '          echo "cd a && terraform init"\n'
        '          echo "do terraform init"\n'
        '          echo "ok" # ; terraform init\n'
        "          terraform init -help\n"
        "          terraform initialize\n"
        "          terraform -chdir=c init -backend=false\n"
    )
    assert _RULE.check(_WORKFLOW, quoted_and_comments) == []


def test_handles_line_continuations_and_conditional_prefixes() -> None:
    source = (
        "on: push\n"
        "jobs:\n"
        "  iac:\n"
        "    runs-on: ubuntu-24.04\n"
        "    steps:\n"
        "      - run: |\n"
        "          if terraform \\\n"
        "            -chdir=a \\\n"
        "            init -backend=false; then echo ok; fi\n"
        "          terraform -chdir=b init -backend=false\n"
    )
    assert len(_RULE.check(_WORKFLOW, source)) == 1


def test_skips_non_workflow_files_and_malformed_yaml() -> None:
    assert _RULE.check(Path("scripts/ci.yml"), "terraform init\nterraform init\n") == []
    assert _RULE.check(_WORKFLOW, "jobs: [\nterraform init\nterraform init\n") == []


def test_reports_each_offending_job_separately() -> None:
    source = (
        "on: push\n"
        "jobs:\n"
        "  cached:\n"
        "    runs-on: ubuntu-24.04\n"
        "    env:\n"
        "      TF_PLUGIN_CACHE_DIR: /tmp/tf-cache\n"
        "    steps:\n"
        "      - run: terraform -chdir=a init -backend=false\n"
        "      - run: terraform -chdir=b init -backend=false\n"
        "  uncached:\n"
        "    runs-on: ubuntu-24.04\n"
        "    steps:\n"
        "      - run: terraform -chdir=a init -backend=false\n"
        "      - run: terraform -chdir=b init -backend=false\n"
    )
    [finding] = _RULE.check(_WORKFLOW, source)
    assert finding.line == 13


def test_allows_single_retry_loop_but_reports_nested_environment_loop() -> None:
    single_retry = (
        "on: push\n"
        "jobs:\n"
        "  iac:\n"
        "    runs-on: ubuntu-24.04\n"
        "    steps:\n"
        "      - run: |\n"
        "          for attempt in 1 2 3; do\n"
        "            terraform init -backend=false && break\n"
        "            sleep 5\n"
        "          done\n"
    )
    assert _RULE.check(_WORKFLOW, single_retry) == []

    nested_retry = (
        "on: push\n"
        "jobs:\n"
        "  iac:\n"
        "    runs-on: ubuntu-24.04\n"
        "    steps:\n"
        "      - run: |\n"
        "          for stack in dev prod; do\n"
        "            for attempt in 1 2 3; do\n"
        '              terraform -chdir="iac/$stack" init -backend=false && break\n'
        "              sleep 5\n"
        "            done\n"
        "          done\n"
    )
    [finding] = _RULE.check(_WORKFLOW, nested_retry)
    assert finding.line == 6
