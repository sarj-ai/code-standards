from __future__ import annotations

from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Literal, Self

from sarj_standards.libs.json_boundary import parse_json

from .capabilities import TypeScriptRuleSpec
from .contracts import (
    CatalogRule,
    ExpectedOutcome,
    Language,
    RuleOrigin,
    RuleSpec,
    RuleStatus,
)


if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from pydantic import JsonValue


@dataclass(frozen=True, slots=True)
class RuleCatalog:
    rules: tuple[CatalogRule, ...]

    @classmethod
    def from_rules(cls, rules: Iterable[CatalogRule]) -> Self:
        collected = tuple(rules)
        identifiers = [rule.identifier for rule in collected]
        if len(identifiers) != len(set(identifiers)):
            msg = "catalog rule identifiers must be unique"
            raise ValueError(msg)
        return cls(tuple(sorted(collected, key=lambda rule: rule.identifier)))

    def get(self, identifier: str) -> CatalogRule | None:
        return next((rule for rule in self.rules if rule.identifier == identifier), None)

    def filter(
        self,
        *,
        language: Language | None = None,
        origin: RuleOrigin | None = None,
        configurable: bool | None = None,
    ) -> tuple[CatalogRule, ...]:
        return tuple(
            rule
            for rule in self.rules
            if (language is None or language in rule.languages)
            and (origin is None or rule.origin is origin)
            and (configurable is None or rule.configurable is configurable)
        )


@dataclass(frozen=True, slots=True)
class DocumentedRule:
    spec: RuleSpec
    source: PurePosixPath
    test: PurePosixPath
    status: Literal[RuleStatus.ACTIVE] = RuleStatus.ACTIVE


@dataclass(frozen=True, slots=True)
class RuleCatalogDocument:
    rules: Mapping[str, DocumentedRule]
    schema_version: Literal[1] = 1

    @classmethod
    def from_rules(cls, rules: Iterable[DocumentedRule]) -> Self:
        collected = tuple(rules)
        keyed = {rule.spec.key: rule for rule in collected}
        if len(keyed) != len(collected):
            msg = "catalog rule keys must be unique"
            raise ValueError(msg)
        aliases = tuple(f"{rule.spec.engine.value}:{alias}" for rule in collected for alias in rule.spec.aliases)
        if len(aliases) != len(set(aliases)) or not keyed.keys().isdisjoint(aliases):
            msg = "catalog aliases must be unique and must not shadow live rule keys"
            raise ValueError(msg)
        paths = (path for rule in collected for path in (rule.source, rule.test))
        if any(path.is_absolute() or ".." in path.parts or not path.name or "\\" in path.as_posix() for path in paths):
            msg = "catalog source and test paths must be safe repository-relative paths"
            raise ValueError(msg)
        return cls(keyed)

    def as_public_dict(self) -> dict[str, JsonValue]:
        return {
            "schemaVersion": self.schema_version,
            "rules": [self._rule_dict(self.rules[key]) for key in sorted(self.rules)],
        }

    @staticmethod
    def _rule_dict(rule: DocumentedRule) -> dict[str, JsonValue]:
        spec = rule.spec
        capabilities: dict[str, JsonValue] = {}
        if isinstance(spec, TypeScriptRuleSpec):
            capabilities["requiresTypeInformation"] = spec.requires_type_information
            capabilities["runtimeImports"] = [*sorted(spec.runtime_imports)]
        examples = sorted(
            (example for example in spec.examples if example.public),
            key=lambda example: example.example_id,
        )
        languages: list[JsonValue] = [
            language.value for language in sorted(spec.languages, key=lambda item: item.value)
        ]
        aliases: list[JsonValue] = [*sorted(spec.aliases)]
        return {
            "key": spec.key,
            "engine": spec.engine.value,
            "id": spec.rule_id,
            "code": spec.code,
            "summary": spec.summary,
            "rationale": spec.rationale,
            "remediation": spec.remediation,
            "category": spec.category.value,
            **capabilities,
            "languages": languages,
            "defaultLevel": spec.default_level.value,
            "autofix": spec.autofix.value,
            "status": rule.status.value,
            "aliases": aliases,
            "limitations": list(spec.limitations),
            "filePatterns": list(spec.file_patterns),
            "messageIds": list(spec.message_ids),
            "optionsSchema": parse_json(spec.options_schema) if spec.options_schema is not None else None,
            "references": list(spec.references),
            "since": spec.since,
            "source": rule.source.as_posix(),
            "test": rule.test.as_posix(),
            "examples": [
                {
                    "id": example.example_id,
                    "scenarioId": example.scenario,
                    "title": example.title,
                    "outcome": "reject" if example.outcome is ExpectedOutcome.MATCH else "accept",
                    "focusPath": example.focus_path.as_posix(),
                    "expectedCount": example.expected_count,
                    "files": [
                        {"path": item.path.as_posix(), "source": item.source}
                        for item in sorted(example.files, key=lambda item: item.path)
                    ],
                    **(
                        {"ruleOptions": parse_json(example.rule_options_json)}
                        if example.rule_options_json is not None
                        else {}
                    ),
                    **(
                        {
                            "installedDependencies": [
                                {"module": item.module, "version": item.version}
                                for item in example.installed_dependencies
                            ]
                        }
                        if example.installed_dependencies
                        else {}
                    ),
                    "fixedFiles": [
                        {"path": item.path.as_posix(), "source": item.source}
                        for item in sorted(example.fixed_files, key=lambda item: item.path)
                    ],
                }
                for example in examples
            ],
        }
