import re
from typing import TYPE_CHECKING, Final, NamedTuple, final, override

import yaml
from yaml.nodes import MappingNode, Node, ScalarNode, SequenceNode

from sarj_standards.libs.linting.text_rule_base import Finding, Rule, RuleMeta
from sarj_standards.libs.linting.text_rules._github_expression import secrets_in_value
from sarj_standards.libs.linting.text_rules._workflow_steps import (
    WorkflowTargetKind,
    mapping_sequence,
    mapping_value,
    target_kind,
    uses_action,
    with_input_node,
)
from sarj_standards.libs.rules import DefaultLevel, ExpectedOutcome, Language, RuleCategory, RuleExample
from sarj_standards.libs.yaml_boundary import compose_yaml, mapping_items, scalar_text, sequence_items


if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

_CODE = "SARJ353"
_WORKFLOW = ".github/workflows/deploy.yml"
_STORED_KEY = (
    "on: push\n"
    "permissions:\n"
    "  contents: read\n"
    "jobs:\n"
    "  deploy:\n"
    "    runs-on: ubuntu-24.04\n"
    "    timeout-minutes: 15\n"
    "    steps:\n"
    "      - uses: aws-actions/configure-aws-credentials@v6\n"
    "        with:\n"
    "          aws-access-key-id: ${{ secrets.AWS_ACCESS_KEY_ID }}\n"
    "          aws-secret-access-key: ${{ secrets.AWS_SECRET_ACCESS_KEY }}\n"
    "          aws-region: us-east-1\n"
)
_FEDERATED = (
    "on: push\n"
    "permissions:\n"
    "  contents: read\n"
    "  id-token: write\n"
    "jobs:\n"
    "  deploy:\n"
    "    runs-on: ubuntu-24.04\n"
    "    timeout-minutes: 15\n"
    "    steps:\n"
    "      - uses: aws-actions/configure-aws-credentials@v6\n"
    "        with:\n"
    "          role-to-assume: arn:aws:iam::123456789012:role/deploy\n"
    "          aws-region: us-east-1\n"
)

_ENV_RE: Final = re.compile(r"(?<![\w.-])env(?:\s*\.\s*([\w-]+)|\['([\w-]+)'\])", re.IGNORECASE)
_INPUTS_RE: Final = re.compile(r"(?<![\w.-])inputs(?=\s*[.\[])", re.IGNORECASE)
_EXPRESSION_RE: Final = re.compile(r"\$\{\{.*?\}\}", re.DOTALL)
_OUTPUT_NAME_RE: Final = re.compile(
    r"\boutputs\.[\w-]+|(?<![\w-])endpoint[-_]url=.*GITHUB_OUTPUT",
    re.IGNORECASE,
)
_ENDPOINT_RE: Final = re.compile(
    r"(?:(?<![\w-])(?:--)?endpoint[-_]url(?!\w)"
    r"|--endpoint(?=[=\s]+[\"']?https?://)"
    r"|(?<![a-z0-9])(?:aws|b2|minio|r2|s3|spaces|sts)[-_]endpoint(?![a-z0-9])(?:[-_]\w+)*+"
    r"|(?<!\w)(?!\w*(?:API|APP|CLUSTER|DB|GRAPHQL|OTLP|RDS|SAGEMAKER)_)\w+_ENDPOINT(?:_URL)?(?==))"
    r"(?![\"'=:\s]*https?://[^\s/\"']*\.amazonaws\.com(?:\.cn)?(?![\w.-]))"
    r"|\.r2\.cloudflarestorage\.com",
    re.IGNORECASE,
)


class _Login(NamedTuple):
    action: str
    required: tuple[str, ...]
    key: str
    unless: tuple[str, ...]
    identity: str
    advice: str


_LOGINS: Final = (
    _Login(
        action="google-github-actions/auth",
        required=(),
        key="credentials_json",
        unless=("workload_identity_provider",),
        identity="workload_identity_provider",
        advice="replace credentials_json with workload_identity_provider and service_account",
    ),
    _Login(
        action="aws-actions/configure-aws-credentials",
        required=("aws-access-key-id",),
        key="aws-secret-access-key",
        unless=("aws-session-token",),
        identity="role-to-assume",
        advice="replace both key inputs with a role-to-assume that trusts GitHub",
    ),
    _Login(
        action="azure/login",
        required=(),
        key="creds",
        unless=("client-id", "subscription-id", "tenant-id"),
        identity="client-id",
        advice="replace creds with client-id, tenant-id and subscription-id",
    ),
)


class _Job(NamedTuple):
    node: MappingNode
    envs: tuple[Node | None, ...]
    accepts_inputs: bool


@final
class WorkflowStoredCloudKey(Rule):
    id = "workflow-stored-cloud-key"
    documentation = RuleMeta(
        code=_CODE,
        default_level=DefaultLevel.WARNING,
        summary="Sign in to Google Cloud, AWS and Azure with GitHub's OIDC token, not with a stored key.",
        rationale="A cloud key stored as a GitHub secret works from anywhere until it expires or is revoked. Whoever gets a copy can use it long after the workflow has finished. With OIDC the cloud gives each job credentials that expire on their own, and only to the repository and branch you name, so there is no key to leak or rotate.",
        remediation="In the cloud, add GitHub as an identity provider and limit it to the repository and branch. Then give the job permissions: id-token: write and the action its identity inputs: workload_identity_provider and service_account for google-github-actions/auth, role-to-assume for aws-actions/configure-aws-credentials, or client-id, tenant-id and subscription-id for azure/login. Delete the old key in the cloud and in GitHub.",
        category=RuleCategory.SECURITY,
        languages=frozenset({Language.CONFIG}),
        file_patterns=(
            ".github/workflows/*.yml",
            ".github/workflows/*.yaml",
            ".github/actions/**/action.yml",
            ".github/actions/**/action.yaml",
        ),
        references=(
            "https://docs.github.com/en/actions/concepts/security/openid-connect",
            "https://github.com/google-github-actions/auth#workload-identity-federation-through-a-service-account",
            "https://github.com/aws-actions/configure-aws-credentials#oidc-configuration-details",
            "https://github.com/Azure/login#login-with-openid-connect-oidc-recommended",
        ),
        examples={
            "stored-key": RuleExample(
                title="The deploy job signs in with a key that never expires",
                outcome=ExpectedOutcome.MATCH,
                files={_WORKFLOW: _STORED_KEY},
                focus_path=_WORKFLOW,
                expected_count=1,
                public=True,
            ),
            "federated-role": RuleExample(
                title="The deploy job gets credentials that expire after the run",
                outcome=ExpectedOutcome.NO_MATCH,
                files={_WORKFLOW: _FEDERATED},
                focus_path=_WORKFLOW,
                expected_count=0,
                public=True,
            ),
        },
        limitations=(
            "Checks only google-github-actions/auth, aws-actions/configure-aws-credentials and azure/login. Forks, other login actions, AWS_* variables in env, and key files that a script passes to gcloud, aws or az are not reported.",
            "Reports a key that comes from secrets, from an env variable of the step, job or workflow that holds a secret, or from an input of a composite action. Step outputs and variables written to GITHUB_ENV pass, because they can hold temporary credentials. An env variable that only repeats another env variable is not followed further.",
            "An AWS step that sets role-to-assume next to a stored key is still reported, because the action then uses the key, not OIDC, to assume the role. A step with aws-session-token passes, because its credentials are temporary.",
            "A Google step that also sets workload_identity_provider passes, and so does an Azure step that sets client-id, tenant-id or subscription-id, because azure/login then ignores creds.",
            "The README of google-github-actions/auth says that the Firebase Admin SDK doesn't support workload identity federation and needs the key JSON. A job that uses the SDK is reported too; suppress the finding there and give that reason.",
            "A composite action that signs in to the same cloud with an identity input in any step passes, because its callers choose between the identity and the key.",
            "Skips AWS keys in a job that sets its own endpoint, such as --endpoint-url, AWS_ENDPOINT_URL, STORAGE_ENDPOINT, sts-endpoint or a Cloudflare R2 address, or the region auto, because many S3-compatible stores don't accept GitHub's OIDC token. Any env name that ends in _ENDPOINT or _ENDPOINT_URL counts as such a store, so an unrelated one silences the check, unless the name contains API, APP, CLUSTER, DB, GRAPHQL, OTLP, RDS or SAGEMAKER as a word before the ending. Endpoints of AWS itself and names of outputs don't count. An endpoint that only appears in a script file, a plain endpoint input, a Terraform backend setting or a --host option is not recognized, so the key is reported.",
            "Skips Azure Stack, whose documented login uses creds.",
        ),
    )

    @override
    def check(self, path: Path, source: str) -> list[Finding]:
        kind = target_kind(path)
        if kind is None or not any(login.action in source.lower() for login in _LOGINS):
            return []
        try:
            root = compose_yaml(source)
        except yaml.YAMLError:
            return []
        if not isinstance(root, MappingNode):
            return []
        findings = (finding for job in _jobs(root, kind) for finding in _job_findings(path, job))
        return list(dict.fromkeys(findings))


def _jobs(root: MappingNode, kind: WorkflowTargetKind) -> Iterator[_Job]:
    if kind is WorkflowTargetKind.ACTION:
        if isinstance(runs := mapping_value(root, "runs"), MappingNode):
            yield _Job(runs, (), accepts_inputs=True)
        return
    if not isinstance(jobs := mapping_value(root, "jobs"), MappingNode):
        return
    for _, job in mapping_items(jobs):
        if isinstance(job, MappingNode):
            yield _Job(job, (mapping_value(job, "env"), mapping_value(root, "env")), accepts_inputs=False)


def _job_findings(path: Path, job: _Job) -> Iterator[Finding]:
    steps = tuple(mapping_sequence(mapping_value(job.node, "steps")))
    for login in _LOGINS:
        signs_in = tuple((uses, step) for step in steps if (uses := uses_action(step, frozenset({login.action}))))
        if job.accepts_inputs and any(_input(step, login.identity) for _, step in signs_in):
            continue
        for uses, step in signs_in:
            if _stores_key(step, login, job) and not _lacks_oidc(step, job):
                yield Finding(
                    path,
                    uses.start_mark.line + 1,
                    _CODE,
                    f"{login.action} signs in with a stored key, which anyone who copies it can use until it "
                    f"expires or is revoked. Use GitHub's OIDC token: set permissions: id-token: write and {login.advice}.",
                )


def _stores_key(step: MappingNode, login: _Login, job: _Job) -> bool:
    return (
        all(_input(step, name) for name in login.required)
        and not any(_input(step, name) for name in login.unless)
        and _holds_secret(_input(step, login.key), (mapping_value(step, "env"), *job.envs), job)
    )


def _input(step: MappingNode, name: str) -> str:
    return scalar_text(with_input_node(step, name))


def _holds_secret(text: str, envs: tuple[Node | None, ...], job: _Job) -> bool:
    def resolve(reference: re.Match[str]) -> str:
        value = _env_value(reference[1] or reference[2], envs)
        return f"secrets.{reference[1] or reference[2]}" if _holds_secret(value, (), job) else reference[0]

    if job.accepts_inputs:
        text = _INPUTS_RE.sub("secrets", text)
    return bool(secrets_in_value(_ENV_RE.sub(resolve, text)))


def _env_value(name: str, envs: tuple[Node | None, ...]) -> str:
    values = (mapping_value(env, name) for env in envs if isinstance(env, MappingNode))
    return scalar_text(next((value for value in values if value is not None), None))


def _lacks_oidc(step: MappingNode, job: _Job) -> bool:
    return (
        _input(step, "environment").lower() == "azurestack"
        or _region(step, job) == "auto"
        or (bool(_input(step, "aws-access-key-id")) and any(_sets_endpoint(node) for node in (job.node, *job.envs)))
    )


def _region(step: MappingNode, job: _Job) -> str:
    region = _input(step, "aws-region")
    if (reference := _ENV_RE.search(region)) is not None:
        region = _env_value(reference[1] or reference[2], (mapping_value(step, "env"), *job.envs))
    return region.lower()


def _sets_endpoint(root: Node | None) -> bool:
    return any(_ENDPOINT_RE.search(_without_output_names(text)) for text in _settings(root))


def _without_output_names(text: str) -> str:
    joined = _EXPRESSION_RE.sub(lambda expression: "".join(expression[0].split()), text)
    return _OUTPUT_NAME_RE.sub("", joined)


def _settings(root: Node | None) -> Iterator[str]:
    pending = [root]
    seen: set[int] = set()
    while pending:
        node = pending.pop()
        if node is None or id(node) in seen:
            continue
        seen.add(id(node))
        match node:
            case ScalarNode():
                yield scalar_text(node)
            case MappingNode():
                items = [(scalar_text(key), value) for key, value in mapping_items(node)]
                yield from (f"{name}={scalar_text(value)}" for name, value in items)
                pending.extend(value for name, value in items if name != "outputs")
            case SequenceNode():
                pending.extend(sequence_items(node))
            case _:
                continue
