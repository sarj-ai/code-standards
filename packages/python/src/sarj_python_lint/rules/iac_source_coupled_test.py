from __future__ import annotations

import ast
from typing import TYPE_CHECKING, ClassVar, final, override

from sarj_python_lint.rule_base import (
    Diagnostic,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules.no_raw_source_text_test_oracle import (
    IAC_JSON_SOURCE_SUFFIXES,
    FunctionAnalyzer,
    ephemeral_fixture_names,
    module_source_path_tuples,
    top_level_test_functions,
)


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


IAC_SOURCE_SUFFIXES = (".hcl", ".tf", ".tfvars", ".tftest.hcl", *IAC_JSON_SOURCE_SUFFIXES)


@final
class IacSourceCoupledTest(Rule):
    id = "iac-source-coupled-test"
    code = "SARJ412"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Test uses raw Terraform/HCL text as an infrastructure-behavior oracle.",
        rationale=(
            "Substring and regex checks can pass on comments, formatting, or unreachable Terraform configuration "
            "without proving the plan or deployed behavior."
        ),
        remediation=(
            "Assert on parsed configuration, Terraform test or rendered plan/state JSON, provider state, or runtime behavior. "
            "When exact source representation is the contract, suppress the assertion with that rationale."
        ),
        category=RuleCategory.TESTING,
        limitations=(
            "The rule follows local aliases, path collections, context-managed reads, common normalization, and direct comprehension reads unpacked from stable module-level path tuples; interprocedural flows remain unreported.",
            "Files produced beneath recognized temporary-directory fixtures, or beneath an unnamed, never overridden same-module fixture that only returns such paths, are generated outputs and remain unreported.",
            "The Python detector currently owns Terraform and HCL suffixes; YAML remains with the general source-coupled rule.",
            "Fixture, golden, and snapshot paths are treated as deliberate representation contracts; other packaging, formatter, and compatibility contracts require an exact suppression.",
            "Lambda bodies and unconsumed generators are not inferred. Comprehension targets and match captures cannot inherit stale outer source provenance; proven builtin all/any line-content checks remain in scope.",
            "Exact byte copies into proven temporary outputs and same-path byte preservation following a visible write_bytes of the compared named value remain unreported. Fixed-source byte equality and unproven or overwritten writes still require an exact representation-contract suppression.",
        ),
        examples={
            "rendered-plan-contract": RuleExample(
                title="Assert on structured Terraform plan behavior",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "tests/test_policy.py": "import json\n\ndef test_policy(rendered_plan_json: str):\n"
                    "    plan = json.loads(rendered_plan_json)\n"
                    "    changes = plan['resource_changes']\n"
                    "    assert changes[0]['change']['actions'] == ['create']\n"
                },
                focus_path="tests/test_policy.py",
                expected_count=0,
                public=True,
            ),
            "terraform-substring-contract": RuleExample(
                title="Do not prove Terraform behavior with a substring",
                outcome=ExampleOutcome.MATCH,
                files={
                    "tests/test_policy.py": "from pathlib import Path\n\ndef test_policy():\n    source = Path('main.tf').read_text()\n    assert 'prevent_destroy = true' in source\n"
                },
                focus_path="tests/test_policy.py",
                expected_count=1,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        path = context.path
        if not is_test_path(path) or context.generated:
            return []
        tree = context.tree
        if not isinstance(tree, ast.Module):
            return []
        imports = context.module_imports
        source_lines = context.source_lines
        module_tuples = module_source_path_tuples(tree, imports, IAC_SOURCE_SUFFIXES)
        ephemeral_fixtures = ephemeral_fixture_names(tree, imports)
        assertions = [
            assertion
            for function, unittest_style in top_level_test_functions(tree, imports)
            for assertion in FunctionAnalyzer(
                IAC_SOURCE_SUFFIXES,
                module_path_tuples=module_tuples,
                module_paths=frozenset(),
                module_glob_roots=None,
                generated_json=False,
                is_method=False,
                ephemeral_fixtures=ephemeral_fixtures,
                imports=imports,
                suppression_code=self.code,
                suppression_lines=source_lines,
                unittest_style=unittest_style,
            ).analyze(function)
        ]
        return [
            Diagnostic(
                path=path,
                line=assertion.lineno,
                col=assertion.col_offset + 1,
                code=self.code,
                severity=Severity.ERROR,
                message=(
                    "raw Terraform/HCL text is being used to infer infrastructure behavior; assert on parsed configuration, "
                    "rendered plan or state, provider state, or runtime behavior instead."
                ),
            )
            for assertion in assertions
        ]
