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
    ("body", "ignored"),
    [
        pytest.param(
            '  metadata_startup_script = templatefile("${path.module}/start.sh", {})\n',
            "[metadata_startup_script]",
            id="startup-script-attribute",
        ),
        pytest.param(
            '  metadata = {\n    startup-script = file("${path.module}/start.sh")\n    ssh-keys = var.keys\n  }\n',
            '[metadata["startup-script"]]',
            id="metadata-key",
        ),
        pytest.param(
            '  custom_data = base64encode(templatefile("${path.module}/init.yaml", {}))\n',
            "[custom_data, tags]",
            id="wrapped-render",
        ),
        pytest.param("  metadata_startup_script = local.script\n", "[metadata_startup_script]", id="local"),
        pytest.param('  metadata_startup_script = file("start.sh")\n', "all", id="ignore-all"),
        pytest.param(
            '  boot_disk {\n    initialize_params {\n      image = file("image.txt")\n    }\n  }\n',
            "[boot_disk[0].initialize_params[0].image]",
            id="nested-block",
        ),
    ],
)
def test_reports_ignored_rendered_file(body: str, ignored: str) -> None:
    locals_block = 'locals {\n  script = templatefile("start.sh", {})\n}\n'
    assert _lines(locals_block + _instance(body, ignored)) == [6 + body.count("\n")]


@pytest.mark.parametrize(
    ("body", "ignored"),
    [
        pytest.param("  metadata_startup_script = var.script\n", "[metadata_startup_script]", id="variable"),
        pytest.param(
            '  metadata = {\n    startup-script = file("start.sh")\n    ssh-keys = var.keys\n  }\n',
            '[metadata["ssh-keys"]]',
            id="other-key",
        ),
        pytest.param('  metadata_startup_script = file("start.sh")\n', "[labels]", id="other-attribute"),
        pytest.param("  labels = var.labels\n", "all", id="ignore-all-without-render"),
    ],
)
def test_accepts_other_ignores(body: str, ignored: str) -> None:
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


@pytest.mark.parametrize(
    ("key_expression", "ignored_key"),
    [
        pytest.param("10", "0", id="multi-digit-integer"),
        pytest.param('true ? "rendered" : "stable"', "stable", id="conditional-key"),
        pytest.param("-1", "1", id="unary-minus"),
        pytest.param("!false", "false", id="unary-not"),
        pytest.param("1 + 2", "2", id="binary-addition"),
    ],
)
def test_does_not_split_multi_token_keys_in_multiline_local_objects(key_expression: str, ignored_key: str) -> None:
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
