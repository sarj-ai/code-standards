from dataclasses import dataclass
import json
from typing import TYPE_CHECKING, Final

from sarj_standards.libs.adoption.manifest import MANIFEST_NAME
from sarj_standards.libs.diagnostics import Completion, Diagnostic, Location, Severity, SourceDocument, ToolReport
from sarj_standards.libs.linting.analysis import IAC_PROJECT_RULES


if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

    from sarj_standards.libs.adoption.manifest import ExclusionOverride
    from sarj_standards.libs.diagnostics import Position
    from sarj_standards.libs.linting.policy import HiddenFindings, Policy
    from sarj_standards.libs.linting.runner import GroupedPaths


RULE: Final = "unused-exclusion"
SOURCE: Final = "sarj-standards"
_HELP: Final = "Remove the rule from this entry, or the whole entry when no rule is left."
_OVERRIDE_HEADER: Final = "[[exclude.overrides]]"
_RULES_THAT_READ_OTHER_MODULES: Final = IAC_PROJECT_RULES | {
    "no-environment-conditional",
    "require-closed-string-enum-validation",
}


@dataclass(frozen=True, slots=True)
class _Evidence:
    root: Path
    hidden: HiddenFindings
    checked: Mapping[str, frozenset[str]]

    def unused_rules(self, pattern: str, rules: Sequence[str]) -> tuple[str, ...]:
        path = pattern.removeprefix("/")
        if "/" not in pattern:
            return ()
        return tuple(rule for rule in rules if self._is_unused(path, rule))

    def _is_unused(self, path: str, rule: str) -> bool:
        engine, _, name = rule.partition(":")
        if path not in self.checked.get(engine, ()):
            return False
        if engine == "iac":
            return _infrastructure_rule_finds_nothing(self.root, path, name)
        return path not in self.hidden.paths(rule)


def _infrastructure_rule_finds_nothing(root: Path, path: str, name: str) -> bool:
    from sarj_iac_lint.__main__ import analyze  # ruff: ignore[import-outside-top-level] -- only needed to judge an infrastructure exclusion, because the analysis skips an excluded infrastructure rule.
    from sarj_iac_lint.guard_contracts import GuardContracts  # ruff: ignore[import-outside-top-level] -- only needed to judge an infrastructure exclusion.
    from sarj_iac_lint.rules import REGISTRY  # ruff: ignore[import-outside-top-level] -- only needed to judge an infrastructure exclusion.

    rule_ids = [rule_id for rule_id, rule in REGISTRY.items() if name in {rule_id, rule.code}]
    if not rule_ids or not _RULES_THAT_READ_OTHER_MODULES.isdisjoint(rule_ids):
        return False
    try:
        return not analyze(rule_ids, [root / path], guard_contracts=GuardContracts(root, frozenset()))
    except Exception:  # ruff: ignore[catch-exception-or-base-exception] -- a rule can be excluded because it fails on this file.
        return False


def find(
    policy: Policy, overrides: Sequence[ExclusionOverride], tools: Sequence[ToolReport], *, groups: GroupedPaths
) -> ToolReport | None:
    if policy.hidden is None or not overrides:
        return None
    evidence = _Evidence(
        policy.root,
        policy.hidden,
        {
            engine: frozenset(map(policy.relative, files))
            for engine, tool, files in (
                ("python", "sarj-python-lint", groups.python),
                ("ruff", "ruff", groups.python),
                ("sql", "sarj-sql-lint", groups.sql),
                ("iac", "sarj-iac-lint", groups.iac),
            )
            if _completed(tools, tool)
        },
    )
    unused = tuple(
        _diagnostic(policy.root, index, pattern, rules)
        for index, override in enumerate(overrides)
        for pattern in override.paths
        if (rules := evidence.unused_rules(pattern, override.rules))
    )
    return ToolReport(SOURCE, Completion.COMPLETE, diagnostics=unused) if unused else None


def _completed(tools: Sequence[ToolReport], name: str) -> bool:
    completions = {tool.completion for tool in tools if tool.name == name}
    return completions == {Completion.COMPLETE}


def _diagnostic(root: Path, index: int, pattern: str, rules: Sequence[str]) -> Diagnostic:
    return Diagnostic(
        RULE,
        f"The exclusion of {', '.join(rules)} for {pattern} hides no finding, so it would only hide a new one.",
        Severity.WARNING,
        SOURCE,
        Location(MANIFEST_NAME, position=_position(root, index, pattern)),
        rule_id=RULE,
        help=_HELP,
    )


def _position(root: Path, index: int, pattern: str) -> Position | None:
    document = SourceDocument.read(root / MANIFEST_NAME)
    entries = 0
    for number, line in enumerate(document.text.splitlines(), start=1):
        if line.strip() == _OVERRIDE_HEADER:
            entries += 1
        elif entries == index + 1 and json.dumps(pattern, ensure_ascii=False) in line:
            return document.point(line=number, column=1)
    return None
