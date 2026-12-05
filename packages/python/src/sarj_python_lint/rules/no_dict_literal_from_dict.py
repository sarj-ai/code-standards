from __future__ import annotations

import ast
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleFile,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


@final
class NoDictLiteralFromDict(Rule):
    id = "no-dict-literal-from-dict"
    code = "SARJ633"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Construct typed objects directly instead of passing a dict literal through from_dict.",
        rationale="Passing a dict literal through from_dict hides the field names and value types from the type checker.",
        remediation="Call the typed constructor with named fields and use typed values for nested objects and enums.",
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "The rule matches call syntax and leaves the receiver class unresolved.",
            "It skips from_dict of a variable, of a call result, or of a dict containing a spread.",
            "It deliberately excludes model_validate, **{...} and validate_python literals.",
            "Test and test-support paths are skipped.",
        ),
        examples=(
            RuleExample(
                example_id="dict-literal-through-from-dict",
                title="A dict literal hides the constructor fields from the type checker",
                outcome=ExampleOutcome.MATCH,
                files=(
                    ExampleFile.python("case.py", 'Body.from_dict({"name": name, "settings": {"type": "disable"}})\n'),
                ),
                focus_path=PurePosixPath("case.py"),
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="typed-constructor",
                title="The typed constructor exposes field names and value types",
                outcome=ExampleOutcome.NO_MATCH,
                files=(
                    ExampleFile.python("case.py", "Body(name=name, settings=Settings(type=SettingsType.DISABLE))\n"),
                ),
                focus_path=PurePosixPath("case.py"),
                expected_count=0,
                public=True,
            ),
        ),
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            "from_dict" not in context.symbol_source
            or context.generated
            or context.tree is None
            or is_test_path(context.path)
            or is_test_support_path(context.path)
        ):
            return []
        findings: list[Diagnostic] = []
        for call in context.nodes(ast.Call):
            match call:
                case ast.Call(
                    func=ast.Attribute(attr="from_dict"), args=[ast.Dict(keys=[_, *_] as keys)], keywords=[]
                ) if all(
                    isinstance(key, ast.Constant) and isinstance(key.value, str) for key in keys
                ) and not context.suppressions.is_suppressed(call.lineno, self.code):
                    findings.append(
                        Diagnostic(
                            path=context.path,
                            line=call.lineno,
                            col=call.col_offset + 1,
                            code=self.code,
                            severity=Severity.WARNING,
                            message=(
                                "Build this object with its typed constructor; a dict literal passed through "
                                "from_dict hides its keys and values from the type checker."
                            ),
                        )
                    )
                case _:
                    continue
        return findings
