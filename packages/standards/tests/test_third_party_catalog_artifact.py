from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from sarj_standards.libs.json_boundary import parse_json
from sarj_standards.libs.repository import third_party_catalog_artifact


if TYPE_CHECKING:
    from pydantic import JsonValue


REPO_ROOT = Path(__file__).resolve().parents[3]
ARTIFACT = REPO_ROOT / "apps/docs/src/generated/third-party-rules.v1.json"


def _object(value: JsonValue) -> dict[str, JsonValue]:
    assert isinstance(value, dict)
    return value


def _text(value: JsonValue) -> str:
    assert isinstance(value, str)
    return value


def _array(value: JsonValue) -> list[JsonValue]:
    assert isinstance(value, list)
    return value


def test_parse_enabled_ruff_rules_reads_the_resolved_settings_block() -> None:
    settings = """
linter.rules.enabled = [
    unused-import (F401),
    prefer-isinstance-type-compare (FURB189),
    pytest-fixture-autouse,
]
linter.rules.should_fix = [
]
"""

    assert third_party_catalog_artifact.parse_enabled_ruff_rules(settings) == {
        "F401",
        "FURB189",
        "pytest-fixture-autouse",
    }


def test_parse_enabled_ruff_rules_rejects_missing_block() -> None:
    with pytest.raises(ValueError, match=r"omitted linter\.rules\.enabled"):
        third_party_catalog_artifact.parse_enabled_ruff_rules("linter.preview = true\n")


def test_parse_ruff_metadata_indexes_name_only_preview_metadata() -> None:
    metadata = [
        {
            "code": None,
            "name": "pytest-fixture-autouse",
            "summary": "Avoid autouse fixtures",
            "linter": None,
            "fix_availability": "None",
        },
        {
            "code": "F401",
            "name": "unused-import",
            "summary": "Imported but unused",
            "linter": "Pyflakes",
            "fix_availability": "Always",
        },
    ]
    parsed = third_party_catalog_artifact.parse_ruff_metadata(json.dumps(metadata))

    assert set(parsed) == {"F401", "pytest-fixture-autouse"}


def test_catalog_keeps_every_entry_on_its_own_line_so_two_changes_merge() -> None:
    committed = ARTIFACT.read_text(encoding="utf-8")
    catalog = _object(parse_json(committed))
    changed = catalog | {"rules": [*_array(catalog["rules"]), {"key": "z"}]}

    assert third_party_catalog_artifact.render_catalog(catalog) == committed
    added = set(third_party_catalog_artifact.render_catalog(changed).splitlines()) - set(committed.splitlines())
    assert len(added) == 2
    assert '{"key":"z"}' in added


def test_committed_third_party_catalog_has_a_closed_effective_inventory() -> None:
    payload = _object(parse_json(ARTIFACT.read_text(encoding="utf-8")))
    assert set(payload) == {"profiles", "providers", "rules", "schemaVersion"}
    assert payload["schemaVersion"] == 1
    assert payload["profiles"] == ["application", "standard"]

    providers = [_object(value) for value in _array(payload["providers"])]
    rules = [_object(value) for value in _array(payload["rules"])]
    for rule in rules:
        profiles = [_object(value) for value in _array(rule["profiles"])]
        assert {_text(profile["name"]) for profile in profiles} == {"application", "standard"}
        assert profiles[0]["contexts"] == profiles[1]["contexts"]
    provider_ids = {_text(value["id"]) for value in providers}
    assert {_text(value["provider"]) for value in rules} <= provider_ids
    assert {_text(value["engine"]) for value in providers} == {
        "checkov",
        "deptry",
        "detekt",
        "devops",
        "jscpd",
        "knip",
        "ktlint",
        "mobsfscan",
        "oxlint",
        "react-doctor",
        "ruff",
        "sqlfluff",
        "stylelint",
        "swiftformat",
        "swiftlint",
        "zizmor",
    }
    assert "@sarj" not in provider_ids
    assert {
        "detekt",
        "eslint",
        "ktlint",
        "mobsfscan",
        "react-doctor",
        "regexp",
        "ruff",
        "sqlfluff",
        "swiftformat",
        "swiftlint",
        "typescript",
        "unicorn",
        "unicorn-js",
    } <= provider_ids
    assert len({_text(value["key"]) for value in rules}) == len(rules)

    _assert_react_doctor_inventory(providers, rules)

    typography = next(rule for rule in rules if rule["key"] == "stylelint:declaration-property-value-disallowed-list")
    assert {
        _text(_object(context)["level"])
        for profile in _array(typography["profiles"])
        for context in _array(_object(profile)["contexts"])
    } == {"error"}

    for rule in rules:
        assert set(rule) == {
            "autofix",
            "displayId",
            "docsUrl",
            "family",
            "hasSuggestions",
            "id",
            "key",
            "profiles",
            "provider",
            "summary",
        }
        assert str(rule["docsUrl"]).startswith("https://")
        assert rule["key"] == f"{rule['provider']}:{rule['id']}"
        assert rule["autofix"] in {"always", "available", "none", "sometimes"}
        assert _array(rule["profiles"])

    scopes = {_text(value["id"]): value["projectionScope"] for value in providers}
    assert scopes["detekt"] == "config-explicit"
    assert scopes["ktlint"] == "config-explicit"
    assert scopes["swiftlint"] == "config-explicit"
    assert scopes["swiftformat"] == "provider-only"
    assert scopes["mobsfscan"] == "provider-only"
    assert scopes["checkov"] == "config-explicit"
    assert scopes["knip"] == "config-explicit"
    assert scopes["sqlfluff"] == "config-explicit"
    assert scopes["zizmor"] == "provider-only"
    assert not any(value["provider"] in {"swiftformat", "mobsfscan"} for value in rules)


@pytest.mark.parametrize(
    "key",
    [
        "checkov:CKV_K8S_23",
        "checkov:CKV_K8S_31",
        "eslint-js:preserve-caught-error",
        "unicorn:no-lonely-if",
        "unicorn-js:prefer-single-object-destructuring",
    ],
)
def test_promoted_upstream_catalog_levels_match_every_managed_context(key: str) -> None:
    payload = _object(parse_json(ARTIFACT.read_text(encoding="utf-8")))
    rules = [_object(value) for value in _array(payload["rules"])]
    promoted = next(rule for rule in rules if rule["key"] == key)

    assert {
        _text(_object(context)["level"])
        for profile in _array(promoted["profiles"])
        for context in _array(_object(profile)["contexts"])
    } == {"error"}


@pytest.mark.parametrize("code", ["CKV_K8S_20", "CKV_K8S_37"])
def test_linux_container_catalog_distinguishes_terraform_warnings(code: str) -> None:
    payload = _object(parse_json(ARTIFACT.read_text(encoding="utf-8")))
    rules = [_object(value) for value in _array(payload["rules"])]
    selected = next(rule for rule in rules if rule["key"] == f"checkov:{code}")

    assert {
        (_text(_object(context)["id"]), _text(_object(context)["level"]))
        for profile in _array(selected["profiles"])
        for context in _array(_object(profile)["contexts"])
    } == {("kubernetes", "error"), ("terraform", "warning")}


def test_next_barrel_catalog_preserves_both_contexts_and_warning_severity() -> None:
    payload = _object(parse_json(ARTIFACT.read_text(encoding="utf-8")))
    rules = [_object(value) for value in _array(payload["rules"])]
    barrel = next(rule for rule in rules if rule["key"] == "oxc:no-barrel-file")

    assert {
        (_text(_object(profile)["name"]), _text(_object(context)["id"]), _text(_object(context)["level"]))
        for profile in _array(barrel["profiles"])
        for context in _array(_object(profile)["contexts"])
    } == {
        (profile, context, "warning")
        for profile in ("application", "standard")
        for context in ("next-app-tsx", "next-pages-tsx")
    }


def _assert_react_doctor_inventory(providers: list[dict[str, JsonValue]], rules: list[dict[str, JsonValue]]) -> None:
    react_doctor = next(value for value in providers if value["id"] == "react-doctor")
    assert react_doctor == {
        "engine": "react-doctor",
        "homepage": "https://react.doctor/",
        "id": "react-doctor",
        "label": "React Doctor",
        "package": "oxlint-plugin-react-doctor",
        "projectionScope": "complete",
        "version": "0.9.23",
    }
    react_doctor_rules = [value for value in rules if value["provider"] == "react-doctor"]
    assert react_doctor_rules
    array_index_rule = next(
        value for value in react_doctor_rules if value["displayId"] == "react-doctor/no-array-index-as-key"
    )
    assert all(
        _object(context)["level"] == "error"
        for profile in _array(array_index_rule["profiles"])
        for context in _array(_object(profile)["contexts"])
    )
    assert not any(value["displayId"] == "react-hooks-js/todo" for value in react_doctor_rules)


@pytest.mark.parametrize(
    ("key", "autofix", "suggests"),
    [("eslint:no-debugger", "none", True), ("eslint:no-var", "available", False)],
)
def test_catalog_does_not_present_an_oxlint_suggestion_as_a_fix(key: str, autofix: str, *, suggests: bool) -> None:
    catalog = _object(parse_json(ARTIFACT.read_text(encoding="utf-8")))
    [rule] = [entry for entry in map(_object, _array(catalog["rules"])) if entry["key"] == key]
    assert (rule["autofix"], rule["hasSuggestions"]) == (autofix, suggests)
