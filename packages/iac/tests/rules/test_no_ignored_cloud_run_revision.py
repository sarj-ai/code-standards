import itertools
from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.rule_base import DefaultLevel, Rule
from sarj_iac_lint.rules.no_ignored_cloud_run_revision import NoIgnoredCloudRunRevision


_MAIN = Path("main.tf")


@pytest.fixture
def ignored_revision_rule() -> Rule:
    return NoIgnoredCloudRunRevision()


def _service(ignore_changes: str, kind: str = "google_cloud_run_v2_service", extra_template: str = "") -> str:
    template_body = f"    {extra_template}\n" if extra_template else ""
    return (
        f'resource "{kind}" "api" {{\n'
        '  name     = "api"\n'
        "  location = var.region\n"
        "  template {\n"
        f"{template_body}"
        "    containers {\n"
        "      image = var.image\n"
        "    }\n"
        "  }\n"
        "  lifecycle {\n"
        f"    ignore_changes = {ignore_changes}\n"
        "  }\n"
        "}\n"
    )


def test_documented_examples() -> None:
    verify_native_rule(NoIgnoredCloudRunRevision, analyze)


_RESOURCE_KINDS = ("google_cloud_run_v2_service", "google_cloud_run_v2_worker_pool")
_REVISION_IGNORED_EXPRESSIONS = (
    "[template[0].revision]",
    "[template.0.revision]",
    "[template[ 0 ].revision]",
    "[template . 0 . revision]",
    '[template[0]["revision"]]',
    '[template.0["revision"]]',
    "[template[\n      0\n    ].revision]",
    "[template[0]\n      .revision]",
    "[template[/* idx */ 0].revision]",
    "[template[0].revision,]",
    "[\ttemplate[0].revision\r\n  ]",
    "[\n      client,\n      template[0].containers[0].image,\n      template[0].revision,\n      traffic,\n    ]",
    "[template[0].revision, template.0.revision]",
)


@pytest.mark.parametrize(
    ("kind", "ignore_changes"),
    list(itertools.product(_RESOURCE_KINDS, _REVISION_IGNORED_EXPRESSIONS)),
)
def test_warns_when_template_revision_is_ignored(ignored_revision_rule: Rule, kind: str, ignore_changes: str) -> None:
    (finding,) = ignored_revision_rule.check(_MAIN, _service(ignore_changes, kind=kind))
    assert (finding.line, finding.col, finding.code) == (10, 5, "SARJ286")
    assert finding.severity is DefaultLevel.WARNING
    assert "409 AlreadyExists" in finding.message


def test_warns_even_when_revision_is_explicitly_declared(ignored_revision_rule: Rule) -> None:
    source = _service("[template[0].revision]", extra_template='revision = "api-v1"')
    assert [item.line for item in ignored_revision_rule.check(_MAIN, source)] == [11]


def test_checks_override_files_and_multiple_lifecycle_blocks(ignored_revision_rule: Rule) -> None:
    override_source = (
        'resource "google_cloud_run_v2_service" "api" {\n'
        "  lifecycle {\n"
        "    ignore_changes = [template[0].revision]\n"
        "  }\n"
        "}\n"
    )
    assert [item.line for item in ignored_revision_rule.check(Path("service_override.tf"), override_source)] == [3]

    multi_lifecycle = (
        'resource "google_cloud_run_v2_service" "api" {\n'
        "  lifecycle {\n"
        "    create_before_destroy = true\n"
        "    ignore_changes = [traffic]\n"
        "  }\n"
        "  lifecycle {\n"
        '    precondition {\n      condition = true\n      error_message = "ok"\n    }\n'
        "    ignore_changes = [template[0].revision]\n"
        "  }\n"
        "}\n"
    )
    assert [item.line for item in ignored_revision_rule.check(_MAIN, multi_lifecycle)] == [11]


def test_accepts_near_misses(ignored_revision_rule: Rule, subtests: pytest.Subtests) -> None:
    for case, source in [
        ("other-template-fields", _service("[template[0].containers[0].image, traffic, client, client_version]")),
        ("ignore-all", _service("all")),
        ("whole-template", _service("[template]")),
        ("whole-template-block", _service("[template[0]]")),
        ("revision-prefix-mismatch", _service("[template[0].revision_name]")),
        ("revision-child-attribute", _service("[template[0].revision.extra]")),
        ("label-named-revision", _service('[template[0].labels["revision"]]')),
        ("string-index-zero", _service('[template["0"].revision]')),
        ("non-zero-index", _service("[template[1].revision]")),
        ("string-entry-in-hcl", _service('["template[0].revision"]')),
        ("empty-list", _service("[]")),
        ("commented-entry", _service("[\n      # template[0].revision,\n      traffic,\n    ]")),
        ("cloud-run-v2-job", _service("[template[0].revision]", kind="google_cloud_run_v2_job")),
        ("cloud-run-v1-service-metadata", _service("[template[0].metadata[0].name]", kind="google_cloud_run_service")),
        ("cloud-run-v1-service-revision", _service("[template[0].revision]", kind="google_cloud_run_service")),
        ("data-source", _service("[template[0].revision]").replace("resource", "data", 1)),
        ("malformed-hcl", _service("[template[0].revision")[:-2]),
        (
            "missing-label",
            'resource "google_cloud_run_v2_service" { lifecycle { ignore_changes = [template[0].revision] } }\n',
        ),
        (
            "heredoc-text",
            f"locals {{\n  doc = <<EOT\n{_service('[template[0].revision]')}EOT\n}}\n",
        ),
    ]:
        with subtests.test(case=case):
            assert ignored_revision_rule.check(_MAIN, source) == []
    assert ignored_revision_rule.check(Path("main.tfvars"), _service("[template[0].revision]")) == []


def test_reads_terraform_json(ignored_revision_rule: Rule) -> None:
    source = """{
  "resource": {
    "google_cloud_run_v2_service": {
      "bad_bracket": {
        "lifecycle": {
          "ignore_changes": ["template[0].containers[0].image", "template[0].revision"]
        }
      },
      "bad_legacy": {
        "lifecycle": [
          {"ignore_changes": ["template.0.revision"]}
        ]
      },
      "bad_string_key": {
        "lifecycle": {
          "ignore_changes": ["template[0][\\"revision\\"]"]
        }
      },
      "bad_after_malformed_entry": {
        "lifecycle": {
          "ignore_changes": ["bad\\"quote", "/*", "<<EOF\\nhello", "template[0].revision"]
        }
      },
      "ok_fields": {
        "lifecycle": {
          "ignore_changes": ["template[0].containers[0].image", "traffic"]
        }
      },
      "ok_all": {
        "lifecycle": {
          "ignore_changes": "all"
        }
      },
      "ok_invalid_types": {
        "lifecycle": [
          {"ignore_changes": null},
          {"ignore_changes": 123},
          {"ignore_changes": {}},
          {"ignore_changes": [123, null, true, {}, []]},
          {"ignore_changes": ["bad\\"quote", "/*"]}
        ]
      }
    },
    "google_cloud_run_v2_worker_pool": {
      "bad_pool": {
        "lifecycle": {
          "ignore_changes": ["template[0].revision"]
        }
      }
    }
  }
}
"""
    assert [item.line for item in ignored_revision_rule.check(Path("main.tf.json"), source)] == [6, 11, 16, 21, 47]
    assert [item.line for item in ignored_revision_rule.check(Path("override.tf.json"), source)] == [6, 11, 16, 21, 47]
    assert ignored_revision_rule.check(Path("broken.tf.json"), "{") == []


def test_suppression_names_the_rule(tmp_path: Path) -> None:
    main = tmp_path / _MAIN
    main.write_text(
        _service("[template[0].revision] # sarj-noqa: SARJ286 -- transitional deploy ownership")
        + _service("[template[0].revision] # sarj-noqa: SARJ252 -- unrelated").replace('"api"', '"other"')
    )
    assert [item.line for item in analyze([NoIgnoredCloudRunRevision.id], [main])] == [22]
