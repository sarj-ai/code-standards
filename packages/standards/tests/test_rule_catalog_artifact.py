from __future__ import annotations

import json
from pathlib import PurePosixPath
from typing import TYPE_CHECKING

import pytest

from sarj_standards.libs.repository import rule_catalog_artifact
from sarj_standards.libs.rules import DocumentedRule, RuleCatalogDocument
from sarj_standards.libs.schema_boundary import validate_local_schema
from sarj_standards.schemas import RULE_CATALOG_SCHEMA


if TYPE_CHECKING:
    from pathlib import Path

    from pydantic import JsonValue


def test_shipped_catalog_conforms_to_its_public_schema() -> None:
    assert validate_local_schema(rule_catalog_artifact.load(), RULE_CATALOG_SCHEMA, (RULE_CATALOG_SCHEMA,)) == ()


@pytest.mark.parametrize("schema", [True, 1.0, "1", None], ids=("boolean", "float", "string", "null"))
def test_shipped_catalog_requires_an_integer_schema_version(tmp_path: Path, schema: bool | float | str | None) -> None:
    path = tmp_path / "catalog.json"
    path.write_text(json.dumps({"schemaVersion": schema, "rules": []}), encoding="utf-8")

    with pytest.raises(ValueError, match="schemaVersion 1"):
        rule_catalog_artifact.load(path)


def test_shipped_catalog_load_rejects_duplicate_keys(tmp_path: Path) -> None:
    path = tmp_path / "catalog.json"
    path.write_text('{"schemaVersion":1,"rules":[],"rules":[]}', encoding="utf-8")

    with pytest.raises(ValueError, match="duplicate JSON key"):
        rule_catalog_artifact.load(path)


def test_catalog_has_one_rule_per_line_and_keeps_its_content() -> None:
    rules: list[JsonValue] = [
        {"key": "python:a", "summary": "First\nline"},
        {"key": "python:b", "summary": "\u00e9"},
    ]

    text = rule_catalog_artifact.serialize(rules, schema_version=1)

    assert json.loads(text) == {"schemaVersion": 1, "rules": rules}
    assert text.splitlines() == [
        '{"rules":[',
        '{"key":"python:a","summary":"First\\nline"},',
        '{"key":"python:b","summary":"\u00e9"}',
        '],"schemaVersion":1}',
    ]


def _typescript_rule() -> dict[str, JsonValue]:
    return {
        "engine": "oxlint",
        "ruleId": "sample-rule",
        "code": None,
        "summary": "Report a representative problem.",
        "rationale": "The problem makes maintenance harder.",
        "remediation": "Use the supported construct.",
        "category": "maintainability",
        "defaultLevel": "warning",
        "languages": ["typescript"],
        "autofix": "none",
        "aliases": [],
        "limitations": [],
        "filePatterns": ["**/*.ts"],
        "references": [],
        "since": None,
        "messageIds": ["problem"],
        "optionsSchema": None,
        "examples": [
            {
                "id": "rejected",
                "scenarioId": "primary",
                "title": "Rejected source",
                "outcome": "match",
                "files": [{"path": "src/input.ts", "source": "let value = 1;\n"}],
                "fixedFiles": [],
                "focusPath": "src/input.ts",
                "expectedCount": 1,
            },
            {
                "id": "accepted",
                "scenarioId": "primary",
                "title": "Accepted source",
                "outcome": "no-match",
                "files": [{"path": "src/input.ts", "source": "const value = 1;\n"}],
                "fixedFiles": [],
                "focusPath": "src/input.ts",
                "expectedCount": 0,
            },
        ],
    }


def _object_table(value: object) -> dict[str, object]:
    assert isinstance(value, dict)
    assert all(isinstance(key, str) for key in value)  # pyright: ignore[reportUnknownVariableType] -- the fixture validates this decoded collection's runtime shape before asserting its contents.
    return value  # pyright: ignore[reportUnknownVariableType] -- the fixture validates this decoded collection's runtime shape before asserting its contents.


def _object_list(value: object) -> list[object]:
    assert isinstance(value, list)
    return value  # pyright: ignore[reportUnknownVariableType] -- the fixture validates this decoded collection's runtime shape before asserting its contents.


def test_typescript_projection_accepts_the_closed_public_shape() -> None:
    (spec,) = rule_catalog_artifact.parse_typescript_projection([_typescript_rule()])

    assert spec.key == "oxlint:sample-rule"
    assert spec.default_level.value == "warning"
    assert tuple(spec.examples) == ("rejected", "accepted")


def test_typescript_projection_rejects_unknown_rule_fields() -> None:
    payload = _typescript_rule()
    payload["privateExamples"] = []

    with pytest.raises(ValueError, match="unexpected or missing fields"):
        rule_catalog_artifact.parse_typescript_projection([payload])


def test_typescript_projection_rejects_unknown_example_fields() -> None:
    payload = _typescript_rule()
    first = _object_table(_object_list(payload["examples"])[0])
    first["private"] = True

    with pytest.raises(ValueError, match="unexpected or missing fields"):
        rule_catalog_artifact.parse_typescript_projection([payload])


def test_typescript_projection_rejects_unknown_file_fields() -> None:
    payload = _typescript_rule()
    first = _object_table(_object_list(payload["examples"])[0])
    first_file = _object_table(_object_list(first["files"])[0])
    first_file["fixtureOrigin"] = "internal"

    with pytest.raises(ValueError, match="unexpected or missing fields"):
        rule_catalog_artifact.parse_typescript_projection([payload])


def test_typescript_projection_rejects_boolean_diagnostic_counts() -> None:
    payload = _typescript_rule()
    first = _object_table(_object_list(payload["examples"])[0])
    first["expectedCount"] = True

    with pytest.raises(TypeError, match="expectedCount must be an integer"):
        rule_catalog_artifact.parse_typescript_projection([payload])


def test_typescript_projection_rejects_forged_engine_identity() -> None:
    payload = _typescript_rule()
    payload["engine"] = "python"

    with pytest.raises(ValueError, match="invalid engine or code"):
        rule_catalog_artifact.parse_typescript_projection([payload])


@pytest.mark.parametrize("imports", [[" "], "zod", [1]], ids=("blank", "string", "integer"))
def test_typescript_projection_rejects_malformed_runtime_imports(imports: JsonValue) -> None:
    payload = _typescript_rule()
    payload["runtimeImports"] = imports

    with pytest.raises(ValueError, match="validation error"):
        rule_catalog_artifact.parse_typescript_projection([payload])


def test_selector_index_derives_historical_aliases_from_the_shipped_shape(tmp_path: Path) -> None:
    path = tmp_path / "catalog.json"
    path.write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "rules": [
                    {
                        "engine": "iac",
                        "key": "iac:canonical-rule",
                        "aliases": ["historical-rule"],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    index = rule_catalog_artifact.selector_index(path)

    assert index.resolve("iac:historical-rule") == "iac:canonical-rule"
    assert index.resolve("iac:near-miss") == "iac:near-miss"
    assert index.equivalents("iac:canonical-rule") == (
        "iac:canonical-rule",
        "iac:historical-rule",
    )


def test_selector_index_derives_plugin_qualified_oxlint_aliases(tmp_path: Path) -> None:
    path = tmp_path / "catalog.json"
    path.write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "rules": [
                    {
                        "engine": "oxlint",
                        "key": "oxlint:canonical-rule",
                        "aliases": ["historical-rule"],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    index = rule_catalog_artifact.selector_index(path)

    assert index.resolve("oxlint:@sarj/historical-rule") == "oxlint:canonical-rule"
    assert index.equivalents("oxlint:canonical-rule") == (
        "oxlint:canonical-rule",
        "oxlint:historical-rule",
        "oxlint:@sarj/historical-rule",
    )


def test_selector_index_rejects_aliases_that_resolve_to_multiple_rules(tmp_path: Path) -> None:
    path = tmp_path / "catalog.json"
    path.write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "rules": [
                    {"engine": "iac", "key": "iac:one", "aliases": ["retired"]},
                    {"engine": "iac", "key": "iac:two", "aliases": ["retired"]},
                ],
            }
        ),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="ambiguous"):
        rule_catalog_artifact.selector_index(path)


@pytest.mark.parametrize(
    "rules",
    [
        pytest.param(
            [
                {"engine": "iac", "key": "iac:one", "aliases": ["old-one"]},
                {"engine": "iac", "key": "iac:one", "aliases": ["old-two"]},
            ],
            id="duplicate-canonical",
        ),
        pytest.param(
            [{"engine": "iac", "key": "iac:one", "aliases": ["old", "old"]}],
            id="duplicate-alias-in-rule",
        ),
        pytest.param(
            [
                {
                    "engine": "oxlint",
                    "key": "oxlint:one",
                    "aliases": ["old", "@sarj/old"],
                }
            ],
            id="duplicate-derived-oxlint-alias",
        ),
        pytest.param(
            [{"engine": "iac", "key": "iac:one", "aliases": ["one"]}],
            id="alias-is-own-canonical",
        ),
        pytest.param(
            [{"engine": "iac", "key": "iac:one", "aliases": ["iac:old"]}],
            id="double-qualified-alias",
        ),
    ],
)
def test_selector_index_rejects_duplicate_or_malformed_alias_metadata(
    tmp_path: Path, rules: list[dict[str, JsonValue]]
) -> None:
    path = tmp_path / "catalog.json"
    path.write_text(json.dumps({"schemaVersion": 1, "rules": rules}), encoding="utf-8")

    with pytest.raises(ValueError, match="shipped rule catalog"):
        rule_catalog_artifact.selector_index(path)


def test_typescript_example_setup_round_trips_through_public_catalog() -> None:
    payload = _typescript_rule()
    first = _object_table(_object_list(payload["examples"])[0])
    first["ruleOptions"] = [{"libraries": []}]
    first["installedDependencies"] = [{"module": "zod", "version": "4.6.5"}]
    (spec,) = rule_catalog_artifact.parse_typescript_projection([payload])
    document = RuleCatalogDocument.from_rules(
        (DocumentedRule(spec, PurePosixPath("rule.ts"), PurePosixPath("rule.test.ts")),)
    )
    public = document.as_public_dict()
    assert validate_local_schema(public, RULE_CATALOG_SCHEMA, (RULE_CATALOG_SCHEMA,)) == ()
    rule = _object_table(_object_list(public["rules"])[0])
    examples = [_object_table(item) for item in _object_list(rule["examples"])]
    rejected = next(item for item in examples if item["id"] == "rejected")
    assert rejected["ruleOptions"] == first["ruleOptions"]
    assert rejected["installedDependencies"] == first["installedDependencies"]
    assert all("ruleOptions" not in item for item in examples if item["id"] == "accepted")


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("ruleOptions", None),
        ("ruleOptions", {}),
        ("installedDependencies", None),
        ("installedDependencies", [{"module": "zod", "version": "4.6.5", "extra": True}]),
        ("installedDependencies", [{"module": "../zod", "version": "4.6.5"}]),
        ("installedDependencies", [{"module": "zod", "version": "^4.6.5"}]),
        ("installedDependencies", [{"module": "zod", "version": "4.6.5"}, {"module": "zod", "version": "4.6.6"}]),
        ("files", [{"path": "src/input.ts", "source": "let a = 1;\n"}, {"path": "src/input.ts", "source": "let b;\n"}]),
        ("id", "accepted"),
    ],
)
def test_typescript_example_setup_rejects_malformed_metadata(field: str, value: JsonValue) -> None:
    payload = _typescript_rule()
    first = _object_table(_object_list(payload["examples"])[0])
    first[field] = value
    with pytest.raises((ValueError, TypeError)):
        rule_catalog_artifact.parse_typescript_projection([payload])
