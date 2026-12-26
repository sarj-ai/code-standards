from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.rule_base import DefaultLevel, Rule
from sarj_iac_lint.rules.no_template_file_data_source import NoTemplateFileDataSource


_MAIN = Path("main.tf")


@pytest.fixture
def template_file_rule() -> Rule:
    return NoTemplateFileDataSource()


def test_documented_examples() -> None:
    verify_native_rule(NoTemplateFileDataSource, analyze)


def test_warns_on_template_file_data_blocks(template_file_rule: Rule) -> None:
    source = (
        'data "template_file" "init" {\n'
        '  template = file("${path.module}/init.sh.tftpl")\n'
        "  vars = { service = var.service_name }\n"
        "}\n\n"
        'data "template_file" "inline" {\n'
        '  template = "hello $${name}"\n'
        "}\n"
    )
    findings = template_file_rule.check(_MAIN, source)
    assert [(item.line, item.col, item.code, item.severity) for item in findings] == [
        (1, 1, "SARJ285", DefaultLevel.WARNING),
        (6, 1, "SARJ285", DefaultLevel.WARNING),
    ]
    assert findings[0].message == (
        "data.template_file.init requires the archived hashicorp/template provider; "
        "use the built-in templatefile() or templatestring() function instead"
    )
    assert "data.template_file.inline" in findings[1].message


def test_handles_label_syntax_comments_and_overrides(template_file_rule: Rule, subtests: pytest.Subtests) -> None:
    for path, source, expected_name in [
        ("main.tf", 'data template_file init {\n  template = "hi"\n}\n', "init"),
        ("main.tf", 'data "template_\\u0066ile" "escaped" {\n  template = "hi"\n}\n', "escaped"),
        ("main.tf", 'data /* legacy */ "template_file" "commented" {\n  template = "hi"\n}\n', "commented"),
        ("override.tf", 'data "template_file" "override_init" {\n  template = "hi"\n}\n', "override_init"),
        (
            "main_override.tf.json",
            '{"data": {"template_file": {"json_override": {"template": "hi"}}}}',
            "json_override",
        ),
    ]:
        with subtests.test(path=path, expected_name=expected_name):
            (finding,) = template_file_rule.check(Path(path), source)
            assert finding.code == "SARJ285"
            assert finding.severity is DefaultLevel.WARNING
            assert f"data.template_file.{expected_name}" in finding.message


def test_reads_terraform_json_standard_and_ordered_forms(template_file_rule: Rule) -> None:
    standard = """{
  "data": {
    "template_file": {
      "first": {"template": "a"},
      "second": {"template": "b"}
    },
    "template_cloudinit_config": {
      "ok": {"part": []}
    }
  }
}
"""
    standard_findings = template_file_rule.check(Path("main.tf.json"), standard)
    assert [(item.line, item.code) for item in standard_findings] == [
        (4, "SARJ285"),
        (5, "SARJ285"),
    ]

    ordered = """{
  "data": [
    {"template_file": {"ordered_a": {"template": "a"}}},
    {"template_file": [{"ordered_b": {"template": "b"}}]}
  ]
}
"""
    ordered_findings = template_file_rule.check(Path("ordered.tf.json"), ordered)
    assert [(item.line, item.code) for item in ordered_findings] == [
        (3, "SARJ285"),
        (4, "SARJ285"),
    ]


def test_warns_on_check_scoped_template_file_blocks(template_file_rule: Rule) -> None:
    hcl_source = (
        'check "template_probe" {\n'
        '  data "template_file" "init" {\n'
        '    template = file("${path.module}/init.sh.tftpl")\n'
        "  }\n"
        "  assert {\n"
        "    condition     = length(data.template_file.init.rendered) > 0\n"
        '    error_message = "Rendered template must not be empty."\n'
        "  }\n"
        "}\n"
    )
    (hcl_finding,) = template_file_rule.check(_MAIN, hcl_source)
    assert (hcl_finding.line, hcl_finding.col, hcl_finding.code) == (2, 3, "SARJ285")
    assert "data.template_file.init" in hcl_finding.message

    json_source = """{
  "check": {
    "template_probe": {
      "data": {
        "template_file": {
          "init": {"template": "hi"}
        }
      }
    }
  }
}
"""
    (json_finding,) = template_file_rule.check(Path("check.tf.json"), json_source)
    assert (json_finding.line, json_finding.code) == (6, "SARJ285")
    assert "data.template_file.init" in json_finding.message


def test_skips_json_comment_keys_inside_data_blocks(template_file_rule: Rule) -> None:
    comment_only = """{
  "data": {
    "template_file": {
      "//": {
        "note": "Migrated template_file blocks to built-in templatefile()"
      }
    }
  }
}
"""
    assert template_file_rule.check(Path("migrated.tf.json"), comment_only) == []

    comment_alongside_block = """{
  "data": {
    "//": "legacy data sources",
    "template_file": {
      "//": "still pending",
      "init": {"template": "hi"}
    }
  }
}
"""
    (finding,) = template_file_rule.check(Path("mixed.tf.json"), comment_alongside_block)
    assert (finding.line, finding.code) == (6, "SARJ285")
    assert "data.template_file.init" in finding.message


def test_skips_near_misses_and_unparseable_input(template_file_rule: Rule, subtests: pytest.Subtests) -> None:
    for path, source in [
        ("main.tf", 'resource "template_file" "init" {}'),
        ("main.tf", 'data "template_cloudinit_config" "init" {}'),
        ("main.tf", 'data "null_data_source" "template_file" {}'),
        ("main.tf", 'data "template_file" {}'),
        ("main.tf", 'data "template_file" "a" "b" {}'),
        (
            "main.tf",
            'locals {\n  script = templatefile("${path.module}/init.sh.tftpl", { service = var.service })\n}\n',
        ),
        ("main.tf", '# data "template_file" "commented" {}'),
        ("main.tf", '/* data "template_file" "block_comment" {} */'),
        ("main.tf", 'locals {\n  doc = "data \\"template_file\\" \\"quoted\\" {}"\n}\n'),
        ("main.tf", 'locals {\n  doc = <<EOT\ndata "template_file" "heredoc" {}\nEOT\n}\n'),
        ("main.tf", 'check "probe" {\n  data "template_cloudinit_config" "scoped" {}\n}\n'),
        ("main.tf", 'data "template_file" "broken" {'),
        ("main.tf.json", '{"data": {"template_file":'),
        ("main.tf.json", '{"data": {"template_file": {"a": {}, "a": {}}}}'),
        ("main.tfvars", 'data "template_file" "init" {}'),
        ("main.hcl", 'data "template_file" "init" {}'),
        ("README.md", 'data "template_file" "init" {}'),
    ]:
        with subtests.test(path=path, source=source):
            assert template_file_rule.check(Path(path), source) == []


def test_suppression_names_the_rule(tmp_path: Path) -> None:
    main = tmp_path / _MAIN
    main.write_text(
        'data "template_file" "suppressed" {} # sarj-noqa: SARJ285 -- legacy module\n'
        'data "template_file" "reported" {} # sarj-noqa: SARJ247 -- unrelated\n'
    )
    assert [item.line for item in analyze([NoTemplateFileDataSource.id], [main])] == [2]
