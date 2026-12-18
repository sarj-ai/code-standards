from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.rule_base import DefaultLevel
from sarj_iac_lint.rules.unstable_sorted_instance_identity import UnstableSortedInstanceIdentity


_RULE = UnstableSortedInstanceIdentity.id
_INPUT = 'variable "member_ids" { type = list(string) }\n'
_SORTED = (
    'resource "terraform_data" "member" {\n'
    "  count            = length(sort(var.member_ids))\n"
    "  triggers_replace = sort(var.member_ids)[count.index]\n"
    "}\n"
)


def test_documented_examples_probe() -> None:
    verify_native_rule(UnstableSortedInstanceIdentity, analyze)


def test_binds_count_and_replacement_to_the_same_cross_file_sorted_input(tmp_path: Path) -> None:
    (tmp_path / "variables.tf").write_text(_INPUT)
    (tmp_path / "locals.tf").write_text("locals { sorted_ids = sort(var.member_ids) }\n")
    resource = tmp_path / "main.tf"
    resource.write_text(_SORTED.replace("length(sort(var.member_ids))", "length(local.sorted_ids)"))

    findings = analyze([_RULE], [resource])

    assert len(findings) == 1
    finding = findings[0]
    assert (finding.path, finding.line, finding.col) == (resource, 3, 3)
    assert finding.severity is DefaultLevel.WARNING
    assert "var.member_ids" in finding.message


@pytest.mark.parametrize(
    "source",
    [
        _INPUT + _SORTED.replace("sort(var.member_ids)", "var.member_ids"),
        _INPUT + _SORTED.replace("triggers_replace", "input"),
        _INPUT + _SORTED.replace("length(sort(var.member_ids))", "2"),
        _INPUT + _SORTED.replace("terraform_data", "example_data"),
        _SORTED.replace("var.member_ids", '["api", "worker"]'),
        (
            _INPUT
            + _INPUT.replace("member_ids", "other_ids")
            + _SORTED.replace("sort(var.member_ids)[", "sort(var.other_ids)[")
        ),
        _INPUT + _SORTED.replace("}\n", "\n  lifecycle {\n    ignore_changes = [triggers_replace]\n  }\n}\n"),
        (
            'variable "member_ids" {\n'
            "  type = list(string)\n"
            "  validation {\n"
            '    condition = var.member_ids == tolist(["api", "worker"])\n'
            '    error_message = "The initial members are fixed."\n'
            "  }\n"
            "}\n" + _SORTED
        ),
    ],
    ids=[
        "caller-preserves-order",
        "input-update",
        "fixed-replica-count",
        "unknown-provider",
        "fixed-sorted-values",
        "different-sorted-inputs",
        "replacement-trigger-ignored",
        "variable-validation",
    ],
)
def test_leaves_replacements_without_a_binding_proof_for_review(source: str) -> None:
    assert UnstableSortedInstanceIdentity().check(Path("main.tf"), source) == []


def test_skips_modules_with_override_files(tmp_path: Path) -> None:
    resource = tmp_path / "main.tf"
    resource.write_text(_INPUT + _SORTED)
    (tmp_path / "member_override.tf").write_text(
        'resource "terraform_data" "member" {\n  triggers_replace = "fixed"\n}\n'
    )

    assert analyze([_RULE], [resource]) == []


@pytest.mark.parametrize(("code", "count"), [("SARJ227", 0), ("SARJ221", 1)])
def test_exact_code_suppression_applies_at_the_replacement_trigger(tmp_path: Path, code: str, count: int) -> None:
    resource = tmp_path / "main.tf"
    resource.write_text(
        _INPUT
        + _SORTED.replace("sort(var.member_ids)[count.index]", f"sort(var.member_ids)[count.index] # sarj-noqa: {code}")
    )

    assert len(analyze([_RULE], [resource])) == count
