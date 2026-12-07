from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, ClassVar, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleFile,
    ExampleOutcome,
    ProjectRule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._ast_names import assigned_values
from sarj_python_lint.rules._imports import ImportIndex
from sarj_python_lint.rules._model_scope import SPREAD, config_entries, field_statements
from sarj_python_lint.rules._paths import is_generated, is_test_path, is_test_support_path
from sarj_python_lint.rules._project_index import SymbolRef


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rule_base import DiagnosticSeverity
    from sarj_python_lint.rules._project_index import ClassSummary, ProjectIndexSet, SourceUnit


_MINIMUM_FIELDS = 6
_MAX_ANCESTRY = 8
_MODEL_BASES = frozenset(
    {
        SymbolRef("pydantic", "BaseModel"),
        SymbolRef("pydantic.main", "BaseModel"),
        SymbolRef("pydantic", "RootModel"),
        SymbolRef("pydantic.root_model", "RootModel"),
    }
)
_PYDANTIC_HOOK_SOURCES = frozenset(
    {"pydantic", "pydantic.functional_validators", "pydantic.deprecated.class_validators", "pydantic.class_validators"}
)
_INPUT_OVERRIDES = frozenset({"__init__", "__new__", "__get_pydantic_core_schema__", "model_validate"})
_PROJECTION_CONFIG = frozenset({"extra", "frozen", "strict"})
_PRODUCER_DECORATORS = frozenset({"dataclasses.dataclass", "typing.final", "typing_extensions.final"})
_RECEIVER_DECORATORS = frozenset({"typing.override", "typing_extensions.override"})
_FIELDS = ("canary", "selection", "description", "intent", "view", "error")
_MODEL = "from pydantic import BaseModel\n\n\nclass CanaryReportEntry(BaseModel):\n" + "".join(
    f"    {name}: str\n" for name in _FIELDS
)
_BAD = (
    "from dataclasses import dataclass\n\nfrom app.report import CanaryReportEntry\n\n\n"
    "@dataclass\nclass Entry:\n"
    + "".join(f"    {name}: str\n" for name in _FIELDS)
    + "\n    def snapshot(self) -> CanaryReportEntry:\n        return CanaryReportEntry(\n"
    + "".join(f"            {name}=self.{name},\n" for name in _FIELDS)
    + "        )\n"
)
_PACKAGE = ExampleFile.python("app/__init__.py", '"""Application."""\n')
_GOOD = _BAD.split("        return CanaryReportEntry(")[0] + (
    "        return CanaryReportEntry.model_validate(self, from_attributes=True)\n"
)


@final
class NoFieldByFieldModelCopy(ProjectRule):
    id = "no-field-by-field-model-copy"
    code = "SARJ772"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Project a model with from_attributes instead of copying six or more fields one by one.",
        rationale=(
            "A constructor call that copies every field as `name=source.name` restates the target's field list at "
            "the call site. A field added to both types is silently dropped until someone extends the copy, and "
            "two types that share every copied field are usually one type, or one embedded in the other."
        ),
        remediation=(
            "Use `Target.model_validate(source, from_attributes=True)`, which reads the same attributes and "
            "validates them; or embed the source type in the target, or merge the two types."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Reports a call to a first-party Pydantic model, by name, `cls` in one of its class methods, or a "
                "module attribute, whose ancestry in the project index reaches BaseModel or RootModel, when the call "
                "has no positional or `**` arguments and every keyword, at least six, is `name=source.name` with "
                "the same source expression."
            ),
            (
                "A call that adds or converts any field is skipped, because from_attributes cannot supply the extra "
                "value. Dataclasses, NamedTuples, third-party classes and plain functions are skipped. Tests and "
                "test support are skipped. Without a project index nothing is reported."
            ),
            (
                "Errors require an instance method's unchanged self from a separately resolved producer class, a "
                "statically named target, and a copy of all declared target fields. Unknown sources, classes in each "
                "other's ancestry, partial copies and models with input-sensitive validation are warnings."
            ),
            (
                "There is no automatic fix: attribute validation can read defaulted fields omitted by the call or "
                "reuse an existing target instance."
            ),
        ),
        examples=(
            RuleExample(
                example_id="snapshot-copies-every-field",
                title="A snapshot copies every field of a twin model",
                outcome=ExampleOutcome.MATCH,
                files=(_PACKAGE, ExampleFile.python("app/report.py", _MODEL), ExampleFile.python("app/entry.py", _BAD)),
                focus_path=PurePosixPath("app/entry.py"),
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="from-attributes",
                title="The snapshot validates the entry's attributes",
                outcome=ExampleOutcome.NO_MATCH,
                files=(
                    _PACKAGE,
                    ExampleFile.python("app/report.py", _MODEL),
                    ExampleFile.python("app/entry.py", _GOOD),
                ),
                focus_path=PurePosixPath("app/entry.py"),
                expected_count=0,
                public=True,
            ),
        ),
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        project = self.project_indexes
        if (
            project is None
            or context.tree is None
            or not _production(context.path, context.source)
            or (unit := project.unit(context.path)) is None
        ):
            return []
        findings: list[Diagnostic] = []
        for copy in _copies(context.tree):
            call = copy.call
            expression = _target_expression(copy.owner, call.func)
            if expression is None or context.suppressions.is_suppressed(call.lineno, self.code):
                continue
            summary = project.class_for(unit, expression)
            if summary is None or not _model_ancestry(project, summary, _MAX_ANCESTRY):
                continue
            target = ast.unparse(expression)
            source = ast.unparse(copy.source)
            findings.append(
                Diagnostic(
                    path=context.path,
                    line=call.lineno,
                    col=call.col_offset + 1,
                    code=self.code,
                    severity=_severity(context, project, unit, summary, copy),
                    message=(
                        f"`{target}(...)` copies {len(call.keywords)} fields one by one from `{source}`; use "
                        f"`{target}.model_validate({source}, from_attributes=True)`, or embed or merge the two types."
                    ),
                )
            )
        return findings


def _production(path: Path, source: str) -> bool:
    return not (path.suffix == ".pyi" or is_test_path(path) or is_test_support_path(path) or is_generated(path, source))


@dataclass(frozen=True, slots=True)
class _Copy:
    owner: ast.ClassDef | None
    call: ast.Call
    source: ast.expr


def _copies(tree: ast.Module) -> list[_Copy]:
    found: list[_Copy] = []
    pending: list[tuple[ast.AST, ast.ClassDef | None]] = [(tree, None)]
    while pending:
        node, owner = pending.pop()
        if isinstance(node, ast.Call) and (source := _copied_source(node)) is not None:
            found.append(_Copy(owner, node, source))
        inner = node if isinstance(node, ast.ClassDef) else owner
        pending.extend((child, inner) for child in ast.iter_child_nodes(node))
    return sorted(found, key=lambda copy: (copy.call.lineno, copy.call.col_offset))


def _copied_source(call: ast.Call) -> ast.expr | None:
    if call.args or len(call.keywords) < _MINIMUM_FIELDS:
        return None
    sources: dict[str, ast.expr] = {}
    for keyword in call.keywords:
        match keyword:
            case ast.keyword(arg=str() as name, value=ast.Attribute(value=source, attr=attr)) if attr == name:
                sources[ast.dump(source)] = source
            case _:
                return None
    return next(iter(sources.values())) if len(sources) == 1 else None


def _target_expression(owner: ast.ClassDef | None, func: ast.expr) -> ast.expr | None:
    match func:
        case ast.Name(id="cls") if owner is not None:
            return ast.Name(id=owner.name, ctx=ast.Load())
        case ast.Name() | ast.Attribute():
            return func
        case _:
            return None


def _model_ancestry(project: ProjectIndexSet, summary: ClassSummary, depth: int) -> bool:
    if depth == 0:
        return False
    for base in summary.bases:
        if base in _MODEL_BASES:
            return True
        unit = project.source_unit(base.module)
        parent = project.class_for(unit, ast.Name(id=base.name, ctx=ast.Load())) if unit is not None else None
        if parent is not None and _model_ancestry(project, parent, depth - 1):
            return True
    return False


def _severity(
    context: PythonFileContext, project: ProjectIndexSet, unit: SourceUnit, summary: ClassSummary, copy: _Copy
) -> DiagnosticSeverity:
    if isinstance(copy.call.func, ast.Name) and copy.call.func.id == "cls":
        return Severity.WARNING
    producer = _producer_class(context, project, unit, copy)
    if producer is None or not _distinct_classes(project, producer, summary):
        return Severity.WARNING
    selected = {key.arg for key in copy.call.keywords}
    return Severity.ERROR if _projection_fields(project, summary, _MAX_ANCESTRY) == selected else Severity.WARNING


def _producer_class(
    context: PythonFileContext, project: ProjectIndexSet, unit: SourceUnit, copy: _Copy
) -> ClassSummary | None:
    owner = copy.owner
    if (
        owner is None
        or context.parents.get(owner) is not context.tree
        or unit.module is None
        or not isinstance(copy.source, ast.Name)
        or copy.source.id != "self"
    ):
        return None
    if not _instance_receiver(context, owner, copy.source):
        return None
    producer = project.class_for(unit, ast.Name(id=owner.name, ctx=ast.Load()))
    if producer is not None and producer.symbol == SymbolRef(unit.module, owner.name):
        return producer
    return None


def _instance_receiver(context: PythonFileContext, owner: ast.ClassDef, source: ast.Name) -> bool:
    method = context.binding_inventory.scope(source)
    if not isinstance(method, (ast.FunctionDef, ast.AsyncFunctionDef)) or context.parents.get(method) is not owner:
        return False
    arguments = (*method.args.posonlyargs, *method.args.args)
    return (
        bool(arguments)
        and context.runtime_bindings.lookup(method, "self") == (arguments[0],)
        and all(
            context.module_imports.resolved_qualified_name(decorator) in _RECEIVER_DECORATORS
            for decorator in method.decorator_list
        )
    )


def _distinct_classes(project: ProjectIndexSet, producer: ClassSummary, target: ClassSummary) -> bool:
    source_classes = {producer.symbol, *project.ancestors(producer.symbol)}
    if target.symbol in source_classes or producer.symbol in project.ancestors(target.symbol):
        return False
    return all(_resolved_producer_class(project, symbol) for symbol in source_classes - _MODEL_BASES)


def _resolved_producer_class(project: ProjectIndexSet, symbol: SymbolRef) -> bool:
    unit = project.source_unit(symbol.module)
    if unit is None or unit.tree is None:
        return False
    summary = project.class_for(unit, ast.Name(id=symbol.name, ctx=ast.Load()))
    if summary is None or summary.symbol != symbol or (model := _declared_class(unit.tree, summary)) is None:
        return False
    if any(keyword.arg in {"metaclass", None} for keyword in model.keywords):
        return False
    imports = ImportIndex.from_tree(unit.tree)
    return all(
        imports.resolved_qualified_name(decorator.func if isinstance(decorator, ast.Call) else decorator)
        in _PRODUCER_DECORATORS
        for decorator in model.decorator_list
    )


def _declared_class(tree: ast.Module, summary: ClassSummary) -> ast.ClassDef | None:
    match [node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == summary.symbol.name]:
        case [model] if len(model.bases) == len(summary.bases):
            return model
        case _:
            return None


def _projection_fields(project: ProjectIndexSet, summary: ClassSummary, depth: int) -> set[str] | None:
    unit = project.source_unit(summary.symbol.module)
    if depth == 0 or unit is None or unit.tree is None:
        return None
    if (model := _declared_class(unit.tree, summary)) is None or model.decorator_list:
        return None
    if (fields := _declared_projection_fields(model, unit.tree)) is None:
        return None
    for base in summary.bases:
        if base in _MODEL_BASES and base.name == "BaseModel":
            continue
        parent_unit = project.source_unit(base.module)
        parent = project.class_for(parent_unit, ast.Name(id=base.name, ctx=ast.Load())) if parent_unit else None
        if parent is None or (inherited := _projection_fields(project, parent, depth - 1)) is None:
            return None
        fields.update(inherited)
    return fields


def _declared_projection_fields(model: ast.ClassDef, tree: ast.Module) -> set[str] | None:
    imports = ImportIndex.from_tree(tree)
    if not _ordinary_config(model, tree, imports):
        return None
    if any(
        _input_hook(node, imports) for node in model.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    ):
        return None
    fields: set[str] = set()
    for field in field_statements(model):
        if not isinstance(field.target, ast.Name) or field.target.id == "model_config":
            continue
        if any(
            isinstance(node, ast.keyword) and node.arg in {"alias", "validation_alias", None}
            for node in ast.walk(field)
        ):
            return None
        fields.add(field.target.id)
    return fields


def _ordinary_config(model: ast.ClassDef, tree: ast.Module, imports: ImportIndex) -> bool:
    entries = config_entries(model, {})
    spread = entries.pop(SPREAD, None)
    if not _PROJECTION_CONFIG.issuperset(entries):
        return False
    if spread is None:
        return True
    if not isinstance(spread, ast.Name):
        return False
    values = [
        value for target, value in assigned_values(tree.body) if isinstance(target, ast.Name) and target.id == spread.id
    ]
    match values:
        case [ast.Call(func=func, args=[], keywords=keywords)]:
            return imports.resolved_qualified_name(func) in {
                "pydantic.ConfigDict",
                "pydantic.config.ConfigDict",
            } and all(keyword.arg in _PROJECTION_CONFIG for keyword in keywords)
        case _:
            return False


def _input_hook(node: ast.FunctionDef | ast.AsyncFunctionDef, imports: ImportIndex) -> bool:
    if node.name in _INPUT_OVERRIDES:
        return True
    for decorator in node.decorator_list:
        if not isinstance(decorator, ast.Call):
            continue
        match imports.resolved_symbol(decorator.func, sources=_PYDANTIC_HOOK_SOURCES):
            case "root_validator":
                return True
            case "model_validator" if not any(
                keyword.arg == "mode" and isinstance(keyword.value, ast.Constant) and keyword.value.value == "after"
                for keyword in decorator.keywords
            ):
                return True
            case _:
                continue
    return False
