from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.rules.no_string_absence_sentinel import NoStringAbsenceSentinel


def test_documented_examples() -> None:
    verify_native_rule(NoStringAbsenceSentinel, analyze)


@pytest.mark.parametrize(
    ("declaration", "readers", "expected"),
    [
        ("type = string", 'locals {\n  a = trimspace(var.host) == "" ? null : var.host\n}\n', 1),
        ('type = string\n  default = ""', "locals {\n  a = compact([var.host, var.other])\n}\n", 1),
        ('type = string\n  default = ""', 'locals {\n  a = coalesce(var.host, "fallback")\n}\n', 1),
        ("type = string", "locals {\n  a = compact([var.host, var.other])\n}\n", 0),
        ("type = string", 'locals {\n  a = compact([var.host])\n  b = var.host != ""\n}\n', 1),
        ("type = string", 'locals {\n  a = coalesce(var.host, "fallback")\n}\n', 0),
        ('type = string\n  default = ""', 'provider "p" {\n  api_token = var.host\n}\n', 0),
        ("type = string\n  default = null", "locals {\n  a = var.host != null\n}\n", 0),
        (
            'type = string\n  default = ""',
            'output "o" {\n  value = 1\n  precondition {\n    condition = var.host != ""\n  }\n}\n',
            0,
        ),
        ('type = string\n  default = ""', 'locals {\n  a = "${var.host != "" ? 1 : 0}"\n}\n', 0),
    ],
)
def test_reports_variables_whose_readers_test_the_sentinel(
    tmp_path: Path, declaration: str, readers: str, expected: int
) -> None:
    (tmp_path / "variables.tf").write_text(f'variable "host" {{\n  {declaration}\n}}\n')
    (tmp_path / "main.tf").write_text(readers)

    assert len(analyze([NoStringAbsenceSentinel.id], [tmp_path / "variables.tf"])) == expected


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ('locals {\n  url = var.on ? "ws://host" : ""\n  on  = local.url != ""\n}\n', 1),
        ('locals {\n  url = var.on ? "ws://host" : ""\n  out = templatefile("t", { url = local.url })\n}\n', 0),
        ('output "ip" {\n  value = try(svc.lb.status[0].ingress[0].ip, "pending")\n}\n', 1),
        ('output "ip" {\n  value = try(svc.lb[0].ip, null)\n}\n', 0),
        ('locals {\n  bucket = try(local.descriptor.bucket, "")\n}\n', 0),
    ],
)
def test_reports_string_sentinel_locals_and_fallbacks(tmp_path: Path, source: str, expected: int) -> None:
    (tmp_path / "main.tf").write_text(source)

    assert len(analyze([NoStringAbsenceSentinel.id], [tmp_path / "main.tf"])) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ('coalesce(var.host, "")', 1),
        ("coalesce(var.host, null)", 1),
        ('var.on ? coalesce(module.dns.host, "") : null', 1),
        ('coalesce(var.host, trimspace(""))', 0),
        ('coalesce(var.host, "fallback")', 0),
        ("coalesce(var.hosts, [])", 0),
        ('try(coalesce(var.host, var.other), "")', 0),
        ('try(coalesce(var.host, ""), "none")', 0),
        ('can(regex("^a", coalesce(var.host, "")))', 0),
        ('[can(var.host), coalesce(var.host, "")]', 1),
        ('coalesce(try(var.host, ""), "fallback")', 0),
    ],
)
def test_reports_coalesce_arguments_that_never_apply(tmp_path: Path, value: str, expected: int) -> None:
    (tmp_path / "main.tf").write_text(f"locals {{\n  a = {value}\n}}\n")

    assert len(analyze([NoStringAbsenceSentinel.id], [tmp_path / "main.tf"])) == expected
