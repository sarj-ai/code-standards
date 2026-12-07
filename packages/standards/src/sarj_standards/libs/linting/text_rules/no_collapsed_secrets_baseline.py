from __future__ import annotations

from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import PurePosixPath
import re
from typing import TYPE_CHECKING, final, override

from sarj_standards.libs.linting.text_rule_base import Finding, Rule, RuleMeta
from sarj_standards.libs.rules import DefaultLevel, ExampleFile, ExpectedOutcome, Language, RuleCategory, RuleExample


if TYPE_CHECKING:
    from pathlib import Path


_EXAMPLE_PATH = PurePosixPath(".gitattributes")
_HIDING = frozenset({"linguist-generated", "linguist-vendored"})
_SIZE_EXCLUDED = re.compile(r"(?:^|-)size-(?:excluded?|exclusion|ignored?)$")
_BASELINE_NAMES = (
    ".secrets.baseline",
    "secrets.baseline",
    ".secrets.baseline.json",
    ".secrets-baseline",
    ".secrets-baseline.json",
    "secrets-baseline.json",
    ".secrets_baseline",
    "secrets_baseline.json",
)
_FALSE_VALUES = frozenset({"false", "0", ""})
_PROSE_SUFFIXES = (".md", ".mdx", ".txt", ".rst", ".adoc")


@dataclass(frozen=True, slots=True)
class _Entry:
    line: int
    attributes: frozenset[str]


@final
class NoCollapsedSecretsBaseline(Rule):
    id = "no-collapsed-secrets-baseline"
    documentation = RuleMeta(
        code="SARJ320",
        default_level=DefaultLevel.WARNING,
        summary="Keep the secrets baseline visible in review: do not mark it generated or size-excluded.",
        rationale=(
            "A baseline that is collapsed in diffs or excluded from review-size accounting lets a newly allowed "
            "credential pass without a reviewer ever seeing the entry."
        ),
        remediation=(
            "Remove the generated, vendored, diff-suppressing or size-excluded attribute from the secrets baseline "
            "pattern, or add a later line that unsets it."
        ),
        category=RuleCategory.SECURITY,
        languages=frozenset({Language.CONFIG}),
        file_patterns=("**/.gitattributes",),
        since="9.217.0",
        limitations=(
            "Reads `.gitattributes` only. Size exclusions kept in other configuration files are not inspected.",
            (
                "A pattern is treated as naming the secrets baseline when its last path segment contains the text "
                "`secret` and either spells a baseline name or matches a common secrets baseline file name. Broad "
                "patterns without that text, such as `*.json`, are not reported."
            ),
            (
                "Attributes are tracked per identical pattern text: a later line with the same pattern that unsets "
                "the attribute clears it, and `!diff` or `diff` clears `-diff`. Overrides written under a different "
                "pattern, `[attr]` macros, a bare `*` pattern and baselines whose name lacks the text `secret` "
                "(for example `baseline.json` in a `secrets/` directory) are not followed. Documentation files "
                "(`.md`, `.txt`, `.rst`) are never treated as the baseline."
            ),
        ),
        references=("https://git-scm.com/docs/gitattributes",),
        examples=(
            RuleExample(
                example_id="generated-secrets-baseline",
                title="A collapsed secrets baseline hides new entries",
                outcome=ExpectedOutcome.MATCH,
                files=(ExampleFile(path=_EXAMPLE_PATH, source=".secrets.baseline linguist-generated=true\n"),),
                focus_path=_EXAMPLE_PATH,
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="visible-secrets-baseline",
                title="Only unrelated generated files are collapsed",
                outcome=ExpectedOutcome.NO_MATCH,
                files=(ExampleFile(path=_EXAMPLE_PATH, source="dist/** linguist-generated=true\n"),),
                focus_path=_EXAMPLE_PATH,
                expected_count=0,
                public=True,
            ),
        ),
    )

    @override
    def check(self, path: Path, source: str) -> list[Finding]:
        if path.name != ".gitattributes":
            return []
        return [
            Finding(
                path=path,
                line=entry.line,
                code=self.documentation.code,
                message=(
                    f"`{pattern}` marks the secrets baseline as {', '.join(sorted(entry.attributes))}, "
                    "so new entries are collapsed or excluded from review; unset the attribute."
                ),
            )
            for pattern, entry in _entries(source).items()
            if entry.attributes
        ]


def _entries(source: str) -> dict[str, _Entry]:
    entries: dict[str, _Entry] = {}
    for number, raw in enumerate(source.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        pattern, *tokens = line.split()
        if not tokens or not _names_secrets_baseline(pattern):
            continue
        previous = entries.get(pattern)
        active: set[str] = set(previous.attributes) if previous else set()
        added = [_apply(active, token) for token in tokens]
        entries[pattern] = _Entry(
            line=number if any(added) or previous is None else previous.line, attributes=frozenset(active)
        )
    return entries


def _apply(active: set[str], token: str) -> bool:
    if token.startswith(("-", "!")):
        name = token[1:]
        active.discard(name)
        if name in {"binary", "diff"}:
            active.discard("-diff")
        if token.startswith("-") and name == "diff":
            active.add("-diff")
            return True
        return False
    name, separator, value = token.partition("=")
    if separator and value.casefold() in _FALSE_VALUES:
        active.discard(name)
        return False
    if name == "diff":
        active.discard("-diff")
        return False
    if not _hides_review(name):
        return False
    active.add(name)
    if name == "binary":
        active.add("-diff")
    return True


def _hides_review(name: str) -> bool:
    return name in {*_HIDING, "binary", "-diff"} or _SIZE_EXCLUDED.search(name) is not None


def _names_secrets_baseline(pattern: str) -> bool:
    leaf = pattern.rstrip("/").rpartition("/")[2].casefold()
    if "secret" not in leaf or leaf.endswith(_PROSE_SUFFIXES):
        return False
    if "baseline" in leaf and not any(char in leaf for char in "*?["):
        return True
    return any(fnmatchcase(name, leaf) for name in _BASELINE_NAMES)
