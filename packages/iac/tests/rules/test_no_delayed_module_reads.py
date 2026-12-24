from pathlib import Path, PurePosixPath

import pytest
from sarj_rule_contracts.examples import ExampleFinding, verify_examples

from sarj_iac_lint.rules.no_delayed_module_reads import NoDelayedModuleReads


_CALLER = 'module "child" {\n source = "./child"\n depends_on = [example_service.enabled]\n}\n'
_READ = 'data "example_secret" "key" { name = "key" }\n'


def test_documented_examples() -> None:
    spec = NoDelayedModuleReads.native_spec()
    assert spec is not None

    def analyze(root: Path, _focus: Path) -> list[ExampleFinding]:
        return [
            ExampleFinding(d.path, d.line, d.col, d.code, d.message)
            for d in NoDelayedModuleReads.check_project(
                root, {PurePosixPath(path.relative_to(root)): path.read_text() for path in root.rglob("*.tf")}
            )
        ]

    assert verify_examples(spec.examples, analyze, expected_code="SARJ271") == 2


def test_only_a_module_with_data_sources_and_an_order_is_reported(subtests: pytest.Subtests) -> None:
    for case, caller, child, reported in [
        ("reads-a-secret", _CALLER, _READ, True),
        (
            "ordered-by-reference",
            _CALLER.replace("depends_on =", "wait_for =").replace("[", "").replace("]", ""),
            _READ + 'variable "wait_for" {}\n',
            False,
        ),
        ("empty-list", _CALLER.replace("[example_service.enabled]", "[]"), _READ, False),
        (
            "waits-for-data-sources-only",
            _CALLER.replace("example_service.enabled", 'data.example_zone.main, data.example_zone.all["a"]'),
            _READ,
            False,
        ),
        (
            "waits-for-a-resource-too",
            _CALLER.replace("example_service.enabled", "data.example_zone.main, example_service.enabled"),
            _READ,
            True,
        ),
        ("no-data-source", _CALLER, 'resource "example_account" "agent" {}\n', False),
        (
            "only-a-check-reads",
            _CALLER,
            'check "live" {\n data "example_page" "home" {}\n assert {\n  condition = data.example_page.home.ok\n  error_message = "down"\n }\n}\n',
            False,
        ),
        ("ephemeral-value", _CALLER, 'ephemeral "example_secret" "key" { name = "key" }\n', False),
        ("external-module", _CALLER.replace("./child", "vendor/child/example"), _READ, False),
        (
            "suppressed",
            _CALLER.replace("enabled]", "enabled] # sarj-noqa: SARJ271 -- the read needs the service"),
            _READ,
            False,
        ),
    ]:
        with subtests.test(case):
            sources = {PurePosixPath("main.tf"): caller, PurePosixPath("child/main.tf"): child}
            findings = NoDelayedModuleReads.check_project(Path("/example"), sources)
            assert [(d.path, d.line) for d in findings] == ([(Path("/example/main.tf"), 3)] if reported else [])


def test_data_sources_of_nested_modules_are_named_and_counted() -> None:
    sources = {
        PurePosixPath("main.tf"): _CALLER,
        PurePosixPath("child/main.tf"): _READ + 'module "inner" { source = "./inner" }\n',
        PurePosixPath("child/inner/main.tf"): 'data "example_zone" "main" {}\n',
    }
    [finding] = NoDelayedModuleReads.check_project(Path("/example"), sources)
    assert "(2, such as data.example_secret.key)" in finding.message
    sources[PurePosixPath("child/main.tf")] = 'module "inner" { source = "./inner" }\n'
    [finding] = NoDelayedModuleReads.check_project(Path("/example"), sources)
    assert "(1, such as module.inner.data.example_zone.main)" in finding.message


def test_override_files_do_not_hide_the_finding() -> None:
    sources = {
        PurePosixPath("main.tf"): _CALLER,
        PurePosixPath("child/main.tf"): _READ,
        PurePosixPath("child/override.tf"): "locals { size = 3 }\n",
    }
    assert len(NoDelayedModuleReads.check_project(Path("/example"), sources)) == 1
