from enum import StrEnum
import re
from typing import TYPE_CHECKING, Final, final, override

from pydantic import ConfigDict, RootModel, ValidationError
import yaml
from yaml.nodes import MappingNode, Node, ScalarNode, SequenceNode

from sarj_standards.libs.linting.text_rule_base import Finding, Rule, RuleMeta
from sarj_standards.libs.linting.text_rules._workflow_steps import YAML_NULL_TAG, mapping_value, step_is_disabled
from sarj_standards.libs.rules import DefaultLevel, ExpectedOutcome, Language, RuleCategory, RuleExample
from sarj_standards.libs.yaml_boundary import compose_yaml, mapping_items, scalar_text, sequence_items


if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path


class _Scenario(StrEnum):
    FEATURE_PUSH = "push"
    PULL_REQUEST = "pull_request"


class _Tri(StrEnum):
    TRUE = "true"
    FALSE = "false"
    UNKNOWN = "unknown"


_CODE = "SARJ369"
_WORKFLOW = ".github/workflows/ci.yml"
_COMMIT_PR_TYPES: Final = frozenset({"opened", "synchronize"})
_ALL_BRANCH_PATTERNS: Final = frozenset({"*", "**"})
_OUTER_EXPR: Final = re.compile(r"^\$\{\{(.*)\}\}$", re.DOTALL)
_BYPASSES_UPSTREAM_SKIP: Final = re.compile(r"\b(?:always|failure|cancelled)\s*\(\s*\)", re.IGNORECASE)
_EVENT_EQ: Final = re.compile(
    r"^(?:github\.event_name\s*==\s*'([^']*)'|'([^']*)'\s*==\s*github\.event_name)$",
    re.IGNORECASE,
)
_EVENT_NE: Final = re.compile(
    r"^(?:github\.event_name\s*!=\s*'([^']*)'|'([^']*)'\s*!=\s*github\.event_name)$",
    re.IGNORECASE,
)
_REF_EQ: Final = re.compile(
    r"^(?:github\.(?:ref|ref_name)\s*==\s*(?:'([^']*)'|github\.event\.repository\.default_branch)"
    r"|(?:'([^']*)'|github\.event\.repository\.default_branch)\s*==\s*github\.(?:ref|ref_name))$",
    re.IGNORECASE,
)
_REF_STARTS_WITH: Final = re.compile(
    r"^startsWith\s*\(\s*github\.(ref|ref_name)\s*,\s*'([^']*)'\s*\)$",
    re.IGNORECASE,
)
_REF_TYPE_EQ: Final = re.compile(
    r"^(?:github\.ref_type\s*==\s*'([^']*)'|'([^']*)'\s*==\s*github\.ref_type)$",
    re.IGNORECASE,
)
_CONTAINS_REF: Final = re.compile(
    r"^contains\s*\(\s*github\.ref\s*,\s*'([^']*)'\s*\)$",
    re.IGNORECASE,
)
_CONTAINS_JSON_ARRAY: Final = re.compile(
    r"^contains\s*\(\s*fromJson\s*\(\s*'([^']*)'\s*\)\s*,\s*github\.(event_name|ref|ref_name)\s*\)$",
    re.IGNORECASE,
)
_PR_FIELD_EQ_BOOL: Final = re.compile(
    r"^(?:github\.event\.pull_request(?:\.[A-Za-z0-9_*-]+)*\s*(==|!=)\s*(true|false|null|'[^']*')"
    r"|(true|false|null|'[^']*')\s*(==|!=)\s*github\.event\.pull_request(?:\.[A-Za-z0-9_*-]+)*)$",
    re.IGNORECASE,
)
_PR_FIELD_BARE: Final = re.compile(r"^github\.event\.pull_request(?:\.[A-Za-z0-9_*-]+)*$", re.IGNORECASE)


class _JsonStringList(RootModel[tuple[str, ...]]):
    model_config = ConfigDict(frozen=True)


_PR_CONTAINS: Final = re.compile(
    r"^contains\s*\(\s*github\.event\.pull_request(?:\.[A-Za-z0-9_*-]+)*\s*,\s*'([^']*)'\s*\)$",
    re.IGNORECASE,
)

_DUPLICATE_WORKFLOW = (
    "on:\n"
    "  push:\n"
    "  pull_request:\n"
    "concurrency:\n"
    "  group: ${{ github.workflow }}-${{ github.event.pull_request.number || github.run_id }}\n"
    "  cancel-in-progress: true\n"
    "jobs:\n"
    "  test:\n"
    "    runs-on: ubuntu-24.04\n"
    "    timeout-minutes: 10\n"
    "    steps:\n"
    "      - run: make test\n"
)
_FILTERED_WORKFLOW = (
    "on:\n"
    "  push:\n"
    "    branches: [main]\n"
    "  pull_request:\n"
    "concurrency:\n"
    "  group: ${{ github.workflow }}-${{ github.event.pull_request.number || github.run_id }}\n"
    "  cancel-in-progress: true\n"
    "jobs:\n"
    "  test:\n"
    "    runs-on: ubuntu-24.04\n"
    "    timeout-minutes: 10\n"
    "    steps:\n"
    "      - run: make test\n"
)


@final
class WorkflowDuplicatePullRequestPush(Rule):
    id = "workflow-duplicate-pull-request-push"
    documentation = RuleMeta(
        code=_CODE,
        default_level=DefaultLevel.WARNING,
        summary="Restrict push triggers when a workflow also runs on pull_request.",
        rationale=(
            "Declaring both pull_request and an unfiltered push trigger (including push.branches: ['*'] or ['**']) "
            "starts two full workflow runs on every commit pushed to a pull request branch: one for the branch push "
            "and one for the pull request merge commit. Even with a concurrency group keyed on github.ref, the two "
            "events use different refs and both run to completion, doubling CI compute."
        ),
        remediation=(
            "Restrict push with branches (for example, branches: [main]) or tags, remove push if pull_request alone "
            "covers the workflow, or gate every job so no job runs on both feature-branch pushes and pull requests."
        ),
        category=RuleCategory.PERFORMANCE,
        languages=frozenset({Language.CONFIG}),
        file_patterns=(".github/workflows/*.yml", ".github/workflows/*.yaml"),
        references=(
            "https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-syntax#onpushpull_requestpull_request_targetpathspaths-ignore",
            "https://docs.github.com/en/actions/using-workflows/events-that-trigger-workflows#push",
        ),
        examples={
            "unfiltered-push-and-pull-request": RuleExample(
                title="Unfiltered push alongside pull_request runs jobs twice per PR push",
                outcome=ExpectedOutcome.MATCH,
                files={_WORKFLOW: _DUPLICATE_WORKFLOW},
                focus_path=_WORKFLOW,
                expected_count=1,
                public=True,
            ),
            "branch-filtered-push": RuleExample(
                title="Restricting push to integration branches avoids duplicate PR runs",
                outcome=ExpectedOutcome.NO_MATCH,
                files={_WORKFLOW: _FILTERED_WORKFLOW},
                focus_path=_WORKFLOW,
                expected_count=0,
                public=True,
            ),
        },
        limitations=(
            (
                "Checks pull_request triggers that fire on opened or synchronize commits paired with push triggers "
                "lacking branch or tag filters (or using '*' / '**' wildcards). Workflows with explicit "
                "push.branches-ignore, push.tags-only, or push.tags-ignore-only filters, or whose jobs (accounting "
                "for needs: propagation) never run on both feature-branch pushes and pull requests, are not reported."
            ),
            (
                "Does not report push paired with pull_request_target, and evaluates only job-level if conditions "
                "and needs dependencies rather than per-step guards."
            ),
        ),
    )

    @override
    def check(self, path: Path, source: str) -> list[Finding]:
        workflows = path.parent
        if (workflows.name, workflows.parent.name) != ("workflows", ".github") or path.suffix.lower() not in {
            ".yml",
            ".yaml",
        }:
            return []
        lowered = source.lower()
        if "pull_request" not in lowered or "push" not in lowered:
            return []
        try:
            root = compose_yaml(source)
        except yaml.YAMLError:
            return []
        if not isinstance(root, MappingNode):
            return []
        push_node = _unfiltered_push_with_pr(mapping_value(root, "on"))
        if push_node is None or not _has_overlapping_job(root):
            return []
        return [
            Finding(
                path,
                push_node.start_mark.line + 1,
                _CODE,
                "Workflow triggers on both pull_request and unfiltered push, running jobs twice on every commit "
                "pushed to a pull request branch; restrict push with branches or tags, or remove push.",
            )
        ]


def _unfiltered_push_with_pr(triggers: Node | None) -> Node | None:
    if isinstance(triggers, SequenceNode):
        push_item: Node | None = None
        has_pr = False
        for item in sequence_items(triggers):
            name = scalar_text(item).strip()
            if name == "push":
                push_item = item
            elif name == "pull_request":
                has_pr = True
        return push_item if has_pr else None
    if not isinstance(triggers, MappingNode):
        return None
    push_key: Node | None = None
    push_val: Node | None = None
    pr_val: Node | None = None
    has_pr = False
    for key, value in mapping_items(triggers):
        name = scalar_text(key).strip()
        if name == "push":
            push_key = key
            push_val = value
        elif name == "pull_request":
            has_pr = True
            pr_val = value
    if (
        push_key is None
        or not has_pr
        or not _pull_request_runs_on_commit(pr_val)
        or not _push_runs_on_feature_branches(push_val)
    ):
        return None
    return push_key


def _pull_request_runs_on_commit(event: Node | None) -> bool:
    if not isinstance(event, MappingNode):
        return True
    types_node = mapping_value(event, "types")
    if types_node is None or (isinstance(types_node, ScalarNode) and types_node.tag == YAML_NULL_TAG):
        return True
    names = [name.lower() for name in _scalar_list(types_node)]
    if not names:
        return True
    return any(name in _COMMIT_PR_TYPES for name in names)


def _push_runs_on_feature_branches(event: Node | None) -> bool:
    if not isinstance(event, MappingNode):
        return True
    branches_ignore = mapping_value(event, "branches-ignore")
    if branches_ignore is not None and _scalar_list(branches_ignore):
        return False
    branches_node = mapping_value(event, "branches")
    if branches_node is not None and (patterns := _scalar_list(branches_node)):
        positive = [pattern for pattern in patterns if not pattern.startswith("!")]
        return any(pattern in _ALL_BRANCH_PATTERNS for pattern in positive)
    for tag_key in ("tags", "tags-ignore"):
        tag_node = mapping_value(event, tag_key)
        if tag_node is not None and _scalar_list(tag_node):
            return False
    return True


def _scalar_list(node: Node) -> list[str]:
    items = sequence_items(node) if isinstance(node, SequenceNode) else (node,)
    return [
        text
        for item in items
        if isinstance(item, ScalarNode) and item.tag != YAML_NULL_TAG and (text := scalar_text(item).strip())
    ]


def _has_overlapping_job(root: MappingNode) -> bool:
    jobs_node = mapping_value(root, "jobs")
    if not isinstance(jobs_node, MappingNode):
        return False
    jobs = {scalar_text(key).strip(): job for key, job in mapping_items(jobs_node) if isinstance(job, MappingNode)}
    if not jobs:
        return False
    push_cache: dict[str, bool] = {}
    pr_cache: dict[str, bool] = {}
    return any(
        _job_can_run(job_id, jobs, _Scenario.FEATURE_PUSH, push_cache, set())
        and _job_can_run(job_id, jobs, _Scenario.PULL_REQUEST, pr_cache, set())
        for job_id in jobs
    )


def _job_can_run(
    job_id: str,
    jobs: Mapping[str, MappingNode],
    scenario: _Scenario,
    memo: dict[str, bool],
    visiting: set[str],
) -> bool:
    if (cached := memo.get(job_id)) is not None:
        return cached
    if job_id in visiting or (job := jobs.get(job_id)) is None:
        return True
    visiting.add(job_id)
    result = _compute_job_can_run(job, jobs, scenario, memo, visiting)
    visiting.remove(job_id)
    memo[job_id] = result
    return result


def _compute_job_can_run(
    job: MappingNode,
    jobs: Mapping[str, MappingNode],
    scenario: _Scenario,
    memo: dict[str, bool],
    visiting: set[str],
) -> bool:
    if step_is_disabled(job):
        return False
    condition_node = mapping_value(job, "if")
    raw_cond = (
        scalar_text(condition_node)
        if isinstance(condition_node, ScalarNode) and condition_node.tag != YAML_NULL_TAG
        else ""
    )
    expr = _strip_expression_wrapper(raw_cond)
    if expr and _eval_expr(expr, scenario) is _Tri.FALSE:
        return False
    if expr and _BYPASSES_UPSTREAM_SKIP.search(expr) is not None:
        return True
    needs_node = mapping_value(job, "needs")
    if needs_node is None:
        return True
    return all(_job_can_run(dep, jobs, scenario, memo, visiting) for dep in _scalar_list(needs_node) if dep in jobs)


def _eval_expr(expr: str, scenario: _Scenario) -> _Tri:
    stripped = _strip_outer_parens(expr)
    if not stripped:
        return _Tri.UNKNOWN
    if len(or_parts := _split_top_level(stripped, "||")) > 1:
        return _tri_or([_eval_expr(part, scenario) for part in or_parts])
    if len(and_parts := _split_top_level(stripped, "&&")) > 1:
        return _tri_and([_eval_expr(part, scenario) for part in and_parts])
    if stripped.startswith("!"):
        return _tri_not(_eval_expr(stripped[1:], scenario))
    return _eval_atom(stripped, scenario)


def _tri_not(value: _Tri) -> _Tri:
    match value:
        case _Tri.TRUE:
            return _Tri.FALSE
        case _Tri.FALSE:
            return _Tri.TRUE
        case _Tri.UNKNOWN:
            return _Tri.UNKNOWN


def _tri_and(values: Sequence[_Tri]) -> _Tri:
    if _Tri.FALSE in values:
        return _Tri.FALSE
    if all(value is _Tri.TRUE for value in values):
        return _Tri.TRUE
    return _Tri.UNKNOWN


def _tri_or(values: Sequence[_Tri]) -> _Tri:
    if _Tri.TRUE in values:
        return _Tri.TRUE
    if all(value is _Tri.FALSE for value in values):
        return _Tri.FALSE
    return _Tri.UNKNOWN


def _eval_atom(term: str, scenario: _Scenario) -> _Tri:
    lower = term.lower()
    if lower == "false":
        return _Tri.FALSE
    if lower == "true":
        return _Tri.TRUE
    if (event_result := _eval_event_atom(term, scenario)) is not None:
        return event_result
    if (ref_result := _eval_ref_atom(term, scenario)) is not None:
        return ref_result
    return _eval_pr_field_atom(term, scenario)


def _eval_event_atom(term: str, scenario: _Scenario) -> _Tri | None:
    if (eq := _EVENT_EQ.match(term)) is not None:
        target = (eq.group(1) if eq.group(1) is not None else eq.group(2)).lower()
        return _Tri.TRUE if target == scenario.value else _Tri.FALSE
    if (ne := _EVENT_NE.match(term)) is not None:
        target = (ne.group(1) if ne.group(1) is not None else ne.group(2)).lower()
        return _Tri.FALSE if target == scenario.value else _Tri.TRUE
    if (arr := _CONTAINS_JSON_ARRAY.match(term)) is not None:
        return _eval_json_array_contains(arr.group(1), arr.group(2).lower(), scenario)
    return None


def _eval_json_array_contains(raw_json: str, field_name: str, scenario: _Scenario) -> _Tri:
    try:
        items = [item.lower() for item in _JsonStringList.model_validate_json(raw_json).root]
    except ValidationError:
        return _Tri.UNKNOWN
    if field_name == "event_name":
        return _Tri.TRUE if scenario.value in items else _Tri.FALSE
    return _Tri.FALSE if scenario is _Scenario.PULL_REQUEST else _Tri.UNKNOWN


def _eval_ref_atom(term: str, scenario: _Scenario) -> _Tri | None:
    if _REF_EQ.match(term) is not None:
        return _Tri.FALSE
    if (ref_type := _REF_TYPE_EQ.match(term)) is not None:
        target = (ref_type.group(1) if ref_type.group(1) is not None else ref_type.group(2)).lower()
        if target == "tag":
            return _Tri.FALSE
        if target == "branch":
            return _Tri.TRUE if scenario is _Scenario.FEATURE_PUSH else _Tri.FALSE
        return _Tri.FALSE
    if (prefix := _REF_STARTS_WITH.match(term)) is not None:
        return _eval_ref_prefix(prefix.group(1).lower(), prefix.group(2).lower(), scenario)
    if (contains := _CONTAINS_REF.match(term)) is not None:
        needle = contains.group(1).lower()
        if needle.startswith("refs/tags/"):
            return _Tri.FALSE
        if needle.startswith("refs/heads/"):
            return _Tri.FALSE if scenario is _Scenario.PULL_REQUEST else _Tri.UNKNOWN
    return None


def _eval_ref_prefix(field_name: str, prefix: str, scenario: _Scenario) -> _Tri:
    if field_name == "ref_name":
        return _Tri.FALSE if scenario is _Scenario.PULL_REQUEST and not prefix[:1].isdigit() else _Tri.UNKNOWN
    if prefix in {"", "refs/"}:
        return _Tri.TRUE
    if prefix == "refs/heads/":
        return _Tri.TRUE if scenario is _Scenario.FEATURE_PUSH else _Tri.FALSE
    if prefix == "refs/pull/":
        return _Tri.TRUE if scenario is _Scenario.PULL_REQUEST else _Tri.FALSE
    if prefix.startswith("refs/heads/"):
        return _Tri.FALSE if scenario is _Scenario.PULL_REQUEST else _Tri.UNKNOWN
    return _Tri.FALSE


def _eval_pr_field_atom(term: str, scenario: _Scenario) -> _Tri:
    if scenario is _Scenario.PULL_REQUEST:
        return _Tri.UNKNOWN
    if _PR_FIELD_BARE.match(term) is not None or _PR_CONTAINS.match(term) is not None:
        return _Tri.FALSE
    if (cmp := _PR_FIELD_EQ_BOOL.match(term)) is not None:
        op = cmp.group(1) or cmp.group(4)
        equals_null = (cmp.group(2) or cmp.group(3)).lower() in {"false", "null", "''"}
        return _Tri.TRUE if (op == "==") == equals_null else _Tri.FALSE
    return _Tri.UNKNOWN


def _strip_expression_wrapper(raw: str) -> str:
    text = raw.strip()
    if (match := _OUTER_EXPR.match(text)) is not None:
        text = match.group(1).strip()
    return _strip_outer_parens(text)


def _strip_outer_parens(text: str) -> str:
    stripped = text.strip()
    while stripped.startswith("(") and stripped.endswith(")") and _outer_parens_match(stripped):
        stripped = stripped[1:-1].strip()
    return stripped


def _outer_parens_match(text: str) -> bool:
    depth = 0
    in_quote = False
    index = 0
    length = len(text)
    while index < length:
        char = text[index]
        if in_quote:
            if char == "'":
                if index + 1 < length and text[index + 1] == "'":
                    index += 2
                    continue
                in_quote = False
        elif char == "'":
            in_quote = True
        elif char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0 and index < length - 1:
                return False
        index += 1
    return depth == 0


def _split_top_level(expression: str, separator: str) -> list[str]:
    parts: list[str] = []
    depth = 0
    start = 0
    in_quote = False
    index = 0
    length = len(expression)
    sep_len = len(separator)
    while index < length:
        char = expression[index]
        if in_quote:
            if char == "'":
                if index + 1 < length and expression[index + 1] == "'":
                    index += 2
                    continue
                in_quote = False
            index += 1
            continue
        if char == "'":
            in_quote = True
            index += 1
            continue
        if char in "([":
            depth += 1
        elif char in ")]":
            depth = max(0, depth - 1)
        elif depth == 0 and expression.startswith(separator, index):
            parts.append(expression[start:index])
            start = index + sep_len
            index = start
            continue
        index += 1
    return [*parts, expression[start:]]
