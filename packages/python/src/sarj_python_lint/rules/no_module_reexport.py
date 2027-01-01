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
from sarj_python_lint.rules._first_party import is_first_party_module
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._first_party import FirstPartyFacts


_MODELS = "class Invoice:\n    pass\n"
_STORE = "class InvoiceStore:\n    def load(self) -> Invoice:\n        return Invoice()\n"


@final
class NoModuleReexport(Rule):
    id = "no-module-reexport"
    code = "SARJ866"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Import a name from the module that defines it, not through another module that re-exports it.",
        rationale=(
            "`from models import Invoice as Invoice` inside a service module gives `Invoice` a second import path. "
            "Callers that need only the model then load the service and everything it imports, which hides the real "
            "dependency and leads to import cycles. A patch or a move applied to one path misses the other."
        ),
        remediation=(
            "Drop the `as` alias and import the name from its own module in each caller. basedpyright's "
            "`reportPrivateLocalImportUsage` then lists every caller that still uses the old path. Keep the alias with "
            "a reasoned suppression when code outside the repository imports this path."
        ),
        category=RuleCategory.ARCHITECTURE,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Only a same-name alias in a top-level `from` import of first-party code is reported.",
            (
                "`__init__.py`, modules that contain nothing but imports, tests, test support and generated files are "
                "excluded, because re-exporting is their purpose or pytest needs it."
            ),
            "Callers are not searched, so a re-export that nothing uses is reported as well.",
            "There is no autofix, because the callers are in other files.",
        ),
        examples={
            "service-reexports-model": RuleExample(
                title="A store module re-exports the model it uses",
                outcome=ExampleOutcome.MATCH,
                files={
                    "models.py": _MODELS,
                    "store.py": f"from models import Invoice as Invoice\n\n\n{_STORE}",
                },
                focus_path="store.py",
                expected_count=1,
                public=True,
            ),
            "service-imports-model": RuleExample(
                title="The store imports the model for its own use",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "models.py": _MODELS,
                    "store.py": f"from models import Invoice\n\n\n{_STORE}",
                },
                focus_path="store.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        path = context.path
        tree = context.tree
        if tree is None or context.generated or _may_reexport(path) or _only_imports(tree):
            return []
        facts = context.session.first_party
        return [
            Diagnostic(
                path=path,
                line=alias.lineno,
                col=alias.col_offset + 1,
                code=self.code,
                message=(
                    f"`{alias.name} as {alias.name}` gives this name a second import path. "
                    f"Drop the alias and let callers import `{alias.name}` from `{'.' * node.level}{node.module or ''}`."
                ),
            )
            for node in tree.body
            if isinstance(node, ast.ImportFrom)
            for alias in node.names
            if alias.asname == alias.name and _is_first_party(node, path, facts)
        ]


def _may_reexport(path: Path) -> bool:
    return path.suffix != ".py" or path.name == "__init__.py" or is_test_path(path) or is_test_support_path(path)


def _only_imports(tree: ast.Module) -> bool:
    return all(
        isinstance(node, (ast.Import, ast.ImportFrom))
        or (isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant))
        for node in tree.body
    )


def _is_first_party(node: ast.ImportFrom, path: Path, facts: FirstPartyFacts) -> bool:
    if node.level or node.module is None:
        return True
    top = node.module.partition(".")[0]
    return (
        (path.parent / f"{top}.py").is_file()
        or _is_inside_import_root(path, top)
        or is_first_party_module(node.module, path, facts=facts)
    )


def _is_inside_import_root(path: Path, top: str) -> bool:
    return any(
        parent.name == top and not (parent.parent / "__init__.py").exists() for parent in path.resolve().parents[:-1]
    )
