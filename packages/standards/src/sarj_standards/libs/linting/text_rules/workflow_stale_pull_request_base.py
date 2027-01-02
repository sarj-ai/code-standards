from collections.abc import Sequence
from itertools import dropwhile
import re
from typing import TYPE_CHECKING, Final, final, override

import yaml
from yaml.nodes import MappingNode, Node, ScalarNode, SequenceNode

from sarj_standards.libs.linting.text_rule_base import Finding, Rule, RuleMeta
from sarj_standards.libs.linting.text_rules._github_expression import split_expression
from sarj_standards.libs.linting.text_rules._workflow_steps import (
    WorkflowTargetKind,
    mapping_sequence,
    mapping_value,
    target_kind,
    with_input_node,
)
from sarj_standards.libs.rules import DefaultLevel, ExpectedOutcome, Language, RuleCategory, RuleExample
from sarj_standards.libs.yaml_boundary import compose_yaml, mapping_items, scalar_text, sequence_items


if TYPE_CHECKING:
    from collections.abc import Collection, Iterator, Mapping
    from pathlib import Path

_CODE = "SARJ356"
_WORKFLOW = ".github/workflows/ci.yml"
_EVENT_BASE = "github.event.pull_request.base.sha"
_TRIGGERS: Final = frozenset({"pull_request", "workflow_call"})
_BOUND_TO_HEAD: Final = re.compile(
    r"pull_request\.head\.(?:sha|ref)|github\.head_ref|GITHUB_HEAD_REF|HEAD[\^~]|(?<!@)\^(?:[12@]|\{)"
    r"|merge-base|rev-list\s+--parents"
)
_MERGE_REF: Final = re.compile(
    r"\$\{\{\s*github\.(?:sha|ref|event\.pull_request\.merge_commit_sha)\s*\}\}|refs/pull/.*/merge"
)
_LEAVES_THE_MERGE: Final = re.compile(
    r"\bgh\s+pr\s+checkout\b"
    r"|\bgit\s+(?:checkout|switch|reset)\b[^\n]*(?:HEAD\^2|pull_request\.head\.|head_ref|HEAD_(?:SHA|REF))"
)
_COMPARES: Final = re.compile(r"base|before|from|since|against|commit|sha|args", re.IGNORECASE)
_NOT_A_COMPARISON: Final = re.compile(
    r"actions/(?:cache|upload-artifact|github-script)|docker/|codecov/|dawidd6/action-download-artifact|tj-actions/changed-files"
)
_EXPRESSION: Final = re.compile(r"\$\{\{.*?\}\}", re.DOTALL)
_COMPARED_PART: Final = re.compile(r"(?:^|--from(?:-ref)?[ =]|--base[ =]|ref=)<base>|<base>\.\.")
_CONTINUED_OR_COMMENT: Final = re.compile(r"\\\n|^[ \t]*#.*$", re.MULTILINE)
_FETCHES: Final = re.compile(
    r"\s*(?:git\s+(?:-C\s+\S+\s+)?fetch\b[^|;&]*(?:(?:\|\|\s*(?:true|:|exit\s+\d+)|&&\s*break)\s*)?|(?:\w+=\"?\$\()?gh\s(?!pr\s+checkout).*)"
)
_PREPARES: Final = re.compile(r"\s*(?:(?:echo|printf|set)\b(?:(?!\$\()[^|;&])*)?")
_EVENT: Final = re.compile(r"github\.event_name\s*([!=]=)\s*'(\w+)'")
_JOB = (
    "on: pull_request\n"
    "concurrency: {{ group: 'ci-${{{{ github.ref }}}}', cancel-in-progress: true }}\n"
    "jobs:\n"
    "  api:\n"
    "    runs-on: ubuntu-24.04\n"
    "    timeout-minutes: 10\n"
    "    steps:\n"
    "      - uses: actions/checkout@v7\n"
    "        with:\n"
    "          fetch-depth: 0\n"
    "      - run: ./scripts/check-api-changes.sh\n"
    "        env:\n"
    "          BASE: {base}\n"
)


@final
class WorkflowStalePullRequestBase(Rule):
    id = "workflow-stale-pull-request-base"
    documentation = RuleMeta(
        code=_CODE,
        default_level=DefaultLevel.WARNING,
        summary="Compare GitHub's pull request merge with its first parent, not with the base in the event.",
        rationale=(
            "On a pull request, actions/checkout checks out a merge of the pull request into the target branch. "
            "pull_request.base.sha is the target commit that the event recorded, and the merge can be built on a newer "
            "one. A comparison of the two then also shows what other people merged meanwhile, so a check fails on, or "
            "runs for, changes that the pull request does not make."
        ),
        remediation=(
            "For pull_request events, compare with HEAD^1, the target commit inside the checked-out merge; keep "
            "github.event.before for pushes. Resolve it with git rev-parse HEAD^1 where a tool wants a commit ID. "
            "fetch-depth: 2 is enough to compare files; reading the commits in HEAD^1..HEAD needs fetch-depth: 0. Or "
            "compare the pull request's own commits: git diff base...head with three dots and pull_request.head.sha."
        ),
        category=RuleCategory.CORRECTNESS,
        languages=frozenset({Language.CONFIG}),
        file_patterns=(".github/workflows/*.yml", ".github/workflows/*.yaml"),
        references=(
            "https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#pull_request",
            "https://github.com/actions/checkout#checkout-pull-request-head-commit-instead-of-merge-commit",
        ),
        examples={
            "event-base": RuleExample(
                title="The API check also sees what others merged after the event's base",
                outcome=ExpectedOutcome.MATCH,
                files={_WORKFLOW: _JOB.format(base="${{ github.event.pull_request.base.sha }}")},
                focus_path=_WORKFLOW,
                expected_count=1,
                public=True,
            ),
            "merge-parent": RuleExample(
                title="The first parent of the merge is the target it was built on",
                outcome=ExpectedOutcome.NO_MATCH,
                files={_WORKFLOW: _JOB.format(base="HEAD^1")},
                focus_path=_WORKFLOW,
                expected_count=0,
                public=True,
            ),
        },
        limitations=(
            (
                "Reports steps after a checkout of the merge, and env values of the job or workflow. A step that also "
                "names the head commit, a merge parent or git merge-base is accepted without checking how it uses "
                "them, and one such step clears the env values of its job."
            ),
            (
                "Does not follow a base commit through a script, a step output or a job output, or a checkout of the "
                "base into a second folder. Job and workflow env values are reported even if no step reads them, and a "
                "lookup of the commit outside git and gh is reported as a comparison. A job that also checks out "
                "another ref in place is not reported."
            ),
        ),
    )

    @override
    def check(self, path: Path, source: str) -> list[Finding]:
        if target_kind(path) is not WorkflowTargetKind.WORKFLOW or _EVENT_BASE not in source:
            return []
        try:
            root = compose_yaml(source)
        except yaml.YAMLError, RecursionError:
            return []
        if not isinstance(root, MappingNode) or _TRIGGERS.isdisjoint(_events(mapping_value(root, "on"))):
            return []
        jobs = mapping_value(root, "jobs")
        if not isinstance(jobs, MappingNode):
            return []
        environment = _entries(root, "env")
        bases = {
            node.start_mark.line + 1
            for _, job in mapping_items(jobs)
            if isinstance(job, MappingNode)
            for node in _stale_bases(job, environment)
        }
        return [
            Finding(
                path,
                line,
                _CODE,
                "The checked-out merge can hold a newer target than pull_request.base.sha, so this also compares other "
                "people's changes; use HEAD^1, or check out and compare pull_request.head.sha.",
            )
            for line in sorted(bases)
        ]


def _events(node: Node | None) -> set[str]:
    match node:
        case ScalarNode():
            return {scalar_text(node)}
        case SequenceNode():
            return {scalar_text(item) for item in sequence_items(node)}
        case MappingNode():
            return {scalar_text(key) for key, _ in mapping_items(node)}
        case _:
            return set()


def _stale_bases(job: MappingNode, workflow_environment: Mapping[str, Node]) -> Iterator[Node]:
    steps = list(mapping_sequence(mapping_value(job, "steps")))
    checkouts = [step for step in steps if _is_checkout(step)]
    if (
        not _runs_on_pull_request(job)
        or not any(map(_checks_out_merge, checkouts))
        or any(map(_checks_out_other_commit, checkouts))
    ):
        return
    environment = {**workflow_environment, **_entries(job, "env")}
    heads = {name for name, value in environment.items() if _BOUND_TO_HEAD.search(scalar_text(value))}
    if not heads and not any(map(_names_the_head, steps)):
        yield from filter(_is_event_base, environment.values())
    for step in _steps_on_the_merge(steps):
        if not _names_the_head(step, heads) and (base := _compared_base(step)) is not None:
            yield base


def _steps_on_the_merge(steps: Sequence[MappingNode]) -> Iterator[MappingNode]:
    for step in dropwhile(lambda step: not (_is_checkout(step) and _checks_out_merge(step)), steps):
        if _LEAVES_THE_MERGE.search(scalar_text(mapping_value(step, "run"))):
            return
        if not _is_checkout(step) and _runs_on_pull_request(step):
            yield step


def _compared_base(step: MappingNode) -> Node | None:
    if uses := scalar_text(mapping_value(step, "uses")):
        return _action_base(step, uses)
    return _script_base(step, mapping_value(step, "run"))


def _action_base(step: MappingNode, uses: str) -> Node | None:
    if _NOT_A_COMPARISON.match(uses) or (uses.startswith("dorny/paths-filter@") and _reads_api(step)):
        return None
    inputs = _entries(step, "with")
    return next((value for name, value in inputs.items() if _is_event_base(value) and _COMPARES.search(name)), None)


def _script_base(step: MappingNode, run: Node | None) -> Node | None:
    variables = {name: value for name, value in _entries(step, "env").items() if _is_event_base(value)}
    script = _CONTINUED_OR_COMMENT.sub(" ", _mark_base(scalar_text(run)))
    names = re.compile("|".join(("<base>", *(rf"\b{re.escape(name)}\b" for name in variables))))
    lines = [line for line in script.splitlines() if _PREPARES.fullmatch(line) is None]
    used = [line for line in lines if names.search(line)]
    only_fetched = bool(used) and all(map(_FETCHES.fullmatch, used)) and "FETCH_HEAD" not in script
    if only_fetched or all(map(_FETCHES.fullmatch, lines)):
        return None
    return run if "<base>" in "".join(used) else next(iter(variables.values()), None)


def _names_the_head(step: MappingNode, variables: Collection[str] = ()) -> bool:
    texts = [
        scalar_text(text) for name in ("env", "run", "with") for text in _scalars(mapping_value(step, name), set())
    ]
    return any(
        _BOUND_TO_HEAD.search(text) or any(re.search(rf"\b{re.escape(name)}\b", text) for name in variables)
        for text in texts
    )


def _mark_base(text: str) -> str:
    return _EXPRESSION.sub(lambda match: "<base>" if _EVENT_BASE in match[0] else match[0], text)


def _is_event_base(value: Node) -> bool:
    text = scalar_text(value)
    return _EVENT_BASE in text and _COMPARED_PART.search(_mark_base(text.strip())) is not None


def _runs_on_pull_request(job_or_step: MappingNode) -> bool:
    condition = scalar_text(mapping_value(job_or_step, "if")).strip().removeprefix("${{").removesuffix("}}")
    return "github.event.pull_request." in condition or any(
        map(_allows_pull_request, split_expression(condition, "||"))
    )


def _allows_pull_request(condition: str) -> bool:
    tests = {(test[1], test[2]) for test in _EVENT.finditer(condition)}
    wanted = {event for sign, event in tests if sign == "=="}
    return ("!=", "pull_request") not in tests and (not wanted or "pull_request" in wanted)


def _reads_api(step: MappingNode) -> bool:
    token = with_input_node(step, "token")
    return token is None or bool(scalar_text(token))


def _is_checkout(step: MappingNode) -> bool:
    return scalar_text(mapping_value(step, "uses")).partition("@")[0].endswith("/checkout")


def _checks_out_merge(step: MappingNode) -> bool:
    ref = scalar_text(with_input_node(step, "ref"))
    return _is_in_place(step) and (not ref or _MERGE_REF.fullmatch(ref) is not None)


def _checks_out_other_commit(step: MappingNode) -> bool:
    ref = scalar_text(with_input_node(step, "ref"))
    return (_is_in_place(step) and not _checks_out_merge(step)) or _BOUND_TO_HEAD.search(ref) is not None


def _is_in_place(step: MappingNode) -> bool:
    return all(with_input_node(step, name) is None for name in ("repository", "path"))


def _entries(node: MappingNode, name: str) -> dict[str, Node]:
    entries = mapping_value(node, name)
    return (
        {scalar_text(key): value for key, value in mapping_items(entries)} if isinstance(entries, MappingNode) else {}
    )


def _scalars(node: Node | None, seen: set[int]) -> Iterator[ScalarNode]:
    if node is None or id(node) in seen:
        return
    seen.add(id(node))
    match node:
        case ScalarNode():
            yield node
        case SequenceNode():
            for item in sequence_items(node):
                yield from _scalars(item, seen)
        case MappingNode():
            for _, value in mapping_items(node):
                yield from _scalars(value, seen)
        case _:
            return
