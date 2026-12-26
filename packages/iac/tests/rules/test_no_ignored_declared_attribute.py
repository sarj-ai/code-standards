from pathlib import Path

import pytest

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.rules.no_ignored_declared_attribute import NoIgnoredDeclaredAttribute


@pytest.mark.parametrize(
    ("body", "ignored", "expected"),
    [
        ('metadata = { "startup-script" = templatefile("s.sh", {}) }', 'metadata["startup-script"]', 1),
        ('metadata = { "startup-script" = templatefile("s.sh", {}) }', 'metadata["ssh-keys"]', 0),
        ('labels = { app = "api" }', "labels", 1),
        ("labels = {}", "labels", 0),
        ("labels = var.labels", "labels", 0),
        ('template {\n    image = "hello"\n  }', "template[0].image", 0),
        ("traffic {\n    percent = 100\n  }", "traffic", 0),
        ('labels = { app = "api" }', "all", 0),
    ],
)
def test_reports_ignored_maps_the_body_declares(tmp_path: Path, body: str, ignored: str, expected: int) -> None:
    path = tmp_path / "main.tf"
    path.write_text(f'resource "r" "x" {{\n  {body}\n  lifecycle {{\n    ignore_changes = [{ignored}]\n  }}\n}}\n')

    assert len(analyze([NoIgnoredDeclaredAttribute.id], [path])) == expected
