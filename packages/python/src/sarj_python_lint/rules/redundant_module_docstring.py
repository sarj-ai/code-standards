from __future__ import annotations

import ast
from typing import TYPE_CHECKING, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._docstrings import docstring_expression
from sarj_python_lint.rules.no_unnecessary_docstring import module_docstring_consumed


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


@final
class RedundantModuleDocstring(Rule):
    id: str = "redundant-module-docstring"
    code: str = "SARJ099"
    documentation = RuleDocumentation(
        summary="Delete top-of-file module docstrings without a detected runtime or documentation consumer.",
        rationale="Module prose creates a second maintenance surface; names and code structure should explain the implementation, and carry its hidden constraints.",
        remediation="Delete the module docstring. Preserve legal notices as comments, express ordinary meaning through names and types, and move a necessary hidden constraint into a name, type, helper or assertion, or into documentation. Keep externally consumed documentation with an explained exact-code exception.",
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.SAFE,
        aliases=("module-docstring-restates-path",),
        limitations=(
            "The historical rule ID is retained for compatibility, but every unconsumed module docstring is checked, including multiline prose, tests, special modules, stubs and executable scripts.",
            "Generated files, doctests, explicit __doc__/help/getdoc consumers and exact SARJ099 suppressions are excluded. Module consumer analysis is shared with SARJ420; when both rules are selected, SARJ099 takes diagnostic precedence.",
            "Safe fixes delete a module docstring only when it is empty or repeats the module name (the folder name for `__init__.py`), with or without words such as `the`, `module`, `package` or `src`. Any other text may explain something, so a person decides whether to delete it or move its meaning into names, types, assertions or documentation.",
            "Safe fixes also need a standalone docstring, and only apply when SARJ420 also confirms no detected consumer. Visible dynamic namespace or frame observation, module escapes, adjacent strings, comments within the expression, same-line code and trailing comments prevent fixes.",
            "A fix must retain source encoding and shebang interpretation. Unknown external documentation consumers require an explained local exception; classes and callable documentation remain owned by SARJ420.",
            "Imports of __main__ or pydoc conservatively withhold module fixes because they can publish the module or its help. They do not establish that an imported __main__ is the current module, so diagnostics still require an explicit consumer proof or exception.",
            "Legal/license notices are never automatically deleted. Keep their text as comments when removing the surrounding module docstring manually.",
        ),
        examples={
            "module-prose": RuleExample(
                title="Delete the module's implementation walkthrough",
                outcome=ExampleOutcome.MATCH,
                files={"app/service.py": '"""Service entry points.\n\nCoordinates requests.\n"""\nVALUE = 1\n'},
                focus_path="app/service.py",
                expected_count=1,
                public=True,
            ),
            "module-consumer": RuleExample(
                title="Keep a module description consumed at runtime",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/service.py": '"""Service command help."""\nDESCRIPTION = __doc__\n'},
                focus_path="app/service.py",
                expected_count=0,
                public=True,
            ),
            "safe-autofix-subset": RuleExample(
                title="A docstring that repeats the module name has a convergent deletion fix",
                outcome=ExampleOutcome.MATCH,
                files={"app/service.py": '"""Service module."""\nVALUE = 1\n'},
                fixed_files={"app/service.py": "VALUE = 1\n"},
                focus_path="app/service.py",
                expected_count=1,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        tree = context.tree
        if context.generated or tree is None:
            return []
        expression = docstring_expression(tree)
        if expression is None or ">>>" in (ast.get_docstring(tree, clean=False) or ""):
            return []
        if module_docstring_consumed(context) or context.suppressions.is_suppressed(
            expression.end_lineno or expression.lineno, self.code
        ):
            return []
        return [
            Diagnostic(
                path=context.path,
                line=expression.lineno,
                col=expression.col_offset + 1,
                code=self.code,
                message=self.description,
                severity=Severity.ERROR,
            )
        ]
