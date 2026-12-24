from collections import defaultdict
from dataclasses import dataclass, replace
import re
from typing import TYPE_CHECKING, Final, final, override

from sarj_iac_lint._hcl import blocks, tokens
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
from sarj_iac_lint.terraform import TerraformSession


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence
    from pathlib import Path

    from sarj_iac_lint._hcl import Attribute, Block


_EMPTY_SESSION = TerraformSession({})
_METRIC = "google_logging_metric"
_PREFIX = "logging.googleapis.com/user/"
_READERS = "google_monitoring_"
_ADDRESS_PARTS = 2
_PER_INSTANCE = re.compile(r"\$\{[^{}]*\b(?:each|count|self)\.")
_WRITTEN: Final[re.Pattern[str]] = re.compile(re.escape(_PREFIX) + r"(?P<name>(?:\$\{[^{}]*\}|[\w./-])+)(?=\\?\")")
_READ = re.compile(r"\b(?:local|google_monitoring_\w+)\.[\w-]+")
_DISTRIBUTION_SERIES = ("_bucket", "_count", "_sum")


@dataclass(frozen=True, slots=True)
class _Owner:
    reference: str
    count: str | None
    reads: frozenset[str]


def _metric_and_alert(name: str, tail: str) -> str:
    return (
        'resource "google_logging_metric" "failed_logins" {\n  name   = "failed_logins"\n'
        '  filter = "jsonPayload.event=\\"login_failed\\""\n}\n\n'
        'resource "google_monitoring_alert_policy" "failed_logins" {\n  display_name = "Many failed logins"\n'
        '  combiner     = "OR"\n  conditions {\n    display_name = "Over 50 in 5 minutes"\n'
        "    condition_threshold {\n"
        f'      filter          = "metric.type=\\"logging.googleapis.com/user/{name}\\""\n'
        '      comparison      = "COMPARISON_GT"\n      threshold_value = 50\n      duration        = "300s"\n    }\n  }\n'
        f"{tail}}}\n"
    )


@final
class RequireLogMetricReference(Rule):
    id = "require-log-metric-reference"
    code = "SARJ269"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.WARNING,
        summary="Read the name of a log-based metric from the google_logging_metric that declares it.",
        rationale=(
            "An alert that writes out the name of a log-based metric keeps the old name after the metric is renamed or "
            "deleted. Validate and plan accept that, and the alert then watches a metric that no longer gets data: it stays silent, or fires for good if it uses absent(). "
            "A query in the alert's text goes stale the same way. "
            "Terraform also sees no dependency, so a first apply can create the alert before its metric."
        ),
        remediation=(
            "Write logging.googleapis.com/user/${google_logging_metric.<name>.name}, keep a _bucket, _count or _sum after it, and "
            "drop any depends_on entry for that metric."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Checked are google_monitoring_* resources and locals, and only names that a google_logging_metric in the same module "
                "directory declares as a plain string with the same interpolations. The written name must end at a double quote. Names from "
                "each, count or self are skipped."
            ),
            (
                "A metric with for_each, or a name that two metrics declare, is skipped. A metric with count is matched only by a "
                "resource with the same count expression, never by a local. The suffixes _bucket, _count and _sum are known for metrics "
                "whose value_type is written as DISTRIBUTION."
            ),
            "A local or monitoring resource that the metric itself reads is skipped, because the reference would close a cycle. A longer path back to the metric is not detected.",
            "Not seen: other metric spellings such as logging_googleapis_com:user_, names passed in through variables, template files, modules with an override file and .tf.json files.",
        ),
        examples={
            "written-metric-name": RuleExample(
                title="The alert writes out the metric's name and orders itself by hand",
                outcome=ExampleOutcome.MATCH,
                files={
                    "main.tf": _metric_and_alert(
                        "failed_logins", "  depends_on = [google_logging_metric.failed_logins]\n"
                    )
                },
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "referenced-metric-name": RuleExample(
                title="The alert reads the name from the metric",
                outcome=ExampleOutcome.NO_MATCH,
                files={"main.tf": _metric_and_alert("${google_logging_metric.failed_logins.name}", "")},
                focus_path="main.tf",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    def __init__(self, *, session: TerraformSession = _EMPTY_SESSION) -> None:
        self.session = session

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        if path.suffix.lower() != ".tf" or _PREFIX not in source or self.session.has_overrides(path):
            return []
        here = self.session.file_blocks(path) or blocks(source)
        owners = _owners(self.session.blocks(path) or here)
        if not owners:
            return []
        return [
            Diagnostic(
                path,
                attribute.line,
                attribute.col,
                self.code,
                f'{attribute.name} writes out "{name}", a log-based metric that this module declares; '
                f"use {owner.reference} and drop any depends_on entry for that metric",
                severity=DefaultLevel.WARNING,
            )
            for block in here
            if _reads_metrics(block)
            for attribute in _attributes(block)
            for name in _written_names(attribute, owners)
            if _can_read(block, attribute, owner := owners[name])
        ]


def _reads_metrics(block: Block) -> bool:
    return block.type == "locals" or (
        block.type == "resource" and len(block.labels) == _ADDRESS_PARTS and block.labels[0].startswith(_READERS)
    )


def _can_read(block: Block, attribute: Attribute, owner: _Owner) -> bool:
    if block.type == "locals":
        return owner.count is None and f"local.{attribute.name}" not in owner.reads
    return ".".join(block.labels) not in owner.reads and owner.count in {None, _text(block.attribute("count"))}


def _text(attribute: Attribute | None) -> str | None:
    return None if attribute is None else "".join(tokens(attribute.value))


def _owners(module_blocks: Sequence[Block]) -> Mapping[str, _Owner]:
    declared = _metrics(module_blocks)
    owners: dict[str, _Owner] = {}
    for name, (block, *others) in declared.items():
        if others or block.attribute("for_each") is not None or _PER_INSTANCE.search(name) is not None:
            continue
        owners[name] = _owner(block)
        if _is_distribution(block):
            owners.update(
                (f"{name}{suffix}", replace(owners[name], reference=f"{owners[name].reference}{suffix}"))
                for suffix in _DISTRIBUTION_SERIES
                if f"{name}{suffix}" not in declared
            )
    return owners


def _metrics(module_blocks: Sequence[Block]) -> Mapping[str, list[Block]]:
    found: defaultdict[str, list[Block]] = defaultdict(list)
    for block in module_blocks:
        if block.type != "resource" or len(block.labels) != _ADDRESS_PARTS or block.labels[0] != _METRIC:
            continue
        name = _text(block.attribute("name")) or ""
        if name.startswith('"') and name.endswith('"'):
            found[name[1:-1]].append(block)
    return found


def _owner(block: Block) -> _Owner:
    count = _text(block.attribute("count"))
    index = "" if count is None else "[0]"
    values = " ".join(attribute.value for attribute in _attributes(block))
    return _Owner(f"${{{'.'.join(block.labels)}{index}.name}}", count, frozenset(_READ.findall(values)))


def _is_distribution(block: Block) -> bool:
    descriptor = block.child("metric_descriptor")
    return descriptor is not None and _text(descriptor.attribute("value_type")) == '"DISTRIBUTION"'


def _attributes(block: Block) -> Iterator[Attribute]:
    yield from block.attributes
    for child in block.blocks:
        yield from _attributes(child)


def _written_names(attribute: Attribute, owners: Mapping[str, _Owner]) -> tuple[str, ...]:
    written = (match["name"] for part in tokens(attribute.value) for match in _WRITTEN.finditer(part))
    return tuple({owners[name].reference: name for name in written if name in owners}.values())
