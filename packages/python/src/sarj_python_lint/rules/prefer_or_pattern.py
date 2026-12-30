from __future__ import annotations

import ast
from bisect import bisect_left
from collections import defaultdict
from collections.abc import Sequence
from itertools import groupby
from typing import TYPE_CHECKING, ClassVar, NamedTuple, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._ast_index import walk
from sarj_python_lint.rules._comments import all_comments


if TYPE_CHECKING:
    from pydantic import NonNegativeInt

    from sarj_python_lint._file_context import PythonFileContext


_MIN_RUN = 2

_MAX_RENDERED_PREVIEW = 96

_EMPTY_BODY_NODES = (ast.Pass,)


class PreferOrPattern(Rule):
    id: str = "prefer-or-pattern"
    code: str = "SARJ070"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Consider one or-pattern for `case` arms with identical bodies.",
        rationale="An or-pattern expresses shared handling once and prevents identical arms from drifting apart.",
        remediation="Join equivalent patterns with `|`. For separated arms, first verify that changing comparison order preserves behavior.",
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.SAFE,
        limitations=(
            "Safe fixes merge only comment-free proven runs and preserve the first body verbatim; runs containing comments remain review-only.",
            "Errors compare adjacent, unguarded, refutable arms with structurally identical non-empty bodies.",
            "Warnings compare separated arms in comment-free runs of distinct string literals or members of one simple local string-valued Enum or StrEnum. Custom equality and effects of reordering comparisons are not inferred.",
            "Arms with different bound names or comments, intervening or leading comments, and combined patterns rejected by Python are excluded.",
            "Bodies that read pattern captures or names used by the match subject are excluded: merging can lose correlated narrowing required by typed calls. This syntax-only check also abstains from safe forwarding of those values.",
        ),
        examples={
            "duplicate-match-arms": RuleExample(
                title="Adjacent match arms repeat one body",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/settings.py": "def status(value):\n"
                    "    match value:\n"
                    "        case 'queued':\n"
                    "            return 'active'\n"
                    "        case 'running':\n"
                    "            return 'active'\n"
                },
                focus_path="app/settings.py",
                expected_count=1,
                public=True,
            ),
            "separated-match-arms": RuleExample(
                title="Separated string cases repeat one body and need review",
                scenario="separated",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/settings.py": "def status(value):\n"
                    "    match value:\n"
                    "        case 'queued':\n"
                    "            return 'active'\n"
                    "        case 'done':\n"
                    "            return 'closed'\n"
                    "        case 'running':\n"
                    "            return 'active'\n"
                },
                focus_path="app/settings.py",
                expected_count=1,
                public=True,
            ),
            "combined-string-cases": RuleExample(
                title="String cases share their handling after review",
                scenario="separated",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/settings.py": "def status(value):\n"
                    "    match value:\n"
                    "        case 'queued' | 'running':\n"
                    "            return 'active'\n"
                    "        case 'done':\n"
                    "            return 'closed'\n"
                },
                focus_path="app/settings.py",
                expected_count=0,
                public=True,
            ),
            "shared-or-pattern-arm": RuleExample(
                title="One or-pattern owns the shared body",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/settings.py": "def status(value):\n"
                    "    match value:\n"
                    "        case 'queued' | 'running':\n"
                    "            return 'active'\n"
                },
                focus_path="app/settings.py",
                expected_count=0,
                public=True,
            ),
            "safe-autofix-subset": RuleExample(
                title="A proven subset has a convergent automatic fix",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/service.py": "def label(value):\n"
                    "    match value:\n"
                    "        case 'one':\n"
                    "            return 1\n"
                    "        case 'two':\n"
                    "            return 1\n"
                },
                fixed_files={
                    "app/service.py": "def label(value):\n    match value:\n        case 'one' | 'two':\n            return 1\n"
                },
                focus_path="app/service.py",
                expected_count=1,
            ),
        },
    )
    description: str = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        path = context.path
        source = context.source
        if context.tree is None:
            return []
        matches = context.nodes(ast.Match)
        match_nodes = [node for node in matches if _has_structural_candidate(node)]
        separated = _separated_duplicates(context, matches)
        if not (match_nodes or separated) or context.generated:
            return []
        comment_scan, _first_code_line = all_comments(source)
        comments = [(comment.line, comment.column, comment.body, comment.standalone) for comment in comment_scan]
        diags = [
            Diagnostic(
                path=path,
                line=run[0].pattern.lineno,
                col=run[0].pattern.col_offset + 1,
                code=self.code,
                message=_message(run),
                severity=Severity.ERROR,
            )
            for node in match_nodes
            for run in _mergeable_runs(node, comments)
        ]
        lines = [comment[0] for comment in comments]
        for first, second, start in separated:
            index = bisect_left(lines, start)
            if index < len(lines) and lines[index] <= _arm_end(second):
                continue
            diags.append(
                Diagnostic(
                    path=path,
                    line=first.pattern.lineno,
                    col=first.pattern.col_offset + 1,
                    code=self.code,
                    message=(
                        "Separated `case` arms repeat this body. "
                        "Check equality behavior and comparison order before combining the patterns with `|`."
                    ),
                    severity=Severity.WARNING,
                )
            )
        diags.sort(key=lambda d: (d.line, d.col))
        return diags


class _StringArm(NamedTuple):
    case_index: NonNegativeInt
    owner: str | None
    labels: tuple[str, ...]


class _RepeatedBody(NamedTuple):
    first: ast.match_case
    second: ast.match_case
    start: int


def _separated_duplicates(context: PythonFileContext, matches: Sequence[ast.Match]) -> list[_RepeatedBody]:
    enums: dict[ast.ClassDef, frozenset[str]] = {}
    return [
        duplicate
        for node in matches
        if len(node.cases) > _MIN_RUN
        for duplicate in _separated_in_match(context, node, enums)
    ]


def _separated_in_match(
    context: PythonFileContext, node: ast.Match, enums: dict[ast.ClassDef, frozenset[str]]
) -> list[_RepeatedBody]:
    duplicates: list[_RepeatedBody] = []
    arms = (_string_arm(index, case) for index, case in enumerate(node.cases))
    for owner, group in groupby(arms, key=lambda arm: arm.owner):
        run = list(group)
        if owner is None or len(run) <= _MIN_RUN:
            continue
        labels = [label for arm in run for label in arm.labels]
        if len(set(labels)) != len(labels):
            continue
        repeated = _repeated_bodies(node, run)
        if repeated and (not owner or _enum_members(context, node, owner, enums).issuperset(labels)):
            duplicates.extend(repeated)
    return duplicates


def _string_arm(index: int, case: ast.match_case) -> _StringArm:
    invalid = _StringArm(index, None, ())
    if case.guard is not None:
        return invalid
    patterns = case.pattern.patterns if isinstance(case.pattern, ast.MatchOr) else [case.pattern]
    owners: set[str] = set()
    labels: list[str] = []
    for pattern in patterns:
        match pattern:
            case ast.MatchValue(value=ast.Constant(value=str() as label)):
                owners.add("")
            case ast.MatchValue(value=ast.Attribute(value=ast.Name(id=owner), attr=label)):
                owners.add(owner)
            case _:
                return invalid
        labels.append(label)
    return _StringArm(index, owners.pop(), tuple(labels)) if len(owners) == 1 else invalid


def _enum_members(
    context: PythonFileContext, node: ast.Match, owner: str, enums: dict[ast.ClassDef, frozenset[str]]
) -> frozenset[str]:
    binding = context.static_resource_provenance.runtime_binding(owner, node)
    if not isinstance(binding, ast.ClassDef):
        return frozenset()
    if binding not in enums:
        enums[binding] = _string_enum_members(context, binding)
    return enums[binding]


def _string_enum_members(context: PythonFileContext, enum: ast.ClassDef) -> frozenset[str]:
    if (
        enum.decorator_list
        or enum.keywords
        or len(enum.bases) != 1
        or enum.name in context.binding_inventory.mutated
        or context.static_resource_provenance.runtime_import_name(enum.bases[0]) not in {"enum.StrEnum", "enum.Enum"}
    ):
        return frozenset()
    members: set[str] = set()
    values: set[str] = set()
    for statement in enum.body:
        match statement:
            case ast.Expr(value=ast.Constant(value=str())):
                continue
            case ast.Assign(targets=[ast.Name(id=name)], value=ast.Constant(value=str() as value)):
                if name.startswith("_") or name in members or value in values:
                    return frozenset()
                members.add(name)
                values.add(value)
            case _:
                return frozenset()
    return frozenset(members)


def _repeated_bodies(node: ast.Match, run: Sequence[_StringArm]) -> list[_RepeatedBody]:
    by_body: defaultdict[tuple[str, ...], list[int]] = defaultdict(list)
    for arm in run:
        body = node.cases[arm.case_index].body
        if _is_empty_body(body):
            continue
        try:
            key = tuple(ast.dump(stmt) for stmt in body)
        except RecursionError, ValueError:
            return []
        by_body[key].append(arm.case_index)
    duplicates: list[_RepeatedBody] = []
    for indices in by_body.values():
        if len(indices) < _MIN_RUN or indices[1] == indices[0] + 1:
            continue
        index = indices[0]
        first = node.cases[index]
        if not _body_uses_narrowed_names(first, node.subject):
            start = _arm_end(node.cases[index - 1]) + 1 if index else node.lineno
            duplicates.append(_RepeatedBody(first, node.cases[indices[1]], start))
    return duplicates


def _mergeable_runs(node: ast.Match, comments: Sequence[tuple[int, int, str, bool]]) -> list[list[ast.match_case]]:
    runs: list[list[ast.match_case]] = []
    current: list[ast.match_case] = []
    for index, case in enumerate(node.cases):
        candidate_patterns = [*(arm.pattern for arm in current), case.pattern]
        if (
            current
            and _is_mergeable_arm(case)
            and not (len(current) == 1 and _has_leading_comment(node, index - 1, comments))
            and _arms_merge(current[-1], case, node.subject, comments)
            and _render_valid_or_pattern(candidate_patterns) is not None
        ):
            current.append(case)
            continue
        if len(current) >= _MIN_RUN:
            runs.append(current)
        current = [case] if _is_mergeable_arm(case) else []
    if len(current) >= _MIN_RUN:
        runs.append(current)
    return runs


def _has_structural_candidate(node: ast.Match) -> bool:
    return any(
        _arms_structurally_merge(first, second, node.subject)
        and _render_valid_or_pattern([first.pattern, second.pattern]) is not None
        for first, second in zip(node.cases, node.cases[1:], strict=False)
    )


def _is_mergeable_arm(case: ast.match_case) -> bool:
    if case.guard is not None:
        return False
    if _is_irrefutable(case.pattern):
        return False
    return not _is_empty_body(case.body)


def _is_irrefutable(pattern: ast.pattern) -> bool:
    match pattern:
        case ast.MatchAs():
            return pattern.pattern is None or _is_irrefutable(pattern.pattern)
        case ast.MatchOr():
            return any(_is_irrefutable(member) for member in pattern.patterns)
        case _:
            pass
    return False


def _is_empty_body(body: Sequence[ast.stmt]) -> bool:
    if len(body) != 1:
        return False
    stmt = body[0]
    if isinstance(stmt, _EMPTY_BODY_NODES):
        return True
    return isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant)


def _arms_merge(
    first: ast.match_case,
    second: ast.match_case,
    subject: ast.expr,
    comments: Sequence[tuple[int, int, str, bool]],
) -> bool:
    if not _arms_structurally_merge(first, second, subject):
        return False
    if _comments_in(comments, first.pattern.lineno, _arm_end(first)) != _comments_in(
        comments, second.pattern.lineno, _arm_end(second)
    ):
        return False
    return not _comments_in(comments, _arm_end(first) + 1, second.pattern.lineno - 1)


def _arms_structurally_merge(first: ast.match_case, second: ast.match_case, subject: ast.expr) -> bool:
    return (
        _is_mergeable_arm(first)
        and _is_mergeable_arm(second)
        and _bound_names(first.pattern) == _bound_names(second.pattern)
        and _bodies_equal(first.body, second.body)
        and not _body_uses_narrowed_names(first, subject)
    )


def _body_uses_narrowed_names(case: ast.match_case, subject: ast.expr) -> bool:
    narrowed = _bound_names(case.pattern) | frozenset(node.id for node in walk(subject) if isinstance(node, ast.Name))
    return any(
        isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load) and node.id in narrowed
        for statement in case.body
        for node in walk(statement)
    )


def _has_leading_comment(
    node: ast.Match,
    case_index: NonNegativeInt,
    comments: Sequence[tuple[int, int, str, bool]],
) -> bool:
    start = node.lineno + 1 if case_index == 0 else _arm_end(node.cases[case_index - 1]) + 1
    return bool(_comments_in(comments, start, node.cases[case_index].pattern.lineno - 1))


def _arm_end(case: ast.match_case) -> int:
    return case.body[-1].end_lineno or case.body[-1].lineno


def _bodies_equal(first: Sequence[ast.stmt], second: Sequence[ast.stmt]) -> bool:
    if len(first) != len(second):
        return False
    return all(ast.dump(a) == ast.dump(b) for a, b in zip(first, second, strict=True))


def _bound_names(pattern: ast.pattern) -> frozenset[str]:
    names: set[str] = set()
    for node in walk(pattern):
        match node:
            case ast.MatchAs(name=str() as name) | ast.MatchStar(name=str() as name):
                names.add(name)
            case ast.MatchMapping(rest=str() as rest):
                names.add(rest)
            case _:
                pass
    return frozenset(names)


def _comments_in(comments: Sequence[tuple[int, int, str, bool]], start: int, end: int) -> tuple[str, ...]:
    return tuple(body for line, _column, body, _standalone in comments if start <= line <= end)


def _message(run: Sequence[ast.match_case]) -> str:
    preview = _preview([case.pattern for case in run])
    prefix = f"{len(run)} consecutive `case` arms repeat an identical body — merge them "
    if preview is None:
        return f"{prefix}into one or-pattern so the shared handling is written once."
    return f"{prefix}into one or-pattern (`case {preview}:`) so the shared handling is written once."


def _preview(patterns: list[ast.pattern]) -> str | None:
    preview = _render_valid_or_pattern(patterns)
    return preview if preview is not None and len(preview) <= _MAX_RENDERED_PREVIEW else None


def _render_valid_or_pattern(patterns: list[ast.pattern]) -> str | None:
    try:
        preview = ast.unparse(ast.MatchOr(patterns=patterns))
        compile(  # sarj-noqa: SARJ557 -- Validate generated pattern bindings with the compiler without executing source.
            f"match subject:\n    case {preview}:\n        pass\n", "<sarj-or-pattern>", "exec"
        )
    except SyntaxError, ValueError, AttributeError, TypeError, RecursionError:
        return None
    return preview


def autofix_pattern_runs(context: PythonFileContext) -> list[tuple[list[ast.match_case], str]]:
    scanned, _ = all_comments(context.source)
    comments = [(comment.line, comment.column, comment.body, comment.standalone) for comment in scanned]
    return [
        (run, rendered)
        for match in context.nodes(ast.Match)
        for run in _mergeable_runs(match, comments)
        if (rendered := _render_valid_or_pattern([case.pattern for case in run])) is not None
    ]
