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
    ("source", "left", "moved"),
    [
        pytest.param(f"{_THIS}\n# Rationale\n{_REGION}", _THIS, f"# Rationale\n{_REGION}", id="directly-above"),
        pytest.param(f"{_THIS}\n# One\n// two\n{_REGION}", _THIS, f"# One\n// two\n{_REGION}", id="two-lines"),
        pytest.param(f"{_THIS}\n/* a\n\nb */\n{_REGION}", _THIS, f"/* a\n\nb */\n{_REGION}", id="block-comment"),
        pytest.param(
            f"{_THIS}\n# tflint-ignore: terraform_typed_variables\n{_REGION}",
            _THIS,
            f"# tflint-ignore: terraform_typed_variables\n{_REGION}",
            id="directive",
        ),
        pytest.param(
            f"{_THIS}\n# About both\n{_REGION}\n{_ZONE}", _THIS, f"# About both\n{_REGION}\n{_ZONE}", id="group"
        ),
        pytest.param(f"# All inputs\n{_REGION}\n{_ZONE}", "", f"# All inputs\n{_REGION}\n{_ZONE}", id="whole-file"),
        pytest.param(f"# This\n{_THIS}\n{_REGION}", f"# This\n{_THIS}", _REGION, id="comment-on-another-block"),
        pytest.param(
            f"# About the file\n\n{_THIS}\n{_REGION}", f"# About the file\n\n{_THIS}", _REGION, id="file-comment"
        ),
        pytest.param(
            f"{_THIS}\n{_REGION}\n# This\nlocals {{}}\n", f"{_THIS}\n# This\nlocals {{}}\n", _REGION, id="comment-below"
        ),
        pytest.param(
            f'{_THIS}\nvariable "region" {{\n  # Inside\n  type = string # beside\n}}\n',
            _THIS,
            'variable "region" {\n  # Inside\n  type = string # beside\n}\n',
            id="inside",
        ),
    ],
)
def test_a_comment_moves_only_with_the_declaration_it_describes(source: str, left: str, moved: str) -> None:
    sources = {Path("main.tf"): source, Path("variables.tf"): _PROJECT, Path("outputs.tf"): ""}
    fixed = consolidate_declarations(sources, selected=tuple(sources))

    assert fixed == {Path("main.tf"): left, Path("variables.tf"): f"{_PROJECT}\n{moved}"}
    assert consolidate_declarations(sources | fixed, selected=tuple(sources)) == {}


def test_a_comment_that_may_be_about_more_keeps_the_declaration_in_place(subtests: pytest.Subtests) -> None:
    for case, source in [
        ("first-block-of-a-mixed-file", f"# About the file\n{_REGION}\n{_THIS}"),
        ("licence", f"# SPDX-License-Identifier: MIT\n{_REGION}"),
        ("file-directive", f"# tflint-ignore-file: terraform_typed_variables\n{_REGION}"),
        ("heading", f"{_THIS}\n# Inputs\n\n{_REGION}"),
        ("banner", f"{_THIS}\n# --- Inputs ---\n{_REGION}"),
        ("group-with-two-targets", f"{_THIS}\n# About both\n{_REGION}\n{_VALUE}"),
        ("directly-below", f"{_THIS}\n{_REGION}# About the region\n\nlocals {{}}\n"),
        ("directly-below-at-the-end", f"{_THIS}\n{_REGION}# About the region\n"),
        ("after-the-brace", f'{_THIS}\nvariable "region" {{ type = string }} # beside\n'),
        ("suppressed", f'{_THIS}\nvariable "region" {{ # sarj-noqa: SARJ224 -- kept here\n}}\n'),
    ]:
        with subtests.test(case):
            sources = {
                Path("main.tf"): source,
                Path("variables.tf"): _PROJECT,
                Path("outputs.tf"): _VALUE.replace("value", "v"),
            }
            assert consolidate_declarations(sources, selected=tuple(sources)) == {}


@pytest.mark.parametrize(
    ("target", "accepts"),
    [
        pytest.param(f"# All inputs of this module\n\n{_PROJECT}", True, id="file-comment"),
        pytest.param(f"{_PROJECT}\n# The zone\n{_ZONE}", True, id="comment-on-one-block"),
        pytest.param(f"{_PROJECT}\n# Network\n\n{_ZONE}", False, id="heading"),
        pytest.param(f"{_PROJECT}\n# --- Network ---\n{_ZONE}", False, id="banner"),
        pytest.param(f"{_PROJECT}\n# The end\n", False, id="last-comment"),
        pytest.param("# This module has no inputs\n", False, id="only-a-comment"),
        pytest.param(f"# Code generated by tool. DO NOT EDIT.\n{_PROJECT}", False, id="generated"),
    ],
)
def test_a_target_with_sections_takes_no_declaration(target: str, *, accepts: bool) -> None:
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
    ],
)
def test_reading_another_kind_of_file_does_not_block_a_fix(value: str) -> None:
    sources = _sources() | {Path("locals.tf"): f"locals {{ observed = {value} }}\n"}
    assert consolidate_declarations(sources, selected=tuple(sources))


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


@pytest.mark.parametrize("keep_guards", [False, True])
def test_guards_move_unchanged_unless_a_guard_list_names_files(*, keep_guards: bool) -> None:
    region = 'variable "region" {\n type = string\n validation {\n condition = var.region != ""\n error_message = "An existing safeguard."\n }\n}\n'
    guarded = 'output "guarded" {\n value = var.region\n precondition {\n condition = var.region != ""\n error_message = "Preserve output safety."\n }\n}\n'
    sources = {Path("main.tf"): region + guarded + _ZONE, Path("variables.tf"): "", Path("outputs.tf"): ""}
    fixed = consolidate_declarations(sources, selected=tuple(sources), keep_guards=keep_guards)
    assert fixed == (
        {Path("main.tf"): region + guarded, Path("variables.tf"): _ZONE}
        if keep_guards
        else {Path("main.tf"): "", Path("variables.tf"): f"{region}\n{_ZONE}", Path("outputs.tf"): guarded}
    )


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
    assert [(kept.path, kept.line, kept.reason) for kept in plan.kept] == [(Path("main.tf"), 3, reason)]


def test_the_reason_names_the_file_to_stage() -> None:
    sources = {Path("main.tf"): _REGION, Path("variables.tf"): ""}
    plan = plan_consolidation(sources, selected=(Path("main.tf"),))
    assert [str(kept) for kept in plan.kept] == ["variables.tf is not among the files to fix; stage or name it too"]
