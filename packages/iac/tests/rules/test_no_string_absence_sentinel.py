from pathlib import Path

import pytest

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.rules.no_string_absence_sentinel import NoStringAbsenceSentinel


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


def test_accepts_only_a_launch_template_version_that_ends_coalesce(tmp_path: Path, subtests: pytest.Subtests) -> None:
    path = tmp_path / "main.tf"
    for value, expected in (
        ('coalesce(var.release, try(aws_launch_template.node[0].default_version, "$Default"))', 0),
        ('coalesce(var.release, try(aws_launch_template.node[0].latest_version, "$Latest"))', 0),
        ('{ version = coalesce(var.release, try(module.node[0].version, "$Default")) }', 0),
        ('coalesce(var.release, try(aws_launch_template.node[0].default_version, "none"))', 1),
        ('coalesce(var.release, try(aws_launch_template.node[0].default_version, "Default"))', 1),
        ('coalesce(var.release, try(aws_launch_template.node[0].default_version, ""))', 1),
        ('coalesce(try(aws_launch_template.node[0].default_version, "$Default"), var.release)', 1),
        ('coalesce(var.release, upper(try(aws_launch_template.node[0].default_version, "$Default")))', 1),
        ('coalesce(var.release, try(try(aws_launch_template.node[0].id, ""), "$Default"))', 1),
        ('try(aws_launch_template.node[0].default_version, "$Default")', 1),
        ('[coalesce(), try(aws_launch_template.node[0].default_version, "$Default")]', 1),
        ('[coalesce(var.a, try(aws_launch_template.a[0].v, "$Latest")), try(google_x.y[0].name, "none")]', 1),
        (
            '{ a = coalesce(var.v, try(aws_launch_template.a[0].v, "$Latest")), b = try(aws_launch_template.a[0].v, "$Latest") }',
            1,
        ),
        ('coalesce(var.a, var.b, try(aws_launch_template.a[0].v, "$Latest"))', 0),
        ('coalesce(var.on, try(aws_launch_template.a[0].v, "$Latest") == "$Latest")', 1),
        ('try(var.pins[0], "1.2.3")', 1),
        ('try(var.mirrors[0], "https://charts.example.org")', 1),
    ):
        with subtests.test(value):
            path.write_text(f"locals {{\n  a = {value}\n}}\n")
            assert len(analyze([NoStringAbsenceSentinel.id], [path])) == expected


@pytest.mark.parametrize(
    ("assignment", "expected"),
    [
        ('version = try(secret.value.versions[0], "latest")', 0),
        ('version = try(google_secret_manager_secret_version.a[0].version, "latest")', 0),
        ('version = try(data.external.chart[0].result.version, "latest")', 1),
        ('version = try(try(secret.value.versions[0], ""), "latest")', 1),
        ('version = try(secret.value.versions[0], "")', 1),
        ('version = [try(secret.value.versions[0], "latest")]', 1),
        ('version = try(x.y[0].a, "none") == try(x.y[0].a, "latest")', 1),
        ('release = try(secret.value.versions[0], "latest")', 1),
    ],
)
def test_accepts_latest_as_the_version_of_a_secret(tmp_path: Path, assignment: str, expected: int) -> None:
    (tmp_path / "main.tf").write_text(f"locals {{\n  {assignment}\n}}\n")

    assert len(analyze([NoStringAbsenceSentinel.id], [tmp_path / "main.tf"])) == expected


def test_names_the_counted_reference_behind_a_string_fallback(tmp_path: Path, subtests: pytest.Subtests) -> None:
    path = tmp_path / "main.tf"
    for argument, reference in (
        ("google_x.y[0].attr", "google_x.y"),
        ("module.m[0].out", "module.m"),
        ("module.m.out[0].x", "module.m.out"),
        ("data.a.b[0].c", "data.a.b"),
        ("local.x[0].y", "local.x"),
        ("google_x.y[0].list[0].attr", "google_x.y"),
        ('google_x.y["a"].list[0].attr', "google_x.y"),
        ("google_x.y[each.key].list[0]", "google_x.y"),
        ("google_x.y[*].name[0]", "google_x.y"),
        ("google_x.y.*.name[0]", "google_x.y"),
        ("trimspace(module.m.*.id[0])", "module.m"),
        ('trimsuffix(google_x.y[0].name, ".")', "google_x.y"),
        ('replace(trimspace(google_x.y[0].name), "a", "b")', "google_x.y"),
        ('format("%s/x", module.m[0].id)', "module.m"),
        ('regex("a(.)", google_x.y[0].name)[0]', "google_x.y"),
        ("(google_x.y[0].name)", "google_x.y"),
        ("var.on ? google_x.y[0].name : null", "google_x.y"),
        ("local.names[var.keys[0]]", "var.keys"),
    ):
        with subtests.test(argument):
            path.write_text(f'locals {{\n  a = try({argument}, "")\n}}\n')
            assert [finding.message for finding in analyze([NoStringAbsenceSentinel.id], [path])] == [
                f'try() turns a missing {reference} element into the string ""; return null instead (one({reference}[*].attr) or a null fallback) so readers test != null.'
            ]


def test_ignores_an_index_that_no_unguarded_reference_reaches(tmp_path: Path, subtests: pytest.Subtests) -> None:
    path = tmp_path / "main.tf"
    for argument in (
        'regex("a(.)", var.v)[0]',
        'trimsuffix(regex("a(.)", var.v)[0], "/")',
        'split("/", var.parts["a"])[0]',
        "values(local.x).name[0]",
        "concat(var.names...)[0]",
        "[for name in var.names : name if length(name) > 0][0]",
        '{ a = var.names }["a"][0]',
        "element([0], var.position)",
        "[for index in [0] : var.names[index]][0]",
        "google_x.y[1].name",
        "coalesce(var.on ? try(google_x.y[0].name, local.name) : null, local.name)",
    ):
        with subtests.test(argument):
            path.write_text(f'locals {{\n  a = try({argument}, "")\n}}\n')
            assert analyze([NoStringAbsenceSentinel.id], [path]) == []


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
