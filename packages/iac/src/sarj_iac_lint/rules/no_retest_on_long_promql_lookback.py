from __future__ import annotations

import re
from typing import TYPE_CHECKING, Final, final, override

from sarj_iac_lint._hcl import conditional_branches, literal_string, object_members, tokens
from sarj_iac_lint.rule_base import (
    AutofixPolicy,
    DefaultLevel,
    Diagnostic,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
)
from sarj_iac_lint.rules._literal_policy import (
    balanced_blocks,
    expand_locals,
    local_collections,
    resolve_local_tokens,
)


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping
    from pathlib import Path

    from sarj_iac_lint._hcl import Block

_LIMIT_SECONDS: Final = 25 * 3600
_MIN_INTERVAL_SECONDS: Final = 300
_UNITS: Final[Mapping[str, float]] = {
    "ms": 0.001,
    "s": 1,
    "m": 60,
    "h": 3600,
    "d": 86_400,
    "w": 604_800,
    "y": 31_536_000,
}
_DURATION: Final = r"(?:\d+(?:ms|[smhdwy]))+"
_RANGE = re.compile(rf"\[\s*({_DURATION})\s*(?::[^\]]*)?\]")
_EACH_VALUE = re.compile(r"\$\{\s*each\.value\.(\w+)\s*\}")
_EACH_FIELD = re.compile(r"each\.value\.(\w+)")


def _policy(condition: str) -> dict[str, str]:
    return {
        "main.tf": 'resource "google_monitoring_alert_policy" "disk" {\n  conditions {\n'
        "    condition_prometheus_query_language {\n"
        '      query               = "predict_linear(disk_used_ratio[7d], 14 * 86400) > 0.9"\n'
        f"{condition}"
        "    }\n  }\n}\n"
    }


@final
class NoRetestOnLongPromqlLookback(Rule):
    id = "no-retest-on-long-promql-lookback"
    code = "SARJ240"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.WARNING,
        summary="A PromQL alert that looks back more than 25 hours needs no retest window and a 5-minute interval.",
        rationale=(
            "Cloud Monitoring rejects a PromQL alert condition whose range selector exceeds 25 hours when it also "
            "sets a non-zero `duration` or evaluates more often than every 5 minutes. `terraform validate` accepts "
            "the policy and the apply fails, blocking every later change in the same root."
        ),
        remediation=(
            "Drop `duration` (or set it to `0s`) and set `evaluation_interval` to at least `300s`, or shorten the "
            "range to 25 hours or less."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Only the `query` of `condition_prometheus_query_language` blocks inside `google_monitoring_alert_policy` resources in .tf files is checked.",
            (
                "A range is read from the query text or a local of the same file that the query interpolates. When "
                "`for_each` names a same-file local object of objects, each `each.value` field is read from the "
                "same member, and every member is checked."
            ),
            (
                "Only literal `duration` and `evaluation_interval` values, directly or through such an `each.value` "
                "field, are compared; other references are not followed."
            ),
        ),
        examples={
            "retest-window": RuleExample(
                title="A seven-day forecast keeps a one-hour retest window",
                outcome=ExampleOutcome.MATCH,
                files=_policy('      duration            = "3600s"\n      evaluation_interval = "300s"\n'),
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "five-minute-interval": RuleExample(
                title="A seven-day forecast evaluates every five minutes without a retest window",
                outcome=ExampleOutcome.NO_MATCH,
                files=_policy('      evaluation_interval = "300s"\n'),
                focus_path="main.tf",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        if path.suffix.lower() != ".tf" or "condition_prometheus_query_language" not in source:
            return []
        try:
            top = balanced_blocks(source)
        except ValueError:
            return []
        locals_by_name = local_collections(top)
        return [
            Diagnostic(
                path,
                condition.line,
                condition.col,
                self.code,
                "PromQL lookback over 25h is rejected with a non-zero duration or an evaluation interval under "
                "300s; drop duration and evaluate every 300s or slower",
                severity=DefaultLevel.WARNING,
            )
            for resource in top
            if resource.type == "resource" and resource.labels[:1] == ("google_monitoring_alert_policy",)
            for condition in _conditions(resource)
            if any(_rejected(condition, member, locals_by_name) for member in _members(resource, locals_by_name))
        ]


def _conditions(block: Block) -> Iterator[Block]:
    for child in block.blocks:
        if child.type == "condition_prometheus_query_language":
            yield child
        elif child.type == "dynamic" and child.labels == ("condition_prometheus_query_language",):
            if (content := child.child("content")) is not None:
                yield content
        else:
            yield from _conditions(child)


def _members(resource: Block, local_values: Mapping[str, str]) -> tuple[Mapping[str, tuple[str, ...]], ...]:
    if (for_each := resource.attribute("for_each")) is None:
        return ({},)
    parts = tokens(for_each.value)
    members: list[Mapping[str, tuple[str, ...]]] = []
    for branch in conditional_branches(parts) or (parts,):
        resolved = resolve_local_tokens(branch, local_values)
        collection = None if resolved is None else object_members(resolved)
        if collection is None:
            return ({},)
        for value in collection.values():
            if (fields := object_members(value)) is None:
                return ({},)
            members.append(fields)
    return tuple(members) or ({},)


def _rejected(condition: Block, member: Mapping[str, tuple[str, ...]], local_values: Mapping[str, str]) -> bool:
    if (query := _bound(condition, "query", member)) is None:
        return False
    expanded = _EACH_VALUE.sub(
        lambda match: literal_string(" ".join(member.get(match[1], ()))) or match[0],
        expand_locals(query, local_values),
    )
    if max((_seconds(match[1]) for match in _RANGE.finditer(expanded)), default=0) <= _LIMIT_SECONDS:
        return False
    duration = _literal_seconds(_bound(condition, "duration", member))
    interval = _literal_seconds(_bound(condition, "evaluation_interval", member))
    return bool(duration) or (interval is not None and interval < _MIN_INTERVAL_SECONDS)


def _bound(condition: Block, name: str, member: Mapping[str, tuple[str, ...]]) -> str | None:
    if (attribute := condition.attribute(name)) is None:
        return None
    value = attribute.value.strip()
    if (match := _EACH_FIELD.fullmatch(value)) is None:
        return value
    return " ".join(member[match[1]]) if match[1] in member else None


def _literal_seconds(value: str | None) -> float | None:
    if value is None or re.fullmatch(rf'"{_DURATION}"', value) is None:
        return None
    return _seconds(value)


def _seconds(text: str) -> float:
    return sum(int(match[1]) * _UNITS[match[2]] for match in re.finditer(r"(\d+)(ms|[smhdwy])", text))
