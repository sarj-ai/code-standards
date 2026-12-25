from __future__ import annotations

import json
from pathlib import Path

import pytest

from sarj_iac_lint.declaration_fixes import KeepReason, consolidate_declarations, plan_consolidation


def _sources() -> dict[Path, str]:
    return {
        Path(
            "main.tf"
        ): 'variable "region" { type = string }\nresource "terraform_data" "this" { input = var.region }\noutput "value" { value = terraform_data.this.output }\n',
        Path("variables.tf"): 'variable "project" { type = string }\n',
        Path("outputs.tf"): 'output "project" { value = var.project }\n',
    }


@pytest.mark.parametrize("ending", ["\n", "\r\n"])
def test_moves_only_interfaces_within_one_module_and_converges(ending: str) -> None:
    sources = {path: source.replace("\n", ending) for path, source in _sources().items()}
    fixed = consolidate_declarations(sources, selected=tuple(sources))

    assert fixed[Path("main.tf")] == f'resource "terraform_data" "this" {{ input = var.region }}{ending}'
    assert fixed[Path("variables.tf")].endswith(f'variable "region" {{ type = string }}{ending}')
    assert fixed[Path("outputs.tf")].endswith(f'output "value" {{ value = terraform_data.this.output }}{ending}')
    assert consolidate_declarations(sources | fixed, selected=tuple(sources)) == {}


@pytest.mark.parametrize("target", ["variables.tf", "outputs.tf"])
def test_missing_or_unselected_destination_is_never_created_or_written(target: str) -> None:
    sources = _sources()
    selected = tuple(path for path in sources if path.name != target)
    changes = consolidate_declarations(sources, selected=selected)
    assert Path(target) not in changes
    sources.pop(Path(target))
    assert Path(target) not in consolidate_declarations(sources, selected=tuple(sources))


_REGION = 'variable "region" { type = string }\n'
_ZONE = 'variable "zone" { type = string }\n'
_VALUE = 'output "value" { value = var.region }\n'
_THIS = 'resource "terraform_data" "this" {}\n'
_PROJECT = 'variable "project" { type = string }\n'


@pytest.mark.parametrize(
    ("source", "left"),
    [
        pytest.param(f"# This\n{_THIS}\n{_REGION}", f"# This\n{_THIS}", id="on-another-block"),
        pytest.param(f"# About the file\n\n{_THIS}\n{_REGION}", f"# About the file\n\n{_THIS}", id="on-the-file"),
        pytest.param(f"{_THIS}\n{_REGION}\n# This\nlocals {{}}\n", f"{_THIS}\n# This\nlocals {{}}\n", id="on-the-next"),
    ],
)
def test_a_comment_about_something_else_does_not_hold_a_declaration(source: str, left: str) -> None:
    sources = {Path("main.tf"): source, Path("variables.tf"): _PROJECT}
    fixed = consolidate_declarations(sources, selected=tuple(sources))
    assert fixed == {Path("main.tf"): left, Path("variables.tf"): f"{_PROJECT}\n{_REGION}"}
    assert consolidate_declarations(sources | fixed, selected=tuple(sources)) == {}


def test_a_comment_inside_a_declaration_moves_with_it() -> None:
    region = 'variable "region" {\n  # Inside\n  type = string # beside\n}\n'
    sources = {Path("main.tf"): f"{_THIS}\n{region}", Path("variables.tf"): _PROJECT}
    fixed = consolidate_declarations(sources, selected=tuple(sources))
    assert fixed == {Path("main.tf"): _THIS, Path("variables.tf"): f"{_PROJECT}\n{region}"}


def test_a_declaration_with_a_comment_beside_it_stays(subtests: pytest.Subtests) -> None:
    for case, source in [
        ("directly-above", f"{_THIS}\n# Rationale\n{_REGION}"),
        ("each-with-its-own", f"# The region\n{_REGION}\n# The zone\n{_ZONE}"),
        ("group", f"{_THIS}\n# About both\n{_REGION}\n{_ZONE}"),
        ("with-the-next-resource", f"# Status page\n{_REGION}\n{_THIS}"),
        ("licence", f"# SPDX-License-Identifier: MIT\n{_REGION}"),
        ("heading", f"{_THIS}\n# Inputs\n\n{_REGION}"),
        ("block-comment", f"{_THIS}\n/* a\n\nb */\n{_REGION}"),
        ("directly-below", f"{_THIS}\n{_REGION}# About the region\n\nlocals {{}}\n"),
        ("at-the-end", f"{_THIS}\n{_REGION}# About the region\n"),
        ("after-the-brace", f'{_THIS}\nvariable "region" {{ type = string }} # beside\n'),
        ("suppressed", f'{_THIS}\nvariable "region" {{ # sarj-noqa: SARJ224 -- kept here\n}}\n'),
    ]:
        with subtests.test(case):
            sources = {Path("main.tf"): source, Path("variables.tf"): _PROJECT, Path("outputs.tf"): ""}
            assert consolidate_declarations(sources, selected=tuple(sources)) == {}


def test_a_file_with_headings_neither_gives_nor_takes_while_it_holds_misplaced_blocks() -> None:
    sources = {
        Path("main.tf"): f"{_THIS}\n{_REGION}",
        Path("variables.tf"): f'output "o" {{}}\n\n# Network\n\n{_PROJECT}',
        Path("outputs.tf"): "",
    }
    assert consolidate_declarations(sources, selected=tuple(sources)) == {}


def test_a_crlf_comment_on_the_last_line_without_a_newline_is_the_same_comment() -> None:
    target = 'variable "p" { type = string } # last'
    sources = {
        Path("main.tf"): f"{_THIS}\n{_REGION}".replace("\n", "\r\n"),
        Path("variables.tf"): f"{_PROJECT}\n{target}".replace("\n", "\r\n"),
    }
    fixed = consolidate_declarations(sources, selected=tuple(sources))
    assert fixed[Path("variables.tf")].endswith(f"{target}\r\n\r\n{_REGION[:-1]}\r\n")


def test_a_target_with_sections_takes_no_declaration(subtests: pytest.Subtests) -> None:
    for case, target, accepts in [
        ("file-comment", f"# All inputs of this module\n\n{_PROJECT}", True),
        ("comment-on-an-earlier-block", f"# The zone\n{_ZONE}\n{_PROJECT}", True),
        ("comment-on-the-last-block", f"{_PROJECT}\n# Deprecated\n{_ZONE}", False),
        (
            "line-drawing",
            f"{_PROJECT}\n# \u2500\u2500 Network \u2500\u2500\n{_ZONE}\n{_PROJECT.replace('project', 'last')}",
            False,
        ),
        ("comment-on-the-last-group", f"# Deprecated: both\n{_ZONE}{_PROJECT}", False),
        ("heading", f"{_PROJECT}\n# Network\n\n{_ZONE}", False),
        ("banner", f"{_PROJECT}\n# --- Network ---\n{_ZONE}", False),
        ("last-comment", f"{_PROJECT}\n# The end\n", False),
        ("only-a-comment", "# This module has no inputs\n", False),
        ("generated", f"# Code generated by tool. DO NOT EDIT.\n{_PROJECT}", False),
    ]:
        with subtests.test(case):
            sources = {Path("main.tf"): f"{_THIS}\n{_REGION}", Path("variables.tf"): target}
            fixed = consolidate_declarations(sources, selected=tuple(sources))
            assert fixed == ({Path("main.tf"): _THIS, Path("variables.tf"): f"{target}\n{_REGION}"} if accepts else {})


def test_no_double_blank_line_is_left_where_declarations_stood() -> None:
    sources = {
        Path("main.tf"): f"{_REGION}\n{_THIS}\n{_ZONE}\n{_VALUE}\nlocals {{}}\n",
        Path("variables.tf"): _PROJECT,
        Path("outputs.tf"): "",
    }
    assert consolidate_declarations(sources, selected=tuple(sources))[Path("main.tf")] == f"{_THIS}\nlocals {{}}\n"


@pytest.mark.parametrize("override", ["override.tf", "custom_override.tf", "custom_override.tf.json"])
def test_override_semantics_are_not_reordered(override: str) -> None:
    sources = _sources() | {Path(override): "{}" if override.endswith("json") else ""}
    assert consolidate_declarations(sources, selected=tuple(sources)) == {}


def test_duplicate_native_json_interfaces_prevent_movement() -> None:
    sources = _sources() | {Path("extra.tf.json"): json.dumps({"variable": {"region": {"type": "string"}}})}
    assert consolidate_declarations(sources, selected=tuple(sources)) == {}


def test_source_observation_functions_prevent_movement(subtests: pytest.Subtests) -> None:
    for value in [
        'file("main.tf")',
        '"${file("main.tf")}"',
        'filesha1("variables.tf")',
        'filesha256("variables.tf")',
        'templatefile("main.tf", {})',
        'provider::opaque::read("variables.tf")',
        'file("${path.module}/${var.name}")',
        'file("${path.module}/${var.name}.json")',
        'file("${path.module}/extra.tf.json")',
        'file(var.private ? "notes.md" : "main.tf")',
        'file("main\\u002etf")',
        'file("main.%{ if true }tf%{ endif }")',
        '[for name in fileset(path.module, "*") : filesha256("${path.module}/${name}")]',
        'templatefile("${path.module}/absent.tftpl", {})',
        'file("main.tf/.")',
        'file("main.tf/x/..")',
        'file("MAIN.TF")',
        'file("a.txt" == "" ? "a.txt" : "main.tf")',
        'file("${path.module}/lists/../${var.name}")',
        'file("${path.module}/lists/${var.group}/../../${var.name}")',
        'file("${path.root}/${var.group}/${var.name}")',
        'templatefile("${path.module}/lists/${var.name}", {})',
        '[for name in ["app.py", "../main.tf"] : filemd5("${path.module}/lists/${name}")]',
        '[for name in fileset("${path.module}/lists", "../*.tf") : filemd5("${path.module}/lists/${name}")]',
        'file("${path.module}/lists/${var.own ? "../main.tf" : "a.txt"}")',
        '{ up = "../main.tf", text = file("${path.module}/lists/${local.nested}") }',
    ]:
        with subtests.test(value=value):
            sources = _sources() | {Path("locals.tf"): f"locals {{ observed = {value} }}\n"}
            assert consolidate_declarations(sources, selected=tuple(sources)) == {}


@pytest.mark.parametrize("value", ['"file(main.tf)"', '"provider::opaque::read(path)"'])
def test_string_data_that_mentions_a_file_function_does_not_block_a_fix(value: str) -> None:
    sources = _sources() | {Path("locals.tf"): f"locals {{ text = {value} }}\n"}
    assert consolidate_declarations(sources, selected=tuple(sources))


@pytest.mark.parametrize(
    "value",
    [
        'jsondecode(file("${path.module}/envs.json"))',
        'file("${path.root}/public/${var.name}.tfvars.json")',
        'file("${path.module}/${var.name}.yaml")',
        'file("${path.module}/image-tag")',
        'filesha256("${path.module}/charts/server-1.9.0.tgz")',
        '[for name in fileset("lists", "*") : file("${path.module}/../lists/${name}")]',
    ],
)
def test_reading_another_kind_of_file_does_not_block_a_fix(value: str) -> None:
    sources = _sources() | {Path("locals.tf"): f"locals {{ observed = {value} }}\n"}
    assert consolidate_declarations(sources, selected=tuple(sources))


@pytest.mark.parametrize(
    ("folder", "moves"),
    [
        ("${path.root}/../deploy/${var.environment}", True),
        ("${path.module}/../module", False),
        ("${path.module}", False),
        ("${var.folder}", False),
    ],
)
def test_a_folder_named_by_a_local_blocks_a_fix_only_if_it_may_hold_the_module(
    tmp_path: Path, folder: str, *, moves: bool
) -> None:
    module = tmp_path / "module"
    sources = {module / name: source for name, source in _sources().items()} | {
        module
        / "locals.tf": f'locals {{\n  folder = "{folder}"\n  text = file("${{local.folder}}/${{var.name}}")\n}}\n'
    }
    assert bool(consolidate_declarations(sources, selected=tuple(sources))) is moves


@pytest.mark.parametrize(
    ("template", "path", "fixed"),
    [
        (b"name: ${name}", "${path.module}/values.tftpl", True),
        (b'own: ${filesha256("main.tf")}', "${path.module}/values.tftpl", False),
        (b'own: ${filesha256/**/("main.tf")}', "${path.module}/values.tftpl", False),
        (b'own: ${provider::opaque::read("main.tf")}', "${path.module}/values.tftpl", False),
        (b"\xff", "${path.module}/values.tftpl", False),
        (b"name: ${name}", "${path.root}/values.tftpl", False),
    ],
)
def test_a_template_blocks_a_fix_unless_it_is_seen_to_read_nothing(
    tmp_path: Path, template: bytes, path: str, *, fixed: bool
) -> None:
    (tmp_path / "values.tftpl").write_bytes(template)
    sources = {tmp_path / name: source for name, source in _sources().items()} | {
        tmp_path / "locals.tf": f'locals {{ values = templatefile("{path}", {{}}) }}\n'
    }
    assert bool(consolidate_declarations(sources, selected=tuple(sources))) is fixed


def test_a_link_to_terraform_source_prevents_movement(tmp_path: Path) -> None:
    (tmp_path / "main.txt").symlink_to(tmp_path / "main.tf")
    sources = {tmp_path / name: source for name, source in _sources().items()} | {
        tmp_path / "locals.tf": 'locals { own = filesha256("${path.root}/main.txt") }\n'
    }
    assert consolidate_declarations(sources, selected=tuple(sources)) == {}


@pytest.mark.parametrize("attribute", ["source_dir = path.module", 'source_file = "main.tf"'])
def test_an_archive_of_files_prevents_movement(attribute: str) -> None:
    archive = f'data "archive_file" "bundle" {{\n  type = "zip"\n  {attribute}\n}}\n'
    sources = _sources() | {Path("archive.tf"): archive}
    assert consolidate_declarations(sources, selected=tuple(sources)) == {}


def test_guards_move_unchanged() -> None:
    region = 'variable "region" {\n type = string\n validation {\n condition = var.region != ""\n error_message = "An existing safeguard."\n }\n}\n'
    guarded = 'output "guarded" {\n value = var.region\n precondition {\n condition = var.region != ""\n error_message = "Preserve output safety."\n }\n}\n'
    sources = {Path("main.tf"): region + guarded + _ZONE, Path("variables.tf"): "", Path("outputs.tf"): ""}
    assert consolidate_declarations(sources, selected=tuple(sources)) == {
        Path("main.tf"): "",
        Path("variables.tf"): f"{region}\n{_ZONE}",
        Path("outputs.tf"): guarded,
    }


def test_shared_physical_lines_json_and_tfvars_remain_reviewed() -> None:
    for path, source in (
        (Path("main.tf"), 'variable "region" { type = string } locals { value = "owned" }\n'),
        (Path("main.tf.json"), '{"variable":{"region":{"type":"string"}}}'),
        (Path("prod.auto.tfvars"), 'region = "prod"\n'),
    ):
        sources = {path: source, Path("variables.tf"): "\n"}
        assert consolidate_declarations(sources, selected=tuple(sources)) == {}


def test_mixed_line_endings_are_refused_and_other_modules_are_untouched() -> None:
    sources = {Path("main.tf"): 'variable "region" { type = string }\r\n', Path("variables.tf"): "\n"}
    assert consolidate_declarations(sources, selected=tuple(sources)) == {}
    sources = {Path("main.tf"): 'variable "region" { type = string }\n', Path("child/variables.tf"): "\n"}
    assert consolidate_declarations(sources, selected=tuple(sources)) == {}


@pytest.mark.parametrize(
    ("others", "reason"),
    [
        ({}, KeepReason.NO_TARGET),
        ({"variables.tf": "", "override.tf": ""}, KeepReason.OVERRIDE),
        ({"variables.tf": _REGION}, KeepReason.DECLARED_TWICE),
        ({"variables.tf": "", "hash.tf": 'locals { own = filesha256("main.tf") }\n'}, KeepReason.OBSERVED),
        ({"variables.tf": f"{_PROJECT}\r\n"}, KeepReason.LINE_ENDINGS),
        ({"variables.tf": "# No inputs\n"}, KeepReason.TARGET_SECTIONS),
    ],
)
def test_every_declaration_that_stays_has_a_reason(others: dict[str, str], reason: KeepReason) -> None:
    sources = {Path("main.tf"): f"{_THIS}\n{_REGION}"} | {Path(name): text for name, text in others.items()}
    plan = plan_consolidation(sources, selected=tuple(sources))
    assert plan.changes == {}
    assert [(kept.path, kept.name, kept.reason) for kept in plan.kept] == [(Path("main.tf"), "variable region", reason)]


def test_the_reason_names_the_file_to_fix_too() -> None:
    sources = {Path("main.tf"): _REGION, Path("variables.tf"): ""}
    plan = plan_consolidation(sources, selected=(Path("main.tf"),))
    assert [str(kept) for kept in plan.kept] == [
        "variables.tf is not among the files to fix; pass both files to the same command"
    ]


def test_line_endings_matter_only_between_the_files_of_one_move() -> None:
    sources = {
        Path("main.tf"): f"{_THIS}\n{_REGION}",
        Path("variables.tf"): _PROJECT,
        Path("outputs.tf"): 'output "o" {}\r\n',
        Path("other.tf"): f'{_ZONE}\noutput "p" {{}}\n'.replace("\n", "\r\n"),
    }
    plan = plan_consolidation(sources, selected=tuple(sources))
    assert plan.changes[Path("variables.tf")] == f"{_PROJECT}\n{_REGION}"
    assert plan.changes[Path("outputs.tf")] == 'output "o" {}\r\n\r\noutput "p" {}\r\n'
    assert [(kept.name, kept.reason) for kept in plan.kept] == [("variable zone", KeepReason.LINE_ENDINGS)]


def test_a_permanent_reason_comes_before_one_the_author_can_fix() -> None:
    sources = {Path("main.tf"): _REGION, Path("variables.tf"): _PROJECT.replace("\n", "\r\n")}
    plan = plan_consolidation(sources, selected=tuple(sources), held={Path("main.tf"): {1}})
    assert [kept.reason for kept in plan.kept] == [KeepReason.OTHER_FINDING]


def test_a_canonical_file_with_comments_says_why_it_gives_nothing() -> None:
    sources = {Path("variables.tf"): f'# The zone\n{_ZONE}\noutput "o" {{}}\n', Path("outputs.tf"): ""}
    plan = plan_consolidation(sources, selected=tuple(sources))
    assert [str(kept) for kept in plan.kept] == [
        "variables.tf has comments that may cover several blocks; move it by hand"
    ]
