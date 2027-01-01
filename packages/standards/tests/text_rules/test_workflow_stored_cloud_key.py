from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_examples

from sarj_standards.libs.linting.text_rules.workflow_stored_cloud_key import WorkflowStoredCloudKey
from sarj_standards.libs.repository.rule_examples import selected
from sarj_standards.libs.rules import DefaultLevel, RuleSelector


_WORKFLOW = Path(".github/workflows/deploy.yml")
_ACTION = Path(".github/actions/login/action.yml")
_GOOGLE = "google-github-actions/auth@v3"
_AWS = "aws-actions/configure-aws-credentials@v6"
_AZURE = "azure/login@v3"
_ID = "aws-access-key-id: ${{ secrets.KEY_ID }}"
_KEY = "aws-secret-access-key: ${{ secrets.KEY }}"
_KEY_FROM_ENV = "aws-secret-access-key: ${{ env.KEY }}"
_JSON = "credentials_json: ${{ secrets.KEY }}"
_CREDS = "creds: ${{ secrets.KEY }}"


@pytest.fixture
def rule() -> WorkflowStoredCloudKey:
    return WorkflowStoredCloudKey()


def _step(uses: str, *inputs: str) -> str:
    return f"      - uses: {uses}\n        with:\n" + "".join(f"          {line}\n" for line in inputs)


def _workflow(*steps: str, env: str = "") -> str:
    return f"jobs:\n  deploy:\n    env: {{{env}}}\n    steps:\n{''.join(steps)}"


def _lines(rule: WorkflowStoredCloudKey, source: str, path: Path = _WORKFLOW) -> list[int]:
    return [finding.line for finding in rule.check(path, source)]


def test_documented_examples() -> None:
    rule = selected(RuleSelector.parse("text:workflow-stored-cloud-key"))
    assert rule.spec.default_level is DefaultLevel.WARNING
    verify_examples(rule.spec.examples, rule.analyze)


def test_names_the_action_and_its_identity_inputs(rule: WorkflowStoredCloudKey) -> None:
    findings = rule.check(_WORKFLOW, _workflow(_step(_GOOGLE, _JSON), _step(_AWS, _ID, _KEY), _step(_AZURE, _CREDS)))
    reason = "signs in with a stored key, which anyone who copies it can use until it expires or is revoked."
    fix = "Use GitHub's OIDC token: set permissions: id-token: write and"
    assert [(finding.line, finding.code, finding.message) for finding in findings] == [
        (
            5,
            "SARJ353",
            f"google-github-actions/auth {reason} {fix} replace credentials_json with workload_identity_provider and service_account.",
        ),
        (
            8,
            "SARJ353",
            f"aws-actions/configure-aws-credentials {reason} {fix} replace both key inputs with a role-to-assume that trusts GitHub.",
        ),
        (
            12,
            "SARJ353",
            f"azure/login {reason} {fix} replace creds with client-id, tenant-id and subscription-id.",
        ),
    ]


def test_reports_stored_keys(rule: WorkflowStoredCloudKey, subtests: pytest.Subtests) -> None:
    for step in (
        _step("Azure/Login@a457da9ea143d694b1b9c7c869ebb04ebe844ef5", _CREDS),
        _step(_AZURE, """creds: '{"clientId":"${{ vars.ID }}","clientSecret":"${{ secrets.KEY }}"}'"""),
        _step(_GOOGLE, "credentials_json: ${{ secrets['KEY'] }}"),
        _step(_GOOGLE, "CREDENTIALS_JSON: ${{ inputs.production && secrets.PROD || secrets.DEV }}"),
        _step(_GOOGLE, _JSON, "workload_identity_provider: ''"),
        _step(_AWS, "aws-access-key-id: AKIAEXAMPLE", _KEY),
        _step(_AWS, _ID, _KEY, "role-to-assume: arn:aws:iam::123456789012:role/deploy"),
        _step(_AWS, _ID, _KEY) + "      - run: aws ec2 describe-vpc-endpoints --query VpcEndpoints\n",
        _step(_AWS, _ID, _KEY) + "      - run: ping $VPC_ENDPOINT $PAWS_ENDPOINT\n",
        _step(_AZURE, _CREDS) + "      - run: aws s3 ls --endpoint-url https://minio.example.com\n",
    ):
        with subtests.test(step=step):
            assert _lines(rule, _workflow(step)) == [5]


def test_accepts_federation_and_temporary_credentials(rule: WorkflowStoredCloudKey, subtests: pytest.Subtests) -> None:
    for step in (
        _step(_GOOGLE, "workload_identity_provider: ${{ secrets.PROVIDER }}", "service_account: deploy@example.com"),
        _step(_GOOGLE, "workload_identity_provider: ${{ vars.PROVIDER }}", _JSON),
        _step(_GOOGLE, "credentials_json: ${{ steps.vault.outputs.key }}"),
        _step(_GOOGLE, "credentials_json: ${{ inputs.key }}"),
        _step(_GOOGLE, "credentials_json: ${{ env.KEY }}"),
        _step(_AWS, "role-to-assume: ${{ secrets.ROLE }}"),
        _step(
            _AWS,
            "aws-access-key-id: ${{ steps.role.outputs.id }}",
            "aws-secret-access-key: ${{ steps.role.outputs.key }}",
        ),
        _step(_AWS, _ID, _KEY, "aws-session-token: ${{ secrets.SESSION }}"),
        _step(_AWS, _KEY),
        _step(_AZURE, "client-id: ${{ secrets.ID }}", "tenant-id: ${{ secrets.TENANT }}"),
        _step(_AZURE, _CREDS, "client-id: ${{ vars.ID }}"),
        _step(_AZURE, _CREDS, "environment: AzureStack"),
        _step("acme/auth@v3", _JSON),
        _step("acme/configure-aws-credentials@v6", _ID, _KEY),
        "      # - uses: azure/login@v3\n      #   with: {creds: '${{ secrets.KEY }}'}\n      - run: make\n",
        "      - uses: azure/login@v3\n",
    ):
        with subtests.test(step=step):
            assert _lines(rule, _workflow(step)) == []


def test_follows_env_to_the_secret(rule: WorkflowStoredCloudKey) -> None:
    step = _step(_AWS, _ID, _KEY_FROM_ENV)
    secret = "KEY: '${{ secrets.KEY }}'"
    plain = "KEY: '${{ steps.role.outputs.key }}'"
    assert _lines(rule, _workflow(step, env=secret)) == [5]
    assert _lines(rule, _workflow(f"{step}        env: {{{secret}}}\n")) == [5]
    assert _lines(rule, f"{_workflow(step)}env: {{{secret}}}\n") == [5]
    assert _lines(rule, _workflow(step.replace("env.KEY", "env['KEY']"), env=secret)) == [5]
    assert _lines(rule, _workflow(f"{step}        env: {{{plain}}}\n", env=secret)) == []
    assert _lines(rule, _workflow(step, env="OTHER: '${{ secrets.KEY }}'")) == []


def test_skips_stores_without_oidc(rule: WorkflowStoredCloudKey, subtests: pytest.Subtests) -> None:
    login = _step(_AWS, _ID, _KEY)
    account = "https://${{ secrets.ACCOUNT }}.r2.cloudflarestorage.com"
    for source in (
        _workflow(login, "      - run: aws s3 sync dist s3://site --endpoint-url $STORE\n"),
        _workflow(login, "      - run: aws s3 sync dist s3://site\n        env: {AWS_ENDPOINT_URL: $STORE}\n"),
        _workflow(login, "      - uses: acme/upload@v1\n        with: {s3-endpoint: store.example.com}\n"),
        _workflow(login, env="S3_ENDPOINT: store.example.com"),
        _workflow(login, env=f"HOST: '{account}'"),
        f"env: {{R2_ENDPOINT: store.example.com}}\n{_workflow(login)}",
        _workflow(_step(_AWS, _ID, _KEY, "aws-region: auto")),
        _workflow(_step(_AWS, _ID, _KEY, "aws-region: ${{ env.REGION }}"), env="REGION: auto"),
        _workflow(login, "      - run: s5cmd --endpoint https://store.example.com cp . s3://site\n"),
        _workflow(login, "      - run: aws s3 sync . s3://site --endpoint='https://store.example.com'\n"),
        _workflow(login, "      - run: aws configure set default.s3.endpoint_url https://store.example.com\n"),
        _workflow(login, "      - run: aws s3 ls --endpoint-url https://s3.amazonaws.com.example.com\n"),
        _workflow(login, "      - run: rclone sync dist store\n        env: {HOST: '${{ vars.S3_ENDPOINT }}'}\n"),
        f"{_workflow(login)}    strategy: {{matrix: {{host: [site.r2.cloudflarestorage.com]}}}}\n",
        _workflow(login, env="STORAGE_ENDPOINT: https://store.example.com"),
        _workflow(login, env="BACKUP_ENDPOINT_URL: https://store.example.com"),
        _workflow(_step(_AWS, _ID, _KEY, "sts-endpoint: https://sts.example.com")),
    ):
        with subtests.test(source=source):
            assert _lines(rule, source) == []


def test_endpoints_of_aws_and_output_names_do_not_hide_the_key(
    rule: WorkflowStoredCloudKey, subtests: pytest.Subtests
) -> None:
    login = _step(_AWS, _ID, _KEY)
    for source in (
        _workflow(login, "      - run: aws s3 ls --endpoint-url https://s3.us-east-1.amazonaws.com\n"),
        _workflow(login, "      - run: aws s3 ls --endpoint-url=https://s3.${{ env.REGION }}.amazonaws.com/site\n"),
        _workflow(login, "      - run: aws s3 ls --endpoint https://s3.cn-north-1.amazonaws.com.cn\n"),
        _workflow(login, env="AWS_ENDPOINT_URL: https://s3.us-east-1.amazonaws.com"),
        _workflow(login, env="STORAGE_ENDPOINT_URL: https://s3.us-east-1.amazonaws.com"),
        _workflow(login, env="SAGEMAKER_ENDPOINT_URL: https://model.example.com"),
        _workflow(login, env="REACT_APP_IMAGES_ENDPOINT: https://images.example.com"),
        _workflow(login, env="STORAGE_ENDPOINTS: https://store.example.com"),
        _workflow(login, "      - run: aws sagemaker create-endpoint --endpoint name\n"),
        _workflow(login, "      - run: curl $URL\n        env: {URL: '${{ steps.url.outputs.endpoint-url }}'}\n"),
        _workflow(login, '      - run: echo "endpoint-url=$URL" >> $GITHUB_OUTPUT\n'),
        f"{_workflow(login)}    outputs: {{endpoint_url: '${{{{ steps.url.outputs.value }}}}'}}\n",
        _workflow(_step(_AWS, _ID, _KEY, "aws-region: ${{ env.REGION }}"), env="REGION: us-east-1"),
    ):
        with subtests.test(source=source):
            assert _lines(rule, source) == [5]


def test_endpoint_of_another_job_does_not_hide_the_key(rule: WorkflowStoredCloudKey) -> None:
    other = "  store:\n    steps:\n      - run: aws s3 ls --endpoint-url $STORE\n"
    assert _lines(rule, _workflow(_step(_AWS, _ID, _KEY)) + other) == [5]


def test_expands_anchors_and_reports_a_shared_step_once(rule: WorkflowStoredCloudKey) -> None:
    shared = _workflow(_step(_GOOGLE, _JSON).replace("- uses", "- &login\n        uses"))
    assert _lines(rule, f"{shared}  verify:\n    steps:\n      - *login\n") == [6]
    inputs = "x-login: &login\n  credentials_json: ${{ secrets.KEY }}\n"
    step = "      - uses: google-github-actions/auth@v3\n        with: *login\n"
    assert _lines(rule, inputs + _workflow(step)) == [7]
    recursive = "      - &loop\n        run: make\n        with: {again: *loop}\n"
    assert _lines(rule, _workflow(_step(_AWS, _ID, _KEY), recursive)) == [5]


def test_reads_composite_actions(rule: WorkflowStoredCloudKey) -> None:
    source = (
        "runs:\n  using: composite\n  steps:\n"
        "    - uses: google-github-actions/auth@v3\n      with:\n        credentials_json: ${{ inputs.key }}\n"
    )
    assert _lines(rule, source, _ACTION) == [4]
    assert _lines(rule, source.replace("inputs.key", "steps.vault.outputs.key"), _ACTION) == []
    assert _lines(
        rule, source.replace("inputs.key", "env.KEY") + "      env: {KEY: '${{ inputs.key }}'}\n", _ACTION
    ) == [4]


def test_accepts_composite_actions_that_offer_an_identity(
    rule: WorkflowStoredCloudKey, subtests: pytest.Subtests
) -> None:
    header = "runs:\n  using: composite\n  steps:\n"
    key = (_ID.replace("secrets", "inputs"), _KEY.replace("secrets", "inputs"))
    role = "role-to-assume: ${{ inputs.role }}"
    for steps in (
        _step(_AWS, *key) + _step(_AWS, role),
        _step(_AWS, *key, role),
        _step(_GOOGLE, "credentials_json: ${{ inputs.key }}") + _step(_GOOGLE, "workload_identity_provider: pool"),
        _step(_AZURE, "creds: ${{ inputs.key }}") + _step(_AZURE, "client-id: ${{ inputs.id }}"),
    ):
        with subtests.test(steps=steps):
            assert _lines(rule, header + steps, _ACTION) == []
    other = _step("acme/assume@v1", role)
    assert _lines(rule, header + _step(_AWS, *key) + other, _ACTION) == [4]
    assert _lines(rule, _workflow(_step(_AWS, _ID, _KEY), _step(_AWS, role))) == [5]


def test_ignores_other_files_and_broken_yaml(rule: WorkflowStoredCloudKey, subtests: pytest.Subtests) -> None:
    assert _lines(rule, _workflow(_step(_AZURE, _CREDS)), Path("docs/deploy.yml")) == []
    for source in ("azure/login: [", "- azure/login", "jobs: azure/login", "jobs: {a: azure/login}", "# azure/login"):
        with subtests.test(source=source):
            assert _lines(rule, source) == []
            assert _lines(rule, source, _ACTION) == []
