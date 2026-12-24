from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.rules.no_literal_key_option_bag import NoLiteralKeyOptionBag


def test_documented_examples() -> None:
    verify_native_rule(NoLiteralKeyOptionBag, analyze)


@pytest.mark.parametrize(
    ("declaration", "reader", "expected"),
    [
        ("type = map(string)", 'lookup(var.bag, "db", null)', 1),
        ("type = map(any)", 'contains(keys(var.bag), "db")', 1),
        ("type = map(string)", 'try(var.bag["db"], "latest")', 1),
        ("type = map(string)", 'var.bag["db"]', 0),
        ("type = map(string)", "lookup(var.bag, each.key, null)", 0),
        ("type = map(string)", 'lookup(var.bag, "db", var.fallback)', 0),
        ("type = map(string)\n  validation {\n    condition = true\n  }", 'lookup(var.bag, "db", null)', 0),
        ("type = object({ db = optional(string) })", 'lookup(var.bag, "db", null)', 0),
        ("type = string", 'lookup(jsondecode(file("pins.json")), "db", {})', 1),
    ],
)
def test_reports_literal_key_reads_with_a_fallback(
    tmp_path: Path, declaration: str, reader: str, expected: int
) -> None:
    (tmp_path / "variables.tf").write_text(f'variable "bag" {{\n  {declaration}\n}}\n')
    (tmp_path / "main.tf").write_text(f"locals {{\n  value = {reader}\n}}\n")

    assert len(analyze([NoLiteralKeyOptionBag.id], [tmp_path / "main.tf"])) == expected


def test_follows_one_local_to_a_decoded_file(tmp_path: Path) -> None:
    (tmp_path / "main.tf").write_text(
        'locals {\n  pins = jsondecode(file("pins.json"))\n  db = lookup(local.pins, "db", null)\n}\n'
    )

    assert len(analyze([NoLiteralKeyOptionBag.id], [tmp_path / "main.tf"])) == 1


def test_advises_required_attributes(tmp_path: Path) -> None:
    (tmp_path / "main.tf").write_text(
        'variable "bag" {\n  type = map(string)\n}\nlocals {\n  value = lookup(var.bag, "db", null)\n}\n'
    )

    [finding] = analyze([NoLiteralKeyOptionBag.id], [tmp_path / "main.tf"])

    assert "required object attributes, without optional()" in finding.message
