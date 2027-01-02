import re
from typing import TYPE_CHECKING, Final, NamedTuple, final, override

import yaml
from yaml.nodes import MappingNode, Node

from sarj_standards.libs.linting.text_rule_base import Finding, Rule, RuleMeta
from sarj_standards.libs.linting.text_rules._pytest_config import read_text
from sarj_standards.libs.linting.text_rules._workflow_steps import (
    WorkflowTargetKind,
    mapping_sequence,
    mapping_value,
    target_kind,
    with_input_node,
)
from sarj_standards.libs.rules import DefaultLevel, ExpectedOutcome, Language, RuleCategory, RuleExample
from sarj_standards.libs.yaml_boundary import compose_yaml, mapping_items, scalar_text


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping
    from pathlib import Path

_CODE = "SARJ365"
_WORKFLOW = ".github/workflows/update.yml"
_WORKFLOW_TOKEN: Final = re.compile(r"\$\{\{\s*(?:github\.token|secrets\.GITHUB_TOKEN)\s*\}\}", re.IGNORECASE)
_MARK = "<workflow-token>"
_UNKNOWN = "<unknown>"
_ASSIGNMENT = r"""(?:[A-Za-z_]\w*=(?:"[^"]*"|'[^']*'|[^\s;&|]*)\s+)"""
_COMMAND: Final = re.compile(
    rf"(?:^|[;&|({{!]|(?<!\\)`|\b(?:then|do|else|if|elif|while|until)\b)\s*(?P<assigned>{_ASSIGNMENT}*)gh\s+(?P<arguments>.*)"
)
_ASSIGNED: Final = re.compile(r"""([A-Za-z_]\w*)=("[^"]*"|'[^']*'|[^\s;&|]*)""")
_SET_VARIABLE: Final = re.compile(
    r"""\s*(?:export\s+|readonly\s+)?([A-Za-z_]\w*)=("[^"]*"|'[^']*'|[^\s;&|]*)\s*(?:$|;|&&|#)"""
)
_CHANGES_TOKEN: Final = re.compile(
    r"""\bexport\s+(?P<exported>GH_TOKEN|GITHUB_TOKEN)=|(?:^|[;&]|\bthen\b)\s*(?P<own>GH_TOKEN|GITHUB_TOKEN)="""
    r"""(?:"?\$\(|(?:"[^"]*"|'[^']*'|[^\s;&|]*)\s*(?:$|;|&&|#))"""
)
_REFERENCE: Final = re.compile(r"\$(?:(\w+)|\{(\w+)(?::?[-?=][^}]*)?\})")
_CONTINUATION: Final = re.compile(r"\\\n\s*")
_COMMENT: Final = re.compile(r"^\s*#")
_WRITES: Final = re.compile(
    r"""api\b(?!.*(?:-X|--method)[ =]?["']?GET\b)"""
    r"""(?:"[^"]*"|'[^']*'|[^"';|&])*?(?:(?:-X|--method)[ =]?["']?(?:POST|PATCH)\b|\s(?:-[fF]|--(?:raw-)?field|--input)\b)"""
)
_OPENS: Final = re.compile(r"pr\s+(?:create|new)\b(?!.*\s--(?:dry-run|web)\b)")
_PULLS: Final = re.compile(r"/pulls(?=[\"'\s]|$)")
_BRANCH: Final = re.compile(r"/git/refs\b.*\brefs/heads/|/git/refs/heads/")
_STARTS_WORKFLOWS: Final = re.compile(r"workflow\s+run\b|api\b.*/dispatches\b")
_REQUESTS_WORKFLOW: Final = re.compile(r"\bcurl\b.*/dispatches\b")
_DISPATCH_ACTIONS: Final = frozenset({"benc-uk/workflow-dispatch", "peter-evans/repository-dispatch"})
_SCRIPT_STARTS_WORKFLOWS: Final = re.compile(r"createWorkflowDispatch|createDispatchEvent")
_PUSHES: Final = re.compile(
    r"(?:^|[;&|(])[ \t]*git[ \t]+(?:-C[ \t]+\S+[ \t]+)?push\b(?![^;&|\n]*--tags\b)", re.MULTILINE
)
_SCRIPT: Final = re.compile(
    r"(?:^|[;&|({!]|\b(?:then|do|else|if|elif|while|until)\b)\s*"
    rf"(?:(?!GH_TOKEN|GITHUB_TOKEN){_ASSIGNMENT})*(?:(?:bash|sh|source|\.)\s+(?:-\w+\s+)*)?"
    r"""["']?(?:\$GITHUB_WORKSPACE/|\$\{GITHUB_WORKSPACE\}/|\./)?([\w.-]+(?:/[\w.-]+)*\.(?:sh|bash))\b"""
)
_CREATE_PULL_REQUEST = "peter-evans/create-pull-request"
_RELEASE_PLEASE: Final = frozenset({"googleapis/release-please-action", "google-github-actions/release-please-action"})


class _Script(NamedTuple):
    text: str
    environment: Mapping[str, str]


@final
class WorkflowTokenOpensPullRequest(Rule):
    id = "workflow-token-opens-pull-request"
    documentation = RuleMeta(
        code=_CODE,
        default_level=DefaultLevel.WARNING,
        summary="Open pull requests from a workflow as a bot, not with the workflow's own token.",
        rationale=(
            "GitHub starts no checks by itself on a pull request that github.token opens or pushes to: each run waits "
            "until a person approves it. A repository or organization setting can also forbid that token to open pull "
            "requests, and then the workflow fails on every run. A branch that the token creates is refused when its "
            "commits change a workflow file."
        ),
        remediation=(
            "Mint a GitHub App token with actions/create-github-app-token, limited to contents and pull requests, and "
            "to workflows if the commits change a workflow file. Give it to the commands that create the branch and "
            "open the pull request. Where github.token has to open it, start the checks in the same job with gh "
            "workflow run: the token needs actions: write and the called workflow a workflow_dispatch trigger."
        ),
        category=RuleCategory.CORRECTNESS,
        languages=frozenset({Language.CONFIG}),
        file_patterns=(".github/workflows/*.yml", ".github/workflows/*.yaml"),
        references=(
            "https://docs.github.com/en/actions/concepts/security/github_token",
            "https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/trigger-a-workflow",
        ),
        examples={
            "workflow-token": RuleExample(
                title="The pull request waits for a person before any check runs",
                outcome=ExpectedOutcome.MATCH,
                files={
                    _WORKFLOW: (
                        "on: workflow_dispatch\n"
                        "jobs:\n"
                        "  update:\n"
                        "    runs-on: ubuntu-24.04\n"
                        "    timeout-minutes: 10\n"
                        "    steps:\n"
                        "      - run: gh pr create --head update-prices --fill\n"
                        "        env:\n"
                        "          GH_TOKEN: ${{ github.token }}\n"
                    )
                },
                focus_path=_WORKFLOW,
                expected_count=1,
                public=True,
            ),
            "bot-token": RuleExample(
                title="A GitHub App opens it, so the checks start",
                outcome=ExpectedOutcome.NO_MATCH,
                files={
                    _WORKFLOW: (
                        "on: workflow_dispatch\n"
                        "jobs:\n"
                        "  update:\n"
                        "    runs-on: ubuntu-24.04\n"
                        "    timeout-minutes: 10\n"
                        "    steps:\n"
                        "      - uses: actions/create-github-app-token@v3\n"
                        "        id: bot\n"
                        "        with:\n"
                        "          client-id: ${{ vars.BOT_CLIENT_ID }}\n"
                        "          private-key: ${{ secrets.BOT_PRIVATE_KEY }}\n"
                        "          permission-contents: write\n"
                        "          permission-pull-requests: write\n"
                        "      - run: gh pr create --head update-prices --fill\n"
                        "        env:\n"
                        "          GH_TOKEN: ${{ steps.bot.outputs.token }}\n"
                    )
                },
                focus_path=_WORKFLOW,
                expected_count=0,
                public=True,
            ),
        },
        limitations=(
            (
                "Follows the token through env and plain variables into inline commands and into Bash scripts that a "
                "step starts by a path from the repository root, one level deep. A script changed on its own is "
                "checked when its workflow is checked. Composite actions are not read."
            ),
            (
                "A token with a fallback, such as secrets.BOT_TOKEN || github.token, is accepted. So is a job that "
                "starts a workflow itself, or that pushes again in a later step. A workflow started from another job "
                "is not seen, and the job is reported."
            ),
            (
                "The branch is checked where gh api creates it beside a pull request. A git push is not, because its "
                "credentials come from the checkout."
            ),
        ),
    )

    @override
    def check(self, path: Path, source: str) -> list[Finding]:
        if target_kind(path) is not WorkflowTargetKind.WORKFLOW:
            return []
        try:
            root = compose_yaml(source)
        except yaml.YAMLError, RecursionError:
            return []
        jobs = mapping_value(root, "jobs") if isinstance(root, MappingNode) else None
        if not isinstance(root, MappingNode) or not isinstance(jobs, MappingNode):
            return []
        environment = _environment(root)
        lines = {
            node.start_mark.line + 1
            for _, job in mapping_items(jobs)
            if isinstance(job, MappingNode)
            for node in _token_uses(job, {**environment, **_environment(job)}, path.parent.parent.parent)
        }
        return [
            Finding(
                path,
                line,
                _CODE,
                "github.token opens this pull request or creates its branch, so its checks wait for a person's "
                "approval or GitHub refuses it; use a token from actions/create-github-app-token.",
            )
            for line in sorted(lines)
        ]


def _token_uses(job: MappingNode, environment: Mapping[str, str], root: Path) -> Iterator[Node]:
    found: list[Node] = []
    for step in mapping_sequence(mapping_value(job, "steps")):
        variables = {**environment, **_environment(step)}
        action = scalar_text(mapping_value(step, "uses")).partition("@")[0].lower()
        run = mapping_value(step, "run")
        scripts = [] if action else list(_scripts(_Script(scalar_text(run), variables), root))
        if _action_starts_workflows(step, action) or any(map(_starts_workflows, scripts)):
            return
        opener = mapping_value(step, "uses") if _action_opens(step, action, variables) else None
        if any(map(_script_opens, scripts)):
            opener = run
        if opener is not None:
            found.append(opener)
        elif any(_PUSHES.search(script.text) for script in scripts):
            found.clear()
    yield from found


def _action_starts_workflows(step: MappingNode, action: str) -> bool:
    return action in _DISPATCH_ACTIONS or _SCRIPT_STARTS_WORKFLOWS.search(_input(step, "script")) is not None


def _action_opens(step: MappingNode, action: str, environment: Mapping[str, str]) -> bool:
    if action == _CREATE_PULL_REQUEST:
        return _input_is_token(step, "token", default=True) and _input(step, "draft") != "always-true"
    if action in _RELEASE_PLEASE:
        return _input_is_token(step, "token", default=True) and _input(step, "skip-github-pull-request") != "true"
    if action == "actions/github-script":
        return _input_is_token(step, "github-token", default=True) and "pulls.create(" in _input(step, "script")
    if action == "speakeasy-api/sdk-generation-action":
        return (
            _input_is_token(step, "github_access_token", default=False)
            and _input(step, "mode") == "pr"
            and not _input(step, "pr_creation_pat")
        )
    if action == "changesets/action":
        own = environment.get("GITHUB_TOKEN")
        return _input_is_token(step, "github-token", default=True) if own is None else own == _MARK
    return False


def _input(step: MappingNode, name: str) -> str:
    return scalar_text(with_input_node(step, name)).strip()


def _input_is_token(step: MappingNode, name: str, *, default: bool) -> bool:
    return default if with_input_node(step, name) is None else _mark_token(_input(step, name)) == _MARK


def _scripts(script: _Script, root: Path) -> Iterator[_Script]:
    variables = dict(script.environment)
    yield script
    for line in _lines(script.text):
        _assign(line, variables)
        for match in _SCRIPT.finditer(line):
            called = root / match[1]
            if ".." not in called.parts and called.is_file() and (text := read_text(called)) is not None:
                yield _Script(text, dict(variables))


def _starts_workflows(script: _Script) -> bool:
    return any(
        _REQUESTS_WORKFLOW.search(line)
        or any(_STARTS_WORKFLOWS.match(match["arguments"]) for match in _COMMAND.finditer(line))
        for line in _lines(script.text)
    )


def _script_opens(script: _Script) -> bool:
    variables = dict(script.environment)
    opens = creates_branch = opens_with_token = False
    for line in _lines(script.text):
        _assign(line, variables)
        for match in _COMMAND.finditer(line):
            arguments = match["arguments"]
            writes = _WRITES.match(arguments) is not None
            has_token = _token(match["assigned"], variables) == _MARK
            if _OPENS.match(arguments) or (writes and _PULLS.search(arguments)):
                opens = True
                opens_with_token |= has_token
            elif writes and _BRANCH.search(arguments):
                creates_branch |= has_token
    return opens_with_token or (opens and creates_branch)


def _token(assigned: str, variables: Mapping[str, str]) -> str:
    own = {match[1]: _resolve(match[2], variables) for match in _ASSIGNED.finditer(assigned)}
    effective = {**variables, **own}
    return effective.get("GH_TOKEN") or effective.get("GITHUB_TOKEN") or ""


def _assign(line: str, variables: dict[str, str]) -> None:
    if (match := _SET_VARIABLE.match(line)) is not None:
        variables[match[1]] = _resolve(match[2], variables)
    elif (change := _CHANGES_TOKEN.search(line)) is not None:
        variables[change["exported"] or change["own"]] = _UNKNOWN


def _resolve(value: str, variables: Mapping[str, str]) -> str:
    text = _mark_token(value.strip("\"'"))
    if (reference := _REFERENCE.fullmatch(text)) is not None:
        return variables.get(reference[1] or reference[2], text)
    return text


def _mark_token(value: str) -> str:
    return _WORKFLOW_TOKEN.sub(_MARK, value.strip())


def _lines(script: str) -> Iterator[str]:
    for line in _CONTINUATION.sub(" ", _mark_token(script)).splitlines():
        if _COMMENT.match(line) is None:
            yield line


def _environment(node: MappingNode) -> dict[str, str]:
    entries = mapping_value(node, "env")
    return (
        {scalar_text(key): _mark_token(scalar_text(value)) for key, value in mapping_items(entries)}
        if isinstance(entries, MappingNode)
        else {}
    )
