from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_examples

from sarj_standards.libs.linting.text_rules._github_expression import secrets_in_value
from sarj_standards.libs.linting.text_rules.workflow_job_wide_secret import WorkflowJobWideSecret
from sarj_standards.libs.repository.rule_examples import selected
from sarj_standards.libs.rules import RuleSelector


_WORKFLOW = Path(".github/workflows/release.yml")
_TOKEN = "SENTRY_AUTH_TOKEN: ${{ secrets.SENTRY_AUTH_TOKEN }}"
_CHECKOUT = "uses: actions/checkout@v7"
_INSTALL = "run: npm ci"
_UPLOAD = "run: npm run upload-source-maps"
_STEPS = (_CHECKOUT, _INSTALL, _UPLOAD)


@pytest.fixture
def rule() -> WorkflowJobWideSecret:
    return WorkflowJobWideSecret()


def _workflow(*steps: str, env: str = _TOKEN) -> str:
    listed = "".join(f"      - {step}\n" for step in steps)
    return f"jobs:\n  release:\n    env:\n      {env}\n    steps:\n{listed}"


def _lines(rule: WorkflowJobWideSecret, source: str) -> list[int]:
    return [finding.line for finding in rule.check(_WORKFLOW, source)]


def test_documented_examples() -> None:
    rule = selected(RuleSelector.parse("text:workflow-job-wide-secret"))
    verify_examples(rule.spec.examples, rule.analyze)


def test_names_the_secrets_and_a_step_that_does_not_need_them(rule: WorkflowJobWideSecret) -> None:
    env = f"{_TOKEN}\n      SENTRY_ORG: acme\n      DEPLOY_KEY: ${{{{ secrets.DEPLOY_KEY }}}}"
    findings = rule.check(_WORKFLOW, _workflow(*_STEPS, env=env))
    assert [(finding.line, finding.code, finding.message) for finding in findings] == [
        (
            4,
            "SARJ347",
            (
                "Every step that gets this env can read SENTRY_AUTH_TOKEN, DEPLOY_KEY; 'npm ci' in job 'release' runs "
                "outside code and doesn't mention SENTRY_AUTH_TOKEN. Set each secret in the env of the step that reads it."
            ),
        )
    ]


@pytest.mark.parametrize(
    "step",
    [
        "run: pnpm install --frozen-lockfile",
        "run: pnpm -C apps/web --silent install",
        "run: yarn",
        "run: yarn --immutable",
        "run: bun add -g vercel",
        "run: python -m pip install -r requirements.txt",
        "run: uv sync --frozen",
        "run: poetry install",
        "run: cd web && npm ci",
        "run: |\n          set -e\n          npm install \\\n            --no-audit",
        "run: bash ./scripts/install.sh",
        'run: bash "$GITHUB_WORKSPACE/scripts/ci/frontend-install.sh"',
        "uses: pnpm/action-setup@v5",
        "uses: docker/login-action@v4",
        "uses: google-github-actions/auth@v3",
        "uses: Swatinem/rust-cache@v2",
    ],
)
def test_reports_steps_that_run_outside_code(rule: WorkflowJobWideSecret, step: str) -> None:
    assert _lines(rule, _workflow(_CHECKOUT, step, _UPLOAD)) == [4]


@pytest.mark.parametrize(
    "step",
    [
        "run: npm run build",
        "run: npm ci --ignore-scripts",
        "run: npm ci && npm run upload-source-maps",
        "run: echo done",
        "run: bash ./scripts/uninstall.sh",
        "uses: actions/setup-node@v6",
        "uses: github/setup-licensed@v1",
        "uses: ./.github/actions/setup",
        "uses: $/.github/actions/setup",
        "uses: docker://example/setup:1",
        "uses: goreleaser/goreleaser-action@v7",
        "uses: getsentry/setup-sentry@v1",
    ],
)
def test_accepts_steps_that_may_need_the_secret(rule: WorkflowJobWideSecret, step: str) -> None:
    assert _lines(rule, _workflow(_CHECKOUT, _CHECKOUT, step, _UPLOAD)) == []


@pytest.mark.parametrize(
    "name",
    [
        "AWS_SECRET_ACCESS_KEY",
        "TF_VAR_slack_webhook_url",
        "dst_key",
        "APPLE_CERTIFICATE",
        "SIGNING_PASSPHRASE",
        "DB_PASSWORD",
        "GCP_CREDENTIALS_JSON",
        "APPLE_CERTIFICATE_P12_BASE64",
        "POSTHOG_CLI_API_KEY",
        "AMPLITUDE_SECRET_KEY",
        "PASS",
        "VSCE_PAT",
    ],
)
def test_reports_credential_names(rule: WorkflowJobWideSecret, name: str) -> None:
    assert _lines(rule, _workflow(*_STEPS, env=f"{name}: ${{{{ secrets.VALUE }}}}")) == [4]


@pytest.mark.parametrize(
    "env",
    [
        "AWS_REGION: ${{ secrets.AWS_REGION }}",
        "AWS_ACCESS_KEY_ID: ${{ secrets.AWS_ACCESS_KEY_ID }}",
        "SIGNING_KEY_ALIAS: ${{ secrets.SIGNING_KEY }}",
        "HAS_TOKEN: ${{ secrets.OAUTH_CLIENT_ID }}",
        "NEXT_PUBLIC_MAPS_KEY: ${{ secrets.MAPS_KEY }}",
        "VITE_MAPS_KEY: ${{ secrets.MAPS_KEY }}",
        "REACT_APP_MAPS_KEY: ${{ secrets.MAPS_KEY }}",
        "GATSBY_SEARCH_KEY: ${{ secrets.SEARCH_KEY }}",
        "POSTHOG_KEY: ${{ secrets.POSTHOG_KEY }}",
        "DOCS_AMPLITUDE_API_KEY: ${{ secrets.AMPLITUDE_API_KEY }}",
        "KEY_VAULT: ${{ secrets.VAULT }}",
        "KEY_PATH: ${{ secrets.PATH }}",
        "SKIP_TOKEN_CHECK: ${{ secrets.CHECK }}",
        "MONKEY: ${{ secrets.MONKEY }}",
        "TURBO_TOKEN: ${{ secrets.TURBO_TOKEN }}",
        "ARM_CLIENT_SECRET: ${{ secrets.ARM_CLIENT_SECRET }}",
        "OTEL_EXPORTER_OTLP_HEADERS: ${{ secrets.OTLP_TOKEN }}",
        "NPM_TOKEN: ${{ secrets.NPM_TOKEN }}",
        "NODE_AUTH_TOKEN: ${{ secrets.REGISTRY_TOKEN }}",
        "GITHUB_TOKEN: ${{ secrets.BOT_PAT }}",
        "GH_TOKEN: ${{ secrets.BOT_PAT }}",
        "API_TOKEN: ${{ secrets.GITHUB_TOKEN }}",
        "API_TOKEN: ${{ vars.API_TOKEN }}",
        "API_TOKEN: secrets.API_TOKEN",
        "HAS_TOKEN: ${{ secrets.API_TOKEN != '' }}",
    ],
)
def test_accepts_values_that_are_not_step_credentials(rule: WorkflowJobWideSecret, env: str) -> None:
    assert _lines(rule, _workflow(*_STEPS, env=env)) == []


@pytest.mark.parametrize(
    ("steps", "lines"),
    [
        pytest.param((_INSTALL,), [], id="single-step"),
        pytest.param((_CHECKOUT, _INSTALL), [], id="no-step-that-could-read-it"),
        pytest.param((_CHECKOUT, _INSTALL, "uses: acme/upload@v1"), [4], id="read-by-an-action"),
        pytest.param((_CHECKOUT, _INSTALL, "run: make a", "run: make b"), [4], id="half-commands"),
        pytest.param((_INSTALL, "run: make a", "run: make b"), [], id="two-thirds-commands"),
        pytest.param((_INSTALL, "run: echo $SENTRY_AUTH_TOKEN"), [], id="half-mention-it"),
        pytest.param((_CHECKOUT, _INSTALL, "run: echo $SENTRY_AUTH_TOKEN"), [4], id="third-mentions-it"),
        pytest.param(
            (_INSTALL, "run: make a", "run: make b", "run: echo $SENTRY_AUTH_TOKEN"), [4], id="reader-is-known"
        ),
        pytest.param((_INSTALL, "run: echo $SENTRY_AUTH_TOKEN_OLD"), [4], id="longer-name"),
        pytest.param((_INSTALL, "run: echo $OLD_SENTRY_AUTH_TOKEN"), [4], id="name-with-a-prefix"),
        pytest.param(
            (_CHECKOUT, _CHECKOUT, f"{_INSTALL}\n        env:\n          SENTRY_AUTH_TOKEN: ''", _UPLOAD),
            [],
            id="install-clears-it",
        ),
    ],
)
def test_weighs_which_steps_may_need_the_secret(
    rule: WorkflowJobWideSecret, steps: tuple[str, ...], lines: list[int]
) -> None:
    assert _lines(rule, _workflow(*steps)) == lines


def test_reports_workflow_env_once_for_all_jobs(rule: WorkflowJobWideSecret) -> None:
    jobs = "".join(
        f"  {name}:\n    steps:\n      - {_INSTALL}\n      - {_CHECKOUT}\n      - {_UPLOAD}\n" for name in "ab"
    )
    findings = rule.check(_WORKFLOW, f"env:\n  {_TOKEN}\njobs:\n{jobs}")
    assert [
        (finding.line, "can read SENTRY_AUTH_TOKEN; 'npm ci' in job 'a'" in finding.message) for finding in findings
    ] == [(2, True)]


def test_accepts_workflow_env_that_the_job_replaces(rule: WorkflowJobWideSecret) -> None:
    source = f"env:\n  {_TOKEN}\n{_workflow(*_STEPS, env="SENTRY_AUTH_TOKEN: ''")}"
    assert _lines(rule, source) == []


def test_reports_workflow_env_beside_an_unrelated_job_env(rule: WorkflowJobWideSecret) -> None:
    assert _lines(rule, f"env:\n  {_TOKEN}\n{_workflow(*_STEPS, env='CI: 1')}") == [2]


def test_reports_an_aliased_env_once_when_only_the_second_job_leaks(rule: WorkflowJobWideSecret) -> None:
    source = (
        f"jobs:\n  plan:\n    env: &shared\n      {_TOKEN}\n    steps:\n      - {_UPLOAD}\n"
        f"  apply:\n    env: *shared\n    steps:\n      - {_CHECKOUT}\n      - {_INSTALL}\n      - {_UPLOAD}\n"
    )
    assert [(finding.line, "'apply'" in finding.message) for finding in rule.check(_WORKFLOW, source)] == [(4, True)]


def test_reports_an_aliased_env_once_when_both_jobs_leak(rule: WorkflowJobWideSecret) -> None:
    steps = f"    steps:\n      - {_CHECKOUT}\n      - {_INSTALL}\n      - {_UPLOAD}\n"
    source = f"jobs:\n  plan:\n    env: &shared\n      {_TOKEN}\n{steps}  apply:\n    env: *shared\n{steps}"
    assert _lines(rule, source) == [4]


@pytest.mark.parametrize(
    "source",
    [
        "# secrets\non: [invalid\n",
        "# secrets\n- item\n",
        "# secrets\njobs: none\n",
        "# secrets\njobs:\n  release: none\n",
        "# secrets\nenv: none\njobs:\n  release:\n    env: none\n    steps: none\n",
        "jobs:\n  release:\n    uses: ./.github/workflows/deploy.yml\n    secrets: inherit\n",
    ],
)
def test_accepts_files_without_runner_steps(rule: WorkflowJobWideSecret, source: str) -> None:
    assert _lines(rule, source) == []


@pytest.mark.parametrize(
    "path", ["docs/release.yml", ".github/workflows/review.lock.yml", ".github/actions/release/action.yml"]
)
def test_ignores_other_and_generated_files(rule: WorkflowJobWideSecret, path: str) -> None:
    assert rule.check(Path(path), _workflow(*_STEPS)) == []


def test_finds_secrets_whose_value_reaches_the_text(subtests: pytest.Subtests) -> None:
    cases: dict[str, set[str]] = {
        "${{ secrets.A }}": {"A"},
        "Bearer ${{ secrets.a }} ${{ secrets['B'] }}": {"A", "B"},
        "${{ matrix.env == 'dev' && secrets.A || '' }}": {"A"},
        "${{ github.ref == 'x' && (secrets.A || secrets.B) }}": {"A", "B"},
        "${{ format('{0}, {1}', github.ref, secrets.A) }}": {"A"},
        "${{ secrets[matrix.name] }}": {"*"},
        "${{ toJSON(secrets) }}": {"*"},
        "${{ secrets.A && 'yes' || 'no' }}": set(),
        "${{ !secrets.A }}": set(),
        "${{ secrets.A == '' }}": set(),
        "${{ (secrets.A != '') }}": set(),
        "${{ contains(secrets.A, 'x') }}": set(),
        "${{ startsWith(secrets.A, 'x') }}": set(),
        "${{ github.event.secrets.A }}": set(),
        "${{ 'secrets.A || secrets.B' }}": set(),
        "${{ secretsX.A }}": set(),
    }
    for value, secrets in cases.items():
        with subtests.test(value):
            assert secrets_in_value(value) == secrets
