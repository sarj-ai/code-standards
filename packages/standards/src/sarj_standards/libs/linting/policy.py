from __future__ import annotations

from dataclasses import dataclass, field, replace
from functools import lru_cache
from pathlib import Path
import re
from types import MappingProxyType
from typing import TYPE_CHECKING, Final, Self

from pathspec import PathSpec
from pathspec.pattern import Pattern

from sarj_standards._meta import CONFIGS_DIR
from sarj_standards.libs.adoption.manifest import MANIFEST_NAME, ExclusionOverride, Manifest
from sarj_standards.libs.rules import oxlint_ids


if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from sarj_standards.libs.diagnostics import Diagnostic
    from sarj_standards.libs.rules import RuleSelector


_SOURCE_ENGINES: Final[Mapping[str, str]] = MappingProxyType(
    {
        "sarj-python-lint": "python",
        "sarj-sql-lint": "sql",
        "sarj-iac-lint": "iac",
        "sarj-text-lint": "text",
        "sarj-library-policy": "python",
        "ruff": "ruff",
        "basedpyright": "basedpyright",
        oxlint_ids.LEGACY_SOURCE: oxlint_ids.SOURCE,
        oxlint_ids.SOURCE: oxlint_ids.SOURCE,
    }
)


_UNUSED_SUPPRESSION: Final = re.compile(r"`# sarj-noqa: (SARJ\d+)`")


@dataclass(frozen=True, slots=True)
class _Override:
    paths: PathSpec[Pattern]
    rules: frozenset[str]


class HiddenFindings:
    def __init__(self) -> None:
        self._paths: dict[str, set[str]] = {}

    def record(self, rule: str, path: str) -> None:
        self._paths.setdefault(rule, set()).add(path)

    def paths(self, rule: str) -> frozenset[str]:
        return frozenset(self._paths.get(rule, ()))


@dataclass(frozen=True, slots=True)
class Policy:
    root: Path
    excluded_paths: PathSpec[Pattern]
    excluded_rules: frozenset[str]
    overrides: tuple[_Override, ...]
    hidden: HiddenFindings | None = field(default=None, compare=False)

    def recording_hidden(self) -> Self:
        return replace(self, hidden=HiddenFindings())

    @classmethod
    def from_manifest(cls, root: Path, manifest: Manifest | None) -> Self:
        resolved = root.resolve()
        if manifest is None:
            return cls(resolved, PathSpec.from_lines("gitignore", ()), frozenset(), ())
        if cls is Policy:
            return _compiled_policy(  # pyright: ignore[reportReturnType] -- exact Policy subclass guard above guarantees Self is Policy.
                resolved,
                manifest.excluded_paths,
                manifest.excluded_rules,
                manifest.exclusion_overrides,
            )
        return cls(
            resolved,
            PathSpec.from_lines("gitignore", manifest.excluded_paths),
            frozenset(manifest.excluded_rules),
            tuple(_compile_override(item) for item in manifest.exclusion_overrides),
        )

    @classmethod
    def corpus_from_manifest(cls, root: Path, manifest: Manifest | None) -> Self:
        policy = cls.from_manifest(root, manifest)
        return cls(policy.root, policy.excluded_paths, frozenset(), ())

    @classmethod
    def observe_from_manifest(cls, root: Path, manifest: Manifest | None) -> Self:
        return cls.from_manifest(root, manifest)

    def allows_path(self, path: str | Path) -> bool:
        relative = self.relative(path)
        if relative == MANIFEST_NAME:
            return True
        return not self.excluded_paths.match_file(relative)

    def excludes_tree(self, path: str | Path) -> bool:
        matched = self.excluded_paths.check_file(self.relative(path) + "/")
        if matched.include is not True or matched.index is None:
            return False
        return not any(pattern.include is False for pattern in self.excluded_paths.patterns[matched.index + 1 :])

    def allows_rule(self, diagnostic: Diagnostic) -> bool:
        if not {"required-cast-policy", "required-source-policy"}.isdisjoint(diagnostic.tags):
            return True
        engine = _SOURCE_ENGINES.get(diagnostic.source, diagnostic.source)
        selectors = frozenset(
            {
                f"{engine}:{diagnostic.code}",
                f"{engine}:{diagnostic.rule_id}",
            }
            if diagnostic.rule_id is not None
            else {f"{engine}:{diagnostic.code}"}
        )
        if diagnostic.rule_id == "no-unused-suppression" and (named := _UNUSED_SUPPRESSION.match(diagnostic.message)):
            selectors |= {f"{engine}:{named[1]}"}
        if not selectors.isdisjoint(self.excluded_rules):
            return False
        relative = diagnostic.location.path
        hiding = {
            rule
            for override in self.overrides
            if (shared := selectors & override.rules) and override.paths.match_file(relative)
            for rule in shared
        }
        if self.hidden is not None:
            for rule in hiding:
                self.hidden.record(rule, relative)
        return not hiding

    def filter_paths(self, paths: Iterable[str]) -> tuple[str, ...]:
        return tuple(path for path in paths if self.allows_path(path))

    def matching_override_indexes(self, path: str | Path) -> tuple[int, ...]:
        relative = self.relative(path)
        return tuple(index for index, override in enumerate(self.overrides) if override.paths.match_file(relative))

    def excluded_rule_ids(self, path: str | Path, engine: str) -> frozenset[str]:
        selectors = set(self.excluded_rules)
        for index in self.matching_override_indexes(path):
            selectors.update(self.overrides[index].rules)
        prefix = f"{engine}:"
        return frozenset(selector.removeprefix(prefix) for selector in selectors if selector.startswith(prefix))

    def filter_diagnostics(self, diagnostics: Iterable[Diagnostic]) -> tuple[Diagnostic, ...]:
        allows_path = (
            self.allows_path
            if isinstance(diagnostics, tuple) and len(diagnostics) <= 1
            else lru_cache()(self.allows_path)
        )
        return tuple(item for item in diagnostics if allows_path(item.location.path) and self.allows_rule(item))

    def relative(self, path: str | Path) -> str:
        candidate = Path(path)
        resolved = (candidate if candidate.is_absolute() else self.root / candidate).resolve()
        try:
            return resolved.relative_to(self.root).as_posix()
        except ValueError as exc:
            msg = f"policy path is outside repository root: {path}"
            raise ValueError(msg) from exc


@lru_cache(maxsize=16)
def _compiled_policy(
    resolved: Path,
    excluded_paths: tuple[str, ...],
    excluded_rules: tuple[str, ...],
    exclusion_overrides: tuple[ExclusionOverride, ...],
) -> Policy:
    return Policy(
        resolved,
        PathSpec.from_lines("gitignore", excluded_paths),
        frozenset(excluded_rules),
        tuple(_compile_override(item) for item in exclusion_overrides),
    )


def _compile_override(value: ExclusionOverride) -> _Override:
    return _Override(PathSpec.from_lines("gitignore", value.paths), frozenset(value.rules))


@lru_cache(maxsize=1)
def warning_selectors() -> frozenset[RuleSelector]:
    from sarj_standards.libs.repository import rule_catalog_artifact  # ruff: ignore[import-outside-top-level] -- defer catalog helpers off lightweight CLI startup paths.

    return rule_catalog_artifact.warning_selectors(CONFIGS_DIR.parent / "schemas/rule-catalog.v1.json")
