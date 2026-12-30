from pathlib import Path, PurePosixPath

import pytest
from sarj_rule_contracts.examples import ExampleFinding, verify_examples

from sarj_iac_lint.module_default_fixes import remove_unused_defaults
from sarj_iac_lint.rules.no_unused_module_default import NoUnusedModuleDefault


_CALLER = 'module "child" {\n source = "./child"\n size = 1\n}\n'
_INPUT = 'variable "size" {\n default = 2\n}\n'


def test_documented_examples() -> None:
    spec = NoUnusedModuleDefault.native_spec()
    assert spec is not None

    def analyze(root: Path, _focus: Path) -> list[ExampleFinding]:
        return [
            ExampleFinding(d.path, d.line, d.col, d.code, d.message)
            for d in NoUnusedModuleDefault.check_project(
                root, {PurePosixPath(path.relative_to(root)): path.read_text() for path in root.rglob("*.tf")}
            )
        ]

    def fix(root: Path, path: Path, source: str) -> str:
        sources = {PurePosixPath(item.relative_to(root)): item.read_text() for item in root.rglob("*.tf")}
        return remove_unused_defaults(root, sources, selected=tuple(sources)).get(
            PurePosixPath(path.relative_to(root)), source
        )

    assert verify_examples(spec.examples, analyze, expected_code="SARJ264", fix=fix) == 2


def test_default_is_reported_only_when_every_caller_overrides_it(subtests: pytest.Subtests) -> None:
    for case, caller, declaration, reported in [
        ("only-caller-sets-it", _CALLER, _INPUT, True),
        ("null-replaces-a-nullable-default", _CALLER.replace("= 1", "= null"), _INPUT, True),
        ("null-default", _CALLER, 'variable "size" {\n default = null\n nullable = true\n}\n', True),
        ("null-means-default", _CALLER, _INPUT.replace(" default", " nullable = false\n default"), False),
        ("already-required", _CALLER, 'variable "size" { type = number }\n', False),
        ("caller-omits-it", _CALLER.replace(" size = 1\n", ""), _INPUT, False),
        ("nobody-calls-the-module", "", _INPUT, False),
        ("external-module", _CALLER.replace("./child", "vendor/child/example"), _INPUT, False),
        ("also-a-root", _CALLER, _INPUT + 'terraform {\n backend "gcs" {}\n}\n', False),
        ("suppressed", _CALLER, _INPUT.replace("{", "{ # sarj-noqa: SARJ264 -- used by another repository", 1), False),
    ]:
        with subtests.test(case):
            sources = {PurePosixPath("main.tf"): caller, PurePosixPath("child/variables.tf"): declaration}
            findings = NoUnusedModuleDefault.check_project(Path("/example"), sources)
            assert [(d.path, d.line) for d in findings] == (
                [(Path("/example/child/variables.tf"), 1)] if reported else []
            )


def test_override_files_leave_the_graph_incomplete() -> None:
    sources = {
        PurePosixPath("main.tf"): _CALLER,
        PurePosixPath("child/variables.tf"): _INPUT,
        PurePosixPath("child/override.tf"): "locals { size = 3 }\n",
    }
    assert NoUnusedModuleDefault.check_project(Path("/example"), sources) == []


@pytest.mark.parametrize(
    ("path", "source"),
    [
        ("child/tests/size.tftest.hcl", 'run "plan" {\n command = plan\n}\n'),
        ("child/checks/unit/size.tftest.hcl", 'run "plan" { command = plan }\n'),
        ("tests/one_line.tftest.hcl", 'run "plan" {\n module { source = "./child" }\n}\n'),
        ("tests/root.tftest.json", '{"run": {"plan": {"module": {"source": "./child"}}}}'),
        ("tests/root.tftest.hcl", 'run "plan" {\n module {\n  source = "./child"\n }\n}\n'),
    ],
)
def test_a_module_with_tests_keeps_its_defaults(path: str, source: str) -> None:
    sources = {
        PurePosixPath("main.tf"): _CALLER,
        PurePosixPath("child/variables.tf"): _INPUT,
        PurePosixPath(path): source,
    }
    assert NoUnusedModuleDefault.check_project(Path("/example"), sources) == []
