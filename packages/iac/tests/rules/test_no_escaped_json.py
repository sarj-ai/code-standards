from pathlib import Path
import shutil
import subprocess

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.autofix import fix_source
from sarj_iac_lint.rule_base import DefaultLevel
from sarj_iac_lint.rules.no_escaped_json import NoEscapedJson


_RULE = NoEscapedJson.id
_FIXES = [
    (r'"[\"https://a.example\",\"https://b.example\"]"', '["https://a.example", "https://b.example"]'),
    (r'"{\"ingress\":true}"', "{ ingress = true }"),
    (
        r'"{\"a/b\":null,\"false\":2,\"for\":[1,{\"x\":\"é\"}],\"with-dash\":{}}"',
        '{ "a/b" = null, "false" = 2, "for" = [1, { x = "é" }], "with-dash" = {} }',
    ),
    (r'"[\"a\\\"b\\\\c\"]"', r'["a\"b\\c"]'),
    (r'"[\"\\\\bword\"]"', r'["\\bword"]'),
]


def _local(value: str) -> str:
    return f"locals {{\n  value = {value}\n}}\n"


def _fix(source: str) -> str:
    return fix_source(Path("main.tf"), source, rule_ids=[_RULE])


def _count(tmp_path: Path, source: str) -> int:
    path = tmp_path / "main.tf"
    path.write_text(source)
    return len(analyze([_RULE], [path]))


def test_documented_examples() -> None:
    verify_native_rule(NoEscapedJson, analyze)


def test_an_escaped_list_blocks() -> None:
    [found] = NoEscapedJson().check(Path("main.tf"), _local(_FIXES[0][0]))

    assert found.severity is DefaultLevel.ERROR


@pytest.mark.parametrize(
    ("escaped", "expression"), _FIXES, ids=["list", "object", "awkward-keys", "escapes", "escaped-backslash"]
)
def test_fix_writes_the_same_value_with_jsonencode(escaped: str, expression: str) -> None:
    fixed = _fix(_local(escaped))

    assert fixed == _local(f"jsonencode({expression})")
    assert _fix(fixed) == fixed


def test_terraform_returns_the_original_text_for_every_fix(tmp_path: Path) -> None:
    executable = shutil.which("terraform")
    assert executable is not None, "Terraform is required to prove that the fix keeps the text"
    pairs = ",".join(f"{escaped} == jsonencode({expression})" for escaped, expression in _FIXES)

    result = subprocess.run(
        [executable, "console"],
        cwd=tmp_path,
        input=f"alltrue([{pairs}])\n",
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )

    assert result.stdout.strip() == "true"


@pytest.mark.parametrize(
    "value",
    [
        r'"[\"b\", \"a\"]"',
        r'"{\"b\":\"x\",\"a\":\"y\"}"',
        r'"{\"a\":\"x\",\"a\":\"y\"}"',
        r'"[\"<token>\"]"',
        r'"[\"$${name}\"]"',
        r'"[\"x\",1.50]"',
        rf'"[\"x\",{10**160 + 7}]"',
        r'"[\"\\bword\"]"',
        r'"{\"a\\\\\\f\":1}"',
        '"{\\"e\u0301\\":1,\\"f\\":2}"',
        rf'"{"[" * 1000}\"x\"{"]" * 1000}"',
    ],
    ids=[
        "spaces",
        "key-order",
        "duplicate-key",
        "html-escapes",
        "literal-template",
        "float",
        "big-integer",
        "backspace-escape",
        "form-feed-after-backslash",
        "decomposed-key",
        "deep-nesting",
    ],
)
def test_text_that_jsonencode_would_change_is_reported_but_not_fixed(tmp_path: Path, value: str) -> None:
    assert _count(tmp_path, _local(value)) == 1
    assert _fix(_local(value)) == _local(value)


@pytest.mark.parametrize(
    "source",
    [
        _local(r'"{\"logging.example/user/x\", monitored_resource=\"api\"}"'),
        _local(r'"{\"name\":\"${var.name}\"}"'),
        _local(r'"[\"open"'),
        _local(r'"\"text\""'),
        _local('"[]"'),
        _local(r'jsondecode("{\"a\":\"b\"}")'),
        _local(r'{ "[\"key\"]" = 1 }'),
        _local(r'{ "[\"key\"]" : 1 }'),
        _local('<<-EOT\n    ["a"]\n  EOT'),
        'variable "origins" {\n  default = "[\\"a\\"]"\n}\n',
        'output "origins" {\n  description = "[\\"a\\"]"\n  value       = 1\n}\n',
        'output "x" {\n  value       = 1\n  description = (\n    "[\\"a\\"]"\n  )\n}\n',
        'moved {\n  from = terraform_data.x["[\\"a\\"]"]\n  to   = terraform_data.y["[\\"a\\"]"]\n}\n',
        'resource "terraform_data" "x" {\n  depends_on = [terraform_data.y[0]["[\\"a\\"]"]]\n}\n',
    ],
    ids=[
        "selector",
        "interpolation",
        "broken",
        "plain-string",
        "no-quotes",
        "decoded",
        "key",
        "colon-key",
        "heredoc",
        "variable-default",
        "output-description",
        "wrapped-output-description",
        "moved-address",
        "index",
    ],
)
def test_other_strings_are_untouched(tmp_path: Path, source: str) -> None:
    assert _count(tmp_path, source) == 0
    assert _fix(source) == source


def test_a_conditional_branch_is_reported(tmp_path: Path) -> None:
    source = _local(r'var.on ? "[\"a\"]" : "[\"b\"]"')

    assert _count(tmp_path, source) == 2
    assert _fix(source) == _local('var.on ? jsonencode(["a"]) : jsonencode(["b"])')


def test_lists_and_output_values_are_reported(tmp_path: Path) -> None:
    source = 'output "x" {\n  description = "JSON"\n  value       = ["[\\"a\\"]", "[\\"b\\"]"]\n}\n'

    assert _count(tmp_path, source) == 2
    assert (
        _fix(source)
        == 'output "x" {\n  description = "JSON"\n  value       = [jsonencode(["a"]), jsonencode(["b"])]\n}\n'
    )


def test_only_terraform_files_are_checked() -> None:
    assert NoEscapedJson().check(Path("a.tfvars"), r'origins = "[\"a\"]"') == []
