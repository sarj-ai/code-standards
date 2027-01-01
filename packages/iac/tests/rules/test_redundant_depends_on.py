from pathlib import Path

import pytest

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.autofix import fix_source
from sarj_iac_lint.rule_base import DefaultLevel
from sarj_iac_lint.rules.redundant_depends_on import RedundantDependsOn


_RULE = RedundantDependsOn.id
_BIGQUERY = (
    'resource "google_bigquery_table" "funnel" {\n'
    "  dataset_id = google_bigquery_dataset.analytics.dataset_id\n"
    "  view {\n"
    "    query = <<-SQL\n"
    "      SELECT * FROM `${google_bigquery_table.events.table_id}`\n"
    "    SQL\n"
    "  }\n"
    "  depends_on = [google_bigquery_dataset.analytics, google_bigquery_table.events, google_project_service.bq]\n"
    "}\n"
)


def _findings(tmp_path: Path, source: str) -> list[str]:
    path = tmp_path / "main.tf"
    path.write_text(source)
    return [item.message for item in analyze([_RULE], [path])]


def test_reports_each_implied_entry_including_template_references(tmp_path: Path) -> None:
    path = tmp_path / "main.tf"
    path.write_text(_BIGQUERY)

    findings = analyze([_RULE], [path])

    assert [(item.line, item.message.split()[2]) for item in findings] == [
        (8, "google_bigquery_dataset.analytics"),
        (8, "google_bigquery_table.events"),
    ]
    assert {item.severity for item in findings} == {DefaultLevel.ERROR}


def test_fix_keeps_the_unimplied_entry_and_converges() -> None:
    fixed = fix_source(Path("main.tf"), _BIGQUERY, rule_ids=[_RULE])

    assert "  depends_on = [google_project_service.bq]\n" in fixed
    assert fix_source(Path("main.tf"), fixed, rule_ids=[_RULE]) == fixed


def test_fix_drops_implied_lines_from_a_multi_line_list() -> None:
    source = (
        'resource "kubernetes_deployment" "agent" {\n'
        "  metadata {\n"
        "    namespace = kubernetes_namespace.voice.metadata[0].name\n"
        "  }\n"
        "  service_account_name = kubernetes_service_account.agent[0].metadata[0].name\n"
        "  depends_on = [\n"
        "    kubernetes_namespace.voice,\n"
        "    kubernetes_service_account.agent,\n"
        "    google_service_account_iam_member.workload_identity,\n"
        "  ]\n"
        "}\n"
    )

    fixed = fix_source(Path("main.tf"), source, rule_ids=[_RULE])

    assert "  depends_on = [\n    google_service_account_iam_member.workload_identity,\n  ]\n" in fixed


@pytest.mark.parametrize(
    "source",
    [
        'module "child" {\n  source = "./child"\n  name = google_x.a.name\n  depends_on = [google_x.a]\n}\n',
        'data "google_x" "read" {\n  name = google_x.a.name\n  depends_on = [google_x.a]\n}\n',
        'resource "google_y" "b" {\n  name = module.m.name\n  depends_on = [module.m]\n}\n',
        'resource "google_y" "b" {\n  lifecycle {\n    replace_triggered_by = [google_x.a]\n  }\n  depends_on = [google_x.a]\n}\n',
        'resource "google_y" "b" {\n  name = google_x.ab.name\n  depends_on = [google_x.a]\n}\n',
        'resource "google_y" "b" {\n  name = "google_x.a"\n  depends_on = [google_x.a]\n}\n',
    ],
)
def test_keeps_dependencies_a_reference_does_not_imply(tmp_path: Path, source: str) -> None:
    assert _findings(tmp_path, source) == []


def test_fix_skips_commented_arguments_and_suppressed_entries() -> None:
    commented = 'resource "google_y" "b" {\n  name = google_x.a.name\n  depends_on = [google_x.a] # keep\n}\n'
    suppressed = commented.replace("# keep", "# sarj-noqa: SARJ243 -- reviewed")

    assert fix_source(Path("main.tf"), commented, rule_ids=[_RULE]) == commented
    assert fix_source(Path("main.tf"), suppressed, rule_ids=[_RULE]) == suppressed


_THROUGH_LOCALS = (
    "locals {\n"
    '  events = "${google_bigquery_table.events.table_id}"\n'
    "  query  = local.events\n"
    "}\n"
    'resource "google_bigquery_table" "funnel" {\n'
    "  view {\n"
    "    query = <<-SQL\n"
    "      SELECT * FROM `${local.query}`\n"
    "    SQL\n"
    "  }\n"
    "  depends_on = [google_bigquery_table.events, google_project_service.bq]\n"
    "}\n"
)


def test_reports_and_fixes_an_entry_implied_through_locals(tmp_path: Path) -> None:
    assert [message.split()[2] for message in _findings(tmp_path, _THROUGH_LOCALS)] == ["google_bigquery_table.events"]
    assert "  depends_on = [google_project_service.bq]\n" in fix_source(
        Path("main.tf"), _THROUGH_LOCALS, rule_ids=[_RULE]
    )


@pytest.mark.parametrize(
    "source",
    [
        _THROUGH_LOCALS.replace("  query  = local.events\n", '  query  = "events"\n'),
        _THROUGH_LOCALS.replace("  query  = local.events\n", ""),
        'locals {\n  name = local.name\n}\nresource "google_y" "b" {\n  name = local.name\n  depends_on = [google_x.a]\n}\n',
        _THROUGH_LOCALS.replace("  view {", "  lifecycle {"),
        _THROUGH_LOCALS.replace("${local.query}", "${var.sources[0].local.query}"),
    ],
    ids=["unused-local", "local-in-another-file", "cycle", "lifecycle-only", "attribute-named-local"],
)
def test_keeps_an_entry_locals_do_not_imply(tmp_path: Path, source: str) -> None:
    assert _findings(tmp_path, source) == []


_PREFIXED = (
    'resource "google_y" "b" {{\n'
    "  name = {reference}.name\n"
    "  tags = [resource.google_x.other[0].name]\n"
    "  depends_on = {entries}\n"
    "}}\n"
)


@pytest.mark.parametrize(
    ("reference", "entry"),
    [
        ("google_x.a", "resource.google_x.a"),
        ("resource.google_x.a", "google_x.a"),
        ("resource.google_x.a", "resource.google_x.a"),
        ("resource.google_x.a[0]", "google_x.a"),
    ],
)
def test_the_resource_prefix_names_the_same_object(tmp_path: Path, reference: str, entry: str) -> None:
    path = tmp_path / "main.tf"
    path.write_text(_PREFIXED.format(reference=reference, entries=f"[google_z.c, {entry}]"))

    (finding,) = analyze([_RULE], [path])

    assert (finding.line, finding.col, finding.message.split()[2]) == (4, 29, entry)


@pytest.mark.parametrize(
    ("reference", "entry"),
    [
        ("data.google_x.a", "resource.google_x.a"),
        ("resource.google_x.a", "data.google_x.a"),
        ("resource.google_x.ab", "resource.google_x.a"),
        ("data.resource.google_x.a", "google_x.a"),
        ("var.items[0].resource.google_x.a", "google_x.a"),
        ("module.google_x.a", "resource.module.google_x"),
        ("google_resource.x.a", "google_x.a"),
    ],
)
def test_the_resource_prefix_keeps_other_objects_distinct(tmp_path: Path, reference: str, entry: str) -> None:
    assert _findings(tmp_path, _PREFIXED.format(reference=reference, entries=f"[{entry}]")) == []


@pytest.mark.parametrize(
    ("entries", "expected"),
    [
        ("[resource.google_x.a, resource.google_z.c]", "  depends_on = [resource.google_z.c]\n"),
        ("[google_x.a, resource.google_z.c, resource.google_x.a]", "  depends_on = [resource.google_z.c]\n"),
        (
            "[\n    resource.google_x.a,\n    resource.google_z.c,\n    google_x.other\n  ]",
            "  depends_on = [\n    resource.google_z.c,\n  ]\n",
        ),
        ("[\n    resource.google_x.a,\n  ]", ""),
    ],
    ids=["single-line", "both-forms", "multi-line", "whole-argument"],
)
def test_fix_removes_prefixed_entries_and_converges(entries: str, expected: str) -> None:
    source = _PREFIXED.format(reference="google_x.a", entries=entries)

    fixed = fix_source(Path("main.tf"), source, rule_ids=[_RULE])

    assert fixed == _PREFIXED.format(reference="google_x.a", entries="").replace("  depends_on = \n", expected)
    assert fix_source(Path("main.tf"), fixed, rule_ids=[_RULE]) == fixed
