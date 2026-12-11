from __future__ import annotations

import re
from typing import TYPE_CHECKING, Final, final, override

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
from sarj_iac_lint.rules._literal_policy import balanced_blocks, expand_locals, local_collections


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping
    from pathlib import Path

    from sarj_iac_lint._hcl import Attribute, Block

_LIMIT_SECONDS: Final = 25 * 3600
_MIN_INTERVAL_SECONDS: Final = 300
_UNITS: Final = {"ms": 0.001, "s": 1, "m": 60, "h": 3600, "d": 86_400, "w": 604_800, "y": 31_536_000}
_DURATION: Final = r"(?:\d+(?:ms|[smhdwy]))+"
_RANGE = re.compile(rf"\[\s*({_DURATION})\s*(?::[^\]]*)?\]")
_EACH_VALUE = re.compile(r"\$\{\s*each\.value\.(\w+)\s*\}")
_LOCAL_NAME = re.compile(r"\blocal\.(\w+)")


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
                "A range is read from the query text, a local of the same file that the query interpolates, or an "
                "`each.value` field taken from the locals that the resource's `for_each` names; the largest value "
                "found is used."
            ),
            "Only literal `duration` and `evaluation_interval` values are compared; references are not followed.",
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
            if _rejected(condition, _each_values(resource, locals_by_name), locals_by_name)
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


def _each_values(resource: Block, local_values: Mapping[str, str]) -> str:
    for_each = resource.attribute("for_each")
    if for_each is None:
        return ""
    return "\n".join(local_values.get(match[1], "") for match in _LOCAL_NAME.finditer(for_each.value))


def _rejected(condition: Block, each_values: str, local_values: Mapping[str, str]) -> bool:
    if (query := condition.attribute("query")) is None:
        return False
    expanded = _EACH_VALUE.sub(
        lambda match: _largest_field(each_values, match[1]), expand_locals(query.value, local_values)
    )
    if max((_seconds(match[1]) for match in _RANGE.finditer(expanded)), default=0) <= _LIMIT_SECONDS:
        return False
    duration = _literal_seconds(condition.attribute("duration"))
    interval = _literal_seconds(condition.attribute("evaluation_interval"))
    return bool(duration) or (interval is not None and interval < _MIN_INTERVAL_SECONDS)


def _largest_field(text: str, field: str) -> str:
    return max(
        (match[1] for match in re.finditer(rf'\b{re.escape(field)}\s*=\s*"({_DURATION})"', text)),
        key=_seconds,
        default=field,
    )


def _literal_seconds(attribute: Attribute | None) -> float | None:
    if attribute is None or re.fullmatch(rf'"{_DURATION}"', attribute.value.strip()) is None:
        return None
    return _seconds(attribute.value)


def _seconds(text: str) -> float:
    return sum(int(match[1]) * _UNITS[match[2]] for match in re.finditer(r"(\d+)(ms|[smhdwy])", text))
