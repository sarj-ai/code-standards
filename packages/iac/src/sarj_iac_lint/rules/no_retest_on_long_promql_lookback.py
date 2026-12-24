from dataclasses import dataclass
import re
from typing import TYPE_CHECKING, Final, final, override

from sarj_iac_lint._hcl import (
    conditional_branches,
    object_members,
    strip_outer_parentheses,
    template_pieces,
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
from sarj_iac_lint.rules._literal_policy import (
    balanced_blocks,
    local_collections,
    resolve_local_tokens,
)


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping
    from pathlib import Path

    from sarj_iac_lint._hcl import Block

_LIMIT_SECONDS: Final = 25 * 3600
_MIN_INTERVALS: Final = (
    (93 * 86_400, 43_200),
    (32 * 86_400, 21_600),
    (16 * 86_400, 7200),
    (8 * 86_400, 3600),
    (0, 300),
)
_MAX_REFERENCE_DEPTH: Final = 8
_MAX_METRIC_NAME: Final = 200
_UNRESOLVED: Final = "_"
_UNITS: Final[Mapping[str, float]] = {
    "ms": 0.001,
    "s": 1,
    "m": 60,
    "h": 3600,
    "d": 86_400,
    "w": 604_800,
    "y": 31_536_000,
}
_DURATION: Final = r"(?:\d{1,12}(?:ms|[smhdwy]))+"
_LOG_METRIC: Final = "logging_googleapis_com:user_"
_LOG_METRIC_NAME: Final = "logging.googleapis.com/user/"
_LOOKBACK = re.compile(
    rf"\[\s*(?P<range>{_DURATION})\s*(?::[^\]]*)?\]"
    rf"(?:(?:\s*@\s*(?:\w+\(\s*\)|[\d.]+))?\s*offset\s+(?P<shift>-?{_DURATION}))?"
    rf"|\boffset\s+(?P<offset>{_DURATION})",
    re.IGNORECASE,
)
_LOG_METRIC_NAME_END = re.compile(rf"(?<![\w:]){_LOG_METRIC}\w*\Z")
_LOG_METRIC_MATCHER = re.compile(rf"(?<![\w:]){_LOG_METRIC}")
_PROMQL_TEXT = re.compile(
    r"(?P<label>(?<!\w)\w+\s*(?:=~|!=|!~|=)\s*)?"
    r'(?P<text>"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\'|`[^`]*`)|#[^\n]*'
)
_METRIC_NAME_LABEL = re.compile(r"__name__\s*=~?\s*")
_ESCAPE = re.compile(r"\\(.)")
_EACH_FIELD = re.compile(r"each\.value\.(\w+)")


type _Member = Mapping[str, tuple[str, ...]]


@dataclass(frozen=True, slots=True)
class _Rejection:
    line: int
    col: int
    message: str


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
        default_level=DefaultLevel.ERROR,
        summary="A PromQL alert that looks back more than 25 hours has no retest window, a slow evaluation interval and no log-based metric.",
        rationale=(
            "Cloud Monitoring rejects a PromQL alert condition that looks back more than 25 hours when it sets a "
            "non-zero `duration`, reads a log-based metric over that range or evaluates too often. The "
            "shortest interval is 5 minutes below 8 days, 1 hour below 16 days, 2 hours below 32 days, 6 hours below "
            "93 days and 12 hours beyond. `terraform validate` and the plan accept the policy and the apply fails, "
            "blocking every later change in the same root."
        ),
        remediation=(
            "Drop `duration` (or set it to `0s`) and raise `evaluation_interval` to the minimum for the lookback: "
            "`300s` below 8 days, `3600s` below 16, `7200s` below 32, `21600s` below 93, `43200s` beyond. A log-based "
            "metric can only look back 25 hours: shorten its range or offset."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Only the `query` of `condition_prometheus_query_language` blocks inside `google_monitoring_alert_policy` resources in .tf files is checked.",
            (
                "The query must be one string or heredoc, or a conditional between them, whose interpolations are "
                "locals of the same file. When `for_each` names a same-file local object of objects, each "
                "`each.value` field is read from the same member, and every member is checked. A query built by a "
                "function such as `join()` is not checked, an interpolation that can't be resolved is skipped, "
                "and a conditional in a local or interpolation is read as its first value that isn't empty."
            ),
            (
                "Only literal `duration` and `evaluation_interval` values, directly or through such an `each.value` "
                "field, are compared; other references and a missing `evaluation_interval` are not reported."
            ),
            "Custom metrics (`custom.googleapis.com/`), which Google also limits to 25 hours, are not recognised.",
            "The lookback is the longest single range plus its own `offset`; nested ranges are not added up, and a log-based metric is only found directly before the range.",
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
            Diagnostic(path, rejection.line, rejection.col, self.code, rejection.message)
            for resource in top
            if resource.type == "resource" and resource.labels[:1] == ("google_monitoring_alert_policy",)
            for rejection in _rejected_conditions(resource, locals_by_name)
        ]


def _rejected_conditions(resource: Block, local_values: Mapping[str, str]) -> Iterator[_Rejection]:
    members = _members(resource, local_values)
    for condition in _conditions(resource):
        rejections = (_rejection(condition, member, local_values) for member in members)
        if (message := next(filter(None, rejections), None)) is not None:
            yield _Rejection(condition.line, condition.col, message)


def _conditions(block: Block) -> Iterator[Block]:
    for child in block.blocks:
        if child.type == "condition_prometheus_query_language":
            yield child
        elif child.type == "dynamic" and child.labels == ("condition_prometheus_query_language",):
            if (content := child.child("content")) is not None:
                yield content
        else:
            yield from _conditions(child)


def _members(resource: Block, local_values: Mapping[str, str]) -> tuple[_Member, ...]:
    if (for_each := resource.attribute("for_each")) is None:
        return ({},)
    parts = tokens(for_each.value)
    members: list[_Member] = []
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


def _rejection(condition: Block, member: _Member, local_values: Mapping[str, str]) -> str | None:
    lookbacks = _long_lookbacks(_bound(condition, "query", member), member, local_values)
    if not lookbacks:
        return None
    if any(_reads_log_metric(match.string[: match.start()].rstrip()) for match in lookbacks):
        return (
            "Cloud Monitoring rejects a log-based metric with a PromQL lookback over 25h; shorten the range or offset"
        )
    if _literal_seconds(_bound(condition, "duration", member)):
        return "Cloud Monitoring rejects a non-zero duration with a PromQL lookback over 25h; drop duration"
    longest = max(_lookback_seconds(match) for match in lookbacks)
    minimum = max((interval for limit, interval in _MIN_INTERVALS if longest >= limit), default=0)
    interval = _literal_seconds(_bound(condition, "evaluation_interval", member))
    if interval is None or interval >= minimum:
        return None
    return f"Cloud Monitoring rejects this evaluation interval for so long a PromQL lookback; use {minimum}s or more"


def _long_lookbacks(
    query: tuple[str, ...], member: _Member, local_values: Mapping[str, str]
) -> tuple[re.Match[str], ...]:
    texts = (_text(branch, member, local_values) for branch in _branches(query))
    return tuple(
        match
        for text in texts
        for match in _LOOKBACK.finditer(_PROMQL_TEXT.sub(_masked, text or ""))
        if _lookback_seconds(match) > _LIMIT_SECONDS
    )


def _branches(parts: tuple[str, ...]) -> Iterator[tuple[str, ...]]:
    if not (branches := conditional_branches(parts)):
        yield parts
    for branch in branches:
        yield from _branches(branch)


def _text(parts: tuple[str, ...], member: _Member, local_values: Mapping[str, str], depth: int = 0) -> str | None:
    parts = strip_outer_parentheses(parts)
    if depth > _MAX_REFERENCE_DEPTH:
        return None
    if branches := conditional_branches(parts):
        return next(filter(None, (_text(branch, member, local_values, depth + 1) for branch in branches)), None)
    if len(parts) != 1:
        return None
    token = parts[0]
    if (match := _EACH_FIELD.fullmatch(token)) is not None:
        return _text(member.get(match[1], ()), member, local_values, depth + 1)
    if token.startswith("local."):
        return _text(tokens(local_values.get(token.removeprefix("local."), "")), member, local_values, depth + 1)
    quoted = token.startswith('"')
    if not quoted and not token.startswith("<<"):
        return token if token.isdecimal() else None
    pieces = list(template_pieces(token))
    pieces[0] = pieces[0][1:] if quoted else pieces[0].partition("\n")[2]
    pieces[-1] = pieces[-1][:-1] if quoted else pieces[-1].rpartition("\n")[0]
    pieces[::2] = map(_unescaped, pieces[::2]) if quoted else pieces[::2]
    pieces[1::2] = (_interpolated(piece, member, local_values, depth + 1) for piece in pieces[1::2])
    return "".join(pieces)


def _interpolated(piece: str, member: _Member, local_values: Mapping[str, str], depth: int) -> str:
    if piece.startswith("%"):
        return " "
    value = _text(tokens(piece[2:-1]), member, local_values, depth)
    return _UNRESOLVED if value is None else value


def _unescaped(text: str) -> str:
    return _ESCAPE.sub(lambda match: {"n": "\n", "t": "\t"}.get(match[1], match[1]), text)


def _masked(match: re.Match[str]) -> str:
    names_metric = match["label"] is None or _METRIC_NAME_LABEL.fullmatch(match["label"]) is not None
    return _LOG_METRIC if names_metric and (match["text"] or "").startswith(_LOG_METRIC_NAME, 1) else " "


def _reads_log_metric(selector: str) -> bool:
    name, brace, matchers = selector.rpartition("{") if selector.endswith("}") else (selector, "", "")
    if brace and _LOG_METRIC_MATCHER.search(matchers) is not None:
        return True
    return _LOG_METRIC_NAME_END.search(name.rstrip()[-_MAX_METRIC_NAME:]) is not None


def _lookback_seconds(match: re.Match[str]) -> float:
    shift = match["shift"] or ""
    shift_seconds = -_seconds(shift) if shift.startswith("-") else _seconds(shift)
    return _seconds(match["range"] or match["offset"]) + shift_seconds


def _bound(condition: Block, name: str, member: _Member) -> tuple[str, ...]:
    if (attribute := condition.attribute(name)) is None:
        return ()
    parts = tokens(attribute.value)
    if len(parts) == 1 and (match := _EACH_FIELD.fullmatch(parts[0])) is not None:
        return member.get(match[1], ())
    return parts


def _literal_seconds(parts: tuple[str, ...]) -> float | None:
    if len(parts) != 1 or re.fullmatch(rf'"{_DURATION}"', parts[0]) is None:
        return None
    return _seconds(parts[0])


def _seconds(text: str) -> float:
    return sum(int(match[1]) * _UNITS[match[2]] for match in re.finditer(r"(\d+)(ms|[smhdwy])", text))
