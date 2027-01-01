from collections.abc import Callable
from dataclasses import dataclass
from functools import cache
import json
import shutil
import subprocess  # ruff: ignore[suspicious-subprocess-import] -- lists tracked files with a fixed Git argv.
from types import MappingProxyType
from typing import TYPE_CHECKING, Final

from pathspec import PathSpec
from pathspec.pattern import Pattern

from sarj_standards.libs.adoption.manifest import MANIFEST_NAME
from sarj_standards.libs.diagnostics import Completion, Diagnostic, Location, Severity, SourceDocument, ToolReport


if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

    from sarj_standards.libs.adoption.manifest import ExclusionOverride
    from sarj_standards.libs.diagnostics import Position
    from sarj_standards.libs.linting.policy import HiddenFindings, Policy


RULE: Final = "unused-exclusion"
SOURCE: Final = "sarj-standards"
_HELP: Final = "Remove the rule from this entry, or the whole entry when no rule is left."
_OVERRIDE_HEADER: Final = "[[exclude.overrides]]"
_TOOLS: Final[Mapping[str, str]] = MappingProxyType(
    {"python": "sarj-python-lint", "ruff": "ruff", "sql": "sarj-sql-lint"}
)
_SUFFIXES: Final[Mapping[str, str]] = MappingProxyType({"python": ".py", "ruff": ".py", "sql": ".sql"})


@dataclass(frozen=True, slots=True)
class _Evidence:
    hidden: HiddenFindings
    checked: frozenset[str]
    engines: frozenset[str]
    tracked: Callable[[], frozenset[str] | None]

    def unused_rules(self, pattern: str, rules: Sequence[str]) -> tuple[str, ...]:
        spec = PathSpec.from_lines("gitignore", (pattern,))
        return tuple(rule for rule in rules if self._is_unused(pattern, spec, rule))

    def _is_unused(self, pattern: str, spec: PathSpec[Pattern], rule: str) -> bool:
        engine = rule.partition(":")[0]
        if engine not in self.engines:
            return False
        suffix = _SUFFIXES[engine]
        covered = {path for path in self.checked if path.endswith(suffix) and spec.match_file(path)}
        if not covered or not covered.isdisjoint(self.hidden.paths(rule)):
            return False
        if pattern in covered:
            return True
        tracked = self.tracked()
        return tracked is not None and all(
            path in covered for path in tracked if path.endswith(suffix) and spec.match_file(path)
        )


def find(
    policy: Policy, overrides: Sequence[ExclusionOverride], tools: Sequence[ToolReport], *, checked: Sequence[str]
) -> ToolReport | None:
    if policy.hidden is None or not overrides:
        return None

    @cache
    def tracked() -> frozenset[str] | None:
        return _tracked_files(policy)

    evidence = _Evidence(
        policy.hidden,
        frozenset(map(policy.relative, checked)),
        frozenset(engine for engine, tool in _TOOLS.items() if _completed(tools, tool)),
        tracked,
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


def _tracked_files(policy: Policy) -> frozenset[str] | None:
    if (git := shutil.which("git")) is None:
        return None
    listed = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] -- fixed read-only Git argv.
        (git, "-C", str(policy.root), "ls-files", "-z", "--", *(f"*{suffix}" for suffix in set(_SUFFIXES.values()))),
        check=False,
        capture_output=True,
    )
    if listed.returncode != 0:
        return None
    paths = listed.stdout.decode("utf-8", errors="replace").split("\0")
    return frozenset(path for path in paths if path and policy.allows_path(path))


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
