import ast
from collections import defaultdict
from dataclasses import dataclass
from typing import TYPE_CHECKING, ClassVar, Final, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    ProjectRule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._ast_index import children as child_nodes, walk as walk_ast
from sarj_python_lint.rules._model_scope import declared_config_keys, module_config_constants, mutates_itself
from sarj_python_lint.rules._paths import is_generated, is_test_path, is_test_support_path
from sarj_python_lint.rules._project_index import SymbolRef


if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._project_index import ClassSummary, ProjectIndexSet, SourceUnit


_MAX_ANCESTRY: Final = 8
_MODEL_BASES: Final = frozenset(
    {
        SymbolRef("pydantic", "BaseModel"),
        SymbolRef("pydantic.main", "BaseModel"),
    }
)
_VALIDATING_CONSTRUCTORS: Final = frozenset(
    {"model_construct", "model_validate", "model_validate_json", "model_validate_strings"}
)
_MUTABILITY_KEYS: Final = frozenset({"frozen", "validate_assignment", "**"})
_MUTATING_METHODS: Final = frozenset(
    {
        "add",
        "append",
        "clear",
        "discard",
        "extend",
        "insert",
        "pop",
        "popitem",
        "remove",
        "setdefault",
        "sort",
        "update",
    }
)

_MODELS = """\
from datetime import datetime

from pydantic import BaseModel


class RetryUpdate(BaseModel):
    status: str | None = None
    retry_at: datetime | None = None
"""
_BAD = """\
from datetime import datetime

from app.models import RetryUpdate


def plan_retry(status: str, attempts: int, limit: int, next_retry_at: datetime) -> RetryUpdate:
    update = RetryUpdate(status=status)
    if attempts < limit:
        update.retry_at = next_retry_at
        update.status = "queued"
    else:
        update.retry_at = None
    return update
"""
_GOOD = """\
from datetime import datetime

from app.models import RetryUpdate


def plan_retry(status: str, attempts: int, limit: int, next_retry_at: datetime) -> RetryUpdate:
    if attempts < limit:
        return RetryUpdate(status="queued", retry_at=next_retry_at)
    return RetryUpdate(status=status, retry_at=None)
"""
_PACKAGE = '"""Application."""\n'


type _Function = ast.FunctionDef | ast.AsyncFunctionDef


@dataclass(frozen=True, slots=True)
class _Fresh:
    name: str
    model: str
    value: ast.Call

    @property
    def copied(self) -> bool:
        return isinstance(self.value.func, ast.Attribute) and self.value.func.attr == "model_copy"


@dataclass(frozen=True, slots=True)
class _Patch:
    fresh: _Fresh
    writes: tuple[ast.Attribute, ...]


@final
class NoFieldWriteAfterConstruction(ProjectRule):
    id = "no-field-write-after-construction"
    code = "SARJ774"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Build a Pydantic model with its final values instead of patching it after construction.",
        rationale=(
            "A model that a function constructs, validates or copies and then patches with attribute writes is "
            "never seen in its final state by validation: the writes skip field validators unless the model "
            "validates assignment, and they add fields to `model_fields_set`, which `exclude_unset` dumps and patch "
            "stores read as 'write this column'. The writes also keep the model from being frozen, so every holder "
            "of it can change it later."
        ),
        remediation=(
            "Compute the values first and pass them to the constructor or `model_validate`, one construction per "
            "branch when the values differ, so the model is validated once in its final state and can be frozen. "
            "For a nested field of a copied model, copy the nested model with its new value and pass it in the "
            "same construction."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Reports an attribute write (`x.field = ...`, `x.field += ...` or a deeper `x.a.b = ...`) on a "
                "local name that the same function binds once to a first-party Pydantic model call, "
                "`Model.model_validate*(...)`/`model_construct(...)` or `<expr>.model_copy(...)`. Models are "
                "resolved through the project index; without one nothing is reported."
            ),
            (
                "Skipped: models whose configuration (own or inherited) declares `frozen` or `validate_assignment`, "
                "or spreads a shared config; models whose own methods assign `self` attributes; locals whose "
                "fields the function also mutates in place (`x.items.append(...)`, `x.items[k] = ...`), which are "
                "accumulators; and writes in the branches of an `if`/`elif` chain without a final `else`, the "
                "set-only-when idiom of patch models where passing the default would mark the field as set for "
                "`exclude_unset`. That last case is still reported on a `model_copy(...)`: the changed fields can "
                "go in `update=`, which marks only those fields as set."
            ),
            "Tests, test support and generated files are skipped. One diagnostic per patched local name.",
        ),
        examples={
            "patched-after-construction": RuleExample(
                title="A retry update is built and then patched field by field",
                outcome=ExampleOutcome.MATCH,
                files={"app/__init__.py": _PACKAGE, "app/models.py": _MODELS, "app/retry.py": _BAD},
                focus_path="app/retry.py",
                expected_count=1,
                public=True,
            ),
            "built-once-per-branch": RuleExample(
                title="Each branch builds the update with its final values",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/__init__.py": _PACKAGE, "app/models.py": _MODELS, "app/retry.py": _GOOD},
                focus_path="app/retry.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        project = self.project_indexes
        tree = context.tree
        if (
            project is None
            or tree is None
            or not _production(context.path, context.source)
            or (unit := project.unit(context.path)) is None
        ):
            return []
        findings: list[Diagnostic] = []
        for function in _functions(tree):
            for patch in _patched_locals(function, project, unit):
                first = patch.writes[0]
                if context.suppressions.is_suppressed(first.lineno, self.code):
                    continue
                fields = ", ".join(dict.fromkeys(ast.unparse(write) for write in patch.writes))
                findings.append(
                    Diagnostic(
                        path=context.path,
                        line=first.lineno,
                        col=first.col_offset + 1,
                        code=self.code,
                        severity=Severity.ERROR,
                        message=(
                            f"`{patch.fresh.name}` is a fresh `{patch.fresh.model}` patched after construction "
                            f"({fields}); pass the final values to the construction (one per branch) so the model "
                            "is validated once and can be frozen."
                        ),
                    )
                )
        return findings


def _production(path: Path, source: str) -> bool:
    return not (path.suffix == ".pyi" or is_test_path(path) or is_test_support_path(path) or is_generated(path, source))


def _functions(tree: ast.Module) -> Iterator[_Function]:
    for node in walk_ast(tree):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            yield node


def _patched_locals(function: _Function, project: ProjectIndexSet, unit: SourceUnit) -> Iterator[_Patch]:
    scope = list(_own_scope(function))
    fresh_locals = _fresh_locals(scope, project, unit)
    optional = _optional_writes(scope)
    writes: defaultdict[str, list[ast.Attribute]] = defaultdict(list)
    for node in scope:
        for target in _written_attributes(node):
            fresh = fresh_locals.get(_root(target) or "")
            if (
                fresh is not None
                and target.lineno > fresh.value.lineno
                and (fresh.copied or id(target) not in optional)
            ):
                writes[fresh.name].append(target)
    for name, targets in writes.items():
        yield _Patch(fresh_locals[name], tuple(sorted(targets, key=lambda target: (target.lineno, target.col_offset))))


def _own_scope(function: _Function) -> Iterator[ast.AST]:
    pending: list[ast.AST] = list(function.body)
    while pending:
        node = pending.pop()
        yield node
        if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef | ast.Lambda):
            pending.extend(child_nodes(node))


def _fresh_locals(scope: Sequence[ast.AST], project: ProjectIndexSet, unit: SourceUnit) -> dict[str, _Fresh]:
    stores = _store_counts(scope)
    accumulated = _accumulated_roots(scope)
    fresh_locals: dict[str, _Fresh] = {}
    for node in scope:
        match node:
            case (
                ast.Assign(targets=[ast.Name(id=name)], value=ast.Call() as value)
                | ast.AnnAssign(target=ast.Name(id=name), value=ast.Call() as value)
            ) if (
                stores[name] == 1
                and name not in accumulated
                and (model := _fresh_model(value, project, unit)) is not None
            ):
                fresh_locals[name] = _Fresh(name, model, value)
            case _:
                continue
    return fresh_locals


def _store_counts(scope: Sequence[ast.AST]) -> defaultdict[str, int]:
    stores: defaultdict[str, int] = defaultdict(int)
    for node in scope:
        match node:
            case ast.Name(id=name, ctx=ast.Store() | ast.Del()):
                stores[name] += 1
            case ast.Global(names=names) | ast.Nonlocal(names=names):
                for name in names:
                    stores[name] += 2
            case _:
                continue
    return stores


def _accumulated_roots(scope: Sequence[ast.AST]) -> set[str]:
    roots: set[str] = set()
    for node in scope:
        match node:
            case ast.Call(func=ast.Attribute(value=ast.Attribute() as receiver, attr=method)) if (
                method in _MUTATING_METHODS
            ):
                root = _root(receiver)
            case ast.Subscript(value=ast.Attribute() as receiver, ctx=ast.Store() | ast.Del()):
                root = _root(receiver)
            case _:
                continue
        if root is not None:
            roots.add(root)
    return roots


def _root(target: ast.Attribute) -> str | None:
    node: ast.expr = target
    while isinstance(node, ast.Attribute):
        node = node.value
    return node.id if isinstance(node, ast.Name) else None


def _fresh_model(value: ast.Call, project: ProjectIndexSet, unit: SourceUnit) -> str | None:
    match value.func:
        case ast.Attribute(attr="model_copy"):
            return "model_copy(...)"
        case ast.Attribute(value=owner, attr=attr) if attr in _VALIDATING_CONSTRUCTORS:
            expression = owner
        case ast.Name() | ast.Attribute():
            expression = value.func
        case _:
            return None
    summary = project.class_for(unit, expression)
    if summary is None or not _mutable_model(project, summary, _MAX_ANCESTRY):
        return None
    return ast.unparse(expression)


def _mutable_model(project: ProjectIndexSet, summary: ClassSummary, depth: int) -> bool:
    source = project.source_unit(summary.symbol.module)
    if depth == 0 or source is None or source.tree is None:
        return False
    declaration = _declaration(source.tree, summary.symbol.name)
    if (
        declaration is None
        or not _MUTABILITY_KEYS.isdisjoint(
            declared_config_keys(declaration, module_configs=module_config_constants(source.tree))
        )
        or mutates_itself(declaration)
    ):
        return False
    reaches_model = False
    for base in summary.bases:
        if base not in _MODEL_BASES and not _mutable_parent(project, base, depth):
            return False
        reaches_model = True
    return reaches_model


def _declaration(tree: ast.Module, name: str) -> ast.ClassDef | None:
    return next((node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == name), None)


def _mutable_parent(project: ProjectIndexSet, base: SymbolRef, depth: int) -> bool:
    source = project.source_unit(base.module)
    parent = project.class_for(source, ast.Name(id=base.name, ctx=ast.Load())) if source is not None else None
    return parent is not None and _mutable_model(project, parent, depth - 1)


def _optional_writes(scope: Sequence[ast.AST]) -> set[int]:
    return {
        id(target)
        for node in scope
        if isinstance(node, ast.If) and not _ends_in_else(node)
        for statement in node.body
        for target in _written_attributes(statement)
    }


def _ends_in_else(node: ast.If) -> bool:
    match node.orelse:
        case [ast.If() as branch]:
            return _ends_in_else(branch)
        case orelse:
            return bool(orelse)


def _written_attributes(node: ast.AST) -> Iterator[ast.Attribute]:
    match node:
        case ast.Assign(targets=targets):
            for target in targets:
                if isinstance(target, ast.Attribute):
                    yield target
        case ast.AugAssign(target=ast.Attribute() as target) | ast.AnnAssign(target=ast.Attribute() as target):
            yield target
        case _:
            return
