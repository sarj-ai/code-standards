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
)
from sarj_standards.libs.rules import DefaultLevel, ExpectedOutcome, Language, RuleCategory, RuleExample
from sarj_standards.libs.yaml_boundary import compose_yaml, mapping_items, scalar_text, sequence_items


if TYPE_CHECKING:
    from collections.abc import Collection, Iterator
    from pathlib import Path

_CODE = "SARJ375"
_WORKFLOW = ".github/workflows/ci.yml"
_BEFORE = "github.event.before"
_EXPRESSION: Final = re.compile(r"\$\{\{(.*?)\}\}", re.DOTALL)
_COMMENT: Final = re.compile(r"^[ \t]*#.*$", re.MULTILINE)
_COMPARISON: Final = re.compile(r"[=!]=|[<>]")
_EVENT_TEST: Final = re.compile(r"github\.event_name\s*([=!]=)\s*'(\w+)'")
_EVENT_CALL: Final = re.compile(
    r"(?P<call>startsWith|contains)\(\s*(?:github\.event_name\s*,\s*'(?P<text>\w+)'"
    r"|fromJSON\(\s*'(?P<events>[^']*)'\s*\)\s*,\s*github\.event_name)\s*\)",
    re.IGNORECASE,
)
_CALL: Final = re.compile(r"(?:format|case)\s*\((.*)\)", re.DOTALL | re.IGNORECASE)
_EMPTY_ON_PUSH: Final = re.compile(
    r"github\.(?:event\.(?!(?:ref|before|after|created|deleted|forced|base_ref|compare|commits|head_commit|repository"
    r"|pusher|sender|organization|installation|enterprise)\b)\w+|(?:head|base)_ref\b)[\w.-]*|inputs\.[\w.-]+"
)
_COMPARED_WITH: Final = re.compile(
    r"\s*(?P<sign>[=!]=)\s*(?:(?P<empty>null|false|0|'')|(?P<text>true|'[^']+'|github\.[\w.]+))"
)
_DIFFERS_BY_PUSH: Final = re.compile(
    r"github\.(?:run_id|run_number|sha|workflow_sha|event\.(?:before|after|compare|commits|head_commit))\b"
    r"|\b(?:needs|steps|env)\."
)
_OUTPUT: Final = re.compile(r"\bneeds\.|\bsteps\.(?P<step>[\w-]+)")
_LOOKS_UP_RUNS: Final = re.compile(r"listWorkflowRuns|\bgh\s+run\s+list\b|/actions/(?:workflows/[^\s/]+/)?runs\b")
_NOT_A_COMPARISON: Final = re.compile(r"[\w-]+/cache[/@]|actions/(?:upload|download)-artifact@|(?:docker|depot)/")
_BEFORE_VALUE: Final = r"\$\{\{\s*github\.event\.before\s*\}\}"
_NEW_BRANCH_TEST: Final = re.compile(rf"[\"']?{_BEFORE_VALUE}[\"']?\s*(?:[=!]=?=?\s*[\"']?0{{40}}|=~\s*\^0)")
_LINK: Final = re.compile(rf"/compare/{_BEFORE_VALUE}")
_API: Final = re.compile(r"\bapi\b|api_url", re.IGNORECASE)
_BRANCH_FILTERS: Final = frozenset({"branches", "branches-ignore"})
_TAG_FILTERS: Final = frozenset({"tags", "tags-ignore"})
_TOKENS: Final = frozenset({"GH_TOKEN", "GITHUB_TOKEN", "github-token"})
_READS_RUNS: Final = frozenset({"read", "write", "read-all", "write-all"})
_JOB = (
    "on:\n"
    "  pull_request:\n"
    "  push:\n"
    "    branches: [main]\n"
    "concurrency:\n"
    "  group: ${{{{ github.workflow }}}}-${{{{ {group} }}}}\n"
    "  cancel-in-progress: true\n"
    "jobs:\n"
    "  migrations:\n"
    "    runs-on: ubuntu-24.04\n"
    "    timeout-minutes: 10\n"
    "    steps:\n"
    "      - uses: actions/checkout@v7\n"
    "        with:\n"
    "          fetch-depth: 0\n"
    "      - run: ./scripts/check-new-migrations.sh\n"
    "        env:\n"
    "          BASE: ${{{{ github.event_name == 'push' && github.event.before || 'HEAD^1' }}}}\n"
)


@final
class WorkflowDroppedPushRange(Rule):
    id = "workflow-dropped-push-range"
    documentation = RuleMeta(
        code=_CODE,
        default_level=DefaultLevel.WARNING,
        summary="Give each push its own run when the run looks only at the commits of that push.",
        rationale=(
            "github.event.before is the tip before this push, so the run sees only the commits that this push added. "
            "When pushes share a concurrency group, GitHub drops a run as soon as a newer push arrives: the waiting "
            "one always, the running one with cancel-in-progress. The newer run starts from its own before, so "
            "nothing ever checks, builds or deploys the commits of the dropped run."
        ),
        remediation=(
            "Group pull requests by number and every other run by itself: ${{ github.workflow }}-"
            "${{ github.event.pull_request.number || github.run_id }}. In the group of a job, keep the job's name and "
            "its matrix values in front of that, or the jobs of one run cancel each other. If pushes have to replace "
            "each other, for example in a deployment, compare with the commit of the last successful run instead of "
            "github.event.before; give the job the permission actions: read for it. Where every run has to happen but "
            "not two at once, set queue: max (at most 100 runs wait) and leave cancel-in-progress off."
        ),
        category=RuleCategory.CORRECTNESS,
        languages=frozenset({Language.CONFIG}),
        file_patterns=(".github/workflows/*.yml", ".github/workflows/*.yaml"),
        references=(
            "https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/control-workflow-concurrency",
            "https://docs.github.com/en/webhooks/webhook-events-and-payloads#push",
        ),
        examples={
            "shared-by-pushes": RuleExample(
                title="Two quick merges: the migration of the first one is never checked",
                outcome=ExpectedOutcome.MATCH,
                files={_WORKFLOW: _JOB.format(group="github.ref")},
                focus_path=_WORKFLOW,
                expected_count=1,
                public=True,
            ),
            "own-run": RuleExample(
                title="Only runs of the same pull request replace each other",
                outcome=ExpectedOutcome.NO_MATCH,
                files={_WORKFLOW: _JOB.format(group="github.event.pull_request.number || github.run_id")},
                focus_path=_WORKFLOW,
                expected_count=0,
                public=True,
            ),
        },
        limitations=(
            (
                "Reports the group of the workflow, or of the job that reads github.event.before, once. A job that "
                "only follows such a job is not reported. Nor is a tool that reads the push range by itself, such as "
                "a path filter without a base or a script that reads the event file, and workflows that only other "
                "workflows call, and a job whose script reads a variable of the workflow without naming it in the job."
            ),
            (
                "Accepts a value that takes a step or job output first, and a step that has a GitHub token and may "
                "read workflow runs, without checking that they look up the last successful run. In a workflow that "
                "lists its runs, also accepts a step whose condition uses an earlier step or job. A script that finds its "
                "base in another way, such as a tag that a deployment moves, is reported."
            ),
            (
                "A group that depends on an unknown condition or value is accepted if it can differ between pushes. "
                "Workflows that run only on pushed tags are skipped."
            ),
        ),
    )

    @override
    def check(self, path: Path, source: str) -> list[Finding]:
        if target_kind(path) is not WorkflowTargetKind.WORKFLOW or _BEFORE not in source:
            return []
        try:
            root = compose_yaml(source)
            if not isinstance(root, MappingNode) or not _runs_on_pushed_branches(mapping_value(root, "on")):
                return []
            lines = {group.start_mark.line + 1 for group in _shared_groups(root, source)}
        except yaml.YAMLError, RecursionError:
            return []
        return [
            Finding(
                path,
                line,
                _CODE,
                "Pushes share this concurrency group, so GitHub drops a push run when a newer push arrives, and no "
                "later run looks at its github.event.before range; use github.run_id for pushes, or compare with the "
                "last successful run.",
            )
            for line in sorted(lines)
        ]


def _runs_on_pushed_branches(triggers: Node | None) -> bool:
    match triggers:
        case MappingNode():
            push = mapping_value(triggers, "push")
            if not isinstance(push, MappingNode):
                return push is not None
            filters = {scalar_text(key) for key, _ in mapping_items(push)}
            return _TAG_FILTERS.isdisjoint(filters) or not _BRANCH_FILTERS.isdisjoint(filters)
        case SequenceNode():
            return any(scalar_text(event) == "push" for event in sequence_items(triggers))
        case _:
            return scalar_text(triggers) == "push"


def _shared_groups(root: MappingNode, source: str) -> Iterator[Node]:
    looks_up_runs = _LOOKS_UP_RUNS.search(source) is not None
    workflow_group = _shared_group(root)
    environment = mapping_value(root, "env")
    names = [
        scalar_text(name)
        for name, value in (mapping_items(environment) if isinstance(environment, MappingNode) else ())
        if isinstance(value, ScalarNode) and _passes_before(value)
    ]
    jobs = mapping_value(root, "jobs")
    for _, job in mapping_items(jobs) if isinstance(jobs, MappingNode) else ():
        if not isinstance(job, MappingNode) or _skips_pushes(job):
            continue
        reads = _reads_push_range(job, root, looks_up_runs=looks_up_runs)
        if (reads or names) and workflow_group is not None:
            yield workflow_group
        text = source[job.start_mark.index : job.end_mark.index]
        if (reads or any(name in text for name in names)) and (group := _shared_group(job)) is not None:
            yield group


def _shared_group(node: MappingNode) -> Node | None:
    concurrency = mapping_value(node, "concurrency")
    group = mapping_value(concurrency, "group") if isinstance(concurrency, MappingNode) else concurrency
    if not isinstance(group, ScalarNode) or (
        isinstance(concurrency, MappingNode) and scalar_text(mapping_value(concurrency, "queue")) == "max"
    ):
        return None
    differs = any(_differs_by_push(part[1]) for part in _EXPRESSION.finditer(scalar_text(group)))
    return None if differs else group


def _reads_push_range(job: MappingNode, root: MappingNode, *, looks_up_runs: bool) -> bool:
    if any(_passes_before(text) for name in ("env", "with", "outputs") for text in _scalars(mapping_value(job, name))):
        return True
    may_read_runs = _may_read_runs(job, root)
    steps = list(mapping_sequence(mapping_value(job, "steps")))
    has_token = _has_token(root) or _has_token(job)
    skipped = frozenset(scalar_text(mapping_value(step, "id")) for step in steps if _skips_pushes(step))
    return any(
        _step_reads_range(
            step, skipped, looks_up=may_read_runs and (has_token or _has_token(step) or _lists_runs(step))
        )
        for step in steps
        if not (_skips_pushes(step) or (looks_up_runs and _OUTPUT.search(scalar_text(mapping_value(step, "if")))))
    )


def _step_reads_range(step: MappingNode, skipped: Collection[str], *, looks_up: bool) -> bool:
    if looks_up or _NOT_A_COMPARISON.match(scalar_text(mapping_value(step, "uses"))):
        return False
    return any(
        _passes_before(text, skipped) for name in ("env", "with", "run") for text in _scalars(mapping_value(step, name))
    )


def _has_token(node: MappingNode) -> bool:
    return any(
        scalar_text(key) in _TOKENS
        for name in ("env", "with")
        if isinstance(entries := mapping_value(node, name), MappingNode)
        for key, _ in mapping_items(entries)
    )


def _lists_runs(step: MappingNode) -> bool:
    return any(
        _LOOKS_UP_RUNS.search(scalar_text(text))
        for name in ("run", "with")
        for text in _scalars(mapping_value(step, name))
    )


def _may_read_runs(job: MappingNode, root: MappingNode) -> bool:
    permissions = mapping_value(job, "permissions") or mapping_value(root, "permissions")
    if isinstance(permissions, MappingNode):
        permissions = mapping_value(permissions, "actions")
        return scalar_text(permissions) in _READS_RUNS
    return permissions is None or scalar_text(permissions) in _READS_RUNS


def _skips_pushes(job_or_step: MappingNode) -> bool:
    condition = scalar_text(mapping_value(job_or_step, "if")).strip().removeprefix("${{").removesuffix("}}")
    return _holds_on_push(condition) is False


def _passes_before(node: ScalarNode, skipped: Collection[str] = ()) -> bool:
    text = _NEW_BRANCH_TEST.sub("", _COMMENT.sub("", scalar_text(node)))
    if _API.search(text) is None:
        text = _LINK.sub("", text)
    return any(_may_be_before(part[1], skipped) for part in _EXPRESSION.finditer(text) if _BEFORE in part[1])


def _may_be_before(expression: str, skipped: Collection[str]) -> bool:
    for value in _values_on_push(expression):
        if (output := _OUTPUT.search(value)) is not None:
            if output["step"] not in skipped:
                return False
        elif _BEFORE in value:
            return True
    return False


def _differs_by_push(expression: str) -> bool:
    return any(_DIFFERS_BY_PUSH.search(value) for value in _values_on_push(expression))


def _values_on_push(expression: str) -> Iterator[str]:
    for alternative in split_expression(expression, "||"):
        *conditions, value = (part.strip() for part in split_expression(alternative, "&&"))
        known = [_holds_on_push(condition) for condition in conditions]
        if False in known or _EMPTY_ON_PUSH.match(value):
            continue
        if _is_group(value):
            yield from _values_on_push(value[1:-1])
            continue
        if (call := _CALL.fullmatch(value)) is not None:
            yield call[1]
        elif _COMPARISON.search(value) is None:
            yield value
        if None not in known and not value.startswith(("needs.", "steps.", "env.", "vars.", "matrix.")):
            return


def _holds_on_push(condition: str) -> bool | None:
    alternatives = split_expression(condition, "||")
    if len(alternatives) > 1:
        known = [_holds_on_push(alternative) for alternative in alternatives]
        return True if True in known else None if None in known else False
    parts = split_expression(condition, "&&")
    if len(parts) > 1:
        known = [_holds_on_push(part) for part in parts]
        return False if False in known else None if None in known else True
    return _test_holds_on_push(condition.strip())


def _test_holds_on_push(test: str) -> bool | None:
    if _is_group(test):
        return _holds_on_push(test[1:-1])
    if test.startswith("!"):
        return None if (known := _holds_on_push(test[1:])) is None else not known
    if (event := _EVENT_TEST.fullmatch(test)) is not None:
        return (event[2] == "push") == (event[1] == "==")
    if (call := _EVENT_CALL.fullmatch(test)) is not None:
        if call["text"] is None:
            return '"push"' in call["events"]
        return "push".startswith(call["text"]) if call["call"].lower() == "startswith" else call["text"] in "push"
    if (empty := _EMPTY_ON_PUSH.match(test)) is not None:
        rest = test[empty.end() :]
        compared = _COMPARED_WITH.fullmatch(rest)
        return (compared["empty"] is not None) == (compared["sign"] == "==") if compared else None if rest else False
    if test.startswith("contains(") and test.endswith(")") and _EMPTY_ON_PUSH.match(test, len("contains(")):
        return False
    return False if test == "false" else None


def _is_group(expression: str) -> bool:
    return expression.startswith("(") and expression.endswith(")")


def _scalars(node: Node | None) -> Iterator[ScalarNode]:
    match node:
        case ScalarNode():
            yield node
        case MappingNode():
            yield from (value for _, value in mapping_items(node) if isinstance(value, ScalarNode))
        case _:
            return
