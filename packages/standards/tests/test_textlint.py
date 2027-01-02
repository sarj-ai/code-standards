from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from sarj_rule_contracts import RuleId

from sarj_standards.libs.linting import runner as linting_runner, textlint
from sarj_standards.libs.linting.devops_programs import execution_blocks
from sarj_standards.libs.linting.shell_ast import ShellSyntaxError
from sarj_standards.libs.rules.contracts import (
    DefaultLevel,
    EvaluationCase,
    ExpectedOutcome,
    Language,
    RuleExample,
    relative_path,
)


if TYPE_CHECKING:
    from sarj_standards.libs.linting.devops_programs import ExecutionBlock


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


@dataclass(slots=True)
class _CallbackState:
    manifest_reads: int = 0


@pytest.mark.parametrize(
    ("name", "caveat"),
    [
        ("large-shell-program", "physical lines"),
        ("no-wildcard-secret-read-permission", "cloud IAM permissions are not audited"),
    ],
)
def test_advisory_metadata_describes_its_evidence_boundary(name: str, caveat: str) -> None:
    assert caveat in " ".join(textlint.REGISTRY[name].limitations)


SHELL_IAC_EVALUATION_CASES = (
    EvaluationCase(
        "literal-heredoc-is-data",
        Language.CONFIG,
        "cat <<'DOC'\ngrep resource main.tf\nDOC\n",
        ExpectedOutcome.NO_MATCH,
        relative_path("tests/policy.test.sh"),
    ),
    EvaluationCase(
        "longer-variable-is-not-tainted",
        Language.CONFIG,
        'source=$(cat main.tf)\ntest "$source_metadata" = ok\n',
        ExpectedOutcome.NO_MATCH,
        relative_path("tests/policy.test.sh"),
    ),
    EvaluationCase(
        "grep-pattern-looks-like-terraform-path",
        Language.CONFIG,
        "grep -q main.tf audit.log\n",
        ExpectedOutcome.NO_MATCH,
        relative_path("tests/policy.test.sh"),
    ),
    EvaluationCase(
        "rg-pattern-looks-like-terraform-path",
        Language.CONFIG,
        "rg main.tf audit.log\n",
        ExpectedOutcome.NO_MATCH,
        relative_path("tests/policy.test.sh"),
    ),
    EvaluationCase(
        "sed-expression-looks-like-terraform-path",
        Language.CONFIG,
        "sed -e main.tf audit.log\n",
        ExpectedOutcome.NO_MATCH,
        relative_path("tests/policy.test.sh"),
    ),
    EvaluationCase(
        "awk-program-looks-like-terraform-path",
        Language.CONFIG,
        "awk main.tf audit.log\n",
        ExpectedOutcome.NO_MATCH,
        relative_path("tests/policy.test.sh"),
    ),
    EvaluationCase(
        "pipeline-prints-terraform-filename",
        Language.CONFIG,
        "printf main.tf | grep -q main\n",
        ExpectedOutcome.NO_MATCH,
        relative_path("tests/policy.test.sh"),
    ),
    EvaluationCase(
        "terraform-path-variable-input",
        Language.CONFIG,
        'source_path=iac/main.tf\ngrep -q resource "$source_path"\n',
        ExpectedOutcome.MATCH,
        relative_path("tests/policy.test.sh"),
    ),
    EvaluationCase(
        "continued-terraform-input",
        Language.CONFIG,
        "grep -q resource \\\n  iac/main.tf\n",
        ExpectedOutcome.MATCH,
        relative_path("tests/policy.test.sh"),
    ),
    EvaluationCase(
        "terraform-path-variable-content-flow",
        Language.CONFIG,
        'source_path=iac/main.tf\nsource_text="$(cat "$source_path")"\n[[ "$source_text" == *resource* ]]\n',
        ExpectedOutcome.MATCH,
        relative_path("tests/policy.test.sh"),
    ),
    EvaluationCase(
        "direct-command-substitution-in-double-bracket",
        Language.CONFIG,
        "[[ $(cat iac/main.tf) == *resource* ]]\n",
        ExpectedOutcome.MATCH,
        relative_path("tests/policy.test.sh"),
    ),
    EvaluationCase(
        "direct-command-substitution-in-test",
        Language.CONFIG,
        'test -n "$(cat iac/main.tf)"\n',
        ExpectedOutcome.MATCH,
        relative_path("tests/policy.test.sh"),
    ),
    EvaluationCase(
        "unrelated-command-substitution-with-iac-looking-pattern",
        Language.CONFIG,
        "[[ $(cat audit.log) == *main.tf* ]]\n",
        ExpectedOutcome.NO_MATCH,
        relative_path("tests/policy.test.sh"),
    ),
    EvaluationCase(
        "structured-plan-command-substitution",
        Language.CONFIG,
        'test -n "$(terraform show -json plan.out)"\n',
        ExpectedOutcome.NO_MATCH,
        relative_path("tests/policy.test.sh"),
    ),
)

MARKDOWN_HIDDEN_COMMENT_CASES = (
    EvaluationCase(
        "hidden-heading-block",
        Language.MARKDOWN,
        "<!--\n## Legacy setup\nUse the retired command.\n-->\n",
        ExpectedOutcome.MATCH,
        relative_path("README.md"),
    ),
    EvaluationCase(
        "hidden-heading-single-line",
        Language.MARKDOWN,
        "<!-- ## Legacy setup -->\n",
        ExpectedOutcome.MATCH,
        relative_path("README.md"),
    ),
    EvaluationCase(
        "ordinary-hidden-template-instruction",
        Language.MARKDOWN,
        "<!-- Explain why this change is needed. -->\n",
        ExpectedOutcome.NO_MATCH,
        relative_path(".github/pull_request_template.md"),
    ),
    EvaluationCase(
        "heading-example-in-fence",
        Language.MARKDOWN,
        "```markdown\n<!-- ## Legacy setup -->\n```\n",
        ExpectedOutcome.NO_MATCH,
        relative_path("README.md"),
    ),
    EvaluationCase(
        "heading-example-in-indented-code",
        Language.MARKDOWN,
        "    <!-- ## Legacy setup -->\n",
        ExpectedOutcome.NO_MATCH,
        relative_path("README.md"),
    ),
    EvaluationCase(
        "unclosed-html-comment",
        Language.MARKDOWN,
        "<!--\n## Legacy setup\n",
        ExpectedOutcome.NO_MATCH,
        relative_path("README.md"),
    ),
    EvaluationCase(
        "protected-external-constraint",
        Language.MARKDOWN,
        "<!--\n## Compatibility workaround\nRequired by https://vendor.example/spec.\n-->\n",
        ExpectedOutcome.NO_MATCH,
        relative_path("README.md"),
    ),
    EvaluationCase(
        "markdownlint-directive",
        Language.MARKDOWN,
        "<!-- markdownlint-disable MD025\n# Generated title\n-->\n",
        ExpectedOutcome.NO_MATCH,
        relative_path("README.md"),
    ),
)

EXACT_CONFIG_RESTATEMENT_CASES = (
    EvaluationCase(
        "toml-exact-restatement",
        Language.CONFIG,
        "# Retry count is 3\nretry_count = 3\n",
        ExpectedOutcome.MATCH,
        relative_path("config.toml"),
    ),
    EvaluationCase(
        "yaml-exact-restatement",
        Language.CONFIG,
        "# Deploy environment equals production\ndeploy-environment: production\n",
        ExpectedOutcome.MATCH,
        relative_path("config.yaml"),
    ),
    EvaluationCase(
        "quoted-scalar-restatement",
        Language.CONFIG,
        '# Environment is production\nenvironment = "production"\n',
        ExpectedOutcome.MATCH,
        relative_path("config.toml"),
    ),
    EvaluationCase(
        "rationale-adds-information",
        Language.CONFIG,
        "# Keep three retries because the upstream API is eventually consistent.\nretry_count = 3\n",
        ExpectedOutcome.NO_MATCH,
        relative_path("config.toml"),
    ),
    EvaluationCase(
        "value-does-not-match",
        Language.CONFIG,
        "# Retry count is 5\nretry_count = 3\n",
        ExpectedOutcome.NO_MATCH,
        relative_path("config.toml"),
    ),
    EvaluationCase(
        "comment-has-extra-fact",
        Language.CONFIG,
        "# Retry count is 3 for transient failures\nretry_count = 3\n",
        ExpectedOutcome.NO_MATCH,
        relative_path("config.toml"),
    ),
    EvaluationCase(
        "blank-line-breaks-attachment",
        Language.CONFIG,
        "# Retry count is 3\n\nretry_count = 3\n",
        ExpectedOutcome.NO_MATCH,
        relative_path("config.toml"),
    ),
    EvaluationCase(
        "collection-value-is-out-of-scope",
        Language.CONFIG,
        "# Ports are 80 443\nports: [80, 443]\n",
        ExpectedOutcome.NO_MATCH,
        relative_path("config.yaml"),
    ),
    EvaluationCase(
        "yaml-block-scalar-is-out-of-scope",
        Language.CONFIG,
        "# Script is echo ready\nscript: |\n  echo ready\n",
        ExpectedOutcome.NO_MATCH,
        relative_path("config.yaml"),
    ),
    EvaluationCase(
        "case-sensitive-value-differs",
        Language.CONFIG,
        '# Storage class is STANDARD\nstorage_class = "standard"\n',
        ExpectedOutcome.NO_MATCH,
        relative_path("config.toml"),
    ),
    EvaluationCase(
        "internal-string-whitespace-differs",
        Language.CONFIG,
        '# Banner is hello world\nbanner = "hello  world"\n',
        ExpectedOutcome.NO_MATCH,
        relative_path("config.toml"),
    ),
    EvaluationCase(
        "toml-basic-multiline-string-payload",
        Language.CONFIG,
        'template = """\n# Retry count is 3\nretry_count = 3\n"""\n',
        ExpectedOutcome.NO_MATCH,
        relative_path("config.toml"),
    ),
    EvaluationCase(
        "toml-literal-multiline-string-payload",
        Language.CONFIG,
        "template = '''\n# Retry count is 3\nretry_count = 3\n'''\n",
        ExpectedOutcome.NO_MATCH,
        relative_path("config.toml"),
    ),
    EvaluationCase(
        "malformed-toml-document",
        Language.CONFIG,
        "# Retry count is 3\nretry_count = 3\nbroken = [\n",
        ExpectedOutcome.NO_MATCH,
        relative_path("config.toml"),
    ),
    EvaluationCase(
        "malformed-yaml-document",
        Language.CONFIG,
        "# Retry count is 3\nretry_count: 3\nbroken: [\n",
        ExpectedOutcome.NO_MATCH,
        relative_path("config.yaml"),
    ),
)

COMMAND_ARGUMENT_CASES = (
    EvaluationCase(
        "query-keyword-in-script-name-is-not-sql",
        Language.MARKDOWN,
        '```bash\nscripts/update.sh "$ARGUMENTS"\n```\n',
        ExpectedOutcome.NO_MATCH,
        relative_path(".claude/commands/update.md"),
    ),
    EvaluationCase(
        "comment-heredoc-does-not-hide-following-command",
        Language.MARKDOWN,
        "```bash\n# Example: cat <<'DOC'\nscripts/run.sh $ARGUMENTS\n```\n",
        ExpectedOutcome.MATCH,
        relative_path(".claude/commands/run.md"),
    ),
    EvaluationCase(
        "unquoted-heredoc-still-expands-arguments",
        Language.MARKDOWN,
        "```bash\ncat <<DOC\n$ARGUMENTS\nDOC\n```\n",
        ExpectedOutcome.MATCH,
        relative_path(".claude/commands/run.md"),
    ),
    EvaluationCase(
        "quoted-argument-before-semicolon",
        Language.MARKDOWN,
        '```bash\nscripts/run.sh "$ARGUMENTS";\n```\n',
        ExpectedOutcome.NO_MATCH,
        relative_path(".claude/commands/run.md"),
    ),
    EvaluationCase(
        "shell-comment-is-not-interpolation",
        Language.MARKDOWN,
        "```bash\n# Pass $ARGUMENTS to the wrapper.\n```\n",
        ExpectedOutcome.NO_MATCH,
        relative_path(".claude/commands/run.md"),
    ),
    EvaluationCase(
        "quoted-heredoc-is-not-interpolation",
        Language.MARKDOWN,
        "```bash\ncat <<'DOC'\n$ARGUMENTS\nDOC\n```\n",
        ExpectedOutcome.NO_MATCH,
        relative_path(".claude/commands/run.md"),
    ),
    EvaluationCase(
        "unquoted-shell-argument",
        Language.MARKDOWN,
        "```bash\nscripts/config-diff.sh $ARGUMENTS\n```\n",
        ExpectedOutcome.MATCH,
        relative_path(".claude/commands/config-diff.md"),
    ),
    EvaluationCase(
        "sql-query-interpolation",
        Language.MARKDOWN,
        "```sql\nSELECT id FROM account WHERE id = '$ARGUMENTS';\n```\n",
        ExpectedOutcome.MATCH,
        relative_path(".claude/commands/account.md"),
    ),
    EvaluationCase(
        "sql-inside-wrapper-string",
        Language.MARKDOWN,
        "```bash\nscripts/db.sh \"SELECT id FROM account WHERE id = '$ARGUMENTS';\"\n```\n",
        ExpectedOutcome.MATCH,
        relative_path(".claude/commands/account.md"),
    ),
    EvaluationCase(
        "log-query-interpolation",
        Language.MARKDOWN,
        '```logql\n{job="worker"} |= "$ARGUMENTS"\n```\n',
        ExpectedOutcome.MATCH,
        relative_path(".claude/commands/trace.md"),
    ),
    EvaluationCase(
        "quoted-wrapper-argument",
        Language.MARKDOWN,
        '```bash\nscripts/logs.sh "$ARGUMENTS" 1000\n```\n',
        ExpectedOutcome.NO_MATCH,
        relative_path(".claude/commands/logs.md"),
    ),
    EvaluationCase(
        "argument-in-prose",
        Language.MARKDOWN,
        "Run this command for **$ARGUMENTS**.\n",
        ExpectedOutcome.NO_MATCH,
        relative_path(".claude/commands/help.md"),
    ),
    EvaluationCase(
        "non-command-document",
        Language.MARKDOWN,
        "```bash\nscripts/config-diff.sh $ARGUMENTS\n```\n",
        ExpectedOutcome.NO_MATCH,
        relative_path("docs/command-authoring.md"),
    ),
)

SECRET_PERMISSION_CASES = (
    EvaluationCase(
        "gcloud-wildcard-secret-read",
        Language.CONFIG,
        '{"permissions":{"allow":["Bash(gcloud secrets versions access:*)"]}}\n',
        ExpectedOutcome.MATCH,
        relative_path(".claude/settings.json"),
    ),
    EvaluationCase(
        "aws-wildcard-secret-read",
        Language.CONFIG,
        '{"permissions":{"allow":["Bash(aws secretsmanager get-secret-value:*)"]}}\n',
        ExpectedOutcome.MATCH,
        relative_path(".claude/settings.local.json"),
    ),
    EvaluationCase(
        "project-secret-wrapper",
        Language.CONFIG,
        '{"permissions":{"allow":["Bash(make pull-development-secrets)"]}}\n',
        ExpectedOutcome.NO_MATCH,
        relative_path(".claude/settings.json"),
    ),
    EvaluationCase(
        "unrelated-gcloud-read",
        Language.CONFIG,
        '{"permissions":{"allow":["Bash(gcloud logging read:*)"]}}\n',
        ExpectedOutcome.NO_MATCH,
        relative_path(".claude/settings.json"),
    ),
    EvaluationCase(
        "non-claude-json",
        Language.CONFIG,
        '{"permissions":{"allow":["Bash(gcloud secrets versions access:*)"]}}\n',
        ExpectedOutcome.NO_MATCH,
        relative_path("config/settings.json"),
    ),
    EvaluationCase(
        "invalid-settings-json",
        Language.CONFIG,
        "{not json}\n",
        ExpectedOutcome.NO_MATCH,
        relative_path(".claude/settings.json"),
    ),
)

WORKFLOW_EMBEDDED_PROGRAM_CASES = (
    EvaluationCase(
        "shell-single-arm-if-guard",
        Language.CONFIG,
        "jobs:\n  test:\n    steps:\n      - run: |\n          if make probe; then\n            make test\n          fi\n",
        ExpectedOutcome.MATCH,
        relative_path(".github/workflows/ci.yml"),
    ),
    EvaluationCase(
        "shell-single-if-else-gate",
        Language.CONFIG,
        "jobs:\n  test:\n    steps:\n      - run: |\n          if make probe; then\n            make test\n          else\n            make test-fallback\n          fi\n",
        ExpectedOutcome.MATCH,
        relative_path(".github/workflows/ci.yml"),
    ),
    EvaluationCase(
        "shell-if-elif-program",
        Language.CONFIG,
        "jobs:\n  test:\n    steps:\n      - run: |\n          if make probe; then\n            make test\n          elif make fallback-probe; then\n            make test-fallback\n          fi\n",
        ExpectedOutcome.MATCH,
        relative_path(".github/workflows/ci.yml"),
    ),
    EvaluationCase(
        "shell-repeated-if-program",
        Language.CONFIG,
        "jobs:\n  test:\n    steps:\n      - run: |\n          if make probe-api; then make test-api; fi\n          if make probe-worker; then make test-worker; fi\n",
        ExpectedOutcome.MATCH,
        relative_path(".github/workflows/ci.yml"),
    ),
    EvaluationCase(
        "shell-nested-if-program",
        Language.CONFIG,
        "jobs:\n  test:\n    steps:\n      - run: |\n          if make probe; then\n            if make nested-probe; then make test; fi\n          fi\n",
        ExpectedOutcome.MATCH,
        relative_path(".github/workflows/ci.yml"),
    ),
    EvaluationCase(
        "shell-loop-program",
        Language.CONFIG,
        "jobs:\n  test:\n    steps:\n      - run: |\n          for item in api worker; do\n            make test-package PACKAGE=$item\n          done\n",
        ExpectedOutcome.MATCH,
        relative_path(".github/workflows/ci.yml"),
    ),
    EvaluationCase(
        "shell-case-program",
        Language.CONFIG,
        "jobs:\n  test:\n    steps:\n      - run: |\n          case $MODE in\n            fast) make test-fast ;;\n          esac\n",
        ExpectedOutcome.MATCH,
        relative_path(".github/workflows/ci.yml"),
    ),
    EvaluationCase(
        "shell-function-program",
        Language.CONFIG,
        "jobs:\n  test:\n    steps:\n      - run: |\n          retry() {\n            make probe\n          }\n          retry\n",
        ExpectedOutcome.MATCH,
        relative_path(".github/workflows/ci.yml"),
    ),
    EvaluationCase(
        "python-inline-program",
        Language.CONFIG,
        "jobs:\n  test:\n    steps:\n      - run: python3 -c 'import json; print(json.dumps({}))'\n",
        ExpectedOutcome.MATCH,
        relative_path(".github/workflows/ci.yml"),
    ),
    EvaluationCase(
        "absolute-python-inline-program",
        Language.CONFIG,
        "jobs:\n  test:\n    steps:\n      - run: /usr/bin/python3 -c 'print(1)'\n",
        ExpectedOutcome.MATCH,
        relative_path(".github/workflows/ci.yml"),
    ),
    EvaluationCase(
        "node-inline-program",
        Language.CONFIG,
        "jobs:\n  test:\n    steps:\n      - run: node -e 'process.stdout.write(`ok`)'\n",
        ExpectedOutcome.MATCH,
        relative_path(".github/workflows/ci.yml"),
    ),
    EvaluationCase(
        "shell-inline-program",
        Language.CONFIG,
        "jobs:\n  test:\n    steps:\n      - run: bash -c 'if make probe; then make test; fi'\n",
        ExpectedOutcome.MATCH,
        relative_path(".github/workflows/ci.yml"),
    ),
    EvaluationCase(
        "php-inline-program",
        Language.CONFIG,
        "jobs:\n  test:\n    steps:\n      - run: php -r 'echo json_encode([]);'\n",
        ExpectedOutcome.MATCH,
        relative_path(".github/workflows/ci.yml"),
    ),
    EvaluationCase(
        "interpreter-heredoc-program",
        Language.CONFIG,
        "jobs:\n  test:\n    steps:\n      - run: |\n          python3 - <<'PY'\n          print('ok')\n          PY\n",
        ExpectedOutcome.MATCH,
        relative_path(".github/workflows/ci.yml"),
    ),
    EvaluationCase(
        "combined-bash-inline-program",
        Language.CONFIG,
        "jobs:\n  test:\n    steps:\n      - run: bash -lc 'make test'\n",
        ExpectedOutcome.NO_MATCH,
        relative_path(".github/workflows/ci.yml"),
    ),
    EvaluationCase(
        "combined-python-inline-program",
        Language.CONFIG,
        "jobs:\n  test:\n    steps:\n      - run: python3 -Bc 'print(1)'\n",
        ExpectedOutcome.MATCH,
        relative_path(".github/workflows/ci.yml"),
    ),
    EvaluationCase(
        "attached-node-inline-program",
        Language.CONFIG,
        "jobs:\n  test:\n    steps:\n      - run: node -pe'process.version'\n",
        ExpectedOutcome.MATCH,
        relative_path(".github/workflows/ci.yml"),
    ),
    EvaluationCase(
        "workflow-if-expression",
        Language.CONFIG,
        "jobs:\n  test:\n    if: github.ref == 'refs/heads/main'\n    steps:\n      - run: make test\n",
        ExpectedOutcome.NO_MATCH,
        relative_path(".github/workflows/ci.yml"),
    ),
    EvaluationCase(
        "manual-wrapper-workflow",
        Language.CONFIG,
        "on: workflow_dispatch\njobs:\n  capture:\n    steps:\n      - run: ./scripts/capture.sh\n",
        ExpectedOutcome.NO_MATCH,
        relative_path(".github/workflows/capture.yml"),
    ),
    EvaluationCase(
        "interpreter-script-argument",
        Language.CONFIG,
        "jobs:\n  test:\n    steps:\n      - run: python3 scripts/check.py -c strict\n",
        ExpectedOutcome.NO_MATCH,
        relative_path(".github/workflows/ci.yml"),
    ),
    EvaluationCase(
        "interpreter-script-stdin",
        Language.CONFIG,
        "jobs:\n  test:\n    steps:\n      - run: |\n          python3 scripts/check.py <<'DATA'\n          input\n          DATA\n",
        ExpectedOutcome.NO_MATCH,
        relative_path(".github/workflows/ci.yml"),
    ),
    EvaluationCase(
        "bash-errexit-script",
        Language.CONFIG,
        "jobs:\n  test:\n    steps:\n      - run: bash -e scripts/check.sh\n",
        ExpectedOutcome.NO_MATCH,
        relative_path(".github/workflows/ci.yml"),
    ),
    EvaluationCase(
        "node-check-script",
        Language.CONFIG,
        "jobs:\n  test:\n    steps:\n      - run: node -c scripts/check.js\n",
        ExpectedOutcome.NO_MATCH,
        relative_path(".github/workflows/ci.yml"),
    ),
    EvaluationCase(
        "data-heredoc-control-word",
        Language.CONFIG,
        "jobs:\n  test:\n    steps:\n      - run: |\n          cat > report.txt <<'DATA'\n          if this is data\n          DATA\n",
        ExpectedOutcome.NO_MATCH,
        relative_path(".github/workflows/ci.yml"),
    ),
    EvaluationCase(
        "numeric-data-heredoc",
        Language.CONFIG,
        "jobs:\n  test:\n    steps:\n      - run: |\n          cat <<123\n          if this is data\n          123\n",
        ExpectedOutcome.NO_MATCH,
        relative_path(".github/workflows/ci.yml"),
    ),
    EvaluationCase(
        "dashed-data-heredoc",
        Language.CONFIG,
        "jobs:\n  test:\n    steps:\n      - run: |\n          cat <<'END-DATA'\n          for this is data\n          END-DATA\n",
        ExpectedOutcome.NO_MATCH,
        relative_path(".github/workflows/ci.yml"),
    ),
    EvaluationCase(
        "dynamic-looking-data-heredoc",
        Language.CONFIG,
        "jobs:\n  test:\n    steps:\n      - run: |\n          cat <<'$END'\n          while this is data\n          $END\n",
        ExpectedOutcome.NO_MATCH,
        relative_path(".github/workflows/ci.yml"),
    ),
    EvaluationCase(
        "multiple-data-heredocs-before-program",
        Language.CONFIG,
        "jobs:\n  test:\n    steps:\n      - run: |\n          cat <<ONE <<'TWO'\n          if this is data\n          ONE\n          for this is also data\n          TWO\n          while make probe; do make test; done\n",
        ExpectedOutcome.MATCH,
        relative_path(".github/workflows/ci.yml"),
    ),
    EvaluationCase(
        "tab-stripped-data-heredoc",
        Language.CONFIG,
        "jobs:\n  test:\n    steps:\n      - run: |\n          cat <<-'DATA'\n\tif this is data\n\tDATA\n",
        ExpectedOutcome.NO_MATCH,
        relative_path(".github/workflows/ci.yml"),
    ),
    EvaluationCase(
        "escaped-data-heredoc",
        Language.CONFIG,
        "jobs:\n  test:\n    steps:\n      - run: |\n          cat <<END\\-DATA\n          case this is data\n          END-DATA\n",
        ExpectedOutcome.NO_MATCH,
        relative_path(".github/workflows/ci.yml"),
    ),
    EvaluationCase(
        "quoted-heredoc-operator-before-program",
        Language.CONFIG,
        "jobs:\n  test:\n    steps:\n      - run: |\n          echo '<<DATA'\n          if make probe; then make test; elif make fallback-probe; then make test-fallback; fi\n",
        ExpectedOutcome.MATCH,
        relative_path(".github/workflows/ci.yml"),
    ),
    EvaluationCase(
        "here-string-before-program",
        Language.CONFIG,
        "jobs:\n  test:\n    steps:\n      - run: |\n          cat <<< 'if this is data'\n          while make probe; do make test; done\n",
        ExpectedOutcome.MATCH,
        relative_path(".github/workflows/ci.yml"),
    ),
    EvaluationCase(
        "ordinary-multiline-orchestration",
        Language.CONFIG,
        "jobs:\n  test:\n    steps:\n      - run: |\n          make lint\n          make test\n",
        ExpectedOutcome.NO_MATCH,
        relative_path(".github/workflows/ci.yml"),
    ),
    EvaluationCase(
        "simple-shell-guard",
        Language.CONFIG,
        'jobs:\n  test:\n    steps:\n      - run: test -n "$TOKEN" || exit 1\n',
        ExpectedOutcome.NO_MATCH,
        relative_path(".github/workflows/ci.yml"),
    ),
    EvaluationCase(
        "quoted-control-flow-word",
        Language.CONFIG,
        "jobs:\n  test:\n    steps:\n      - run: echo 'if this were procedural'\n",
        ExpectedOutcome.NO_MATCH,
        relative_path(".github/workflows/ci.yml"),
    ),
    EvaluationCase(
        "control-word-executable-path",
        Language.CONFIG,
        "jobs:\n  test:\n    steps:\n      - run: ./if --check\n",
        ExpectedOutcome.NO_MATCH,
        relative_path(".github/workflows/ci.yml"),
    ),
    EvaluationCase(
        "nested-control-word-executable-path",
        Language.CONFIG,
        "jobs:\n  test:\n    steps:\n      - run: tools/for --check\n",
        ExpectedOutcome.NO_MATCH,
        relative_path(".github/workflows/ci.yml"),
    ),
    EvaluationCase(
        "commented-control-flow-word",
        Language.CONFIG,
        "jobs:\n  test:\n    steps:\n      - run: |\n          # if this were procedural\n          make test\n",
        ExpectedOutcome.NO_MATCH,
        relative_path(".github/workflows/ci.yml"),
    ),
    EvaluationCase(
        "multiline-jq-program",
        Language.CONFIG,
        "jobs:\n  test:\n    steps:\n      - run: |\n          jq '\n            .items |\n            select(.active)\n          ' report.json\n",
        ExpectedOutcome.MATCH,
        relative_path(".github/workflows/ci.yml"),
    ),
    EvaluationCase(
        "external-action",
        Language.CONFIG,
        "jobs:\n  test:\n    steps:\n      - uses: actions/checkout@v7\n",
        ExpectedOutcome.NO_MATCH,
        relative_path(".github/workflows/ci.yml"),
    ),
    EvaluationCase(
        "reusable-workflow-job",
        Language.CONFIG,
        "jobs:\n  test:\n    uses: ./.github/workflows/reusable.yml\n",
        ExpectedOutcome.NO_MATCH,
        relative_path(".github/workflows/ci.yml"),
    ),
    EvaluationCase(
        "malformed-workflow",
        Language.CONFIG,
        "jobs: [unterminated\n",
        ExpectedOutcome.NO_MATCH,
        relative_path(".github/workflows/ci.yml"),
    ),
    EvaluationCase(
        "non-workflow-yaml",
        Language.CONFIG,
        "steps:\n  - run: |\n      if make probe; then make test; fi\n",
        ExpectedOutcome.NO_MATCH,
        relative_path("config/pipeline.yml"),
    ),
    EvaluationCase(
        "nested-non-workflow-yaml",
        Language.CONFIG,
        "jobs:\n  test:\n    steps:\n      - run: if make probe; then make test; fi\n",
        ExpectedOutcome.NO_MATCH,
        relative_path(".github/workflows/archive/ci.yml"),
    ),
    EvaluationCase(
        "action-command-input",
        Language.CONFIG,
        "jobs:\n  test:\n    steps:\n      - uses: vendor/action@v1\n        with:\n          command: if make probe\n",
        ExpectedOutcome.NO_MATCH,
        relative_path(".github/workflows/ci.yml"),
    ),
)


def _codes(path: Path, *, root: Path | None = None) -> list[str]:
    return [finding.code for finding in textlint.check_paths([str(path)], root=root)]


@pytest.mark.parametrize(
    ("relative", "source"),
    [
        (".github/workflows/deploy.yml", "steps:\n  - run: gcloud run deploy api --image $IMAGE --memory=1Gi\n"),
        (
            ".github/workflows/jobs.yml",
            "steps:\n  - run: gcloud run jobs update migrate --image image --set-secrets=TOKEN=token:latest\n",
        ),
        ("cloudbuild/database.yml", "gcloud sql instances patch main --activation-policy=ALWAYS\n"),
        ("deploy/scheduler.sh", "gcloud scheduler jobs create http cleanup --uri=https://example.test\n"),
        ("iac/state.sh", "terraform -chdir=stack state replace-provider old/provider new/provider\n"),
        ("k8s/cluster.sh", "if ! kubectl -n agent annotate deployment/api owner=terraform; then exit 1; fi\n"),
        ("scripts/secrets.sh", "gcloud secrets create api-key\n"),
        ("tools/state.sh", "tofu state rm module.legacy\n"),
        ("deploy/function.sh", "gcloud functions deploy api\n"),
        ("deploy/services.sh", "gcloud services enable run.googleapis.com\n"),
        ("deploy/build-trigger.sh", "gcloud builds triggers create github --name=deploy\n"),
        ("deploy/workflow.sh", "gcloud workflows deploy sync --source=workflow.yaml\n"),
        ("deploy/job.sh", "gcloud run jobs update migrate --image=image --service-account=runtime@example.test\n"),
        ("deploy/schedule.sh", "gcloud scheduler jobs update http cleanup --uri=https://example.test\n"),
        ("tools/database.sh", "wrangler --env dev d1 create app\n"),
        ("iac/import.sh", "opentofu import google_project.main project\n"),
        ("iac/taint.sh", "terraform taint google_project.main\n"),
        ("iac/untaint.sh", "tofu untaint google_project.main\n"),
        ("deploy/command.sh", "command -- gcloud run deploy api\n"),
        ("deploy/background.sh", "sleep 1 & gcloud secrets create api-key\n"),
        ("deploy/subshell.sh", "(cd stack); gcloud secrets create api-key\n"),
    ],
)
def test_declarative_deployment_boundary_flags_parallel_mutation(tmp_path: Path, relative: str, source: str) -> None:
    path = _write(tmp_path / relative, source)
    assert _codes(path, root=tmp_path) == ["SARJ309"]


@pytest.mark.parametrize(
    ("entrypoint", "arguments", "expected"),
    [
        ("gcloud", '["projects", "add-iam-policy-binding", "demo", "--role=roles/editor"]', 1),
        ("/usr/bin/gcloud", '["sql", "instances", "patch", "main", "--activation-policy=ALWAYS"]', 1),
        ("gcloud", '["projects", "describe", "demo"]', 0),
        ("gcloud", '["run", "deploy", "api", "--image=image", "--region=us"]', 0),
        ("echo", '["gcloud projects add-iam-policy-binding demo --role=roles/editor"]', 0),
        ("terraform", '["apply", "saved.tfplan"]', 0),
    ],
)
def test_declarative_boundary_reads_cloudbuild_argv(
    tmp_path: Path, entrypoint: str, arguments: str, expected: int
) -> None:
    path = _write(
        tmp_path / "cloudbuild" / "deploy.yaml",
        f"steps:\n  - name: builder:1\n    entrypoint: {entrypoint}\n    args: {arguments}\n",
    )
    findings = textlint.check_paths([str(path)], root=tmp_path, rule_ids=frozenset({"declarative-deployment-boundary"}))
    assert len(findings) == expected
    assert all(finding.code == "SARJ309" and finding.line == 3 for finding in findings)


def test_declarative_boundary_preserves_non_executable_argv_shaped_data(tmp_path: Path) -> None:
    path = _write(
        tmp_path / "cloudbuild" / "metadata.yaml",
        "metadata:\n  entrypoint: gcloud\n  args: [projects, add-iam-policy-binding, demo]\n",
    )
    findings = textlint.check_paths([str(path)], root=tmp_path, rule_ids=frozenset({"declarative-deployment-boundary"}))
    assert findings == []


@pytest.mark.parametrize(
    "source",
    [
        "steps:\n  - run: terraform apply saved.tfplan\n",
        "steps:\n  - run: terraform show -json saved.tfplan\n",
        "steps:\n  - run: terraform state list\n",
        "steps:\n  - run: gcloud run services describe api\n",
        "steps:\n  - run: gcloud storage cp gs://artifacts/input.json input.json\n",
        "steps:\n  - run: kubectl get deployment api\n",
        "steps:\n  - run: kubectl -n agent rollout status deployment/api\n",
        "steps:\n  - run: yarn exec wrangler deploy --env dev --dry-run\n",
        "steps:\n  - run: pnpm exec wrangler deploy --tag $GITHUB_SHA\n",
        "steps:\n  - run: yarn exec wrangler versions deploy abc@100 --yes\n",
        "steps:\n  - run: npx --yes wrangler deploy\n",
        "steps:\n  - run: gcloud run deploy api --image $IMAGE --region us --platform managed --quiet\n",
        "steps:\n  - run: gcloud run deploy api --source . --region us --no-traffic --tag candidate\n",
        "steps:\n  - run: gcloud run services update api --image=$IMAGE --region=us --no-traffic\n",
        "steps:\n  - run: gcloud --project platform beta run jobs update migrate --image image --region us --wait\n",
        "steps:\n  - run: gcloud run services update api --image=$IMAGE --region=us --project=platform\n",
        (
            "steps:\n  - run: gcloud run jobs update ${{ matrix.job }} --image ${{ needs.build.outputs.image }} "
            "--project=${{ vars.PROJECT }} --region=${{ vars.REGION }}\n"
        ),
        "steps:\n  - run: gcloud run deploy api --image $IMAGE --region us & wait\n",
        "steps:\n  - run: gcloud workflows run sync\n",
        "steps:\n  - run: gcloud run jobs execute migrate --wait\n",
        "steps:\n  - run: gcloud scheduler jobs run cleanup\n",
        "steps:\n  - run: gcloud builds triggers run deploy\n",
        "steps:\n  - run: gcloud builds cancel build-id\n",
        "steps:\n  - run: gcloud compute instances stop worker\n",
        "steps:\n  - run: gcloud sql instances restart database\n",
        "steps:\n  - run: gcloud tasks queues pause jobs\n",
        "steps:\n  - run: kubectl rollout restart deployment/api\n",
        "steps:\n  - run: kubectl drain node-1\n",
        "steps:\n  - run: gcloud secrets versions add api-key --data-file=-\n",
        "steps:\n  - run: gcloud deploy releases create release-1 --region=us\n",
        'steps:\n  - name: "Example: run: gcloud run deploy api"\n',
        "steps:\n  - run: echo 'gcloud run deploy api'\n",
    ],
)
def test_declarative_deployment_boundary_allows_plan_apply_and_diagnostics(tmp_path: Path, source: str) -> None:
    path = _write(tmp_path / ".github" / "workflows" / "deploy.yml", source)
    assert "SARJ309" not in _codes(path, root=tmp_path)


@pytest.mark.parametrize(
    "source",
    [
        'steps:\n  - run: "gcloud run deploy api"\n',
        "steps:\n  - run: >\n      gcloud run\n      deploy api\n",
    ],
)
def test_declarative_deployment_boundary_parses_yaml_run_scalar_semantics(tmp_path: Path, source: str) -> None:
    path = _write(tmp_path / ".github" / "workflows" / "deploy.yml", source)

    assert _codes(path, root=tmp_path) == ["SARJ309"]


@pytest.mark.parametrize(
    "source",
    [
        "steps:\n  - uses: google-github-actions/deploy-cloud-functions@v4\n",
    ],
)
def test_declarative_deployment_boundary_flags_direct_deployment_actions(tmp_path: Path, source: str) -> None:
    path = _write(tmp_path / ".github" / "workflows" / "deploy.yml", source)

    assert _codes(path, root=tmp_path) == ["SARJ309"]


@pytest.mark.parametrize(
    ("command", "expected_line"),
    [
        ("terraform plan -out=plan.tfplan", 6),
        ("gcloud run services delete api", 5),
    ],
)
def test_deployment_boundary_preserves_workflow_run_and_action_priority(
    tmp_path: Path, command: str, expected_line: int
) -> None:
    path = _write(
        tmp_path / ".github" / "workflows" / "deploy.yml",
        "jobs:\n  deploy:\n    steps:\n      - run: |\n"
        f"          {command}\n"
        "      - uses: google-github-actions/deploy-cloud-functions@v4\n",
    )

    findings = textlint.check_paths([str(path)], root=tmp_path, rule_ids=frozenset({"declarative-deployment-boundary"}))
    assert [(finding.code, finding.line) for finding in findings] == [("SARJ309", expected_line)]


def test_declarative_deployment_boundary_allows_cloud_run_application_publish_action(tmp_path: Path) -> None:
    path = _write(
        tmp_path / ".github" / "workflows" / "deploy.yml",
        "steps:\n  - uses: google-github-actions/deploy-cloudrun@v3\n",
    )

    assert "SARJ309" not in _codes(path, root=tmp_path)


def test_declarative_deployment_boundary_allows_worker_application_publish_action(tmp_path: Path) -> None:
    path = _write(
        tmp_path / ".github" / "workflows" / "deploy.yml",
        "steps:\n  - uses: cloudflare/wrangler-action@v3\n    with:\n      command: versions deploy abc@100\n",
    )

    assert "SARJ309" not in _codes(path, root=tmp_path)


def test_declarative_deployment_boundary_ignores_application_commands(tmp_path: Path) -> None:
    path = _write(tmp_path / "packages" / "cloud-client" / "commands.sh", "gcloud run deploy api --image $IMAGE\n")
    assert "SARJ309" not in _codes(path, root=tmp_path)


def test_declarative_deployment_boundary_ignores_operational_markdown(tmp_path: Path) -> None:
    path = _write(tmp_path / "iac" / "README.md", "```sh\nkubectl apply -f deployment.yaml\n```\n")
    assert "SARJ309" not in _codes(path, root=tmp_path)


def test_declarative_deployment_boundary_reports_once_per_file(tmp_path: Path) -> None:
    path = _write(tmp_path / "scripts" / "deploy.sh", "gcloud run deploy api\nkubectl apply -f deployment.yaml\n")
    assert _codes(path, root=tmp_path).count("SARJ309") == 1


@pytest.mark.parametrize("context", ["terraform", "workflow", "shell"])
@pytest.mark.parametrize(
    ("command", "expected"),
    [
        ("kubectl set image deployment/app app=registry/app@sha256:abc --namespace=app", False),
        ("kubectl -n app set image deployment/app app=registry/app@sha256:abc", False),
        ("kubectl set env deployment/app ENABLE_FEATURE=true", True),
        ("kubectl set resources deployment/app --limits=cpu=200m", True),
        ("kubectl annotate deployment/app configuration=changed", True),
        ("kubectl scale deployment/app --replicas=3", True),
        (
            "kubectl set image deployment/app app=registry/app@sha256:abc; kubectl scale deployment/app --replicas=3",
            True,
        ),
    ],
)
def test_kubernetes_artifact_publication_keeps_infrastructure_mutations_reportable(
    tmp_path: Path, context: str, command: str, expected: bool
) -> None:
    path = _deployment_script_fixture(tmp_path, context, command + "\n")
    findings = textlint.check_paths([str(path)], root=tmp_path, rule_ids=frozenset({"declarative-deployment-boundary"}))
    assert bool(findings) is expected


@pytest.mark.parametrize("context", ["terraform", "workflow", "shell"])
@pytest.mark.parametrize(
    ("command", "expected"),
    [
        ("kubectl apply --dry-run=server -f x.yaml", False),
        ("kubectl apply -f x.yaml --dry-run", False),
        ("kubectl apply -f x.yaml --dry-run=true", False),
        ("kubectl create --dry-run=client -o json -f x.yaml | render >x.json", False),
        ("kubectl apply -f x.yaml --dry-run=none --dry-run=client >x.log 2>&1", False),
        ("kubectl apply -f x.yaml >x.log 2>&1 --dry-run=client", False),
        ("kubectl create configmap n --from-literal=at=$(date +%s) --dry-run=client -o yaml", False),
        ("(kubectl apply -f x.yaml --dry-run=client)", False),
        ("kubectl apply -f x.yaml --dry-run=none", True),
        ("kubectl apply -f x.yaml --dry-run=false", True),
        ("kubectl apply -f x.yaml --dry-run=$MODE", True),
        ("kubectl apply -f x.yaml --dry-run=client --dry-run=none", True),
        ("kubectl annotate pod/x a=b -- --dry-run=client", True),
        ("kubectl create configmap n --from-file=f --dry-run=client -o yaml | kubectl apply -f -", True),
        ("kubectl apply -f <(kubectl create configmap n --dry-run=client -o yaml)", True),
        ("kubectl label pod/x a=`kubectl create configmap n --dry-run=client -o name`", True),
        ("(kubectl apply -f x.yaml) --dry-run=client", True),
        ("(kubectl apply -f x.yaml) & (kubectl apply -f y.yaml --dry-run=client)", True),
        ("(kubectl apply -f x.yaml); kubectl apply -f x.yaml --dry-run=client", True),
        ("kubectl apply -f x.yaml & kubectl apply -f y.yaml --dry-run=client", True),
        ("kubectl apply -f <(render)& kubectl apply -f y.yaml --dry-run=client", True),
        ("kubectl apply -f x.yaml # --dry-run=client", True),
        ("kubectl apply -f x.yaml --dry-run=client & kubectl apply -f x.yaml", True),
        ("(kubectl apply -f x.yaml --dry-run=client); kubectl apply -f x.yaml", True),
        ("(cd a; kubectl apply -f x.yaml --dry-run=client); kubectl apply -f x.yaml", True),
        ("(cd a && kubectl apply -f x.yaml --dry-run=client); kubectl apply -f x.yaml", True),
        ("(kubectl apply -f x.yaml --dry-run=client)&& kubectl apply -f x.yaml", True),
        ("(kubectl apply -f x.yaml --dry-run=client;)&& kubectl apply -f x.yaml", True),
        ("(kubectl create configmap n --dry-run=client -o yaml)| kubectl apply -f -", True),
        ("kubectl create --dry-run=client -o yaml -f <(render)| kubectl apply -f -", True),
        ("kubectl apply --dry-run=client -f $(pick); kubectl apply -f x.yaml", True),
        ("kubectl create configmap n --dry-run=client -o yaml |& kubectl apply -f -", True),
        ("(kubectl apply -f x.yaml)&&(kubectl apply -f x.yaml --dry-run=client)", True),
        ("(kubectl apply -f x.yaml)||(kubectl apply -f x.yaml --dry-run=client)", True),
        ("(kubectl apply -f x.yaml);(kubectl apply -f x.yaml --dry-run=client)", True),
        ("(kubectl apply -f x.yaml)&(kubectl apply -f x.yaml --dry-run=client)", True),
        ("(kubectl apply -f x.yaml --dry-run=client)&&(kubectl apply -f x.yaml)", True),
        ("kubectl create -f $(cd a; kubectl apply -f x.yaml) --dry-run=client", True),
        ("echo $(cd a; kubectl apply -f x.yaml) $(pick --dry-run=client)", True),
        ('if [ "$x" ]; then kubectl apply -f x.yaml; fi', True),
        (
            'if [ "$DRY" != 1 ]; then kubectl apply -f x.yaml; else kubectl apply -f x.yaml --dry-run=client; fi',
            True,
        ),
        (
            "if [[ -z $DRY ]]; then kubectl apply -f x.yaml; else kubectl apply -f x.yaml --dry-run=client; fi",
            True,
        ),
        ('kubectl apply -f x.yaml --dry-run=client; [ "$x" ]&& kubectl apply -f x.yaml', True),
        ('if [ "$x" ]; then kubectl apply -f x.yaml --dry-run=client; fi', False),
        ("kubectl apply -f x.yaml &>x.log --dry-run=client", False),
        ("kubectl apply -f x.yaml >|x.log --dry-run=client", False),
    ],
)
def test_kubernetes_dry_run_is_not_an_infrastructure_mutation(
    tmp_path: Path, context: str, command: str, expected: bool
) -> None:
    path = _deployment_script_fixture(tmp_path, context, command + "\n")
    findings = textlint.check_paths([str(path)], root=tmp_path, rule_ids=frozenset({"declarative-deployment-boundary"}))
    assert bool(findings) is expected


def test_kubernetes_dry_run_does_not_hide_a_later_apply(tmp_path: Path) -> None:
    path = _write(
        tmp_path / "scripts" / "deploy.sh",
        "kubectl apply --dry-run=server -f x.yaml\nkubectl apply -f x.yaml\n",
    )
    findings = textlint.check_paths([str(path)], root=tmp_path, rule_ids=frozenset({"declarative-deployment-boundary"}))
    assert [(finding.code, finding.line) for finding in findings] == [("SARJ309", 2)]


@pytest.mark.parametrize(
    ("command", "expected_line"),
    [
        ('"gcloud services enable example.googleapis.com"', 3),
        ('"kubectl apply -f deployment.yaml"', 3),
        ("<<EOT\n    echo preparing\n    gcloud services enable example.googleapis.com\nEOT", 5),
        ("<<-EOT\n    gcloud services \\\n      enable example.googleapis.com\n  EOT", 4),
        ('"echo ready\\ngcloud services enable example.googleapis.com"', 3),
        ('\n      "gcloud services enable example.googleapis.com"', 4),
        ("\n      <<-EOT\n        echo ready\n        gcloud services enable example.googleapis.com\n      EOT", 6),
        (
            "<<-EOT\n    cat <<'DOC'\n    sample data\n    DOC\n    gcloud services enable example.googleapis.com\n  EOT",
            7,
        ),
    ],
)
def test_deployment_boundary_extracts_owned_local_exec_commands(
    tmp_path: Path, command: str, expected_line: int
) -> None:
    path = _write(
        tmp_path / "main.tf",
        f'resource "terraform_data" "enable_api" {{\n  provisioner "local-exec" {{\n    command = {command}\n  }}\n}}\n',
    )
    findings = textlint.check_paths([str(path)], root=tmp_path)
    assert [(finding.code, finding.line) for finding in findings] == [("SARJ309", expected_line)]
    grouped = linting_runner.group_paths([str(path)])
    assert grouped.iac == grouped.text == [str(path)]


@pytest.mark.parametrize(
    "source",
    [
        'locals { command = "gcloud services enable example.googleapis.com" }',
        'resource "terraform_data" "example" { input = "kubectl apply -f deployment.yaml" }',
        (
            'resource "terraform_data" "example" {\n provisioner "remote-exec" {\n'
            ' command = "gcloud services enable example.googleapis.com"\n }\n}'
        ),
        ('resource "terraform_data" "example" {\n provisioner "local-exec" {\n command = var.command\n }\n}'),
        (
            'resource "terraform_data" "example" {\n provisioner "local-exec" {\n'
            ' command = format("gcloud services enable %s", var.api)\n }\n}'
        ),
        (
            'resource "terraform_data" "example" {\n provisioner "local-exec" {\n'
            ' command = "gcloud services list --enabled"\n }\n}'
        ),
        (
            'resource "terraform_data" "example" {\n provisioner "local-exec" {\n'
            ' command = "terraform apply saved.tfplan"\n }\n}'
        ),
        (
            'resource "terraform_data" "example" {\n provisioner "local-exec" {\n'
            ' command = "gcloud run services update api --image $IMAGE --region us"\n }\n}'
        ),
        (
            'resource "terraform_data" "example" {\n provisioner "local-exec" {\n'
            " command = <<EOT\ncat <<'DOC'\ngcloud services enable example.googleapis.com\nDOC\nEOT\n }\n}"
        ),
        (
            'resource "terraform_data" "example" {\n provisioner "local-exec" {\n'
            ' command = <<EOT\necho "gcloud services enable example.googleapis.com"\nEOT\n }\n}'
        ),
        (
            '/* resource "terraform_data" "example" {\n provisioner "local-exec" {\n'
            ' command = "gcloud services enable example.googleapis.com"\n }\n} */'
        ),
        (
            'resource "terraform_data" "example" {\n input = <<EOT\nprovisioner "local-exec" {\n'
            ' command = "gcloud services enable example.googleapis.com"\n}\nEOT\n}'
        ),
        (
            'resource "terraform_data" "example" {\n provisioner "local-exec" {\n'
            " command = <<EOT\ngcloud services enable example.googleapis.com\n }\n}"
        ),
    ],
)
def test_deployment_boundary_ignores_unowned_or_nonmutating_hcl(tmp_path: Path, source: str) -> None:
    path = _write(tmp_path / "main.tf", source)
    assert textlint.check_paths([str(path)], root=tmp_path) == []


def test_local_exec_respects_rule_selection_and_exact_suppression(tmp_path: Path) -> None:
    path = tmp_path / "main.tf"
    path.write_text(
        'resource "terraform_data" "example" {\n provisioner "local-exec" {\n'
        " # sarj-noqa: SARJ309\n"
        ' command = "gcloud services enable example.googleapis.com"\n }\n}'
    )
    assert textlint.check_paths([str(path)], root=tmp_path) == []
    assert textlint.check_paths([str(path)], root=tmp_path, rule_ids=frozenset()) == []


@pytest.mark.parametrize(
    ("interpreter", "expected"),
    [
        ('["bash", "-c"]', True),
        ('["/bin/sh", "-c"]', True),
        ('["bash", "-eu", "-c"]', True),
        ('["echo"]', False),
        ('["python3", "-c"]', False),
        ('["powershell", "-Command"]', False),
        ('["bash", "-c", "echo"]', False),
        ('["bash", "-n", "-c"]', False),
        ('[var.shell, "-c"]', False),
        ('["${var.shell}", "-c"]', False),
    ],
)
def test_local_exec_only_classifies_executed_shell_commands(tmp_path: Path, interpreter: str, expected: bool) -> None:
    path = _write(
        tmp_path / "main.tf",
        'resource "terraform_data" "example" {\n provisioner "local-exec" {\n'
        f" interpreter = {interpreter}\n"
        ' command = "gcloud services enable example.googleapis.com"\n }\n}',
    )
    assert bool(textlint.check_paths([str(path)], root=tmp_path)) is expected


@pytest.mark.parametrize(
    "command",
    [
        '"gcloud services enable ${var.api}"',
        '"gcloud run deploy api ${var.release_args}"',
        '"%{ if var.enable }gcloud services enable example.googleapis.com%{ endif }"',
        "<<EOT\n%{ if var.enable }\ngcloud services enable example.googleapis.com\n%{ endif }\nEOT",
    ],
)
def test_local_exec_does_not_guess_terraform_templates(tmp_path: Path, command: str) -> None:
    path = _write(
        tmp_path / "main.tf",
        f'resource "terraform_data" "example" {{\n provisioner "local-exec" {{\n command = {command}\n }}\n}}',
    )
    assert textlint.check_paths([str(path)], root=tmp_path) == []


@pytest.mark.parametrize(
    "source",
    [
        "block {\n" * 130 + "}\n" * 130,
        (
            'resource "terraform_data" "example" {\n provisioner "local-exec" {\n'
            ' command = "gcloud services enable example.googleapis.com"\n'
        ),
    ],
)
def test_local_exec_abstains_on_malformed_hcl(tmp_path: Path, source: str) -> None:
    path = _write(tmp_path / "main.tf", source)
    assert textlint.check_paths([str(path)], root=tmp_path) == []


@pytest.mark.parametrize("context", ["terraform", "workflow", "shell"])
@pytest.mark.parametrize("quote", ["'", '"'])
def test_deployment_boundary_never_executes_multiline_quoted_data(tmp_path: Path, context: str, quote: str) -> None:
    body = (
        f"description={quote}\ngcloud services enable example.googleapis.com\n{quote}\nprintf '%s' \"$description\"\n"
    )
    path = _deployment_script_fixture(tmp_path, context, body)
    findings = textlint.check_paths([str(path)], root=tmp_path, rule_ids=frozenset({"declarative-deployment-boundary"}))
    assert findings == []


@pytest.mark.parametrize("context", ["terraform", "workflow", "shell"])
@pytest.mark.parametrize(
    "tail", ["'\ngcloud services enable example.googleapis.com", "'; gcloud services enable example.googleapis.com"]
)
def test_deployment_boundary_preserves_commands_after_quoted_data_and_physical_positions(
    tmp_path: Path, context: str, tail: str
) -> None:
    body = f"description='\ngcloud services list --enabled\n{tail}\n"
    path = _deployment_script_fixture(tmp_path, context, body)
    findings = textlint.check_paths([str(path)], root=tmp_path, rule_ids=frozenset({"declarative-deployment-boundary"}))
    expected_line = next(
        index for index, line in enumerate(path.read_text().splitlines(), start=1) if "services enable" in line
    )
    assert [(finding.code, finding.line) for finding in findings] == [("SARJ309", expected_line)]


@pytest.mark.parametrize("context", ["terraform", "workflow", "shell"])
@pytest.mark.parametrize(
    "prefix",
    ["# documentation mentions an unmatched ' quote", "printf '%s' \\'", "printf '%s' \"single-line quoted data\""],
)
def test_deployment_boundary_quote_ownership_respects_comments_escapes_and_inline_strings(
    tmp_path: Path, context: str, prefix: str
) -> None:
    path = _deployment_script_fixture(tmp_path, context, f"{prefix}\ngcloud services enable example.googleapis.com\n")
    findings = textlint.check_paths([str(path)], root=tmp_path, rule_ids=frozenset({"declarative-deployment-boundary"}))
    expected_line = next(
        index for index, line in enumerate(path.read_text().splitlines(), start=1) if "services enable" in line
    )
    assert [(finding.code, finding.line) for finding in findings] == [("SARJ309", expected_line)]


@pytest.mark.parametrize("code", ["SARJ309", "SARJ310"])
def test_terraform_command_suppression_remains_exact_after_multiline_data(tmp_path: Path, code: str) -> None:
    body = f"description='\nquoted data\n'\n# sarj-noqa: {code}\ngcloud services enable example.googleapis.com\n"
    path = _deployment_script_fixture(tmp_path, "terraform", body)
    findings = textlint.check_paths([str(path)], root=tmp_path, rule_ids=frozenset({"declarative-deployment-boundary"}))
    assert len(findings) == (0 if code == "SARJ309" else 1)


def _deployment_script_fixture(root: Path, context: str, body: str) -> Path:
    match context:
        case "terraform":
            path = root / "main.tf"
            source = f'resource "terraform_data" "example" {{\n provisioner "local-exec" {{\n command = <<EOT\n{body}EOT\n }}\n}}\n'
        case "workflow":
            path = root / ".github" / "workflows" / "ci.yml"
            source = "jobs:\n  deploy:\n    steps:\n      - run: |\n" + "".join(
                f"          {line}\n" for line in body.splitlines()
            )
        case _:
            path = root / "deploy" / "example.sh"
            source = body
    _write(path, source)
    return path


def test_workflow_embedded_program_reports_once_per_run_scalar_at_run_line(
    tmp_path: Path,
) -> None:
    path = _write(
        tmp_path / ".github" / "workflows" / "ci.yml",
        "jobs:\n  test:\n    steps:\n      - name: procedural\n        run: |\n"
        "          if make probe; then\n            for item in api worker; do\n"
        "              make test-package PACKAGE=$item\n            done\n          fi\n",
    )

    findings = [finding for finding in textlint.check_paths([str(path)], root=tmp_path) if finding.code == "SARJ310"]

    assert [(finding.line, finding.code) for finding in findings] == [(5, "SARJ310")]


def test_workflow_embedded_program_preserves_yaml_alias_use_sites(tmp_path: Path) -> None:
    path = _write(
        tmp_path / ".github" / "workflows" / "ci.yml",
        "jobs:\n  test:\n    steps:\n"
        "      - &procedural\n"
        "        run: for item in api worker; do make test-package PACKAGE=$item; done\n"
        "      - *procedural\n",
    )

    findings = [finding for finding in textlint.check_paths([str(path)], root=tmp_path) if finding.code == "SARJ310"]

    assert [(finding.line, finding.code) for finding in findings] == [(5, "SARJ310"), (6, "SARJ310")]


def test_deployment_boundary_does_not_hide_embedded_program(tmp_path: Path) -> None:
    path = _write(
        tmp_path / ".github" / "workflows" / "deploy.yml",
        "jobs:\n  deploy:\n    steps:\n      - run: |\n"
        '          if test -n "$IMAGE"; then\n'
        '            gcloud run deploy api --image "$IMAGE" --memory 1Gi\n'
        "          fi\n"
        '          if test -n "$IMAGE"; then make verify; fi\n',
    )

    assert set(_codes(path, root=tmp_path)) == {"SARJ309", "SARJ310"}

    selected = textlint.check_paths(
        [str(path)],
        root=tmp_path,
        rule_ids=frozenset({"workflow-embedded-program"}),
    )
    assert [finding.code for finding in selected] == ["SARJ310"]


def test_heredoc_data_does_not_create_deployment_precedence(tmp_path: Path) -> None:
    path = _write(
        tmp_path / ".github" / "workflows" / "report.yml",
        "jobs:\n  report:\n    steps:\n      - run: |\n"
        "          while make report; do echo ready; done\n"
        "          cat > report.txt <<'DATA'\n"
        "          gcloud run deploy api --memory 1Gi\n"
        "          DATA\n",
    )

    assert _codes(path, root=tmp_path) == ["SARJ310"]


def test_workflow_embedded_program_blocks_new_violations(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _write(
        tmp_path / ".github" / "workflows" / "ci.yml",
        "jobs:\n  test:\n    steps:\n      - run: |\n          while make probe; do make test; done\n",
    )
    monkeypatch.chdir(tmp_path)

    assert textlint.run([str(path)]) == 1
    assert "SARJ310 Execution block" in capsys.readouterr().out


def test_declarative_deployment_boundary_preserves_plan_authorization_fixture(tmp_path: Path) -> None:
    fixture = Path(__file__).parent / "fixtures" / "textlint" / "envs.json"
    path = tmp_path / "iac" / "example" / "envs.json"
    path.parent.mkdir(parents=True)
    path.write_bytes(fixture.read_bytes())

    assert "SARJ309" not in _codes(path, root=tmp_path)


def test_plan_authorization_key_is_not_an_infrastructure_mutation(tmp_path: Path) -> None:
    prose = _write(tmp_path / "iac" / "prose.json", '{"note":"allowed_change_addresses explains the retired design"}\n')
    config = _write(tmp_path / "iac" / "envs.json", '{"dev":{"allowedChangeAddresses":[]}}\n')

    assert "SARJ309" not in _codes(prose, root=tmp_path)
    assert "SARJ309" not in _codes(config, root=tmp_path)


@pytest.mark.parametrize(
    ("name", "source"),
    [
        ("authorization.json", '{"deployment":{"allowed_change_addresses":["module.api"]}}\n'),
        ("authorization.jsonc", '// Deployment approval boundary\n{"allowedChangeAddresses":["module.api"]}\n'),
        ("authorization.toml", '[deployment]\nallowed_change_addresses = ["module.api"]\n'),
        ("authorization.yaml", "deployment:\n  allowed_change_addresses: [module.api]\n"),
        ("authorization.yml", "deployment:\n  allowedChangeAddresses: [module.api]\n"),
    ],
)
def test_deployment_authorization_policy_is_not_a_mutation(tmp_path: Path, name: str, source: str) -> None:
    path = _write(tmp_path / "iac" / name, source)

    findings = textlint.check_paths([str(path)], root=tmp_path, rule_ids=frozenset({"declarative-deployment-boundary"}))

    assert findings == []


def test_plan_authorization_policy_does_not_hide_an_infrastructure_mutation(tmp_path: Path) -> None:
    path = _write(
        tmp_path / ".github" / "workflows" / "deploy.yml",
        "jobs:\n  deploy:\n    steps:\n"
        "      - run: gcloud services enable example.googleapis.com\n"
        "        env:\n          allowed_change_addresses: module.api\n",
    )

    findings = textlint.check_paths([str(path)], root=tmp_path, rule_ids=frozenset({"declarative-deployment-boundary"}))

    assert [(finding.code, finding.line) for finding in findings] == [("SARJ309", 4)]


def test_declarative_deployment_boundary_does_not_resolve_wrappers(tmp_path: Path) -> None:
    workflow = _write(tmp_path / ".github" / "workflows" / "deploy.yml", "steps:\n  - run: ./scripts/deploy.sh\n")
    wrapper = _write(tmp_path / "scripts" / "deploy.sh", "gcloud run deploy api --image image --memory 1Gi\n")

    assert "SARJ309" not in _codes(workflow, root=tmp_path)
    assert _codes(wrapper, root=tmp_path) == ["SARJ309"]


@pytest.mark.parametrize(
    "case",
    SHELL_IAC_EVALUATION_CASES,
    ids=tuple(case.case_id for case in SHELL_IAC_EVALUATION_CASES),
)
def test_shell_iac_labeled_evaluation_cases(case: EvaluationCase, tmp_path: Path) -> None:
    path = _write(tmp_path / case.path, case.source)

    findings = [finding for finding in textlint.check_paths([str(path)], root=tmp_path) if finding.code == "SARJ304"]

    assert bool(findings) is (case.expected is ExpectedOutcome.MATCH)


@pytest.mark.parametrize(
    "case",
    MARKDOWN_HIDDEN_COMMENT_CASES,
    ids=tuple(case.case_id for case in MARKDOWN_HIDDEN_COMMENT_CASES),
)
def test_markdown_hidden_comment_labeled_evaluation_cases(case: EvaluationCase, tmp_path: Path) -> None:
    path = _write(tmp_path / case.path, case.source)

    findings = [finding for finding in textlint.check_paths([str(path)], root=tmp_path) if finding.code == "SARJ305"]

    assert bool(findings) is (case.expected is ExpectedOutcome.MATCH)


@pytest.mark.parametrize(
    "case",
    COMMAND_ARGUMENT_CASES,
    ids=tuple(case.case_id for case in COMMAND_ARGUMENT_CASES),
)
def test_command_argument_labeled_evaluation_cases(case: EvaluationCase, tmp_path: Path) -> None:
    path = _write(tmp_path / case.path, case.source)

    findings = [finding for finding in textlint.check_paths([str(path)], root=tmp_path) if finding.code == "SARJ307"]

    assert bool(findings) is (case.expected is ExpectedOutcome.MATCH)


@pytest.mark.parametrize(
    "case",
    SECRET_PERMISSION_CASES,
    ids=tuple(case.case_id for case in SECRET_PERMISSION_CASES),
)
def test_secret_permission_labeled_evaluation_cases(case: EvaluationCase, tmp_path: Path) -> None:
    path = _write(tmp_path / case.path, case.source)

    findings = [finding for finding in textlint.check_paths([str(path)], root=tmp_path) if finding.code == "SARJ308"]

    assert bool(findings) is (case.expected is ExpectedOutcome.MATCH)


@pytest.mark.parametrize(
    ("permission", "expected"),
    [
        ("Bash(env gcloud secrets versions access:*)", 1),
        ("Bash(env CLOUDSDK_CORE_PROJECT=demo gcloud secrets versions access:*)", 1),
        ("Bash(command -- /usr/bin/gcloud secrets versions access:*)", 1),
        ("Bash(env aws secretsmanager get-secret-value:*)", 1),
        ("Bash(gcloud secrets versions access:projects/*/secrets/name:latest)", 1),
        ("Bash(env gcloud secrets versions access: --secret=*)", 1),
        ("Bash(env gcloud secrets versions access --secret=public-config:1)", 0),
        ("Bash(env gcloud secrets versions access --secret=public-config:*)", 0),
        ("Bash(env gcloud projects describe:*)", 0),
        ("Bash(env $GCLOUD secrets versions access:*)", 0),
        ("Bash(command -v gcloud secrets versions access:*)", 0),
    ],
)
def test_secret_read_permissions_preserve_static_wrappers_and_explicit_scopes(
    tmp_path: Path, permission: str, expected: int
) -> None:
    path = _write(tmp_path / ".claude" / "settings.json", '{"permissions":{"allow":["' + permission + '"]}}\n')
    findings = textlint.check_paths(
        [str(path)], root=tmp_path, rule_ids=frozenset({"no-wildcard-secret-read-permission"})
    )
    assert len(findings) == expected


@pytest.mark.parametrize(
    "case",
    WORKFLOW_EMBEDDED_PROGRAM_CASES,
    ids=tuple(case.case_id for case in WORKFLOW_EMBEDDED_PROGRAM_CASES),
)
def test_workflow_embedded_program_labeled_cases(case: EvaluationCase, tmp_path: Path) -> None:
    path = _write(tmp_path / case.path, case.source)

    findings = [finding for finding in textlint.check_paths([str(path)], root=tmp_path) if finding.code == "SARJ310"]

    assert bool(findings) is (case.expected is ExpectedOutcome.MATCH)


@pytest.mark.parametrize(
    "case",
    EXACT_CONFIG_RESTATEMENT_CASES,
    ids=tuple(case.case_id for case in EXACT_CONFIG_RESTATEMENT_CASES),
)
def test_exact_config_restatement_labeled_evaluation_cases(case: EvaluationCase, tmp_path: Path) -> None:
    path = _write(tmp_path / case.path, case.source)

    findings = [finding for finding in textlint.check_paths([str(path)], root=tmp_path) if finding.code == "SARJ306"]

    assert bool(findings) is (case.expected is ExpectedOutcome.MATCH)


def test_shell_iac_source_rule_blocks(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _write(tmp_path / "tests" / "policy.test.sh", "grep -q resource iac/main.tf\n")
    monkeypatch.chdir(tmp_path)

    assert textlint.run(["tests/policy.test.sh"]) == 1
    assert "SARJ304 warning:" not in capsys.readouterr().out


def test_shell_iac_source_rule_runs_when_selected_explicitly(tmp_path: Path) -> None:
    path = _write(tmp_path / "tests" / "policy.test.sh", "grep -q resource iac/main.tf\n")

    findings = textlint.check_paths(
        [str(path)],
        root=tmp_path,
        rule_ids=frozenset({"iac-source-coupled-test"}),
    )

    assert [(finding.line, finding.code) for finding in findings] == [(1, "SARJ304")]


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        ("command grep -q alert_policy iac/alerts.tf", 1),
        ("command -- /usr/bin/grep -q alert_policy iac/alerts.tf", 1),
        ("env LC_ALL=C grep -q alert_policy iac/alerts.tf", 1),
        ("command -v grep", 0),
        ("command grep -q main.tf audit.log", 0),
        ('echo "command grep -q alert_policy iac/alerts.tf"', 0),
    ],
)
def test_iac_source_oracle_normalizes_static_command_wrappers(tmp_path: Path, command: str, expected: int) -> None:
    path = _write(tmp_path / "tests" / "policy.test.sh", f"{command}\n")
    findings = textlint.check_paths([str(path)], root=tmp_path, rule_ids=frozenset({"iac-source-coupled-test"}))
    assert len(findings) == expected
    assert all(finding.code == "SARJ304" for finding in findings)


@pytest.mark.parametrize(
    "command",
    [
        "grep -q resource iac/main.tf",
        "rg resource iac/main.hcl",
        "sed -n /resource/p iac/main.tfvars",
        "awk /resource/ iac/main.tf.json",
        "cat iac/main.tf | grep -q resource",
        "sleep 1 & grep -q resource iac/main.tf",
        "test -n $(cat iac/main.tf)|| exit 1",
        "cd stack&&(grep -q resource iac/main.tf)",
        'cd stack&&[ "$(cat iac/main.tf)" = resource ]',
        "[ -n $(cat iac/main.tf) ]|| exit 1",
        "[[ $(cat iac/main.tf) == *resource* ]]&& exit 1",
        "grep -q '[|]' iac/main.tf",
    ],
)
def test_shell_iac_source_rule_flags_direct_labeled_cases(tmp_path: Path, command: str) -> None:
    path = _write(tmp_path / "tests" / "policy.test.sh", f"#!/bin/sh\n{command}\n")
    findings = [finding for finding in textlint.check_paths([str(path)], root=tmp_path) if finding.code == "SARJ304"]
    assert [(finding.line, finding.code) for finding in findings] == [(2, "SARJ304")]


def test_shell_iac_source_rule_follows_local_cat_to_assertion_flow(tmp_path: Path) -> None:
    path = _write(
        tmp_path / "tests" / "policy.test.sh",
        '#!/bin/sh\nsource_text="$(cat iac/main.tf)"\n[[ "$source_text" == *resource* ]]\n',
    )
    findings = [finding for finding in textlint.check_paths([str(path)], root=tmp_path) if finding.code == "SARJ304"]
    assert [(finding.line, finding.code) for finding in findings] == [(3, "SARJ304")]


@pytest.mark.parametrize(
    "source",
    [
        "terraform show -json plan.out | jq -e '.resource_changes | length > 0'\n",
        "curl -fsS https://service.test/health | jq -e '.healthy == true'\n",
        "grep -q permissions workflow.yml\n",
        "# grep -q resource iac/main.tf\n",
    ],
)
def test_shell_iac_source_rule_allows_structured_runtime_near_misses(tmp_path: Path, source: str) -> None:
    path = _write(tmp_path / "tests" / "policy.test.sh", source)
    assert "SARJ304" not in _codes(path, root=tmp_path)


@pytest.mark.parametrize(
    ("assignment", "expected"),
    [
        ('plan="$(terraform plan -var-file=ci.tfvars)"', 0),
        ("plan=$(tofu plan -var-file=ci.tfvars) || exit 1", 0),
        ('plan="$(printf local.x | "$packer_bin" console "$template")"', 0),
        ('plan="$(PLUGINS="$root" "${PACKER_BIN}" plugins required "$template")"', 0),
        ("plan=iac/main.tf\nplan=plan.json", 0),
        ("plan=$(cat iac/main.tf)\nplan=plan.json", 0),
        ('plan="$("$bin_dir/terraform" plan -var-file=ci.tfvars)"', 0),
        ('plan="$(terraform fmt - < iac/main.tf)"', 1),
        ('plan="$(terraform version) $(cat iac/main.tf)"', 1),
        ('plan="$(terraform validate `cat iac/main.tf` iac/main.tf)"', 1),
        ('plan="$(packer fmt -write=false "$template")"', 1),
        ('plan="$(sed -n /open/p "$template")"', 1),
        ('plan="$(terraform validate; cat iac/main.tf)"', 1),
        ('plan="$(grep "open | terraform plan" iac/main.tf)"', 1),
        ('plan="$("$TERRAFORM_DIR"/extract iac/main.tf)"', 1),
        ('plan="$(terraform output -raw directory)/main.tf"', 1),
        ('plan="$(terraform output -raw path)" || plan=iac/main.tf', 1),
        ('plan="$(./locate)" || plan=iac/main.tf', 1),
        ('plan="$(terraform plan -var-file=ci.tfvars)"\nplan="$(realpath iac/main.tf)"', 1),
    ],
)
def test_shell_iac_source_rule_allows_evaluated_output(tmp_path: Path, assignment: str, expected: int) -> None:
    path = _write(
        tmp_path / "tests" / "policy.test.sh",
        f'template=packer/image.pkr.hcl\n{assignment}\ngrep -q open "$plan" <<< "$plan"\n',
    )
    findings = textlint.check_paths([str(path)], root=tmp_path, rule_ids=frozenset({"iac-source-coupled-test"}))
    assert len(findings) == expected


def test_shell_iac_source_rule_skips_non_tests_and_rejects_malformed_shell(tmp_path: Path) -> None:
    helper = _write(tmp_path / "scripts" / "deploy.sh", "grep resource iac/main.tf\n")
    malformed = _write(tmp_path / "tests" / "bad.test.sh", "grep 'unterminated iac/main.tf\n")
    assert "SARJ304" not in _codes(helper, root=tmp_path)
    with pytest.raises(ShellSyntaxError, match="reached EOF"):
        _codes(malformed, root=tmp_path)


@pytest.mark.parametrize(("substantive", "expected"), [(199, False), (200, True), (201, True)])
def test_large_shell_program_uses_a_fixed_substantive_line_boundary(
    tmp_path: Path, substantive: int, expected: bool
) -> None:
    path = _write(tmp_path / "release.sh", "#!/bin/sh\n# rationale\n\n" + "run_step\n" * substantive)

    findings = [item for item in textlint.check_paths([str(path)], root=tmp_path) if item.code == "SARJ311"]

    assert bool(findings) is expected
    if findings:
        assert findings[0].line == 4
        assert "fully annotated Python" in findings[0].message


def test_large_shell_program_excludes_heredoc_bodies_and_supports_extensionless_shebangs(tmp_path: Path) -> None:
    path = _write(
        tmp_path / "release",
        "#!/usr/bin/env -S bash -eu\ncat <<'FIRST' <<- SECOND\n"
        + "payload\n" * 250
        + "FIRST\n"
        + "\tpayload\n" * 250
        + '\tSECOND\nexec python -m tools.release "$@"\n',
    )

    assert textlint.shell_dialect(path) == "bash"
    assert "SARJ311" not in _codes(path, root=tmp_path)


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        pytest.param("SWEEP='\n" + "return 1\n" * 250 + '\'\nredis-cli EVAL "$SWEEP" 0\n', False, id="embedded-lua"),
        pytest.param('body="\n' + "a line of text\n" * 250 + '"\nsend "$body"\n', False, id="message-text"),
        pytest.param("run_step 'one argument'\n" * 200, True, id="single-line-strings"),
        pytest.param('result="$(\n' + "run_step\n" * 199 + ')"\n', True, id="quoted-command-substitution"),
        pytest.param("mask=$((1 << 3))\n" + "run_step\n" * 199, True, id="shift-is-not-a-heredoc"),
        pytest.param("awk '/<<EOF/'\n" + "run_step\n" * 199, True, id="quoted-heredoc-text"),
        pytest.param('text="$(cat <<EOF\n' + "it's \"\n" * 250 + 'EOF\n)"\nsend "$text"\n', False, id="nested-heredoc"),
        pytest.param("echo don\\'t # it's fine\n" * 200, True, id="escaped-and-commented-quotes"),
        pytest.param('y="${x//\'"\'/_}"\n' + "run_step\n" * 199, True, id="quote-inside-an-expansion"),
        pytest.param('x="`sed \'s/"//\' f`"\n' + "run_step\n" * 199, True, id="quote-inside-backticks"),
        pytest.param("__mise_bootstrap() {\n" + "  run_step\n" * 250 + "}\n", False, id="mise-bootstrap"),
        pytest.param("__mise_bootstrap() {\n  :\n}\n" + "run_step\n" * 200, True, id="code-after-mise-bootstrap"),
    ],
)
def test_large_shell_program_counts_only_shell_code(tmp_path: Path, source: str, expected: bool) -> None:
    path = _write(tmp_path / "release.sh", "#!/bin/sh\n" + source)

    assert ("SARJ311" in _codes(path, root=tmp_path)) is expected


def test_large_shell_program_is_warning_only(tmp_path: Path) -> None:
    path = _write(tmp_path / "release.zsh", "#!/bin/zsh\n" + "run_step\n" * 200)

    finding = next(item for item in textlint.check_paths([str(path)], root=tmp_path) if item.code == "SARJ311")

    assert " warning:" in finding.render()


def test_registry_exposes_complete_neutral_rule_metadata() -> None:
    safe_rules = {
        "cloudbuild-contract",
        "commented-out-config",
        "config-comment-wall",
        "exact-config-comment-restatement",
        "hidden-markdown-heading",
        "no-collapsed-secrets-baseline",
        "no-shell-comments",
    }
    assert set(textlint.REGISTRY) == {
        "agent-instruction-budget",
        "baseline-gate-regeneration-command",
        "commented-out-config",
        "cloudbuild-contract",
        "cloudbuild-explicit-logging",
        "compose-port-address",
        "no-shell-comments",
        "config-comment-wall",
        "container-health-start-interval",
        "credential-in-arguments",
        "cronjob-deadline",
        "curl-without-fail",
        "declarative-deployment-boundary",
        "docker-uv-sync-cache",
        "docker-uvicorn-keep-alive-timeout",
        "docker-uvicorn-shutdown-timeout",
        "ephemeral-execution-artifact",
        "exact-config-comment-restatement",
        "gcloud-secret-out-file",
        "gh-list-filter-without-limit",
        "require-download-checksum",
        "require-download-retry",
        "workflow-artifact-missing-files",
        "workflow-artifact-retention",
        "workflow-duplicate-pull-request-push",
        "workflow-job-outlives-cancel",
        "workflow-job-wide-secret",
        "workflow-pull-request-concurrency",
        "workflow-runner-image-version",
        "workflow-setup-node-cache",
        "workflow-setup-python-cache",
        "workflow-setup-terraform-wrapper",
        "workflow-stale-pull-request-base",
        "workflow-terraform-plugin-cache",
        "hidden-markdown-heading",
        "iac-source-coupled-test",
        "large-shell-program",
        "no-collapsed-secrets-baseline",
        "no-pull-request-voice-in-docs",
        "no-tsconfig-strictness-relaxation",
        "no-unsafe-command-argument-interpolation",
        "no-wildcard-secret-read-permission",
        "openapi-generic-schema-name",
        "openapi-operation-id-carries-url",
        "openapi-private-schema-name",
        "openapi-schema-module-path",
        "install-signature-check-disabled",
        "pipefail-grep-quiet",
        "poll-read-ends-wait",
        "pytest-strict-mode",
        "repeated-instruction-text",
        "shell-wait-without-limit",
        "slack-event-text-in-mrkdwn",
        "kotlin-swallowed-cancellation",
        "liveness-probe-timeout",
        "no-bare-python-script-launch",
        "subshell-masked-pipeline-failure",
        "test-file-outside-testpaths",
        "workflow-embedded-program",
        "workflow-token-opens-pull-request",
        "workflow-tool-version-matches-mise",
        "workflow-job-timeout",
        "build-image-digest",
        "wrangler-opennext-html-handling",
    }

    for rule_id, meta in textlint.REGISTRY.items():
        spec = meta.native_spec(rule_id)
        assert spec.key == f"text:{rule_id}"
        assert spec.code == meta.code
        assert spec.summary == meta.description
        assert spec.rationale
        assert spec.remediation
        assert spec.languages
        assert spec.file_patterns
        assert spec.autofix == ("safe" if rule_id in safe_rules else "none")
        assert spec.message_ids == ()
        assert {example.outcome for example in meta.public_examples.values()} == {"match", "no-match"}


def test_text_rule_blocking_flags_match_source_severity() -> None:
    for rule_id, meta in textlint.REGISTRY.items():
        assert meta.blocking is (meta.native_spec(rule_id).default_level is DefaultLevel.ERROR), rule_id


def test_mutable_github_action_is_no_longer_a_textlint_finding(tmp_path: Path) -> None:
    workflow = _write(
        tmp_path / ".github/workflows/ci.yml", "jobs:\n  test:\n    steps:\n      - uses: actions/checkout@v4\n"
    )

    assert "SARJ303" not in _codes(workflow, root=tmp_path)


def test_historical_text_aliases_are_documentation_only() -> None:
    aliases = {alias: rule_id for rule_id, meta in textlint.REGISTRY.items() for alias in meta.aliases}

    assert aliases["ephemeral-ai-artifact"] == "ephemeral-execution-artifact"
    assert set(aliases).isdisjoint(textlint.REGISTRY)


def test_rule_examples_are_private_by_default_and_path_safe() -> None:
    example = RuleExample(
        title="Private config fixture",
        outcome=ExpectedOutcome.NO_MATCH,
        files={"config.toml": "enabled = true\n"},
        focus_path="config.toml",
        expected_count=0,
    )

    assert example.public is False
    with pytest.raises(ValueError, match="safe relative paths"):
        relative_path("../private.toml")


@pytest.mark.parametrize("selected_only", [False, True], ids=["all-rules", "selected-rule"])
def test_public_rule_examples_execute_against_the_real_checker(tmp_path: Path, *, selected_only: bool) -> None:
    for rule_id, meta in textlint.REGISTRY.items():
        for example_id, example in meta.public_examples.items():
            root = tmp_path / rule_id / example_id
            paths: list[str] = []
            for name, source in example.files.items():
                path = _write(root / name, source)
                paths.append(str(path))

            findings = textlint.check_paths(paths, root=root, rule_ids=frozenset({rule_id}) if selected_only else None)
            codes = [finding.code for finding in findings]
            expected = [meta.code] * example.expected_count
            assert codes == expected, f"{rule_id}:{example_id}"


def test_flags_commented_out_yaml(tmp_path: Path) -> None:
    path = _write(tmp_path / "workflow.yml", "# timeout-minutes: 30\ntimeout-minutes: 10\nname: CI\n")
    assert _codes(path) == ["SARJ301"]


def test_flags_indented_commented_out_yaml(tmp_path: Path) -> None:
    path = _write(tmp_path / "workflow.yml", "jobs:\n  # timeout-minutes: 30\n  timeout-minutes: 10\n  build: {}")
    assert _codes(path) == ["SARJ301"]


@pytest.mark.parametrize(
    ("filename", "source"),
    [
        ("workflow.yml", "timeout: 10\n# timeout: 30\n"),
        ("config.toml", '# "timeout" = 30\ntimeout = 10\n'),
        ("settings.jsonc", '{\n  "debug": false,\n  // "debug": true\n}\n'),
    ],
    ids=["active-before-yaml", "normalized-quoted-toml-key", "active-before-jsonc"],
)
def test_flags_single_commented_assignment_adjacent_to_exact_active_key(
    tmp_path: Path, filename: str, source: str
) -> None:
    path = _write(tmp_path / filename, source)

    assert _codes(path) == ["SARJ301"]


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("# contents: write allows the action(s) to create github releases\ncontents: write\n", []),
        ("# contents: write is required here\ncontents: write # tags\n", []),
        ("# hostNetwork: true prevents a pod IP from being allocated\nhostNetwork: true\n", []),
        ("timeout: 10\n# timeout: 10 is plenty\n", []),
        ("# contents: read\ncontents: write\n", ["SARJ301"]),
        ("# contents: read is not enough\ncontents: write\n", ["SARJ301"]),
        ("# contents: write always\ncontents: write\n", ["SARJ301"]),
        ("# timeout: 100 is plenty\ntimeout: 10\n", ["SARJ301"]),
        ("# run: make test lint\nrun: make\n", ["SARJ301"]),
        ("# name: Deploy to the cluster\nname: Deploy\n", ["SARJ301"]),
    ],
)
def test_sentence_about_the_active_entry_is_not_disabled_config(
    tmp_path: Path, source: str, expected: list[str]
) -> None:
    path = _write(tmp_path / "workflow.yml", source)
    assert [code for code in _codes(path) if code == "SARJ301"] == expected


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("# NOTE: The first run fills the cache.\n# NOTE: Later runs read it.\n- run: make\n", []),
        ("# NOTE: The first run fills the cache.\n# timeout: 20\ntimeout: 10\n", ["SARJ301"]),
        ("# note: value\n# retries: 2\ntimeout: 10\n", ["SARJ301"]),
        ("# note: value\nnote: other\n", ["SARJ301"]),
        ("# NOTES: value\n# NOTES_DIR: docs\ntimeout: 10\n", ["SARJ301"]),
    ],
    ids=["prose", "disabled-key-below-prose", "lowercase-keys", "lowercase-adjacent-key", "uppercase-keys"],
)
def test_capital_note_is_prose_only_without_disabled_keys(tmp_path: Path, source: str, expected: list[str]) -> None:
    path = _write(tmp_path / "workflow.yml", source)
    assert [code for code in _codes(path) if code == "SARJ301"] == expected


@pytest.mark.parametrize(
    ("filename", "source"),
    [
        ("config.toml", "# timeout = 30\ntimeout = 10\n"),
        ("config.jsonc", '{\n  // "debug": true,\n  "debug": false\n}\n'),
    ],
    ids=["toml", "jsonc"],
)
def test_flags_commented_out_syntax_in_each_supported_config_format(tmp_path: Path, filename: str, source: str) -> None:
    path = _write(tmp_path / filename, source)
    assert _codes(path) == ["SARJ301"]


def test_ignores_documented_config_examples(tmp_path: Path) -> None:
    config = _write(tmp_path / "config.toml", "# Default:\n# timeout = 30\ntimeout = 10\n")
    assert _codes(config) == []


@pytest.mark.parametrize(
    "filename",
    ["service.conf", "service.ini", "service.properties", "setup.sh", "Makefile", "Dockerfile"],
    ids=["conf", "ini", "properties", "shell", "make", "docker"],
)
def test_ignores_unsupported_commented_config_dialects(tmp_path: Path, filename: str) -> None:
    path = _write(tmp_path / filename, "# timeout = 30\n# retries = 2\ntimeout = 10\n")

    assert [code for code in _codes(path) if code != "SARJ325"] == []


@pytest.mark.parametrize(
    "source",
    [
        "# Optional:\n# timeout = 30\ntimeout = 10\n",
        "# Example values:\n# timeout = 30\n# retries = 2\n",
        "# Local development settings\n# timeout = 30\n# retries = 2\n",
        "# timeout = 30\n# Local development settings\n# retries = 2\n",
        "# timeout = 30\n# retries = 2\n# Local development settings\n",
    ],
    ids=["optional", "example", "prose-before", "prose-between", "prose-after"],
)
def test_preserves_documented_or_explained_config_blocks(tmp_path: Path, source: str) -> None:
    path = _write(tmp_path / "config.toml", source)

    assert _codes(path) == []


@pytest.mark.parametrize(
    "source",
    [
        "# See RFC 9110 for retry semantics\n# timeout: 30\n# retries: 2\n",
        "# timeout: 30\n# Keep this because the upstream service is slow\n# retries: 2\n",
        "# endpoint: https://api.example.test\nendpoint: https://backup.example.test\n",
    ],
    ids=["reference", "rationale", "protected-value"],
)
def test_preserves_protected_config_comment_blocks(tmp_path: Path, source: str) -> None:
    path = _write(tmp_path / "workflow.yml", source)

    assert _codes(path) == []


def test_tool_directive_does_not_hide_disabled_config_block(tmp_path: Path) -> None:
    path = _write(
        tmp_path / "workflow.yml",
        "# yamllint disable rule:line-length\n# timeout-minutes: 30\n# retries: 2\nname: CI\n",
    )

    assert _codes(path) == ["SARJ301"]


def test_config_shaped_tool_directive_is_not_reported_as_disabled_config(tmp_path: Path) -> None:
    path = _write(
        tmp_path / "workflow.yml", "# renovate: datasource=docker\n# timeout-minutes: 30\n# retries: 2\nname: CI\n"
    )

    findings = [finding for finding in textlint.check_paths([str(path)]) if finding.code == "SARJ301"]

    assert [(finding.line, finding.code) for finding in findings] == [(2, "SARJ301")]


def test_config_shaped_tool_directive_does_not_hide_adjacent_alternative(tmp_path: Path) -> None:
    path = _write(
        tmp_path / "workflow.yml", "# renovate: datasource=docker\n# timeout-minutes: 30\ntimeout-minutes: 10\n"
    )

    findings = [finding for finding in textlint.check_paths([str(path)]) if finding.code == "SARJ301"]

    assert [(finding.line, finding.code) for finding in findings] == [(2, "SARJ301")]


@pytest.mark.parametrize(
    "source",
    [
        "# Optional: Add a sentence\n# description: Custom description\n",
        "# Required: field list\n# Optional: other\n",
    ],
    ids=["optional-example", "required-optional-field-list"],
)
def test_preserves_title_cased_yaml_documentation_labels(tmp_path: Path, source: str) -> None:
    path = _write(tmp_path / "workflow.yml", source)

    assert _codes(path) == []


@pytest.mark.parametrize(
    "source",
    [
        "# timeout: 30\nname: CI\n",
        "# timeout: 30\n",
        "  # timeout: 30\ntimeout: 10\n",
        "# Timeout: 30\ntimeout: 10\n",
    ],
    ids=["different-adjacent-key", "end-of-file", "different-indent", "different-case"],
)
def test_ignores_uncorroborated_single_commented_assignment(tmp_path: Path, source: str) -> None:
    path = _write(tmp_path / "workflow.yml", source)

    assert _codes(path) == []


@pytest.mark.parametrize(
    "source",
    [
        "# timeout: 30\n#\n# retries: 2\n",
        "# timeout: 30\n  # retries: 2\n",
    ],
    ids=["blank-comment", "indent-change"],
)
def test_comment_block_boundaries_do_not_combine_ambiguous_assignments(tmp_path: Path, source: str) -> None:
    path = _write(tmp_path / "workflow.yml", source)

    assert _codes(path) == []


def test_protects_config_rationale_and_tool_directives(tmp_path: Path) -> None:
    path = _write(
        tmp_path / "workflow.yml",
        "# yamllint disable rule:line-length\n"
        "# Keep one worker because upstream rejects parallel uploads\n"
        "concurrency: 1\n",
    )
    assert _codes(path) == []


def test_ignores_comments_inside_yaml_block_scalars(tmp_path: Path) -> None:
    path = _write(tmp_path / "workflow.yml", "script: |\n  # timeout-minutes: 30\n  # retries: 2\nname: CI\n")
    assert _codes(path) == []


@pytest.mark.parametrize("indicator", ["|", ">"], ids=["literal", "folded"])
def test_yaml_block_scalar_mask_ends_before_following_comment_block(tmp_path: Path, indicator: str) -> None:
    path = _write(
        tmp_path / "workflow.yml",
        f"script: {indicator}\n  # timeout-minutes: 30\n  # retries: 2\n# timeout-minutes: 30\n# retries: 2\n",
    )

    findings = [finding for finding in textlint.check_paths([str(path)]) if finding.code == "SARJ301"]

    assert [(finding.line, finding.code) for finding in findings] == [(4, "SARJ301")]


@pytest.mark.parametrize(
    "source",
    [
        'template: "\n# timeout: 30\n# retries: 2\n"\n',
        "template: '\n# timeout: 30\n# retries: 2\n'\n",
    ],
    ids=["double-quoted", "single-quoted"],
)
def test_ignores_comment_shapes_inside_multiline_yaml_strings(tmp_path: Path, source: str) -> None:
    path = _write(tmp_path / "workflow.yml", source)

    assert _codes(path) == []


@pytest.mark.parametrize(
    "source",
    [
        'template = """\n# timeout = 30\n# retries = 2\n"""\n',
        "template = '''\n# timeout = 30\n# retries = 2\n'''\n",
    ],
    ids=["basic", "literal"],
)
def test_ignores_comment_shapes_inside_multiline_toml_strings(tmp_path: Path, source: str) -> None:
    path = _write(tmp_path / "config.toml", source)

    assert _codes(path) == []


def test_ignores_long_escaped_basic_multiline_toml_payload(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    escaped_payload = "\\\\" * 2_048 + '\\"' * 3
    _write(path, f'template = """\n{escaped_payload}\n# timeout = 30\n# retries = 2\n"""\n')

    assert _codes(path) == []


def test_long_escaped_basic_multiline_toml_does_not_hide_later_disabled_settings(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    escaped_payload = "\\\\" * 2_048 + '\\"' * 3
    _write(path, f'template = """\n{escaped_payload}\n"""\n# timeout = 30\n# retries = 2\n')

    assert _codes(path) == ["SARJ301"]


def test_basic_multiline_toml_backslash_continuation_masks_comment_shapes(tmp_path: Path) -> None:
    path = _write(
        tmp_path / "config.toml", 'template = """continued\\\n    value\n# timeout = 30\n# retries = 2\n"""\n'
    )

    assert _codes(path) == []


def test_escaped_backslash_before_toml_delimiter_does_not_hide_later_settings(tmp_path: Path) -> None:
    path = _write(tmp_path / "config.toml", 'template = """escaped-backslash\\\\"""\n# timeout = 30\n# retries = 2\n')

    assert _codes(path) == ["SARJ301"]


@pytest.mark.parametrize(
    "source",
    [
        'template = """\nvalue\\',
        'template = """\n# timeout = 30\n# retries = 2\n',
    ],
    ids=["dangling-escape", "unclosed-triple"],
)
def test_malformed_basic_multiline_toml_abstains(tmp_path: Path, source: str) -> None:
    path = _write(tmp_path / "config.toml", source)

    assert _codes(path) == []


@pytest.mark.parametrize(
    "prefix",
    [
        'marker = \'"""\'\n',
        "marker = \"'''\"\n",
        '# delimiter text: """\n\n',
    ],
    ids=["double-delimiter-in-literal", "literal-delimiter-in-basic", "delimiter-in-comment"],
)
def test_toml_quote_mask_does_not_hide_later_comment_block(tmp_path: Path, prefix: str) -> None:
    path = _write(tmp_path / "config.toml", f"{prefix}# timeout = 30\n# retries = 2\n")

    assert _codes(path) == ["SARJ301"]


def test_collapses_a_commented_out_config_block(tmp_path: Path) -> None:
    path = _write(tmp_path / "workflow.yml", "# timeout-minutes: 30\n# retries: 2\nname: CI\n")
    assert _codes(path) == ["SARJ301"]


def test_collapses_commented_config_block_to_one_leader(tmp_path: Path) -> None:
    path = _write(tmp_path / "workflow.yml", "# timeout-minutes: 30\n# retries: 2\n# workers: 1\nname: CI\n")

    findings = [finding for finding in textlint.check_paths([str(path)]) if finding.code == "SARJ301"]

    assert [(finding.line, finding.code) for finding in findings] == [(1, "SARJ301")]


def test_collapses_repeated_config_narration(tmp_path: Path) -> None:
    path = _write(
        tmp_path / "workflow.yml",
        "# Set build name\nname: build\n"
        "# Run build command\nrun: make build\n"
        "# Set deploy image\nimage: app\n"
        "# Run deploy command\ncommand: deploy\n",
    )
    assert _codes(path) == ["SARJ300"]


@pytest.mark.parametrize(
    ("filename", "source"),
    [
        (
            "config.toml",
            (
                '# Set build name\nname = "build"\n# Define build image\nimage = "app"\n'
                '# Configure deploy target\ntarget = "prod"\n# Set deploy command\ncommand = "deploy"\n'
            ),
        ),
        (
            "config.jsonc",
            (
                '{\n  // Set build name\n  "name": "build",\n  // Define build image\n  "image": "app",\n'
                '  // Configure deploy target\n  "target": "prod",\n  // Set deploy command\n  "command": "deploy"\n}\n'
            ),
        ),
    ],
    ids=["toml", "jsonc"],
)
def test_config_wall_supports_each_parsed_config_format(tmp_path: Path, filename: str, source: str) -> None:
    path = _write(tmp_path / filename, source)

    assert _codes(path) == ["SARJ300"]


def test_config_wall_ignores_narrated_shell_phases(tmp_path: Path) -> None:
    path = _write(
        tmp_path / "test-api.sh",
        '# Test fraud alert\necho "fraud alert"\n'
        '# Check error response\necho "$response"\n'
        '# Get first item\nitem="first"\n'
        "# Install system packages\napt-get install curl\n",
    )

    assert [code for code in _codes(path) if code != "SARJ325"] == []


@pytest.mark.parametrize("separator", ["\n", "---\n"], ids=["blank-line", "yaml-document"])
def test_config_wall_does_not_cross_physical_or_document_boundaries(tmp_path: Path, separator: str) -> None:
    path = _write(
        tmp_path / "workflow.yml",
        "# Set first name\nfirst_name: first\n# Set second name\nsecond_name: second\n"
        f"{separator}"
        "# Set third name\nthird_name: third\n# Set fourth name\nfourth_name: fourth\n",
    )

    assert _codes(path) == []


@pytest.mark.parametrize(
    ("filename", "source"),
    [
        (
            "workflow.yml",
            (
                "first:\n  # Set first name\n  first_name: first\n  # Set first image\n  first_image: app\n"
                "second:\n  # Set second name\n  second_name: second\n  # Set second image\n  second_image: app\n"
            ),
        ),
        (
            "config.jsonc",
            (
                '{\n  "first": {\n    // Set first name\n    "first_name": "first",\n'
                '    // Set first image\n    "first_image": "app"\n  },\n  "second": {\n'
                '    // Set second name\n    "second_name": "second",\n'
                '    // Set second image\n    "second_image": "app"\n  }\n}\n'
            ),
        ),
        (
            "config.toml",
            (
                '[first]\n# Set first name\nfirst_name = "first"\n# Set first image\nfirst_image = "app"\n'
                '[second]\n# Set second name\nsecond_name = "second"\n# Set second image\nsecond_image = "app"\n'
            ),
        ),
    ],
    ids=["yaml-sibling-objects", "jsonc-sibling-objects", "toml-tables"],
)
def test_config_wall_does_not_cross_configuration_owners(tmp_path: Path, filename: str, source: str) -> None:
    path = _write(tmp_path / filename, source)

    assert _codes(path) == []


def test_config_wall_keeps_same_owner_entries_together(tmp_path: Path) -> None:
    path = _write(
        tmp_path / "workflow.yml",
        "service:\n"
        "  # Set build name\n  build_name: build\n"
        "  # Set build image\n  build_image: app\n"
        "  # Set deploy target\n  deploy_target: prod\n"
        "  # Set deploy command\n  deploy_command: deploy\n",
    )

    assert _codes(path) == ["SARJ300"]


@pytest.mark.parametrize("code", ["SARJ301", "SARJ306"], ids=["different-rule", "neighbor-rule"])
def test_only_exact_config_wall_suppression_hides_the_leader(tmp_path: Path, code: str) -> None:
    path = tmp_path / "workflow.yml"
    path.write_text(
        f"# sarj-noqa: {code}\n"
        "# Set build name\nname: build\n"
        "# Set build command\ncommand: build\n"
        "# Set deploy image\nimage: deploy\n"
        "# Set deploy target\ntarget: deploy\n"
    )

    assert _codes(path) == ["SARJ300"]


def test_exact_config_wall_suppression_hides_the_leader(tmp_path: Path) -> None:
    path = tmp_path / "workflow.yml"
    path.write_text(
        "# sarj-noqa: SARJ300\n"
        "# Set build name\nname: build\n"
        "# Set build command\ncommand: build\n"
        "# Set deploy image\nimage: deploy\n"
        "# Set deploy target\ntarget: deploy\n"
    )

    assert _codes(path) == []


def test_exact_jsonc_config_wall_suppression_hides_the_leader(tmp_path: Path) -> None:
    path = tmp_path / "config.jsonc"
    path.write_text(
        "{\n  // sarj-noqa: SARJ300\n"
        '  // Set build name\n  "name": "build",\n'
        '  // Set build command\n  "command": "build",\n'
        '  // Set deploy image\n  "image": "deploy",\n'
        '  // Set deploy target\n  "target": "deploy"\n}\n'
    )

    assert _codes(path) == []


@pytest.mark.parametrize("action", ["Create", "Publish", "Validate"], ids=str.lower)
def test_substantive_config_action_must_appear_in_adjacent_entry(tmp_path: Path, action: str) -> None:
    path = _write(
        tmp_path / "workflow.yml",
        f"# {action} build name\nname: build\n"
        f"# {action} build image\nimage: build\n"
        f"# {action} deploy target\ntarget: deploy\n"
        f"# {action} deploy command\ncommand: deploy\n",
    )

    assert _codes(path) == []


def test_substantive_config_action_restatement_is_still_weak(tmp_path: Path) -> None:
    path = _write(
        tmp_path / "workflow.yml",
        "# Validate build name\nvalidate_name: build\n"
        "# Create build image\ncreate_image: build\n"
        "# Publish deploy target\npublish_target: deploy\n"
        "# Run deploy command\nrun: deploy\n",
    )

    assert _codes(path) == ["SARJ300"]


@pytest.mark.parametrize(
    ("filename", "source"),
    [
        (
            "workflow.yml",
            (
                "template: |\n  # Set build name\n  name: build\n  # Set build image\n  image: app\n"
                "  # Set deploy target\n  target: prod\n  # Set deploy command\n  command: deploy\n"
            ),
        ),
        (
            "config.toml",
            (
                'template = """\n# Set build name\nname = "build"\n# Set build image\nimage = "app"\n'
                '# Set deploy target\ntarget = "prod"\n# Set deploy command\ncommand = "deploy"\n"""\n'
            ),
        ),
    ],
    ids=["yaml", "toml"],
)
def test_config_wall_ignores_comments_inside_multiline_literals(tmp_path: Path, filename: str, source: str) -> None:
    path = _write(tmp_path / filename, source)

    assert _codes(path) == []


@pytest.mark.parametrize(
    ("filename", "source"),
    [
        (
            "workflow.yml",
            (
                "# Code generated by SchemaTool.\n# DO NOT EDIT.\n"
                "# Set build name\nname: build\n# Set build image\nimage: app\n"
                "# Set deploy target\ntarget: prod\n# Set deploy command\ncommand: deploy\n"
            ),
        ),
        (
            "config.toml",
            (
                "# Generated by ConfigTool; do not hand-edit.\n"
                '# Set build name\nname = "build"\n# Set build image\nimage = "app"\n'
                '# Set deploy target\ntarget = "prod"\n# Set deploy command\ncommand = "deploy"\n'
            ),
        ),
        (
            "config.jsonc",
            (
                "/* Code generated by ConfigTool.\n * Do not edit.\n */\n{\n"
                '  // Set build name\n  "name": "build",\n  // Set build image\n  "image": "app",\n'
                '  // Set deploy target\n  "target": "prod",\n'
                '  // Set deploy command\n  "command": "deploy"\n}\n'
            ),
        ),
    ],
    ids=["yaml", "toml", "jsonc"],
)
def test_config_wall_ignores_strong_generated_headers(tmp_path: Path, filename: str, source: str) -> None:
    path = _write(tmp_path / filename, source)

    assert "SARJ300" not in _codes(path)


@pytest.mark.parametrize(
    "header",
    [
        "# Generated by ConfigTool.\n",
        "# Generated values are documented here.\n# Do not edit these defaults casually.\n",
        "# Auto-generated values are documented here; do not edit these defaults casually.\n",
        "# Do not edit the generated identifier below.\n",
    ],
    ids=["no-hands-off", "generated-values", "auto-generated-values", "value-instruction"],
)
def test_config_wall_does_not_treat_near_generated_markers_as_file_ownership(tmp_path: Path, header: str) -> None:
    path = _write(
        tmp_path / "workflow.yml",
        f"{header}\n# Set build name\nname: build\n# Set build image\nimage: app\n"
        "# Set deploy target\ntarget: prod\n# Set deploy command\ncommand: deploy\n",
    )

    assert "SARJ300" in _codes(path)


def test_generated_marker_inside_multiline_data_does_not_hide_authored_wall(tmp_path: Path) -> None:
    path = _write(
        tmp_path / "workflow.yml",
        "template: |\n  # Code generated by ConfigTool.\n  # DO NOT EDIT.\n  payload\n"
        "# Set build name\nname: build\n# Set build image\nimage: app\n"
        "# Set deploy target\ntarget: prod\n# Set deploy command\ncommand: deploy\n",
    )

    assert "SARJ300" in _codes(path)


def test_generated_header_exclusion_preserves_only_commented_out_config(tmp_path: Path) -> None:
    path = _write(
        tmp_path / "workflow.yml",
        "# Code generated by ConfigTool.\n# DO NOT EDIT.\n\n"
        "# old_name: old\n# old_image: app\n\n"
        "# Retry count is 3\nretry_count: 3\n\n"
        "# Set build name\nname: build\n# Set build image\nimage: app\n"
        "# Set deploy target\ntarget: prod\n# Set deploy command\ncommand: deploy\n",
    )

    assert _codes(path) == ["SARJ301"]


@pytest.mark.parametrize(
    ("filename", "source"),
    [
        ("workflow.yml", "name: [unterminated\n# Set build name\nname: build\n"),
        ("config.toml", '# Set build name\nname = "unterminated\n'),
        ("config.jsonc", '{ // Set build name\n "name": invalid }\n'),
    ],
    ids=["yaml", "toml", "jsonc"],
)
def test_config_wall_abstains_on_invalid_source(tmp_path: Path, filename: str, source: str) -> None:
    path = _write(tmp_path / filename, source)

    assert "SARJ300" not in _codes(path)


def test_config_wall_requires_four_attached_comments(tmp_path: Path) -> None:
    path = _write(
        tmp_path / "workflow.yml",
        "# Set build name\nname: build\n# Run build command\nrun: make build\n# Set deploy image\nimage: app\n",
    )
    assert _codes(path) == []


def test_config_wall_requires_three_weak_comments(tmp_path: Path) -> None:
    path = _write(
        tmp_path / "workflow.yml",
        "# Set build name\nname: build\n"
        "# Run build command\nrun: make build\n"
        "# Application lifecycle owner\nimage: app\n"
        "# Deployment entry point\ncommand: deploy\n",
    )
    assert _codes(path) == []


def test_config_wall_requires_75_percent_weak_comments(tmp_path: Path) -> None:
    path = _write(
        tmp_path / "workflow.yml",
        "# Set build name\nname: build\n"
        "# Run build command\nrun: make build\n"
        "# Set deploy image\nimage: app\n"
        "# Deployment entry point\ncommand: deploy\n"
        "# Release lifecycle owner\ntarget: production\n",
    )
    assert _codes(path) == []


def test_config_wall_flags_three_weak_comments_out_of_four(tmp_path: Path) -> None:
    path = _write(
        tmp_path / "workflow.yml",
        "# Set build name\nname: build\n"
        "# Run build command\nrun: make build\n"
        "# Set deploy image\nimage: app\n"
        "# Deployment entry point\ncommand: deploy\n",
    )
    findings = textlint.check_paths([str(path)])
    assert [finding.code for finding in findings] == ["SARJ300"]
    assert "3 narrated entries" in findings[0].message


def test_rationale_comments_count_against_wall_ratio(tmp_path: Path) -> None:
    path = _write(
        tmp_path / "workflow.yml",
        "# Set build name\nname: build\n"
        "# Run build command\nrun: make build\n"
        "# Keep the timeout because upstream can stall\ntimeout: 30\n"
        "# Set deploy image\nimage: app\n"
        "# Run deploy command\ncommand: deploy\n"
        "# Keep one worker because uploads race\nconcurrency: 1\n",
    )
    assert _codes(path) == []


def test_groups_narration_across_multiline_sibling_entries(tmp_path: Path) -> None:
    path = _write(
        tmp_path / "workflow.yml",
        "# Set build job\n"
        "build_job:\n  image: node\n  script:\n    - npm ci\n    - npm build\n"
        "# Set test job\n"
        "test_job:\n  image: node\n  script:\n    - npm test\n"
        "# Set deploy job\n"
        "deploy_job:\n  image: node\n  script:\n    - npm deploy\n"
        "# Set publish job\n"
        "publish_job:\n  image: node\n  script:\n    - npm publish\n",
    )
    assert _codes(path) == ["SARJ300"]


def test_config_wall_requires_comments_attached_to_entries(tmp_path: Path) -> None:
    path = _write(
        tmp_path / "workflow.yml",
        "# Set build name\n\nname: build\n"
        "# Run build command\n\nrun: make build\n"
        "# Set deploy image\n\nimage: app\n"
        "# Run deploy command\n\ncommand: deploy\n",
    )
    assert _codes(path) == []


def test_config_wall_does_not_combine_different_indentation_levels(tmp_path: Path) -> None:
    path = _write(
        tmp_path / "workflow.yml",
        "# Set build name\nname: build\n"
        "# Run build command\nrun: make build\n"
        "  # Set deploy image\n  image: app\n"
        "  # Run deploy command\n  command: deploy\n",
    )
    assert _codes(path) == []


@pytest.mark.parametrize(
    "protected_comment",
    [
        "# yamllint disable rule:line-length",
        "# See RFC 9110 for retry semantics",
        "# Keep one worker because uploads are serialized",
        "# Invariant: the deployment name is immutable",
        "# The timeout is 30 sec",
        "# Compatibility with legacy runners",
        "# Upstream rejects parallel uploads",
    ],
    ids=["directive", "reference", "rationale", "invariant", "unit", "compatibility", "upstream"],
)
def test_config_wall_protects_high_signal_comments(tmp_path: Path, protected_comment: str) -> None:
    path = _write(
        tmp_path / "workflow.yml",
        "# Set build name\nname: build\n"
        "# Run build command\nrun: make build\n"
        "# Application lifecycle owner\nimage: app\n"
        f"{protected_comment}\ncommand: deploy\n",
    )
    assert _codes(path) == []


def test_flags_jsonc_block_comment_and_toml_section(tmp_path: Path) -> None:
    jsonc = _write(tmp_path / "settings.jsonc", '{\n  /* "debug": true */\n  "debug": false\n}\n')
    toml = _write(tmp_path / "settings.toml", "# [debug]\n# enabled = true\n")
    assert _codes(jsonc) == ["SARJ301"]
    assert _codes(toml) == ["SARJ301"]


def test_flags_multiline_jsonc_block_with_two_properties(tmp_path: Path) -> None:
    path = _write(tmp_path / "settings.jsonc", '/*\n * "debug": true,\n * "retries": 2\n */\n{}\n')

    assert _codes(path) == ["SARJ301"]


def test_preserves_explanatory_prose_inside_jsonc_block_comment(tmp_path: Path) -> None:
    path = _write(
        tmp_path / "settings.jsonc", '/*\n * Optional settings:\n * "debug": true,\n * "retries": 2\n */\n{}\n'
    )

    assert _codes(path) == []


def test_jsonc_requires_quoted_property_syntax(tmp_path: Path) -> None:
    path = _write(tmp_path / "settings.jsonc", "{\n  // debug: true\n  // retries: 2\n}\n")

    assert _codes(path) == []


@pytest.mark.parametrize(
    "source",
    [
        "# timeout: 30\n# retries: 2\n",
        "# timeout = bare prose\n# retries = also prose\n",
        "# [debug]\n# enabled:\n",
    ],
    ids=["yaml-separators", "invalid-bare-values", "malformed-table-body"],
)
def test_toml_requires_parseable_commented_config(tmp_path: Path, source: str) -> None:
    path = _write(tmp_path / "settings.toml", source)

    assert _codes(path) == []


def test_manifest_can_exclude_documented_template_config(tmp_path: Path) -> None:
    _write(tmp_path / ".sarj-standards.toml", '[text]\nexclude = ["templates/**"]\n')
    templates = tmp_path / "templates"
    config = _write(templates / "values.yaml", "# timeout: 30\n# retries: 2\n")
    assert _codes(config, root=tmp_path) == []


def test_manifest_exclusion_applies_to_artifact_findings(tmp_path: Path) -> None:
    _write(tmp_path / ".sarj-standards.toml", '[text]\nexclude = ["docs/backups/**"]\n')
    artifact = _write(tmp_path / "docs" / "backups" / "README.md", "# Archived operational reference\n")

    assert _codes(artifact, root=tmp_path) == []


def test_manifest_is_read_once_per_textlint_run(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    manifest = _write(
        tmp_path / ".sarj-standards.toml", '[artifacts]\ndurable = ["docs/**"]\n[text]\nexclude = ["templates/**"]\n'
    )
    config = _write(tmp_path / "values.yaml", "enabled: true\n")
    real_read_text = Path.read_text
    callback_state = _CallbackState(manifest_reads=0)

    def recording_read_text(
        path: Path, encoding: str | None = None, errors: str | None = None, *, newline: str | None = None
    ) -> str:
        if path == manifest:
            callback_state.manifest_reads += 1
        return real_read_text(path, encoding=encoding, errors=errors, newline=newline)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- global file reads are counted to verify cache behavior.
        Path, "read_text", recording_read_text
    )

    assert textlint.check_paths([str(config)], root=tmp_path) == []
    assert callback_state.manifest_reads == 1


@pytest.mark.parametrize(
    "filename",
    ["FIX-BRIEF-V3.md", "diagnosis-handoff.md", "project-status.md", "qa-fixlist.md"],
    ids=["brief", "handoff", "status", "qa"],
)
def test_flags_named_ai_execution_artifacts(tmp_path: Path, filename: str) -> None:
    path = _write(tmp_path / filename, "# Temporary execution record\n")
    assert _codes(path, root=tmp_path) == ["SARJ302"]


@pytest.mark.parametrize("filename", ["FIX-BRIEF.md", "docs/backups/README.md", "bugs-found.md"])
def test_artifact_path_alone_does_not_classify_durable_content(tmp_path: Path, filename: str) -> None:
    path = _write(
        tmp_path / filename, "# Maintained operations guide\n\nCurrent deployment commands and recovery contracts.\n"
    )
    assert _codes(path, root=tmp_path) == []


def test_artifact_message_does_not_infer_authorship(tmp_path: Path) -> None:
    path = _write(tmp_path / "FIX-BRIEF.md", "# Temporary execution record\n")
    [finding] = textlint.check_paths([str(path)], root=tmp_path)
    assert "AI" not in finding.message


def test_new_artifact_rule_blocks(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    path = _write(tmp_path / "FIX-BRIEF.md", "# Temporary execution record\n")

    assert textlint.run([str(path)]) == 1
    assert "SARJ302 warning:" not in capsys.readouterr().out


def test_markdown_artifact_suppression_is_exact_code_specific(tmp_path: Path) -> None:
    path = tmp_path / "FIX-BRIEF.md"
    path.write_text("<!-- sarj-noqa: SARJ302 -->\n# Preserved external artifact\n", encoding="utf-8")
    assert _codes(path, root=tmp_path) == []

    path.write_text("<!-- sarj-noqa: SARJ301 -->\n# Temporary execution record\n", encoding="utf-8")
    assert _codes(path, root=tmp_path) == ["SARJ302"]


def test_hidden_markdown_heading_suppression_is_exact_code_specific(tmp_path: Path) -> None:
    path = tmp_path / "README.md"
    hidden = "<!-- ## Retired setup -->\n"
    path.write_text(f"<!-- sarj-noqa: SARJ305 -->\n{hidden}", encoding="utf-8")
    assert _codes(path, root=tmp_path) == []

    path.write_text(f"<!-- sarj-noqa: SARJ302 -->\n{hidden}", encoding="utf-8")
    assert _codes(path, root=tmp_path) == ["SARJ305"]


def test_hidden_markdown_heading_suppression_is_local(tmp_path: Path) -> None:
    path = tmp_path / "README.md"
    path.write_text(
        "<!-- sarj-noqa: SARJ305 -->\n<!-- ## Preserved setup -->\n\n<!-- ## Stale setup -->\n",
        encoding="utf-8",
    )
    assert _codes(path, root=tmp_path) == ["SARJ305"]


def test_exact_config_restatement_suppression_is_local_and_code_specific(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    restatement = "# Retry count is 3\nretry_count = 3\n"
    path.write_text(f"# sarj-noqa: SARJ306\n{restatement}", encoding="utf-8")
    assert _codes(path, root=tmp_path) == []

    path.write_text(f"# sarj-noqa: SARJ301\n{restatement}", encoding="utf-8")
    assert _codes(path, root=tmp_path) == ["SARJ306"]


@pytest.mark.parametrize(
    ("comment", "entry"),
    [
        ("# Retry count is 3", "retry_count = -3"),
        ("# Endpoint is api-v1", 'endpoint = "api_v1"'),
    ],
)
def test_exact_config_restatement_preserves_scalar_punctuation(tmp_path: Path, comment: str, entry: str) -> None:
    path = _write(tmp_path / "config.toml", f"{comment}\n{entry}\n")
    assert _codes(path, root=tmp_path) == []


def test_comment_reduction_rules_preserve_global_blocking_severity(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    markdown = _write(tmp_path / "README.md", "<!-- ## Retired setup -->\n")
    config = _write(tmp_path / "config.toml", "# Retry count is 3\nretry_count = 3\n")
    monkeypatch.chdir(tmp_path)

    assert textlint.run([markdown.name, config.name]) == 1
    output = capsys.readouterr().out
    assert "SARJ305 " in output
    assert "SARJ306 " in output
    assert "SARJ306 warning:" not in output


def test_exact_config_restatement_is_blocking(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _write(tmp_path / "config.toml", "# Retry count is 3\nretry_count = 3\n")
    monkeypatch.chdir(tmp_path)

    assert textlint.run([path.name]) == 1
    assert "SARJ306 " in capsys.readouterr().out


def test_exact_restatements_take_precedence_over_generic_comment_wall(tmp_path: Path) -> None:
    path = _write(
        tmp_path / "config.yaml",
        "# Build name is build\nbuild_name: build\n"
        "# Test name is test\ntest_name: test\n"
        "# Deploy name is deploy\ndeploy_name: deploy\n"
        "# Publish name is publish\npublish_name: publish\n",
    )

    assert _codes(path, root=tmp_path) == ["SARJ306", "SARJ306", "SARJ306", "SARJ306"]


@pytest.mark.parametrize(
    "example",
    [
        "```markdown\n<!-- sarj-noqa: SARJ302 -->\n```",
        "    <!-- sarj-noqa: SARJ302 -->",
        "`<!-- sarj-noqa: SARJ302 -->`",
    ],
)
def test_markdown_suppression_examples_do_not_suppress_real_findings(tmp_path: Path, example: str) -> None:
    path = _write(tmp_path / "FIX-BRIEF.md", f"{example}\n# Temporary execution record\n")

    assert _codes(path, root=tmp_path) == ["SARJ302"]


def test_commented_out_config_is_blocking(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _write(tmp_path / "config.toml", "# timeout = 30\ntimeout = 10\n")
    monkeypatch.chdir(tmp_path)

    finding = next(item for item in textlint.check_paths([path.name]) if item.code == "SARJ301")

    assert "SARJ301 warning:" not in finding.render()
    assert textlint.run([path.name]) == 1
    assert "SARJ301 " in capsys.readouterr().out


def test_shared_runner_preserves_commented_out_config_blocking_exit(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _write(tmp_path / "config.toml", "# timeout = 30\ntimeout = 10\n")
    monkeypatch.chdir(tmp_path)

    assert linting_runner.run([path.name]) == 1
    assert "SARJ301 " in capsys.readouterr().out


def test_flags_change_diary_inside_readme(tmp_path: Path) -> None:
    path = _write(tmp_path / "README.md", "# App\n\n## Fixes + learnings\n\n## Verification passes\n")
    assert _codes(path, root=tmp_path) == ["SARJ302"]


@pytest.mark.parametrize(
    "heading",
    ["Verification pass", "Verification passes", "QA pass", "Implementation status", "Session summary"],
    ids=["verification", "verification-plural", "qa", "implementation-status", "session-status"],
)
def test_flags_repeated_execution_log_headings(tmp_path: Path, heading: str) -> None:
    path = _write(tmp_path / "notes.md", f"# Work\n\n## {heading}\n\n## {heading}\n")
    assert _codes(path, root=tmp_path) == ["SARJ302"]


def test_allows_durable_docs_and_single_verification_section(tmp_path: Path) -> None:
    docs = tmp_path / "docs"
    path = _write(docs / "operations.md", "# Operations\n\n## Verification\nRun `make verify`.\n")
    assert _codes(path, root=tmp_path) == []


@pytest.mark.parametrize(
    "relative",
    [
        "README.md",
        "CHANGELOG.md",
        "CONTRIBUTING.md",
        "SECURITY.md",
        "AGENTS.md",
        "CLAUDE.md",
        ".github/policy.md",
        "architecture/system.md",
        "adr/001-decision.md",
    ],
    ids=[
        "readme",
        "changelog",
        "contributing",
        "security",
        "agents",
        "claude",
        "github",
        "architecture",
        "adr",
    ],
)
def test_allows_durable_markdown_locations(tmp_path: Path, relative: str) -> None:
    path = _write(tmp_path / relative, "# Current design\n")
    assert _codes(path, root=tmp_path) == []


def test_changelog_issue_heading_is_durable(tmp_path: Path) -> None:
    path = _write(tmp_path / "CHANGELOG.md", "# Changelog\n\n## Issues fixed\n\n- Corrected retry behavior.\n")
    assert _codes(path, root=tmp_path) == []


@pytest.mark.parametrize(
    "filename",
    [
        "Dockerfile.nginx",
        "release.dockerfile",
        "workflow.yaml.tftpl",
        "settings.ini",
        ".env.example",
        ".gitattributes",
        "Justfile",
        "tsconfig.json",
        "tsconfig.app.json",
    ],
)
def test_extended_text_file_routing(filename: str) -> None:
    assert textlint.is_text_path(Path(filename))


def test_manifest_can_allow_a_durable_research_report(tmp_path: Path) -> None:
    _write(tmp_path / ".sarj-standards.toml", '[artifacts]\ndurable = ["evidence/**"]\n')
    evidence = tmp_path / "evidence"
    report = _write(evidence / "research-report.md", "# Reproducible benchmark evidence\n")
    assert _codes(report, root=tmp_path) == []


@pytest.mark.parametrize(
    ("filename", "heading"),
    [("FIX-BRIEF.md", "# Fix brief\n"), ("END-TO-END-PLAN.md", "# End-to-end plan\n")],
    ids=["fix-brief", "end-to-end-plan"],
)
def test_durable_directory_does_not_hide_execution_artifacts(tmp_path: Path, filename: str, heading: str) -> None:
    docs = tmp_path / "docs"
    artifact = _write(docs / filename, heading)
    assert _codes(artifact, root=tmp_path) == ["SARJ302"]


def test_flags_strong_change_diary_heading_without_a_second_heading(tmp_path: Path) -> None:
    readme = _write(tmp_path / "README.md", "# App\n\n## What changed this session\n")
    assert _codes(readme, root=tmp_path) == ["SARJ302"]


def test_markdown_fences_do_not_create_artifact_headings(tmp_path: Path) -> None:
    readme = _write(tmp_path / "README.md", "# CLI\n\n```markdown\n## Fixes + learnings\n## Verification passes\n```\n")

    assert _codes(readme, root=tmp_path) == []


def test_tilde_markdown_fences_do_not_create_artifact_headings(tmp_path: Path) -> None:
    readme = _write(tmp_path / "README.md", "# CLI\n\n~~~markdown\n## Fixes + learnings\n## Verification passes\n~~~\n")

    assert _codes(readme, root=tmp_path) == []


def test_long_markdown_fence_is_not_closed_by_a_shorter_example_fence(tmp_path: Path) -> None:
    readme = _write(
        tmp_path / "README.md",
        "# CLI\n\n````markdown\n```markdown\n## Fixes + learnings\n## Verification passes\n```\n````\n",
    )

    assert _codes(readme, root=tmp_path) == []


def test_indented_markdown_code_does_not_create_artifact_headings(tmp_path: Path) -> None:
    readme = _write(tmp_path / "README.md", "# CLI\n\n    ## Fixes + learnings\n    ## Verification passes\n")

    assert _codes(readme, root=tmp_path) == []


def test_matching_sarj_suppression_is_code_specific(tmp_path: Path) -> None:
    config = tmp_path / "config.toml"
    config.write_text(
        "# sarj-noqa: SARJ301\n# timeout = 30\n# retries = 2\n",
        encoding="utf-8",
    )
    assert _codes(config) == []

    config.write_text(
        "# sarj-noqa: SARJ999\n# timeout = 30\n# retries = 2\n",
        encoding="utf-8",
    )
    assert _codes(config) == ["SARJ301"]


def test_custom_durable_paths_extend_builtin_locations(tmp_path: Path) -> None:
    _write(tmp_path / ".sarj-standards.toml", '[artifacts]\ndurable = ["evidence/**"]\n')
    docs = tmp_path / "docs"
    report = _write(docs / "architecture-report.md", "# Maintained architecture\n")

    assert _codes(report, root=tmp_path) == []


def test_flags_large_dated_audit_inside_docs(tmp_path: Path) -> None:
    docs = tmp_path / "docs"
    audit = _write(
        docs / "pagerduty-audit-2026-08.md",
        "# PagerDuty audit — 2026-08-04\n\n"
        "## Inventory\n\n| Object | Count |\n| --- | --- |\n| Services | 4 |\n\n"
        "## Findings\n\n**1. Stale rotation.** Remove it.\n\n"
        "## What was actually changed\n\nThe rotation was replaced.\n\n"
        "## Recommended order of work\n\n1. Remove the stale rotation.\n\n"
        "## Post-change verification\n\nThe API returned the expected state.\n\n"
        + "Evidence captured during the audit.\n"
        * 180,
    )
    assert _codes(audit, root=tmp_path) == ["SARJ302"]


def test_large_architecture_reference_is_not_an_execution_artifact(tmp_path: Path) -> None:
    docs = tmp_path / "docs"
    architecture = _write(
        docs / "ARCHITECTURE.md",
        "# Architecture\n\n## Components\n\nThe API accepts requests and publishes domain events.\n\n"
        + "### Service contract\n\nEach consumer processes one versioned event schema.\n\n" * 80,
    )
    assert _codes(architecture, root=tmp_path) == []


def test_large_document_needs_multiple_artifact_signals(tmp_path: Path) -> None:
    docs = tmp_path / "docs"
    operations = _write(
        docs / "operations-2026-08.md", "# Operations\n\n## Inventory\n\n" + "Current service fact.\n" * 210
    )
    assert _codes(operations, root=tmp_path) == []


def test_large_design_findings_and_actions_need_artifact_provenance(tmp_path: Path) -> None:
    docs = tmp_path / "docs"
    design = _write(
        docs / "database-design.md",
        "# Database design\n\n## Findings\n\n1. Writes need stable keys.\n2. Reads need an index.\n\n"
        "## Action Items\n\nAdd the index during implementation.\n\n"
        + "The maintained design explains a durable constraint.\n"
        * 200,
    )
    assert _codes(design, root=tmp_path) == []


@pytest.mark.parametrize(
    "filename",
    ["BUGS-FOUND.md", "bugs_found.md", "bugs-found-fe.md"],
)
def test_flags_bug_hunt_artifacts_even_in_durable_locations(tmp_path: Path, filename: str) -> None:
    docs = tmp_path / "docs"
    report = _write(docs / filename, "# Bugs found during the testing initiative\n")
    assert _codes(report, root=tmp_path) == ["SARJ302"]


@pytest.mark.parametrize(
    "filename",
    ["bugs-foundation.md", "ladybugs-found.md", "debugs-foundation.md"],
)
def test_bug_hunt_name_requires_complete_filename_tokens(tmp_path: Path, filename: str) -> None:
    docs = tmp_path / "docs"
    document = _write(docs / filename, "# Maintained reference\n")
    assert _codes(document, root=tmp_path) == []


@pytest.mark.parametrize(
    "rule_id",
    [
        RuleId("config-comment-wall"),
        RuleId("ephemeral-execution-artifact"),
        RuleId("hidden-markdown-heading"),
        RuleId("no-unsafe-command-argument-interpolation"),
        RuleId("no-wildcard-secret-read-permission"),
    ],
    ids=str,
)
def test_utf8_signatures_preserve_text_rule_outcomes(tmp_path: Path, rule_id: RuleId) -> None:
    rule = textlint.REGISTRY[rule_id]
    for example in rule.examples.values():
        for file_path, file_source in example.files.items():
            path = tmp_path / file_path
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(file_source, encoding="utf-8-sig")
        findings = textlint.check_paths(
            [str(tmp_path / example.focus_path)], root=tmp_path, rule_ids=frozenset({rule_id})
        )
        assert len(findings) == example.expected_count


@pytest.mark.parametrize(
    ("relative", "source"),
    [
        (".github/workflows/ci.yml", "jobs:\n  deploy:\n    steps:\n      - run: gcloud run deploy service\n"),
        ("scripts/Dockerfile", "FROM runner\nRUN gcloud run deploy service\n"),
        ("scripts/Makefile", "deploy:\n\tgcloud run deploy service\n"),
        ("scripts/mise.toml", '[tasks.deploy]\nrun = "gcloud run deploy service"\n'),
    ],
)
def test_selected_rules_share_execution_parsing_without_changing_findings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, relative: str, source: str
) -> None:
    path = _write(tmp_path / relative, source)
    selected = frozenset({"declarative-deployment-boundary", "workflow-embedded-program"})
    expected = sorted(
        (
            finding
            for rule_id in sorted(selected)
            for finding in textlint.check_paths([str(path)], root=tmp_path, rule_ids=frozenset({rule_id}))
        ),
        key=lambda finding: (finding.line, finding.code),
    )
    original = execution_blocks
    calls: list[tuple[str, str]] = []

    def counted(relative: str, source: str) -> list[ExecutionBlock]:
        calls.append((relative, source))
        return original(relative, source)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- intercept textlint's global parser lookup; injection would bypass the shared-cache boundary.
        textlint, "execution_blocks", counted
    )
    assert textlint.check_paths([str(path)], root=tmp_path, rule_ids=selected) == expected
    assert calls == [(relative, source)]
    _write(path, "")
    assert textlint.check_paths([str(path)], root=tmp_path, rule_ids=selected) == []
    assert calls == [(relative, source), (relative, "")]


def test_unselected_execution_rules_leave_other_file_formats_unparsed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _write(tmp_path / "notes.md", "# Notes\n")
    calls: list[tuple[str, str]] = []

    def counted(relative: str, source: str) -> list[ExecutionBlock]:
        calls.append((relative, source))
        return []

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- intercept textlint's global parser lookup; injection would bypass the lazy-selection boundary.
        textlint, "execution_blocks", counted
    )
    assert textlint.check_paths([str(path)], root=tmp_path, rule_ids=frozenset({"hidden-markdown-heading"})) == []
    assert not calls


def test_utf8_signature_keeps_embedded_config_characters(tmp_path: Path) -> None:
    path = tmp_path / ".claude/settings.json"
    path.parent.mkdir()
    path.write_text(
        '{"permissions":{"allow":["Bash(gcloud secrets versions access --secret=\\ufeff*)"]}}', encoding="utf-8-sig"
    )
    assert (
        textlint.check_paths([str(path)], root=tmp_path, rule_ids=frozenset({"no-wildcard-secret-read-permission"}))
        == []
    )


@pytest.mark.parametrize("identifier", ["mise-program-use-site", "mise-inert-command-data"])
def test_public_mise_examples_bind_findings_to_native_execution_fields(tmp_path: Path, identifier: str) -> None:
    example = textlint.REGISTRY["workflow-embedded-program"].examples[identifier]
    source = example.focus_source
    path = _write(tmp_path / "mise.toml", source)
    findings = textlint.check_paths([str(path)], root=tmp_path, rule_ids=frozenset({"workflow-embedded-program"}))
    expected_lines = [6] if example.outcome is ExpectedOutcome.MATCH else []
    assert [finding.line for finding in findings] == expected_lines


@pytest.mark.parametrize(
    ("filename", "known_dialect", "expected"),
    [
        ("service.py", None, False),
        ("migration.sql", None, False),
        ("notes.md", None, True),
        (".env.example.py", None, True),
        ("Dockerfile.service.py", None, True),
        ("Dockerfile-arm", None, True),
        ("Dockerfile_ubuntu22.04-slim", None, True),
        ("Dockerfile-alpine.template", None, False),
        ("dockerfile-parse.py", None, False),
        ("dockerfile_test.go", None, False),
        ("Dockerfile-1.2.j2", None, False),
        ("Dockerfiles", None, False),
        ("dockerfile-lint", None, False),
        ("dockerfile_build", None, False),
        ("Dockerfile-arm.dockerignore", None, False),
        ("service.py", "bash", True),
        (".dockerignore", "bash", False),
    ],
)
def test_text_routing_with_known_dialect_never_reprobes(
    filename: str, known_dialect: str | None, expected: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    def unexpected_probe(_path: Path) -> str | None:
        msg = "known dialect, including None, must not be read again"
        raise AssertionError(msg)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- intercept global dialect lookup; injection would bypass the known-dialect no-read boundary.
        textlint, "shell_dialect", unexpected_probe
    )
    assert textlint.is_text_path_with_dialect(Path(filename), known_dialect=known_dialect) is expected


@pytest.mark.parametrize(
    ("filename", "expected"),
    [
        ("notes.md", True),
        (".gitattributes", True),
        ("Dockerfile", True),
        (".env.example.py", True),
        ("tsconfig.json", True),
        ("apps/web/tsconfig.app.json", True),
        ("clients/openapi.json", True),
        (".dockerignore", False),
    ],
)
def test_public_text_routing_preserves_name_only_fastpaths(
    filename: str, expected: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    def unexpected_probe(_path: Path) -> str | None:
        msg = "pathname fast path must not probe shell content"
        raise AssertionError(msg)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- intercept the public predicate lookup; injection would bypass its pathname-only no-read contract.
        textlint, "shell_dialect", unexpected_probe
    )
    assert textlint.is_text_path(Path(filename)) is expected


@pytest.mark.parametrize(
    ("filename", "expected_dialect", "expected_text"),
    [("missing.sh", "sh", True), ("missing.py", None, False), ("missing.zsh", "zsh", True)],
)
def test_known_dialect_preserves_missing_file_suffix_fallback(
    filename: str, expected_dialect: str | None, expected_text: bool, tmp_path: Path
) -> None:
    path = tmp_path / filename
    known_dialect = textlint.shell_dialect(path)

    assert known_dialect == expected_dialect
    assert textlint.is_text_path_with_dialect(path, known_dialect=known_dialect) is expected_text
    assert textlint.is_text_path(path) is expected_text


def test_public_text_routing_observes_edits_between_independent_calls(tmp_path: Path) -> None:
    path = _write(tmp_path / "service.py", "value = 1\n")
    assert not textlint.is_text_path(path)

    _write(path, "#!/usr/bin/env bash\necho ok\n")
    assert textlint.is_text_path(path)
