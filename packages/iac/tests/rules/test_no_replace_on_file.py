from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.rules.no_replace_on_file import NoReplaceOnFile


def _lines(tmp_path: Path, expression: str) -> list[int]:
    path = tmp_path / "main.tf"
    path.write_text(f"locals {{\n  value = {expression}\n}}\n")
    return [diagnostic.line for diagnostic in analyze([NoReplaceOnFile.id], [path])]


def test_documented_examples() -> None:
    verify_native_rule(NoReplaceOnFile, analyze)


def test_reports_a_nested_chain_once(tmp_path: Path) -> None:
    chain = 'replace(\n    replace(\n      file("a.yaml"),\n      "A", var.a,\n    ),\n    "B", var.b,\n  )'

    assert _lines(tmp_path, chain) == [3]


@pytest.mark.parametrize(
    "expression",
    [
        'replace(file("${path.module}/a.yaml"), "$${BUCKET}", var.bucket)',
        'replace(file(join("/", [path.module, "a.yaml"])), var.search, "x")',
        'replace(replace(file("a.sh"), "\\r\\n", "\\n"), "NAME", var.name)',
        'replace(file("a.yaml"), "/(?s)job: a.*?job: b/", "job: b")',
        'var.patched ? replace(file("a.yaml"), "a", "b") : file("a.yaml")',
        'replace(file("a.yaml"), "/\\\\s+PORT/", "8080")',
        '{ script = replace(file("a.sh"), "PORT", "8080") }',
    ],
)
def test_reports_replaced_file_content(tmp_path: Path, expression: str) -> None:
    assert _lines(tmp_path, expression) == [2]


@pytest.mark.parametrize(
    "expression",
    [
        'replace(file("a.sh"), "\\r\\n", "\\n")',
        'replace(file("key.pub"), "\\n", "")',
        'replace(file("key.pub"), "/\\\\s+$/", "")',
        'replace(file("a.sh"), "/(?m)^\\\\s*$/", "")',
        'replace(file("a.sh"), "/\\\\n{2,}/", "\\n")',
        'replace(file("a.sh"), "/[[:space:]]+/", " ")',
        'replace(file("a.sh"), "\\"", "\\\\\\"")',
        'replace(file("a.json"), "/(?m)^\\\\s*#.*$/", "")',
        'replace(var.name, "_", "-")',
        'replace(filesha256("a.yaml"), "a", "b")',
        'replace(var.name, "a", file("a.txt"))',
        'templatefile("a.tftpl", { name = replace(var.name, "_", "-") })',
        '"replace(file(a), b, c)"',
        'file("a.yaml") # replace(file("a.yaml"), "a", "b")',
    ],
)
def test_allows_other_text(tmp_path: Path, expression: str) -> None:
    assert not _lines(tmp_path, expression)
