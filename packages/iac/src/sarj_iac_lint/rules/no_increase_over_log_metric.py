from __future__ import annotations

from dataclasses import dataclass
from pathlib import PurePosixPath
import re
from typing import TYPE_CHECKING, final, override

from sarj_iac_lint.rule_base import (
    AutofixPolicy,
    DefaultLevel,
    Diagnostic,
    ExampleFile,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
)
from sarj_iac_lint.rules._literal_policy import balanced_blocks, local_collections


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping
    from pathlib import Path

    from sarj_iac_lint._hcl import Block

_LOG_METRIC_MARKERS = ("logging.googleapis.com/user/", "logging_googleapis_com:user_")
_INCREASE = re.compile(r"\bincrease\s*\(")
_LOCAL_REFERENCE = re.compile(r"\$\{\s*local\.(\w+)\s*\}")
_MAX_LOCAL_EXPANSIONS = 4


@dataclass(frozen=True, slots=True)
class _Query:
    line: int
    col: int
    query: str


@final
class NoIncreaseOverLogMetric(Rule):
    id = "no-increase-over-log-metric"
    code = "SARJ231"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.WARNING,
        summary="An alert query should not apply increase() to a log-based user metric.",
        rationale=(
            "A log-based metric series is sparse, so `increase()` sees one sample or none in the window and returns "
            "nothing. The alert never evaluates to a value and never pages."
        ),
        remediation="Use `sum_over_time` over the window instead of `increase`.",
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Only the `query` of `condition_prometheus_query_language` blocks inside `google_monitoring_alert_policy` resources in .tf files is checked.",
            (
                "A metric is recognised by the `logging.googleapis.com/user/` or `logging_googleapis_com:user_` prefix "
                "written in the query or in a local of the same file that the query interpolates."
            ),
            "Metrics reached through module inputs, variables, `each.value` or `format()` are not followed, and only `increase` is checked, not `rate`.",
        ),
        examples=(
            RuleExample(
                example_id="increase-over-log-metric",
                title="An alert applies increase to a log-based metric",
                outcome=ExampleOutcome.MATCH,
                files=(
                    ExampleFile.iac(
                        "main.tf",
                        'resource "google_monitoring_alert_policy" "errors" {\n  conditions {\n'
                        "    condition_prometheus_query_language {\n"
                        '      query = "sum(increase({\\"logging.googleapis.com/user/errors\\"}[10m])) > 0"\n'
                        "    }\n  }\n}\n",
                    ),
                ),
                focus_path=PurePosixPath("main.tf"),
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="sum-over-time",
                title="An alert sums the log-based metric over the window",
                outcome=ExampleOutcome.NO_MATCH,
                files=(
                    ExampleFile.iac(
                        "main.tf",
                        'resource "google_monitoring_alert_policy" "errors" {\n  conditions {\n'
                        "    condition_prometheus_query_language {\n"
                        '      query = "sum(sum_over_time({\\"logging.googleapis.com/user/errors\\"}[10m])) > 0"\n'
                        "    }\n  }\n}\n",
                    ),
                ),
                focus_path=PurePosixPath("main.tf"),
                expected_count=0,
                public=True,
            ),
        ),
    )
    description = documentation.summary

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        if path.suffix.lower() != ".tf" or "increase" not in source:
            return []
        try:
            top = balanced_blocks(source)
        except ValueError:
            return []
        locals_by_name = local_collections(top)
        findings: list[Diagnostic] = []
        for resource in top:
            if resource.type != "resource" or resource.labels[:1] != ("google_monitoring_alert_policy",):
                continue
            findings.extend(
                Diagnostic(
                    path,
                    found.line,
                    found.col,
                    self.code,
                    "increase() over a log-based user metric returns nothing on a sparse series; use "
                    "sum_over_time instead",
                    severity=DefaultLevel.WARNING,
                )
                for found in _queries(resource)
                if _increase_over_log_metric_count(_expand_locals(found.query, locals_by_name))
            )
        return findings


def _queries(block: Block) -> Iterator[_Query]:
    for child in block.blocks:
        if child.type == "condition_prometheus_query_language" or (
            child.type == "dynamic" and child.labels == ("condition_prometheus_query_language",)
        ):
            body = child if child.type != "dynamic" else child.child("content")
            attribute = body.attribute("query") if body is not None else None
            if attribute is not None:
                yield _Query(attribute.line, attribute.col, attribute.value)
        else:
            yield from _queries(child)


def _expand_locals(query: str, local_values: Mapping[str, str]) -> str:
    for _ in range(_MAX_LOCAL_EXPANSIONS):
        expanded = _LOCAL_REFERENCE.sub(lambda match: local_values.get(match.group(1), match.group(0)), query)
        if expanded == query:
            break
        query = expanded
    return query


def _increase_over_log_metric_count(query: str) -> int:
    return sum(
        any(marker in argument for marker in _LOG_METRIC_MARKERS)
        for match in _INCREASE.finditer(query)
        if (argument := _balanced_argument(query, match.end())) is not None
    )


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
