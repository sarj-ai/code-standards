import ast
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from sarj_python_lint._fixes import python_source_hash
from sarj_python_lint.rule_base import AutofixPolicy, Fix, TextEdit
from sarj_python_lint.rules._annotation_semantics import scope_bound_names
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._scalar_rewrites import import_edit


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


_TITLE: Final = "Hide the credential from the dataclass repr once you have confirmed nothing depends on that text"
_DATACLASSES: Final = "dataclasses"
_FIELD: Final = "field"


@dataclass(frozen=True, slots=True)
class _FieldName:
    text: str
    imports: tuple[TextEdit, ...] = ()


def hidden_repr_fixes(field: ast.AnnAssign, owner: ast.ClassDef, context: PythonFileContext) -> tuple[Fix, ...]:
    if (
        not _is_only_use(field, owner)
        or not _is_plain_dataclass(owner)
        or (name := _field_name(owner, context)) is None
        or (edits := _field_edits(field, name.text, context)) is None
    ):
        return ()
    return (Fix(_TITLE, AutofixPolicy.SUGGESTION, python_source_hash(context.source), (*name.imports, *edits)),)


def _is_only_use(field: ast.AnnAssign, owner: ast.ClassDef) -> bool:
    target = field.target
    return (
        isinstance(target, ast.Name)
        and bool(field.simple)
        and not target.id.startswith("__")
        and sum(target.id in scope_bound_names([statement]) for statement in owner.body) == 1
        and not any(
            isinstance(node, ast.Name) and node.id == target.id and node is not target for node in walk_ast(owner)
        )
    )


def _is_plain_dataclass(owner: ast.ClassDef) -> bool:
    return (
        not owner.bases
        and not owner.keywords
        and len(owner.decorator_list) == 1
        and scope_bound_names(owner.body).isdisjoint({"__repr__", "__slots__"})
    )


def _field_edits(field: ast.AnnAssign, name: str, context: PythonFileContext) -> tuple[TextEdit, ...] | None:
    match field.value:
        case ast.Constant() as default:
            return (
                _insertion(default.lineno, default.col_offset, f"{name}(default="),
                _append(default, ", repr=False)"),
            )
        case ast.Call(func=function, args=[], keywords=[first, *_] as keywords) if _is_field(function, context) and all(
            keyword.arg not in {None, "repr"} for keyword in keywords
        ):
            return (_insertion(first.lineno, first.col_offset, "repr=False, "),)
        case None:
            return (_append(field, f" = {name}(repr=False)"),)
        case _:
            return None


def _field_name(owner: ast.ClassDef, context: PythonFileContext) -> _FieldName | None:
    tree = context.tree
    if tree is None or context.has_wildcard_import or context.path.name == "__init__.py":
        return None
    imports = [
        statement for statement in tree.body if statement.lineno < owner.lineno and _imports_dataclasses(statement)
    ]
    for reference in filter(None, map(_imported_field, imports)):
        if _is_dataclasses_name(reference.partition(".")[0], owner, tree, context) and _is_field(
            ast.parse(reference, mode="eval").body, context
        ):
            return _FieldName(reference)
    if _FIELD in scope_bound_names(tree.body) or _is_loop_target(_FIELD, context):
        return None
    statement = next((statement for statement in imports if isinstance(statement, ast.ImportFrom)), None)
    if statement is None or not _is_dataclasses_name(_FIELD, owner, tree, context):
        return None
    return _FieldName(_FIELD, (import_edit(statement.names, _FIELD),))


def _imported_field(statement: ast.stmt) -> str | None:
    match statement:
        case ast.Import(names=[ast.alias(name=module, asname=local)]):
            return f"{local or module}.{_FIELD}"
        case ast.ImportFrom(names=names):
            return next((alias.asname or alias.name for alias in names if alias.name == _FIELD), None)
        case _:
            return None


def _is_field(function: ast.expr, context: PythonFileContext) -> bool:
    return context.module_imports.resolves(function, sources=frozenset({_DATACLASSES}), symbol=_FIELD)


def _is_dataclasses_name(name: str, owner: ast.ClassDef, tree: ast.Module, context: PythonFileContext) -> bool:
    return (
        not name.startswith("__")
        and name not in scope_bound_names(owner.body)
        and name not in _type_parameters(owner)
        and all(name not in statement.names for statement in context.nodes(ast.Global))
        and all(_imports_dataclasses(statement) for statement in tree.body if name in scope_bound_names([statement]))
    )


def _imports_dataclasses(statement: ast.stmt) -> bool:
    match statement:
        case ast.Import(names=[ast.alias(name="dataclasses")]) | ast.ImportFrom(module="dataclasses", level=0):
            return True
        case _:
            return False


def _is_loop_target(name: str, context: PythonFileContext) -> bool:
    targets = (target for loop in context.nodes(ast.For, ast.AsyncFor) for target in walk_ast(loop.target))
    return any(isinstance(target, ast.Name) and target.id == name for target in targets)


def _type_parameters(owner: ast.ClassDef) -> frozenset[str]:
    return frozenset(
        parameter.name
        for parameter in owner.type_params
        if isinstance(parameter, ast.TypeVar | ast.TypeVarTuple | ast.ParamSpec)
    )


def _insertion(line: int, offset: int, text: str) -> TextEdit:
    return TextEdit(line, offset + 1, line, offset + 1, text)


def _append(node: ast.stmt | ast.expr, text: str) -> TextEdit:
    line = node.lineno if node.end_lineno is None else node.end_lineno
    return _insertion(line, node.col_offset if node.end_col_offset is None else node.end_col_offset, text)
