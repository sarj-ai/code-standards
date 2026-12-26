from dataclasses import dataclass
import re
from typing import TYPE_CHECKING, Final, final, override

from sarj_rule_contracts import TextEdit

from sarj_iac_lint._hcl import (
    call_arguments,
    object_members,
    physical_lines,
    strip_outer_parentheses,
    template_expressions,
    tokens,
)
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
from sarj_iac_lint.rules._literal_policy import balanced_blocks, group_body, local_collections, resolve_local_tokens


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence
    from pathlib import Path

    from sarj_iac_lint._hcl import Attribute, Block


_ALERT = "google_monitoring_alert_policy"
_CONDITION = "condition_prometheus_query_language"
_FLAG = "disable_metric_validation"
_PLAIN_FLAG: Final[re.Pattern[str]] = re.compile(rf"\s*{_FLAG}\s*=\s*(?P<value>[^\s#/]+)\s*")
_VALIDATES: Final = frozenset({"false", "null"})
_PREFIXED_KEY: Final[re.Pattern[str]] = re.compile(r'"([\w-]+)\$\{\w+\}"')


@dataclass(frozen=True, slots=True)
class _Reader:
    condition: Block
    query: Attribute
    via_loop: bool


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
            "Only a reference to a google_logging_metric counts. A metric name written as text or passed through a variable or module output is ignored.",
            "For query = each.value.field, the rule reads that field in literal for_each entries and merge arguments. A later unknown map hides earlier entries unless its keys have a distinct fixed prefix.",
            "Loop findings have no automatic fix. Set disable_metric_validation per entry to keep checking alerts that only use built-in metrics.",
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
                f"A new log-based metric can block this loop. Set {_FLAG} = true only for alerts that read it"
                if reader.via_loop
                else "Google refuses this alert while its new log-based metric doesn't exist yet, so the first apply in an "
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
            if query is None or not _validates(condition):
                continue
            if _reads_log_metric(tokens(query.value), local_values):
                yield _Reader(condition, query, via_loop=False)
            elif (
                condition.type == _CONDITION
                and condition.depth == resource.depth + 2
                and _loop_reads_metric(resource, query, local_values)
            ):
                yield _Reader(condition, query, via_loop=True)


def _loop_reads_metric(resource: Block, query: Attribute, local_values: Mapping[str, str]) -> bool:
    each = resource.attribute("for_each")
    match strip_outer_parentheses(tokens(query.value)):
        case (reference,) if each is not None and reference.startswith("each.value."):
            field = reference.removeprefix("each.value.")
        case _:
            return False
    collection = resolve_local_tokens(tokens(each.value), local_values)
    if not collection or not field.isidentifier():
        return False
    for value in _policy_entries(collection, local_values).values():
        fields = object_members(value)
        if fields and field in fields and _reads_log_metric(fields[field], local_values):
            return True
    return False


def _policy_entries(collection: tuple[str, ...], local_values: Mapping[str, str]) -> dict[str, tuple[str, ...]]:
    arguments = call_arguments(collection) if collection[:1] == ("merge",) else (collection,)
    entries: dict[str, tuple[str, ...]] = {}
    for argument in arguments or ():
        parts = resolve_local_tokens(argument, local_values) or ()
        members = object_members(parts) if group_body(parts, "{", "}") is not None else None
        if members is not None and all("$" not in key and "%" not in key for key in members):
            entries.update(members)
            continue
        prefix = _key_prefix(parts)
        entries = {key: value for key, value in entries.items() if not key.startswith(prefix)}
    return entries


def _key_prefix(parts: tuple[str, ...]) -> str:
    match group_body(parts, "{", "}"):
        case ("for", _, "in", _, ":", key, "=", ">", *_) if match := _PREFIXED_KEY.fullmatch(key):
            return match[1]
        case _:
            return ""


def _reads_log_metric(query: tuple[str, ...], local_values: Mapping[str, str]) -> bool:
    seen: set[str] = set()
    pending = [query]
    while pending:
        parts = pending.pop()
        references = set(_references(parts))
        for part in parts:
            for expression in template_expressions(part):
                references.update(_references(tokens(expression)))
        for reference in references:
            if reference.startswith("google_logging_metric."):
                return True
            name = reference.removeprefix("local.").partition(".")[0]
            if name not in seen and name in local_values:
                seen.add(name)
                pending.append(tokens(local_values[name]))
    return False


def _references(parts: tuple[str, ...]) -> Iterator[str]:
    for index, part in enumerate(parts):
        if (index == 0 or parts[index - 1] != ".") and part.startswith(("google_logging_metric.", "local.")):
            yield part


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
        if reader.via_loop or (query.line, query.col) not in allowed:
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
