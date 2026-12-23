import ast
from collections.abc import Mapping
from typing import TYPE_CHECKING, Final, final, override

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
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._imports import ImportIndex
from sarj_python_lint.rules._model_scope import field_statements, parse_annotation
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._project_index import ProjectIndexSet, SourceUnit


_MINIMUM_FIELDS: Final = 3
_TYPE_PARAMETERS: Final = "[type parameters]"
_MODEL_BASES: Final = frozenset({"pydantic.BaseModel", "pydantic.main.BaseModel"})
_PYDANTIC_HOOKS: Final = frozenset(
    {
        "field_validator",
        "model_validator",
        "field_serializer",
        "model_serializer",
        "computed_field",
        "validator",
        "root_validator",
    }
)
_ALIAS_SETTINGS: Final = ("alias", "serialization_alias", "validation_alias", "alias_generator")

_SOURCE = """\
import pydantic

from app.models import ActionMethod


class PaymentAction(pydantic.BaseModel):
    model_config = pydantic.ConfigDict(frozen=True)

    operation_id: str
    title: str
    method: ActionMethod
    input_schema: dict[str, pydantic.JsonValue]
"""
_MIRROR = """\
from typing import Self

import pydantic

from app.models import ActionMethod
from app.payments import PaymentAction


class PaymentActionView(pydantic.BaseModel):
    operation_id: str
    title: str
    method: ActionMethod
    input_schema: dict[str, pydantic.JsonValue]

    @classmethod
    def of(cls, action: PaymentAction) -> Self:
        return cls.model_validate(action.model_dump())
"""
_REUSE = """\
import pydantic

from app.payments import PaymentAction


class PaymentDetail(pydantic.BaseModel):
    actions: list[PaymentAction]
"""
_SHARED: Final[Mapping[str, str]] = {
    "pyproject.toml": '[project]\nname = "example"\n',
    "app/__init__.py": '"""Application."""\n',
    "app/models.py": "from enum import StrEnum\n\n\nclass ActionMethod(StrEnum):\n    GET = 'GET'\n",
    "app/payments.py": _SOURCE,
}


@final
class NoMirrorModel(ProjectRule):
    id = "no-mirror-model"
    code = "SARJ623"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Reuse an imported Pydantic model instead of declaring a model with exactly its fields.",
        rationale=(
            "A model that declares the same fields with the same types as a model its module already imports is a "
            "second name for one type. Values cross between the two only by copying, and a field added to the "
            "original is silently missing from the copy until someone notices."
        ),
        remediation=(
            "Use the imported model where the copy was used, for example as a response field type, and delete the "
            "copy and its conversion. Keep a separate model only when it must differ; then the fields differ too."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Compares two first-party classes whose only base is `pydantic.BaseModel`, the reported one in a "
                "non-test, non-generated module that imports the other. Both must declare at least three public "
                "fields, and the names, annotations and defaults must all be equal. Names resolve to their imported "
                "or module-level origin, so a same-named alias from another module is a different type."
            ),
            (
                "A class with the same name as a model in a module that the reported module imports from is "
                "compared even when it is not imported itself and declares a single field. Generic models also "
                "compare their type parameters."
            ),
            (
                "A class with a Pydantic validator, serializer or computed field, or whose fields or config set an "
                "alias, is skipped: those change what the model accepts or emits. Model config such as `frozen` or "
                "`extra` is not compared."
            ),
            "Copies that do not import each other, dataclasses, TypedDicts and NamedTuples are not compared.",
        ),
        examples={
            "mirror-model": RuleExample(
                title="A view model redeclares every field of the model it copies",
                outcome=ExampleOutcome.MATCH,
                files={**_SHARED, "app/router.py": _MIRROR},
                focus_path="app/router.py",
                expected_count=1,
                public=True,
            ),
            "reuse": RuleExample(
                title="The response uses the model itself",
                outcome=ExampleOutcome.NO_MATCH,
                files={**_SHARED, "app/router.py": _REUSE},
                focus_path="app/router.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        project = self.project_indexes
        if (
            project is None
            or context.tree is None
            or not _production(context)
            or (unit := project.unit(context.path)) is None
            or unit.module is None
        ):
            return []
        imports = ImportIndex.from_tree(context.tree, module_scope_only=True)
        originals: dict[tuple[tuple[str, tuple[str, str]], ...], tuple[str, str]] = {}
        for name in imports.bindings:
            if (source := _imported_model(project, unit, name)) is not None:
                originals.setdefault(tuple(sorted(source[1].items())), source[0])
        namesakes = _namesakes(project, context.tree, imports)
        findings: list[Diagnostic] = []
        for model in context.tree.body if originals or namesakes else ():
            if not isinstance(model, ast.ClassDef) or context.suppressions.is_suppressed(model.lineno, self.code):
                continue
            fields = _shape(model, context.tree, unit.module, imports, minimum=1)
            original = None if fields is None else _original(model.name, fields, originals, namesakes)
            if fields is None or original is None or original == (unit.module, model.name):
                continue
            module, name = original
            findings.append(
                Diagnostic(
                    context.path,
                    model.lineno,
                    model.col_offset + 1,
                    self.code,
                    f"`{model.name}` declares the same {_field_count(fields)} fields as `{name}` from `{module}`, "
                    f"which this module imports; use `{name}` instead of a copy.",
                    severity=Severity.ERROR,
                )
            )
        return findings


def _original(
    name: str,
    fields: Mapping[str, tuple[str, str]],
    originals: Mapping[tuple[tuple[str, tuple[str, str]], ...], tuple[str, str]],
    namesakes: Mapping[tuple[str, tuple[tuple[str, tuple[str, str]], ...]], tuple[str, str]],
) -> tuple[str, str] | None:
    key = tuple(sorted(fields.items()))
    imported = originals.get(key) if _field_count(fields) >= _MINIMUM_FIELDS else None
    return imported or namesakes.get((name, key))


def _production(context: PythonFileContext) -> bool:
    return not (context.generated or is_test_path(context.path) or is_test_support_path(context.path))


def _imported_model(
    project: ProjectIndexSet, unit: SourceUnit, name: str
) -> tuple[tuple[str, str], dict[str, tuple[str, str]]] | None:
    summary = project.class_for(unit, ast.Name(id=name, ctx=ast.Load()))
    if summary is None:
        return None
    source = project.source_unit(summary.symbol.module)
    if source is None or source.tree is None or source.module is None or is_test_path(source.path):
        return None
    declared = next(
        (node for node in source.tree.body if isinstance(node, ast.ClassDef) and node.name == summary.symbol.name),
        None,
    )
    if declared is None:
        return None
    fields = _shape(declared, source.tree, source.module, ImportIndex.from_tree(source.tree, module_scope_only=True))
    return None if fields is None else ((source.module, declared.name), fields)


def _namesakes(
    project: ProjectIndexSet, tree: ast.Module, imports: ImportIndex
) -> dict[tuple[str, tuple[tuple[str, tuple[str, str]], ...]], tuple[str, str]]:
    names = {node.name for node in tree.body if isinstance(node, ast.ClassDef)}
    modules = {target.module for target in imports.bindings.values() if target.symbol is not None}
    found: dict[tuple[str, tuple[tuple[str, tuple[str, str]], ...]], tuple[str, str]] = {}
    for module in sorted(modules) if names else ():
        source = project.source_unit(module)
        if source is None or source.tree is None or source.module is None or is_test_path(source.path):
            continue
        source_imports = ImportIndex.from_tree(source.tree, module_scope_only=True)
        for declared in source.tree.body:
            if (
                isinstance(declared, ast.ClassDef)
                and declared.name in names
                and (fields := _shape(declared, source.tree, source.module, source_imports, minimum=1)) is not None
            ):
                found.setdefault((declared.name, tuple(sorted(fields.items()))), (source.module, declared.name))
    return found


def _field_count(fields: Mapping[str, tuple[str, str]]) -> int:
    return len(fields) - (_TYPE_PARAMETERS in fields)


def _shape(
    model: ast.ClassDef, tree: ast.Module, module: str, imports: ImportIndex, *, minimum: int = _MINIMUM_FIELDS
) -> dict[str, tuple[str, str]] | None:
    if (
        len(model.bases) != 1
        or imports.resolved_qualified_name(model.bases[0]) not in _MODEL_BASES
        or _changes_input_or_output(model, tree)
    ):
        return None
    local = _module_names(tree)
    fields: dict[str, tuple[str, str]] = {}
    for statement in field_statements(model):
        annotation = parse_annotation(statement.annotation)
        if annotation is None or not isinstance(statement.target, ast.Name):
            return None
        default = "" if statement.value is None else _render(statement.value, module, imports, local)
        fields[statement.target.id] = (_render(annotation, module, imports, local), default)
    if model.type_params:
        fields[_TYPE_PARAMETERS] = (", ".join(ast.unparse(parameter) for parameter in model.type_params), "")
    return fields if _field_count(fields) >= minimum else None


def _changes_input_or_output(model: ast.ClassDef, tree: ast.Module) -> bool:
    settings: list[ast.AST] = list(model.keywords)
    for statement in model.body:
        match statement:
            case ast.FunctionDef(decorator_list=decorators) | ast.AsyncFunctionDef(decorator_list=decorators) if any(
                _decorator_name(decorator) in _PYDANTIC_HOOKS for decorator in decorators
            ):
                return True
            case (
                ast.AnnAssign(target=ast.Name(id="model_config"), value=ast.expr() as value)
                | ast.Assign(targets=[ast.Name(id="model_config")], value=value)
            ):
                settings.append(value)
                settings.extend(_module_value(tree, value))
            case ast.AnnAssign(value=ast.expr() as value):
                settings.append(value)
            case _:
                continue
    return any(
        isinstance(node, ast.keyword) and node.arg in _ALIAS_SETTINGS for item in settings for node in walk_ast(item)
    )


def _module_value(tree: ast.Module, value: ast.expr) -> list[ast.expr]:
    if not isinstance(value, ast.Name):
        return []
    return [
        statement.value
        for statement in tree.body
        if isinstance(statement, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == value.id for target in statement.targets)
    ]


def _decorator_name(decorator: ast.expr) -> str | None:
    match decorator:
        case ast.Call(func=function):
            return _decorator_name(function)
        case ast.Name(id=name) | ast.Attribute(attr=name):
            return name
        case _:
            return None


def _module_names(tree: ast.Module) -> frozenset[str]:
    names: set[str] = set()
    for statement in tree.body:
        match statement:
            case ast.ClassDef(name=name) | ast.FunctionDef(name=name) | ast.TypeAlias(name=ast.Name(id=name)):
                names.add(name)
            case ast.Assign(targets=targets):
                names.update(target.id for target in targets if isinstance(target, ast.Name))
            case ast.AnnAssign(target=ast.Name(id=name)):
                names.add(name)
            case _:
                continue
    return frozenset(names)


def _render(node: ast.expr, module: str, imports: ImportIndex, local: frozenset[str]) -> str:
    match node:
        case ast.Name(id=name) if name in local:
            return f"{module}.{name}"
        case ast.Name() | ast.Attribute() if (qualified := imports.resolved_qualified_name(node)) is not None:
            return qualified
        case ast.Attribute(value=owner, attr=attribute):
            return f"{_render(owner, module, imports, local)}.{attribute}"
        case ast.Subscript(value=owner, slice=item):
            return f"{_render(owner, module, imports, local)}[{_render(item, module, imports, local)}]"
        case ast.Tuple(elts=items) | ast.List(elts=items):
            return "(" + ", ".join(_render(item, module, imports, local) for item in items) + ")"
        case ast.BinOp(left=left, op=operator, right=right):
            rendered = (_render(left, module, imports, local), _render(right, module, imports, local))
            return f"({rendered[0]} {type(operator).__name__} {rendered[1]})"
        case ast.Call(func=function, args=arguments, keywords=keywords):
            parts = [_render(argument, module, imports, local) for argument in arguments]
            parts.extend(
                sorted(f"{item.arg or '**'}={_render(item.value, module, imports, local)}" for item in keywords)
            )
            return f"{_render(function, module, imports, local)}({', '.join(parts)})"
        case _:
            return ast.dump(node, annotate_fields=False)
