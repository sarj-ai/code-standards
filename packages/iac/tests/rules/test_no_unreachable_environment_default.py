from pathlib import Path, PurePosixPath

import pytest
from sarj_rule_contracts.examples import ExampleFinding, verify_examples

from sarj_iac_lint.rules.no_unreachable_environment_default import NoUnreachableEnvironmentDefault


_ROOT = Path("/example")
_DECLARATION = 'variable "host" {\n  type    = string\n  default = ""\n}\n'
_DEV = 'host = "dev.example.com"\n'
_PROD = 'host = "example.com"\n'


def _lines(declaration: str, dev: str, prod: str, extra: dict[PurePosixPath, str] | None = None) -> list[int]:
    sources = {
        PurePosixPath("variables.tf"): declaration,
        PurePosixPath("env/dev/terraform.tfvars"): dev,
        PurePosixPath("env/prod/terraform.tfvars"): prod,
    }
    findings = NoUnreachableEnvironmentDefault.check_project(_ROOT, sources | (extra or {}))
    assert all(finding.path == _ROOT / "variables.tf" for finding in findings)
    return [finding.line for finding in findings]


def test_documented_examples() -> None:
    spec = NoUnreachableEnvironmentDefault.native_spec()
    assert spec is not None

    def analyze(root: Path, _focus: Path) -> list[ExampleFinding]:
        return [
            ExampleFinding(d.path, d.line, d.col, d.code, d.message)
            for d in NoUnreachableEnvironmentDefault.check_project(
                root, {PurePosixPath(path.relative_to(root)): path.read_text() for path in root.rglob("*.tf*")}
            )
        ]

    assert verify_examples(spec.examples, analyze, expected_code="SARJ274") == 2


def test_reports_only_defaults_that_no_environment_uses(subtests: pytest.Subtests) -> None:
    switch = 'variable "on" {\n  type    = bool\n  default = false\n}\n'
    hosts = 'variable "hosts" {\n  type    = list(string)\n  default = []\n}\n'
    sizes = 'variable "sizes" {\n  type    = object({ a = optional(string) })\n  default = {}\n}\n'
    for case, declaration, dev, prod, reported in [
        ("own-value-everywhere", _DECLARATION, _DEV, _PROD, True),
        ("null-default", _DECLARATION.replace('""', "null"), _DEV, _PROD, True),
        ("one-environment-uses-the-default", _DECLARATION, _DEV, "", False),
        ("default-is-one-environments-value", _DECLARATION, _DEV, 'host = ""\n', False),
        ("one-value-everywhere", _DECLARATION, _DEV, _DEV, False),
        ("already-required", _DECLARATION.replace('  default = ""\n', ""), _DEV, _PROD, False),
        ("switch", switch, "on = true\n", "on = false\n", False),
        ("collection", hosts, 'hosts = ["a"]\n', 'hosts = [\n  "b",\n]\n', True),
        ("collection-default-in-use", hosts.replace("[]", '["a"]'), 'hosts = [\n  "a",\n]\n', 'hosts = ["b"]\n', False),
        (
            "set-order",
            hosts.replace("list(", "set(").replace("[]", '["a", "b"]'),
            'hosts = ["b", "a"]\n',
            'hosts = ["c"]\n',
            False,
        ),
        ("omitted-optional-field", sizes, "sizes = { a = null }\n", 'sizes = { a = "x" }\n', False),
        ("null-for-optional-fields", sizes.replace("{}", "null"), "sizes = {}\n", 'sizes = { a = "x" }\n', True),
        (
            "nested-set",
            hosts.replace("list(string)", "list(set(string))").replace("[]", '[["a"]]'),
            'hosts = [["b"]]\n',
            'hosts = [["c"]]\n',
            False,
        ),
        ("template", _DECLARATION, 'host = "${local.x}"\n', _PROD, False),
        (
            "null-means-default",
            _DECLARATION.replace("  type ", "  nullable = false\n  type "),
            "host = null\n",
            _PROD,
            False,
        ),
        (
            "suppressed",
            _DECLARATION.replace("{", "{ # sarj-noqa: SARJ274 -- local runs have no tfvars", 1),
            _DEV,
            _PROD,
            False,
        ),
    ]:
        with subtests.test(case):
            assert _lines(declaration, dev, prod) == ([1] if reported else [])


def test_skips_roots_where_the_default_may_be_in_use(subtests: pytest.Subtests) -> None:
    for case, path, text in [
        ("generated-environment", "env/staging/terraform.tfvars", "# generated, do not edit\n"),
        ("deeply-nested-environment", "env/eu/west/live/staging.tfvars", 'region = "eu"\n'),
        ("example-inputs", "examples/small.tfvars", 'host = "small"\n'),
        ("called-as-module", "other/main.tf", 'module "copy" {\n  source = "../"\n}\n'),
        ("terraform-test", "tests/plan.tftest.hcl", 'run "plan" {}\n'),
        ("environment-without-inputs", "envs.json", '{"dev": {}, "prod": {}, "staging": {}}'),
        ("auto-loaded-baseline", "terraform.tfvars", 'host = "local"\n'),
        ("override-file", "main_override.tf", "locals { size = 3 }\n"),
    ]:
        with subtests.test(case):
            assert _lines(_DECLARATION, _DEV, _PROD, {PurePosixPath(path): text}) == []
