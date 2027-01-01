import re
from typing import TYPE_CHECKING, final, override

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
from sarj_iac_lint.rules._alert_query import loop_values, prometheus_conditions
from sarj_iac_lint.rules._literal_policy import balanced_blocks, expand_locals, local_collections


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping
    from pathlib import Path

    from sarj_iac_lint._hcl import Attribute, Block

_LOG_METRIC_MARKERS = ("logging.googleapis.com/user/", "logging_googleapis_com:user_")
_EXTRAPOLATION = re.compile(r"\b(increase|rate)\s*\(")
_LOCAL = re.compile(r"(?<![\w.])local\.(\w+)")


@final
class NoIncreaseOverLogMetric(Rule):
    id = "no-increase-over-log-metric"
    code = "SARJ231"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.WARNING,
        summary="An alert query should not apply increase() or rate() to a log-based user metric.",
        rationale=(
            "Cloud Monitoring stores a log-based metric as the count of each minute. `increase()` and `rate()` treat these "
            "counts as samples of a counter and stretch the few they find over the whole window. The result is too high "
            "or too low while the alert is evaluated, and a later replay of the same query gives another number."
        ),
        remediation=(
            "Use `sum_over_time` over the window instead of `increase`, and divide it by the window's seconds instead of "
            "`rate`. Use it on `_bucket` and `_count` too. Cloud Monitoring includes the minute at the start of the "
            "window, so `[5m]` adds six counts; where that matters, write `[299s]`."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Only the `query` of `condition_prometheus_query_language` blocks inside `google_monitoring_alert_policy` resources in .tf files is checked.",
            (
                "A metric is recognised by the `logging.googleapis.com/user/` or `logging_googleapis_com:user_` prefix "
                "written in the query or in a local of the same file that the query reads. Reading one key of a map "
                "counts as reading the whole map."
            ),
            "For `query = each.value.field` the rule reads that field in literal `for_each` entries and `merge` arguments.",
            "Metrics reached through module inputs, variables or `format()` are not followed.",
        ),
        examples={
            "increase-over-log-metric": RuleExample(
                title="An alert applies increase to a log-based metric",
                outcome=ExampleOutcome.MATCH,
                files={
                    "main.tf": 'resource "google_monitoring_alert_policy" "errors" {\n  conditions {\n'
                    "    condition_prometheus_query_language {\n"
                    '      query = "sum(increase({\\"logging.googleapis.com/user/errors\\"}[10m])) > 0"\n'
                    "    }\n  }\n}\n"
                },
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "sum-over-time": RuleExample(
                title="An alert sums the log-based metric over the window",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "main.tf": 'resource "google_monitoring_alert_policy" "errors" {\n  conditions {\n'
                    "    condition_prometheus_query_language {\n"
                    '      query = "sum(sum_over_time({\\"logging.googleapis.com/user/errors\\"}[10m])) > 0"\n'
                    "    }\n  }\n}\n"
                },
                focus_path="main.tf",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        if path.suffix.lower() != ".tf" or _EXTRAPOLATION.search(source) is None:
            return []
        try:
            top = balanced_blocks(source)
        except ValueError:
            return []
        local_values = local_collections(top)
        return [
            Diagnostic(
                path,
                query.line,
                query.col,
                self.code,
                f"{function}() over a log-based user metric miscounts while the alert is evaluated; use sum_over_time "
                "instead",
                severity=DefaultLevel.WARNING,
            )
            for resource in top
            if resource.type == "resource" and resource.labels[:1] == ("google_monitoring_alert_policy",)
            for condition in prometheus_conditions(resource)
            if (query := condition.attribute("query")) is not None
            and (function := _extrapolation(_query_texts(resource, query, local_values), local_values)) is not None
        ]


def _query_texts(resource: Block, query: Attribute, local_values: Mapping[str, str]) -> Iterator[str]:
    pending = [query.value, *(" ".join(value) for value in loop_values(resource, query, local_values))]
    seen: set[str] = set()
    while pending:
        text = pending.pop()
        yield text
        names = local_values.keys() & {match[1] for match in _LOCAL.finditer(text)} - seen
        seen |= names
        pending.extend(local_values[name] for name in names)


def _extrapolation(texts: Iterator[str], local_values: Mapping[str, str]) -> str | None:
    for text in texts:
        query = expand_locals(text, local_values)
        for match in _EXTRAPOLATION.finditer(query):
            argument = _balanced_argument(query, match.end())
            if argument is not None and any(marker in argument for marker in _LOG_METRIC_MARKERS):
                return match[1]
    return None


def _balanced_argument(text: str, start: int) -> str | None:
    depth = 1
    for index in range(start, len(text)):
        if text[index] == "(":
            depth += 1
        elif text[index] == ")":
            depth -= 1
            if depth == 0:
                return text[start:index]
    return None
