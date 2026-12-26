from dataclasses import dataclass
import re
from typing import TYPE_CHECKING, Final, final, override

from sarj_rule_contracts import TextEdit

from sarj_iac_lint._hcl import physical_lines, tokens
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
from sarj_iac_lint.rules._literal_policy import balanced_blocks, local_collections


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence
    from pathlib import Path

    from sarj_iac_lint._hcl import Attribute, Block


_ALERT = "google_monitoring_alert_policy"
_CONDITION = "condition_prometheus_query_language"
_FLAG = "disable_metric_validation"
_METRIC: Final[re.Pattern[str]] = re.compile(r"(?<![\w.-])google_logging_metric\.")
_LOCAL: Final[re.Pattern[str]] = re.compile(r"(?<![\w.-])local\.(\w+)")
_PLAIN_FLAG: Final[re.Pattern[str]] = re.compile(rf"\s*{_FLAG}\s*=\s*(?P<value>[^\s#/]+)\s*")
_VALIDATES: Final = frozenset({"false", "null"})


@dataclass(frozen=True, slots=True)
class _Reader:
    condition: Block
    query: Attribute


def _example(flag: str) -> Mapping[str, str]:
    return {
        "main.tf": (
            'resource "google_logging_metric" "failed_logins" {\n  name   = "failed_logins"\n'
            '  filter = "jsonPayload.event=\\"login_failed\\""\n}\n\n'
            f'resource "{_ALERT}" "failed_logins" {{\n  display_name = "Many failed logins"\n  combiner     = "OR"\n'
            f'  conditions {{\n    display_name = "Over 50 in 5 minutes"\n    {_CONDITION} {{\n'
            '      query = "sum(sum_over_time({\\"logging.googleapis.com/user/${google_logging_metric.failed_logins.name}\\"}[5m])) > 50"\n'
            f"{flag}    }}\n  }}\n}}\n"
        )
    }


@final
class NoValidationOfNewLogMetric(Rule):
    id = "no-validation-of-new-log-metric"
    code = "SARJ279"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.WARNING,
        summary=f"Set {_FLAG} = true on a PromQL alert condition that reads a google_logging_metric.",
        rationale=(
            "Google checks that every metric in a PromQL condition exists when the alert is created or updated, and says "
            "that a new metric can take up to ten minutes to appear. An apply that creates both passes validate and plan "
            'and can then fail with "The following PromQL metric(s) are invalid", after the rest of the release has '
            "started. It works in the environment where the metric already exists and can fail in the next one."
        ),
        remediation=(
            f"Add {_FLAG} = true to the condition. The reference to the google_logging_metric already keeps that name "
            "right. Other metrics in the query are no longer checked either, so look at their spelling. When the alert "
            "fires doesn't change."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.SAFE,
        limitations=(
            f"Checked is the query of {_CONDITION} blocks in {_ALERT} resources, together with the locals of the same file that it reads. Reading one key of a map counts as reading the whole map.",
            "Only a reference to a google_logging_metric counts. A metric name written as text, or passed in through a variable, each.value or a module output, is not reported.",
            "condition_threshold and condition_absent fail in the same way but have no such option: write a new alert on a new log-based metric in PromQL.",
            f"A {_FLAG} that is an expression is left alone.",
            "An alert that waits for its metric in another way, such as depends_on a time_sleep, is reported too.",
            "The option needs version 6.13.0 or newer of the google provider.",
            "The fix adds the line at the end of the block or replaces a literal false or null; run terraform fmt to align it. Not fixed: a literal with a comment on its line, and a block whose closing brace shares its line with anything else.",
        ),
        examples={
            "validated-new-metric": RuleExample(
                title="The first apply fails, because the new metric doesn't exist yet",
                outcome=ExampleOutcome.MATCH,
                files=_example(""),
                fixed_files=_example(f"      {_FLAG} = true\n"),
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "unvalidated-new-metric": RuleExample(
                title="The alert can be created together with its metric",
                outcome=ExampleOutcome.NO_MATCH,
                files=_example(f"      {_FLAG} = true\n"),
                focus_path="main.tf",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        if path.suffix.lower() != ".tf":
            return []
        return [
            Diagnostic(
                path,
                reader.query.line,
                reader.query.col,
                self.code,
                "Google refuses this alert while its new log-based metric doesn't exist yet, so the first apply in an "
                f"environment can fail; set {_FLAG} = true",
                severity=DefaultLevel.WARNING,
            )
            for reader in _validating_readers(source)
        ]


def _validating_readers(source: str) -> Iterator[_Reader]:
    if _CONDITION not in source or "google_logging_metric." not in source:
        return
    try:
        top = balanced_blocks(source)
    except ValueError:
        return
    local_values = local_collections(top)
    for resource in top:
        if resource.type != "resource" or resource.labels[:1] != (_ALERT,):
            continue
        for condition in _conditions(resource):
            query = condition.attribute("query")
            if query is not None and _validates(condition) and _reads_log_metric(query.value, local_values):
                yield _Reader(condition, query)


def _reads_log_metric(query: str, local_values: Mapping[str, str]) -> bool:
    seen: set[str] = set()
    pending = [query]
    while pending:
        value = pending.pop()
        if _METRIC.search(value) is not None:
            return True
        new = {match[1] for match in _LOCAL.finditer(value)} - seen
        seen |= new
        pending.extend(local_values[name] for name in new if name in local_values)
    return False


def _conditions(block: Block) -> Iterator[Block]:
    for child in block.blocks:
        if child.type == _CONDITION:
            yield child
        elif child.type == "dynamic" and child.labels == (_CONDITION,):
            if (content := child.child("content")) is not None:
                yield content
        else:
            yield from _conditions(child)


def _validates(condition: Block) -> bool:
    flag = condition.attribute(_FLAG)
    return flag is None or "".join(tokens(flag.value)).strip('()"') in _VALIDATES


def log_metric_validation_edits(source: str, diagnostics: Sequence[Diagnostic]) -> list[TextEdit]:
    allowed = {(diagnostic.line, diagnostic.col) for diagnostic in diagnostics}
    lines = physical_lines(source, keepends=True)
    offsets = [0]
    for line in lines:
        offsets.append(offsets[-1] + len(line))
    edits: list[TextEdit] = []
    for reader in _validating_readers(source):
        condition, query = reader.condition, reader.query
        if (query.line, query.col) not in allowed:
            continue
        flag = condition.attribute(_FLAG)
        if flag is not None:
            if (written := _PLAIN_FLAG.fullmatch(lines[flag.line - 1])) is not None:
                start = offsets[flag.line - 1]
                edits.append(TextEdit(start + written.start("value"), start + written.end("value"), "true"))
        elif lines[condition.end_line - 1].strip() == "}":
            indent = lines[query.line - 1][: query.col - 1]
            newline = "\r\n" if lines[condition.end_line - 1].endswith("\r\n") else "\n"
            start = offsets[condition.end_line - 1]
            edits.append(TextEdit(start, start, f"{indent}{_FLAG} = true{newline}"))
    return edits
