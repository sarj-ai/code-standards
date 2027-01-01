import ast
from collections.abc import Sequence
from typing import TYPE_CHECKING, NamedTuple, final, override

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
from sarj_python_lint.rules._first_party import has_first_party_source, is_first_party_module
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from collections.abc import Collection
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._first_party import FirstPartyFacts


_MODELS = "class Invoice:\n    pass\n"
_STORE = "class InvoiceStore:\n    def load(self) -> Invoice:\n        return Invoice()\n"


class _Reexport(NamedTuple):
    node: ast.alias | ast.stmt
    name: str
    text: str
    source: str


@final
class NoModuleReexport(Rule):
    id = "no-module-reexport"
    code = "SARJ866"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Import a name from the module that defines it, not through another module that re-exports it.",
        rationale=(
            "`from models import Invoice as Invoice` inside a service module gives `Invoice` a second import path, and "
            "so does `Invoice = models.Invoice`. "
            "Callers that need only the model then load the service and everything it imports, which hides the real "
            "dependency and leads to import cycles. A patch or a move applied to one path misses the other."
        ),
        remediation=(
            "Drop the alias or the assignment and import the name from its own module in each caller. basedpyright's "
            "`reportPrivateLocalImportUsage` then lists every caller that still uses the old path. Keep the alias with "
            "a reasoned suppression when code outside the repository imports this path."
        ),
        category=RuleCategory.ARCHITECTURE,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Only a same-name alias in a top-level `from` import of first-party code, and a top-level "
                "`Name = module.Name` on an imported first-party module, are reported. An assignment that renames the "
                "value or reads it from a class or an object is not."
            ),
            (
                "`__init__.py`, modules that contain nothing but imports and re-exports, tests, test support and generated files are "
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
            "service-assigns-model": RuleExample(
                title="A store module re-exports the model through an assignment",
                outcome=ExampleOutcome.MATCH,
                files={
                    "models.py": _MODELS,
                    "store.py": f"import models\n\n\nInvoice = models.Invoice\n\n\n{_STORE}",
                },
                focus_path="store.py",
                expected_count=1,
                public=True,
                scenario="assignment",
            ),
            "service-assigns-new-constant": RuleExample(
                title="The store derives its own constant from a class",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "models.py": "class Limits:\n    PAGE_SIZE = 50\n",
                    "store.py": (
                        "from models import Limits\n\n\nPAGE_SIZE = Limits.PAGE_SIZE\n\n\n"
                        "def pages(total: int) -> int:\n    return -(-total // PAGE_SIZE)\n"
                    ),
                },
                focus_path="store.py",
                expected_count=0,
                public=True,
                scenario="assignment",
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
        if tree is None or context.generated or _may_reexport(path):
            return []
        facts = context.session.first_party
        assigned = _assigned(tree, path, facts)
        if _only_imports(tree, {reexport.node for reexport in assigned}):
            return []
        return [
            Diagnostic(
                path=path,
                line=reexport.node.lineno,
                col=reexport.node.col_offset + 1,
                code=self.code,
                message=(
                    f"`{reexport.text}` gives this name a second import path. "
                    f"Drop it and let callers import `{reexport.name}` from `{reexport.source}`."
                ),
            )
            for reexport in (*_aliased(tree, path, facts), *assigned)
        ]


def _aliased(tree: ast.Module, path: Path, facts: FirstPartyFacts) -> list[_Reexport]:
    return [
        _Reexport(alias, alias.name, f"{alias.name} as {alias.name}", _source(node))
        for node in tree.body
        if isinstance(node, ast.ImportFrom)
        for alias in node.names
        if alias.asname == alias.name and _is_first_party(node, path, facts)
    ]


def _assigned(tree: ast.Module, path: Path, facts: FirstPartyFacts) -> list[_Reexport]:
    found: list[_Reexport] = []
    modules: dict[str, str] | None = None
    for node in tree.body:
        match node:
            case (
                ast.Assign(targets=[ast.Name(id=name)], value=ast.Attribute(value=ast.Name(id=owner), attr=attribute))
                | ast.AnnAssign(target=ast.Name(id=name), value=ast.Attribute(value=ast.Name(id=owner), attr=attribute))
            ) if name == attribute:
                if modules is None:
                    modules = _imported_modules(tree, path, facts)
                if (source := modules.get(owner)) is not None:
                    found.append(_Reexport(node, name, f"{name} = {owner}.{name}", source))
            case _:
                pass
    return found


def _imported_modules(tree: ast.Module, path: Path, facts: FirstPartyFacts) -> dict[str, str]:
    modules: dict[str, str] = {}
    for node in tree.body:
        match node:
            case ast.Import():
                modules |= _plain_imports(node, path, facts)
            case ast.ImportFrom():
                modules |= _modules_imported_from(node, path, facts)
            case _:
                pass
    return modules


def _plain_imports(node: ast.Import, path: Path, facts: FirstPartyFacts) -> dict[str, str]:
    return {
        alias.asname or alias.name: alias.name
        for alias in node.names
        if (alias.asname or "." not in alias.name) and _is_first_party_name(alias.name, path, facts)
    }


def _modules_imported_from(node: ast.ImportFrom, path: Path, facts: FirstPartyFacts) -> dict[str, str]:
    source = _source(node)
    prefix = source if source.endswith(".") else f"{source}."
    return {
        alias.asname or alias.name: f"{prefix}{alias.name}"
        for alias in node.names
        if _is_module(node, alias.name, path, facts)
    }


def _is_module(node: ast.ImportFrom, name: str, path: Path, facts: FirstPartyFacts) -> bool:
    segments = [*(node.module.split(".") if node.module else ()), name]
    parents = path.resolve().parents
    if node.level:
        return _declares_module(parents[node.level - 1], segments)
    import_roots = (parents[0], *(parent.parent for parent in parents[:-1] if parent.name == segments[0]))
    return any(_declares_module(root, segments) for root in import_roots) or has_first_party_source(
        ".".join(segments), path, facts=facts
    )


def _declares_module(root: Path, segments: Sequence[str]) -> bool:
    target = root.joinpath(*segments)
    return target.with_suffix(".py").is_file() or (target / "__init__.py").is_file()


def _source(node: ast.ImportFrom) -> str:
    return f"{'.' * node.level}{node.module or ''}"


def _may_reexport(path: Path) -> bool:
    return path.suffix != ".py" or path.name == "__init__.py" or is_test_path(path) or is_test_support_path(path)


def _only_imports(tree: ast.Module, reexports: Collection[ast.AST]) -> bool:
    return all(
        isinstance(node, (ast.Import, ast.ImportFrom))
        or node in reexports
        or (isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant))
        for node in tree.body
    )


def _is_first_party(node: ast.ImportFrom, path: Path, facts: FirstPartyFacts) -> bool:
    return bool(node.level) or node.module is None or _is_first_party_name(node.module, path, facts)


def _is_first_party_name(module: str, path: Path, facts: FirstPartyFacts) -> bool:
    top = module.partition(".")[0]
    return (
        (path.parent / f"{top}.py").is_file()
        or _is_inside_import_root(path, top)
        or is_first_party_module(module, path, facts=facts)
    )


def _is_inside_import_root(path: Path, top: str) -> bool:
    return any(
        parent.name == top and not (parent.parent / "__init__.py").exists() for parent in path.resolve().parents[:-1]
    )
