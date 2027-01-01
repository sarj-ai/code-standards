import ast
import re
from typing import TYPE_CHECKING, Final, NamedTuple

from sarj_python_lint.rules._ast_index import nodes
from sarj_python_lint.rules._ast_names import unqualified_name
from sarj_python_lint.rules._imports import TYPING_SOURCES
from sarj_python_lint.rules._production_modules import ProductionModules
from sarj_python_lint.rules._record_uses import is_dataclass, is_read_by_field


if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from sarj_python_lint._file_context import PythonFileContext


_DATACLASSES: Final = frozenset({"dataclasses"})
_DOTTED_WORD: Final = re.compile(r"\.([A-Za-z_]\w*)")
_TEMPLATE_WORD: Final = re.compile(r"(?:\.\s*|\[\s*[\"'])([A-Za-z_]\w*)")
_SPECIAL_TYPES: Final = frozenset({"Annotated", "ClassVar", "Final", "InitVar", "KW_ONLY", "Literal"})
_OWNED_TYPES: Final = frozenset({"Any", "Future", "Task", "object"})
_FIELD_OPTIONS: Final = frozenset({"compare", "hash", "init", "metadata", None})


class UnreadField(NamedTuple):
    owner: ast.ClassDef
    declaration: ast.AnnAssign
    name: str


def unread_fields(context: PythonFileContext) -> list[UnreadField]:
    if "dataclass" not in context.source or context.tree is None:
        return []
    fields = _declared_fields(context)
    if not fields or (checkout := context.session.checkouts.around(context.path)) is None:
        return []
    read = _reads(context.tree) | checkout.attribute_words
    left = [field for field in fields if field.name not in read]
    return _unread_in_checkout(left, ProductionModules(context, checkout)) if left else []


def _unread_in_checkout(fields: Sequence[UnreadField], modules: ProductionModules) -> list[UnreadField]:
    if not modules.search({word for field in fields for word in (field.name, field.owner.name)}):
        return []
    unread = [field for field in fields if not _is_read_elsewhere(field.name, modules)]
    owners = {owner for owner in {field.owner for field in unread} if is_read_by_field(owner, modules)}
    return [field for field in unread if field.owner in owners]


def _declared_fields(context: PythonFileContext) -> list[UnreadField]:
    owners = [owner for owner in context.nodes(ast.ClassDef) if _is_plain_record(owner, context)]
    return [field for owner in owners for field in _fields(owner)]


def _is_plain_record(owner: ast.ClassDef, context: PythonFileContext) -> bool:
    imports = context.imports
    decorators = [item for item in owner.decorator_list if not _is_final(item, context)]
    match decorators:
        case [ast.Call(func=function, keywords=options)]:
            if any(option.arg in {"order", None} for option in options):
                return False
        case [function]:
            pass
        case _:
            return False
    return (
        imports.resolves(function, sources=_DATACLASSES, symbol="dataclass")
        and not owner.keywords
        and all(
            isinstance(base, ast.Subscript) and imports.resolves(base.value, sources=TYPING_SOURCES, symbol="Generic")
            for base in owner.bases
        )
    )


def _is_final(decorator: ast.expr, context: PythonFileContext) -> bool:
    return context.imports.resolves(decorator, sources=TYPING_SOURCES, symbol="final")


def _fields(owner: ast.ClassDef) -> Iterator[UnreadField]:
    for statement in owner.body:
        match statement:
            case ast.AnnAssign(target=ast.Name(id=name), annotation=annotation, value=value):
                types = {unqualified_name(node) for node in nodes(annotation, ast.Name, ast.Attribute)}
                if (
                    types.isdisjoint(_SPECIAL_TYPES | _OWNED_TYPES)
                    and not isinstance(annotation, ast.Constant)
                    and not _has_field_options(value)
                ):
                    yield UnreadField(owner, statement, name)
            case _:
                pass


def _has_field_options(value: ast.expr | None) -> bool:
    match value:
        case ast.Call(func=function, keywords=options):
            return unqualified_name(function) == "field" and any(option.arg in _FIELD_OPTIONS for option in options)
        case _:
            return False


def _is_read_elsewhere(name: str, modules: ProductionModules) -> bool:
    trees = modules.naming(name)
    return (
        trees is None
        or any(name in _reads(tree) or _is_copied_by_name(name, tree) for tree in trees)
        or any(name in _TEMPLATE_WORD.findall(text) for text in modules.other_texts(name))
    )


def _is_copied_by_name(name: str, tree: ast.Module) -> bool:
    return any(
        _declares(statement, name)
        for model in nodes(tree, ast.ClassDef)
        if (model.bases or model.decorator_list) and not is_dataclass(model)
        for statement in model.body
    )


def _declares(statement: ast.stmt, name: str) -> bool:
    match statement:
        case ast.AnnAssign(target=ast.Name(id=declared)) | ast.Assign(targets=[ast.Name(id=declared)]):
            return declared == name
        case _:
            return False


def _reads(tree: ast.Module) -> frozenset[str]:
    return frozenset(
        name for node in nodes(tree, ast.Attribute, ast.MatchClass, ast.Constant) for name in _read_names(node)
    )


def _read_names(node: ast.Attribute | ast.MatchClass | ast.Constant) -> Sequence[str]:
    match node:
        case ast.Attribute(attr=name, ctx=ast.Load()):
            return [name]
        case ast.MatchClass(kwd_attrs=names):
            return names
        case ast.Constant(value=str() as text):
            return [text, *_DOTTED_WORD.findall(text)]
        case _:
            return []
