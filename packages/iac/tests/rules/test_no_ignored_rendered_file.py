from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.rules.no_ignored_rendered_file import NoIgnoredRenderedFile


def _instance(body: str, ignored: str) -> str:
    return (
        f'resource "google_compute_instance" "vm" {{\n{body}  lifecycle {{\n    ignore_changes = {ignored}\n  }}\n}}\n'
    )


def _lines(source: str, path: str = "main.tf") -> list[int]:
    return [finding.line for finding in NoIgnoredRenderedFile().check(Path(path), source)]


def test_documented_examples() -> None:
    verify_native_rule(NoIgnoredRenderedFile, analyze)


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


def test_skips_override_and_non_native_files() -> None:
    source = _instance('  metadata_startup_script = file("start.sh")\n', "[metadata_startup_script]")
    assert _lines(source, "vm_override.tf") == []
    assert _lines(source, "main.tf.json") == []
