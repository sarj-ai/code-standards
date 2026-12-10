import json
from typing import TYPE_CHECKING

import pytest

from sarj_standards.libs.adoption import doctor, retired_suppressions


if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize(("bom", "newline", "trailing"), [("", "\n", True), ("\ufeff", "\r\n", False)])
def test_removes_only_retired_ratchet_code_budgets(tmp_path: Path, bom: str, newline: str, trailing: bool) -> None:
    target = tmp_path / "suppression-baseline.json"
    document: dict[str, object] = {
        "schema_version": 1,
        "_comment": "Retain reviewed ceilings and metadata",
        "codes": {"sarj-noqa:SARJ052": 1, "sarj-noqa:SARJ096": 2, "noqa:F401": 1},
        "packages_scanned": ["backend"],
        "packages": {"backend": 4},
        "files": {
            "per_file_ceiling": 10,
            "exceptions": {},
            "selectors": {
                "backend/retired.py": {"sarj-noqa:SARJ052": 1},
                "backend/mixed.py": {"sarj-noqa:SARJ052": 1, "noqa:F401": 1},
            },
        },
    }
    source = bom + json.dumps(document, indent=2).replace("\n", newline) + (newline if trailing else "")
    target.write_text(source, encoding="utf-8", newline="")

    rewrites = retired_suppressions.plan((target,))

    expected_document = {
        **document,
        "codes": {"sarj-noqa:SARJ096": 2, "noqa:F401": 1},
        "files": {
            "per_file_ceiling": 10,
            "exceptions": {},
            "selectors": {"backend/mixed.py": {"noqa:F401": 1}},
        },
    }
    expected = bom + json.dumps(expected_document, indent=2).replace("\n", newline) + (newline if trailing else "")
    assert rewrites == (retired_suppressions.Rewrite(target, expected),)
    target.write_text(expected, encoding="utf-8", newline="")
    assert retired_suppressions.plan((target,)) == ()


@pytest.mark.parametrize(
    "source",
    [
        '{"schema_version": 2, "codes": {"sarj-noqa:SARJ052": 1}}',
        '{"schema_version": true, "codes": {"sarj-noqa:SARJ052": 1}}',
        '{"codes": {"sarj-noqa:SARJ052": 1}}',
        '{"schema_version": 1, "codes": {"sarj-noqa:SARJ052": true}}',
        '{"schema_version": 1, "codes": {"sarj-noqa:SARJ052": -1}}',
        '{"schema_version": 1, "codes": {"sarj-noqa:SARJ052": "1"}}',
        '{"schema_version": 1, "codes": {"sarj-noqa:SARJ052": 1, "noqa:F401": []}}',
        '{"schema_version": 1, "codes": {"sarj-noqa:SARJ052": 1, "sarj-noqa:SARJ052": 2}}',
        '{"schema_version": 1, "codes": {}, "codes": {"sarj-noqa:SARJ052": 1}}',
        '{"schema_version": 1, "codes": {"noqa:SARJ052": 1, "sarj-noqa:SARJ052-extra": 1}}',
        '{"schema_version": 1, "codes": {"sarj-noqa:SARJ208": 1}}',
        '{"schema_version": 1, "codes": ["sarj-noqa:SARJ052"]}',
        '{"schema_version": 1, "codes": {"sarj-noqa:SARJ052": 1}',
    ],
)
def test_preserves_unsupported_or_ambiguous_ratchet_baselines(tmp_path: Path, source: str) -> None:
    target = tmp_path / "suppression-baseline.json"
    target.write_text(source, encoding="utf-8")

    assert retired_suppressions.plan((target,)) == ()


def test_does_not_rewrite_a_ratchet_shaped_unrelated_json_file(tmp_path: Path) -> None:
    target = tmp_path / "fixture.json"
    target.write_text('{"schema_version": 1, "codes": {"sarj-noqa:SARJ052": 1}}', encoding="utf-8")

    assert retired_suppressions.plan((target,)) == ()


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            "// eslint-disable-next-line @sarj/prefer-string-literal-union\nconst value = 1;\n",
            "const value = 1;\n",
        ),
        (
            "/* eslint-disable unicorn/no-null, @sarj/prefer-string-literal-union -- migration */\n",
            "/* eslint-disable unicorn/no-null -- migration */\n",
        ),
        (
            "const value = 1; // eslint-disable-line @sarj/prefer-string-literal-union\r\n",
            "const value = 1;\r\n",
        ),
        (
            "// eslint-disable-next-line @sarj/require-interface-for-injected-service\n",
            "// eslint-disable-next-line @sarj/require-port-for-service\n",
        ),
        (
            "// eslint-disable-next-line @sarj/require-interface-for-injected-service, @sarj/require-port-for-service\n",
            "// eslint-disable-next-line @sarj/require-port-for-service\n",
        ),
        (
            "// eslint-enable @sarj/prefer-string-literal-union, unicorn/no-null\n",
            "// eslint-enable unicorn/no-null\n",
        ),
        (
            "// oxlint-disable-next-line @sarj/require-interface-for-injected-service, typescript/no-explicit-any\n",
            "// oxlint-disable-next-line @sarj/require-port-for-service, typescript/no-explicit-any\n",
        ),
        ("value = 1  # sarj-noqa: SARJ061, SARJ096\n", "value = 1  # sarj-noqa: SARJ096\n"),
        ("# sarj-noqa: SARJ061\nvalue = 1\n", "value = 1\n"),
    ],
)
def test_plans_unambiguous_retired_suppression_migrations(tmp_path: Path, source: str, expected: str) -> None:
    target = tmp_path / ("service.py" if "sarj-noqa" in source else "service.ts")
    target.write_text(source, encoding="utf-8", newline="")

    rewrites = retired_suppressions.plan((target,))

    assert rewrites == (retired_suppressions.Rewrite(target, expected),)


@pytest.mark.parametrize("comment", ["#", "//"])
def test_migrates_retired_iac_suppression_to_general_rule(tmp_path: Path, comment: str) -> None:
    target = tmp_path / "main.tf"
    source = f"groups = local.groups  {comment} sarj-noqa: SARJ208 -- reviewed access exception\n"
    target.write_text(source, encoding="utf-8")

    assert retired_suppressions.plan((target,)) == (
        retired_suppressions.Rewrite(
            target,
            f"groups = local.groups  {comment} sarj-noqa: SARJ204 -- reviewed access exception\n",
        ),
    )


@pytest.mark.parametrize(
    "source",
    [
        'const note = "eslint-disable-next-line @sarj/prefer-string-literal-union";\n',
        'export default { rules: { "@sarj/prefer-string-literal-union": "off" } };\n',
        "// The old @sarj/prefer-string-literal-union rule was retired.\n",
        "// eslint-disable\n",
        "// eslint-disable-next-line @sarj/prefer-string-literal-union ???\n",
    ],
)
def test_leaves_ambiguous_or_non_suppression_references_untouched(tmp_path: Path, source: str) -> None:
    target = tmp_path / "service.ts"
    target.write_text(source, encoding="utf-8")

    assert retired_suppressions.plan((target,)) == ()


@pytest.mark.parametrize(
    ("retired", "replacement"),
    [
        ("@sarj/zod-naming-convention", "@sarj/require-pascal-case-zod-schema-name"),
        ("@sarj/require-interface-for-injected-service", "@sarj/require-port-for-service"),
    ],
)
def test_migrates_exact_eslint_config_keys_from_the_retirement_ledger(
    tmp_path: Path, retired: str, replacement: str
) -> None:
    target = tmp_path / "eslint.config.js"
    source = (
        f"// {retired} remains prose\n"
        f"export const note = '{retired}';\n"
        f"export default [{{ rules: {{ '{retired}': 'error', "
        f"'{retired}-extra': 'off' }} }}];\n"
    )
    target.write_text(source, encoding="utf-8")

    assert retired_suppressions.plan((target,)) == (
        retired_suppressions.Rewrite(
            target,
            source.replace(f"'{retired}': 'error'", f"'{replacement}': 'error'"),
        ),
    )


@pytest.mark.parametrize("literal", ['"{"', '"}"', '"("', '")"', '"["', '"]"', '";"', '":"', "'{'", "`}`"])
def test_config_migration_ignores_delimiters_inside_literal_values(tmp_path: Path, literal: str) -> None:
    target = tmp_path / "oxlint.config.ts"
    source = f"export default [{{ name: {literal}, rules: {{ '@sarj/zod-naming-convention': 'error' }} }}];\n"
    expected = source.replace("'@sarj/zod-naming-convention':", "'@sarj/require-pascal-case-zod-schema-name':")
    target.write_text(source, encoding="utf-8")

    assert retired_suppressions.plan((target,)) == (retired_suppressions.Rewrite(target, expected),)
    target.write_text(expected, encoding="utf-8")
    assert retired_suppressions.plan((target,)) == ()


@pytest.mark.parametrize("name", ["eslint.config.mts", "oxlint.config.ts"])
def test_migrates_exact_key_in_exported_lint_config_call(tmp_path: Path, name: str) -> None:
    target = tmp_path / name
    source = "export default defineConfig({ rules: {\n  '@sarj/zod-naming-convention': 'error',\n} });\n"
    target.write_text(source, encoding="utf-8")

    expected = source.replace(
        "'@sarj/zod-naming-convention':",
        "'@sarj/require-pascal-case-zod-schema-name':",
    )
    assert retired_suppressions.plan((target,)) == (
        retired_suppressions.Rewrite(
            target,
            expected,
        ),
    )
    target.write_text(expected, encoding="utf-8")
    assert retired_suppressions.plan((target,)) == ()


@pytest.mark.parametrize(
    "source",
    [
        ("export default [{ settings: { rules: {\n  '@sarj/zod-naming-convention': 'error',\n} } }];\n"),
        ("const options = { rules: { '@sarj/zod-naming-convention': 'error' } };\nexport default [];\n"),
        ("export default [{ custom: [{ rules: {\n  '@sarj/zod-naming-convention': 'error',\n} }] }];\n"),
        ("const words = ['export', 'default', { rules: {\n  '@sarj/zod-naming-convention': 'error',\n} }];\n"),
    ],
)
def test_does_not_rewrite_rule_like_keys_outside_eslint_rules_maps(tmp_path: Path, source: str) -> None:
    target = tmp_path / "eslint.config.mjs"
    target.write_text(source, encoding="utf-8")

    assert retired_suppressions.plan((target,)) == ()


def test_does_not_create_a_duplicate_eslint_config_key_during_migration(tmp_path: Path) -> None:
    target = tmp_path / "eslint.config.mjs"
    source = (
        "export default [{ rules: {\n"
        "  '@sarj/zod-naming-convention': 'off',\n"
        "  '@sarj/require-pascal-case-zod-schema-name': 'error',\n"
        "} }];\n"
    )
    target.write_text(source, encoding="utf-8")

    assert retired_suppressions.plan((target,)) == ()


def test_does_not_rewrite_ambiguous_duplicate_retired_config_keys(tmp_path: Path) -> None:
    target = tmp_path / "eslint.config.mjs"
    source = (
        "export default [{ rules: { '@sarj/zod-naming-convention': 'off' } },\n"
        "  { rules: { '@sarj/zod-naming-convention': 'error' } }];\n"
    )
    target.write_text(source, encoding="utf-8")

    assert retired_suppressions.plan((target,)) == ()


def test_does_not_rewrite_property_like_text_in_comments_or_strings(tmp_path: Path) -> None:
    target = tmp_path / "eslint.config.mjs"
    source = (
        "// { '@sarj/zod-naming-convention': 'error' }\n"
        "const example = \"{ '@sarj/zod-naming-convention': 'error' }\";\n"
        "export default [];\n"
    )
    target.write_text(source, encoding="utf-8")

    assert retired_suppressions.plan((target,)) == ()


def test_honors_doctor_exclusions_and_fixture_sentinel(tmp_path: Path) -> None:
    (tmp_path / ".sarj-standards.toml").write_text(
        'schema = 3\nbundle = "5.6.2"\nprofile = "standard"\nrule_profile = "all"\n'
        '[capabilities]\ndisable = []\n[dest]\npython = "."\ntypescript = "."\n'
        '[hooks]\nmanager = "none"\n[doctor]\nexclude = ["excluded.ts"]\n',
        encoding="utf-8",
    )
    excluded = tmp_path / "excluded.ts"
    excluded.write_text("// eslint-disable @sarj/prefer-string-literal-union\n", encoding="utf-8")
    fixture = tmp_path / "fixture.ts"
    fixture.write_text(
        "// sarj-doctor-ignore-retired-rules -- compatibility fixture\n"
        "// eslint-disable @sarj/prefer-string-literal-union\n",
        encoding="utf-8",
    )

    assert retired_suppressions.plan(doctor.authored_files(tmp_path)) == ()


def test_template_fixture_is_not_rewritten_and_remains_a_blocker(tmp_path: Path) -> None:
    target = tmp_path / "fixture.ts"
    source = "const fixture = `\n// eslint-disable-next-line @sarj/prefer-string-literal-union\nconst value = 1;\n`;\n"
    target.write_text(source, encoding="utf-8")

    assert retired_suppressions.plan((target,)) == ()
    assert retired_suppressions.reference_counts(target, source) == {"@sarj/prefer-string-literal-union": 1}


@pytest.mark.parametrize(
    "source",
    [
        "// Example: // eslint-disable-next-line @sarj/prefer-string-literal-union\n",
        "/* Example: // eslint-disable-next-line @sarj/prefer-string-literal-union */\n",
        "// eslint-disable-next-line @sarj/prefer-string-literal-union ???\n",
    ],
)
def test_nested_or_malformed_directive_is_not_rewritten_and_remains_blocking(tmp_path: Path, source: str) -> None:
    target = tmp_path / "fixture.ts"
    target.write_text(source, encoding="utf-8")

    assert retired_suppressions.plan((target,)) == ()
    assert retired_suppressions.reference_counts(target, source) == {"@sarj/prefer-string-literal-union": 1}


def test_retired_name_in_directive_reason_is_not_a_reference(tmp_path: Path) -> None:
    target = tmp_path / "service.ts"
    source = "// eslint-disable-next-line unicorn/no-null -- migrated from @sarj/prefer-string-literal-union\n"

    assert retired_suppressions.reference_counts(target, source) == {}


def test_migrates_retired_ids_in_mixed_core_plugin_and_scoped_eslint_directive(
    tmp_path: Path,
) -> None:
    target = tmp_path / "service.ts"
    source = (
        "// eslint-disable-next-line no-console, react/jsx-uses-react, "
        "@typescript-eslint/no-explicit-any, @sarj/prefer-string-literal-union, "
        "@sarj/require-interface-for-injected-service -- compatibility bridge\n"
    )
    target.write_text(source, encoding="utf-8")

    assert retired_suppressions.plan((target,)) == (
        retired_suppressions.Rewrite(
            target,
            "// eslint-disable-next-line no-console, react/jsx-uses-react, "
            "@typescript-eslint/no-explicit-any, @sarj/require-port-for-service "
            "-- compatibility bridge\n",
        ),
    )
    assert retired_suppressions.reference_counts(target, source) == {
        "@sarj/prefer-string-literal-union": 1,
        "@sarj/require-interface-for-injected-service": 1,
    }


@pytest.mark.parametrize(
    "malformed_id",
    [
        "@scope",
        "/no-console",
        "react/",
        "react//jsx-uses-react",
        "react/jsx.uses.react",
        "-no-console",
    ],
)
def test_malformed_eslint_id_keeps_mixed_directive_ambiguous_and_blocking(tmp_path: Path, malformed_id: str) -> None:
    target = tmp_path / "service.ts"
    source = (
        "// eslint-disable-next-line "
        f"no-console, {malformed_id}, @sarj/prefer-string-literal-union "
        "-- compatibility bridge\n"
    )
    target.write_text(source, encoding="utf-8")

    assert retired_suppressions.plan((target,)) == ()
    assert retired_suppressions.reference_counts(target, source) == {"@sarj/prefer-string-literal-union": 1}


def test_migrates_python_directive_with_reason_suffix(tmp_path: Path) -> None:
    target = tmp_path / "service.pyi"
    source = "value: int  # sarj-noqa: SARJ061, SARJ096 -- compatibility bridge\r\n"
    target.write_text(source, encoding="utf-8", newline="")

    assert retired_suppressions.plan((target,)) == (
        retired_suppressions.Rewrite(
            target,
            "value: int  # sarj-noqa: SARJ096 -- compatibility bridge\r\n",
        ),
    )


@pytest.mark.parametrize("separator", ["–", "—"])
def test_migrates_python_directive_with_unicode_reason_separator(tmp_path: Path, separator: str) -> None:
    target = tmp_path / "service.py"
    source = f"value = 1  # sarj-noqa: SARJ061, SARJ096 {separator} compatibility bridge\n"
    target.write_text(source, encoding="utf-8")

    assert retired_suppressions.plan((target,)) == (
        retired_suppressions.Rewrite(
            target,
            f"value = 1  # sarj-noqa: SARJ096 {separator} compatibility bridge\n",
        ),
    )


def test_jsx_wrapped_directive_is_not_deleted_into_an_empty_expression(tmp_path: Path) -> None:
    target = tmp_path / "component.tsx"
    source = "<Panel>{/* eslint-disable @sarj/prefer-string-literal-union */}</Panel>\n"
    target.write_text(source, encoding="utf-8")

    assert retired_suppressions.plan((target,)) == ()
    assert retired_suppressions.reference_counts(target, source) == {"@sarj/prefer-string-literal-union": 1}


def test_a_jsx_wrapped_directive_alone_on_its_line_is_deleted_with_its_braces(tmp_path: Path) -> None:
    target = tmp_path / "component.tsx"
    source = "<Panel>\n  {/* eslint-disable-next-line @sarj/prefer-string-literal-union */}\n  <Body />\n</Panel>\n"
    target.write_text(source, encoding="utf-8")

    assert retired_suppressions.plan((target,)) == (
        retired_suppressions.Rewrite(target, "<Panel>\n  <Body />\n</Panel>\n"),
    )


@pytest.mark.parametrize("name", ["eslint-suppressions.json", "oxlint-suppressions.json"])
def test_migrates_valid_bulk_suppressions_without_adding_budgets(tmp_path: Path, name: str) -> None:
    target = tmp_path / name
    target.write_text(
        "{\n"
        '  "src/app.ts": {\n'
        '    "@sarj/jsdoc-restates-signature": {"count": 5},\n'
        '    "@sarj/no-restated-jsdoc": {"count": 2},\n'
        '    "@sarj/no-unsafe-cast": {"count": 7},\n'
        '    "unicorn/no-null": {"count": 1}\n'
        "  }\n"
        "}\n",
        encoding="utf-8",
    )

    rewrites = retired_suppressions.plan((target,))

    assert len(rewrites) == 1
    assert rewrites[0].contents == (
        "{\n"
        '  "src/app.ts": {\n'
        '    "@sarj/no-restated-jsdoc": {\n'
        '      "count": 5\n'
        "    },\n"
        '    "unicorn/no-null": {\n'
        '      "count": 1\n'
        "    }\n"
        "  }\n"
        "}\n"
    )


def test_migrates_bom_crlf_eslint_bulk_suppressions_without_normalizing_file_style(
    tmp_path: Path,
) -> None:
    target = tmp_path / "eslint-suppressions.json"
    target.write_text(
        '\ufeff{\r\n  "src/app.ts": {\r\n    "@sarj/jsdoc-restates-signature": {"count": 2}\r\n  }\r\n}\r\n',
        encoding="utf-8",
        newline="",
    )

    rewrites = retired_suppressions.plan((target,))

    assert len(rewrites) == 1
    assert rewrites[0].contents.startswith("\ufeff{\r\n")
    assert rewrites[0].contents.endswith("\r\n")
    assert "@sarj/no-restated-jsdoc" in rewrites[0].contents


def test_duplicate_bulk_suppression_keys_are_not_lossily_migrated(tmp_path: Path) -> None:
    target = tmp_path / "eslint-suppressions.json"
    source = (
        '{"src/app.ts":{"@sarj/jsdoc-restates-signature":{"count":1},"@sarj/jsdoc-restates-signature":{"count":2}}}\n'
    )
    target.write_text(source, encoding="utf-8")

    assert retired_suppressions.plan((target,)) == ()
    assert retired_suppressions.reference_counts(target, source) == {"@sarj/jsdoc-restates-signature": 2}


@pytest.mark.parametrize(
    "source",
    [
        "[]\n",
        '{"src/app.ts":{"@sarj/no-unsafe-cast":{"count":true}}}\n',
        '{"src/app.ts":{"@sarj/no-unsafe-cast":{"count":1,"note":"keep"}}}\n',
        "{ invalid json\n",
    ],
)
def test_leaves_unknown_eslint_bulk_suppression_shapes_blocking(tmp_path: Path, source: str) -> None:
    target = tmp_path / "eslint-suppressions.json"
    target.write_text(source, encoding="utf-8")

    assert retired_suppressions.plan((target,)) == ()


@pytest.mark.parametrize(
    ("name", "source"),
    [
        ("app.py", "def café() -> int:\n    return 1\n"),
        ("app.pyi", "def value() -> int: ...\n"),
        ("app.ts", "export const café = 'ordinary source';\n"),
        ("main.tf", 'locals { value = "ordinary source" }\n'),
    ],
    ids=("python", "stub", "typescript", "terraform"),
)
def test_skips_comment_parsing_without_retirement_candidates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str, source: str
) -> None:
    target = tmp_path / name
    target.write_text(source, encoding="utf-8")

    def unexpected_comments(_path: Path, _text: str) -> None:
        pytest.fail("source without retirement candidates must not be tokenized")

    monkeypatch.setattr(  # sarj-noqa: SARJ445 — intercept the actual lexer boundary to prove public APIs skip parsing, without adding a production injection API.
        retired_suppressions, "_comment_spans", unexpected_comments
    )

    assert retired_suppressions.plan((target,)) == ()
    assert retired_suppressions.reference_counts(target, source) == {}


@pytest.mark.parametrize(
    ("key", "expected_key"),
    [
        ("@sarj/zod-naming-convention", "@sarj/require-pascal-case-zod-schema-name"),
        (r"@sarj/\u007aod-naming-convention", r"@sarj/\u007aod-naming-convention"),
    ],
    ids=("retired-key", "escaped-key"),
)
def test_eslint_config_without_directives_keeps_existing_key_migration(
    tmp_path: Path, key: str, expected_key: str
) -> None:
    target = tmp_path / "eslint.config.mjs"
    source = f"export default [{{ rules: {{ '{key}': 'error' }} }}];\n"
    target.write_text(source, encoding="utf-8")

    expected = () if key == expected_key else (retired_suppressions.Rewrite(target, source.replace(key, expected_key)),)
    assert retired_suppressions.plan((target,)) == expected


def test_shell_prose_retirement_preserves_live_directives_and_literal_text(tmp_path: Path) -> None:
    path = tmp_path / "service.BASH"
    literal = (
        "printf '%s\\n' '# sarj-noqa: SARJ317 -- String data.'\r\n"
        "cat <<'HELP'\r\n"
        "# sarj-noqa: SARJ317 -- Heredoc data.\r\n"
        "HELP\r\n"
    )
    source = (
        "# SARJ-noqa: sarj317 -- Remove this old exception.\r\n"
        "echo café # sarj-noqa: SARJ317, SARJ304 -- Keep the current exception.\r\n" + literal
    )
    path.write_text(source, encoding="utf-8", newline="")

    findings = list(doctor.check_retired_rules(tmp_path, (path,)))
    assert [finding.where for finding in findings] == ["service.BASH: SARJ317 x2"]
    expected = "echo café # sarj-noqa: SARJ304 -- Keep the current exception.\r\n" + literal
    assert retired_suppressions.plan((path,)) == (retired_suppressions.Rewrite(path, expected),)
    assert doctor.retired_rule_counts(path, expected) == {}
