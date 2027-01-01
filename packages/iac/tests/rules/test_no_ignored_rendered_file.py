from pathlib import Path

import pytest

from sarj_iac_lint.rules.no_ignored_rendered_file import NoIgnoredRenderedFile


def _instance(body: str, ignored: str) -> str:
    return (
        f'resource "google_compute_instance" "vm" {{\n{body}  lifecycle {{\n    ignore_changes = {ignored}\n  }}\n}}\n'
    )


def _lines(source: str, path: str = "main.tf") -> list[int]:
    return [finding.line for finding in NoIgnoredRenderedFile().check(Path(path), source)]


@pytest.mark.parametrize(
    ("kind", "attribute", "ignored", "expected"),
    [
        ("google_secret_manager_secret_version", "secret_data", "[secret_data]", 0),
        ("google_secret_manager_regional_secret_version", "secret_data", "all", 0),
        ("google_secret_manager_secret_version", "secret", "[secret]", 1),
        ("example_secret", "secret_data", "[secret_data]", 1),
    ],
)
def test_accepts_a_secret_that_was_seeded_from_a_file(kind: str, attribute: str, ignored: str, expected: int) -> None:
    source = (
        f'resource "{kind}" "token" {{\n  {attribute} = file(var.token_file)\n'
        f"  lifecycle {{\n    ignore_changes = {ignored}\n  }}\n}}\n"
    )

    assert len(NoIgnoredRenderedFile().check(Path("main.tf"), source)) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("trimspace(file(local.token_path))", 0),
        ('file("${path.module}/app.json")', 1),
        ('file("${path.root}/app.json")', 1),
        ("templatefile(var.template, {})", 1),
    ],
)
def test_reports_a_secret_rendered_from_the_repository(value: str, expected: int) -> None:
    source = (
        f'resource "google_secret_manager_secret_version" "app" {{\n  secret_data = {value}\n'
        "  lifecycle {\n    ignore_changes = [secret_data]\n  }\n}\n"
    )

    assert len(NoIgnoredRenderedFile().check(Path("main.tf"), source)) == expected


def test_reads_a_resource_without_labels() -> None:
    source = 'resource {\n  secret_data = file("x")\n  lifecycle {\n    ignore_changes = all\n  }\n}\n'

    assert _lines(source) == [4]


def test_reports_ignored_rendered_file(subtests: pytest.Subtests) -> None:
    for case, body, ignored in [
        (
            "startup-script-attribute",
            '  metadata_startup_script = templatefile("${path.module}/start.sh", {})\n',
            "[metadata_startup_script]",
        ),
        (
            "metadata-key",
            '  metadata = {\n    startup-script = file("${path.module}/start.sh")\n    ssh-keys = var.keys\n  }\n',
            '[metadata["startup-script"]]',
        ),
        (
            "wrapped-render",
            '  custom_data = base64encode(templatefile("${path.module}/init.yaml", {}))\n',
            "[custom_data, tags]",
        ),
        ("local", "  metadata_startup_script = local.script\n", "[metadata_startup_script]"),
        ("ignore-all", '  metadata_startup_script = file("start.sh")\n', "all"),
        (
            "nested-block",
            '  boot_disk {\n    initialize_params {\n      image = file("image.txt")\n    }\n  }\n',
            "[boot_disk[0].initialize_params[0].image]",
        ),
    ]:
        with subtests.test(case):
            locals_block = 'locals {\n  script = templatefile("start.sh", {})\n}\n'
            assert _lines(locals_block + _instance(body, ignored)) == [6 + body.count("\n")]


def test_accepts_other_ignores(subtests: pytest.Subtests) -> None:
    for case, body, ignored in [
        ("variable", "  metadata_startup_script = var.script\n", "[metadata_startup_script]"),
        (
            "other-key",
            '  metadata = {\n    startup-script = file("start.sh")\n    ssh-keys = var.keys\n  }\n',
            '[metadata["ssh-keys"]]',
        ),
        ("other-attribute", '  metadata_startup_script = file("start.sh")\n', "[labels]"),
        ("ignore-all-without-render", "  labels = var.labels\n", "all"),
    ]:
        with subtests.test(case):
            assert _lines(_instance(body, ignored)) == []


@pytest.mark.parametrize(
    ("key", "expected_count"),
    [
        pytest.param("startup-script", 1, id="rendered-key"),
        pytest.param("cloud-init", 1, id="wrapped-templatefile-key"),
        pytest.param("ssh-keys", 0, id="unrelated-key"),
    ],
)
def test_projects_ignored_map_key_through_local_alias(key: str, expected_count: int) -> None:
    locals_block = (
        "locals {\n"
        '  script = file("start.sh")\n'
        "  base_metadata = {\n"
        "    startup-script = upper(local.script),\n"
        '    cloud-init = base64encode(templatefile("init.yaml", {})),\n'
        "    ssh-keys = var.keys,\n"
        "  }\n"
        "  metadata = (local.base_metadata)\n"
        "}\n"
    )
    source = locals_block + _instance("  metadata = local.metadata\n", f'[metadata["{key}"]]')
    assert len(_lines(source)) == expected_count


@pytest.mark.parametrize("tail", [".stable", '["stable"]'])
def test_does_not_report_sibling_of_nested_ignored_key(tail: str) -> None:
    locals_block = 'locals {\n  config = { app = { rendered = file("start.sh"), stable = "fixed" } }\n}\n'
    source = locals_block + _instance("  metadata = local.config\n", f'[metadata["app"]{tail}]')
    assert _lines(source) == []


def test_does_not_project_a_path_with_an_escaped_nonterminal_selector() -> None:
    locals_block = (
        "locals {\n"
        r'  config = { "\"" = { stable = "fixed" }, stable = file("start.sh") }'
        "\n}\n"
    )
    source = locals_block + _instance("  metadata = local.config\n", r'[metadata["\""]["stable"]]')
    assert _lines(source) == []


def test_does_not_assume_a_position_for_a_keyed_nested_block() -> None:
    source = (
        'locals {\n  rendered_metadata = { script = file("start.sh") }\n}\n'
        'resource "example_keyed_resource" "vm" {\n'
        '  config "rendered" {\n    metadata = local.rendered_metadata\n  }\n'
        '  config "stable" {\n    metadata = { script = "fixed" }\n  }\n'
        '  lifecycle {\n    ignore_changes = [config["stable"].metadata["script"]]\n  }\n'
        "}\n"
    )
    assert _lines(source) == []


@pytest.mark.parametrize(
    "selected",
    [
        "upper(local.config.stable)",
        'upper(local.config["stable"])',
        'upper((local.config)["stable"])',
        'lookup(local.config, "stable", "fixed")',
    ],
)
def test_does_not_report_an_unrelated_member_of_referenced_local(selected: str) -> None:
    locals_block = (
        "locals {\n"
        '  config = { rendered = file("start.sh"), stable = "fixed" }\n'
        f"  projected = {{ selected = {selected} }}\n"
        "}\n"
    )
    source = locals_block + _instance("  metadata = local.projected\n", '[metadata["selected"]]')
    assert _lines(source) == []


def test_does_not_parse_compound_ternary_starting_with_object_literal() -> None:
    locals_block = (
        "locals {\n"
        '  m = { script = file("start.sh"), check = 1 } == var.expected ? { a = "fixed" } : { script = "fixed" }\n'
        "}\n"
    )
    source = locals_block + _instance("  metadata = local.m\n", '[metadata["script"]]')
    assert _lines(source) == []


@pytest.mark.parametrize(
    ("object_key", "selector"),
    [
        pytest.param('"${var.k}"', r'"\u0022$${var.k}\u0022"', id="interpolated-key"),
        pytest.param('""', r'"\u0022\u0022"', id="empty-key"),
    ],
)
def test_does_not_match_raw_quoted_keys_via_unicode_escape(object_key: str, selector: str) -> None:
    locals_block = f'locals {{\n  m = {{ {object_key} = file("start.sh") }}\n}}\n'
    source = locals_block + _instance("  metadata = local.m\n", f"[metadata[{selector}]]")
    assert _lines(source) == []


def test_does_not_split_multi_token_keys_in_multiline_local_objects(subtests: pytest.Subtests) -> None:
    for case, key_expression, ignored_key in [
        ("multi-digit-integer", "10", "0"),
        ("conditional-key", 'true ? "rendered" : "stable"', "stable"),
        ("unary-minus", "-1", "1"),
        ("unary-not", "!false", "false"),
        ("binary-addition", "1 + 2", "2"),
    ]:
        with subtests.test(case):
            locals_block = f'locals {{\n  m = {{\n    a = "fixed"\n    {key_expression} = file("start.sh")\n  }}\n}}\n'
            source = locals_block + _instance("  metadata = local.m\n", f'[metadata["{ignored_key}"]]')
            assert _lines(source) == []


def test_does_not_split_on_non_structural_newlines(subtests: pytest.Subtests) -> None:
    cases = (
        (
            "object-comment-ternary",
            '  m = { script = file("start.sh") } /*\n  */ == var.expected ? { script = "fixed" } : { script = "fixed" }\n',
        ),
        (
            "alias-comment-ternary",
            (
                '  a = { script = file("start.sh") }\n'
                '  m = local.a /*\n  */ == var.expected ? { script = "fixed" } : { script = "fixed" }\n'
            ),
        ),
        (
            "parenthesized-alias-comment-ternary",
            (
                '  a = { script = file("start.sh") }\n'
                '  m = (local.a) /*\n  */ == var.expected ? { script = "fixed" } : { script = "fixed" }\n'
            ),
        ),
        (
            "object-comment-index",
            '  m = { script = file("start.sh"), other = { script = "fixed" } } /*\n  */ ["other"]\n',
        ),
        (
            "object-comment-attr",
            '  m = { script = file("start.sh"), other = { script = "fixed" } } /*\n  */ .other\n',
        ),
        (
            "object-item-comment-quoted-ternary",
            '  m = {\n    a = var.flag ? /*\n    */ "script" : file("start.sh")\n  }\n',
        ),
        (
            "object-item-comment-bare-ternary",
            '  m = {\n    a = var.flag ? /*\n    */ script : file("start.sh")\n  }\n',
        ),
        (
            "multiline-string-interpolation",
            '  m = {\n    a = "${\n      "x"\n    }" == "x" ? "script" : file("start.sh")\n  }\n',
        ),
    )
    for case, local_body in cases:
        with subtests.test(case):
            source = f"locals {{\n{local_body}}}\n" + _instance("  metadata = local.m\n", '[metadata["script"]]')
            assert _lines(source) == []


def test_skips_override_and_non_native_files() -> None:
    source = _instance('  metadata_startup_script = file("start.sh")\n', "[metadata_startup_script]")
    assert _lines(source, "vm_override.tf") == []
    assert _lines(source, "main.tf.json") == []
