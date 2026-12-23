import ast
from typing import TYPE_CHECKING, Final

from sarj_python_lint._fixes import python_source_hash
from sarj_python_lint.rule_base import AutofixPolicy, Fix, TextEdit


if TYPE_CHECKING:
    from collections.abc import Mapping

    from sarj_python_lint._file_context import PythonFileContext


_TITLE: Final = "Default to an immutable container once you have confirmed no caller needs a list or set"
_IMMUTABLE: Final[Mapping[str, str]] = {"list": "tuple", "set": "frozenset"}


def immutable_default_fixes(value: ast.expr, context: PythonFileContext) -> tuple[Fix, ...]:
    if (edits := _immutable_default_edits(value, context)) is None:
        return ()
    return (Fix(_TITLE, AutofixPolicy.SUGGESTION, python_source_hash(context.source), edits),)


def _immutable_default_edits(value: ast.expr, context: PythonFileContext) -> tuple[TextEdit, ...] | None:
    match value:
        case ast.List(elts=[]):
            return _empty_tuple_edits(value)
        case ast.Call(func=ast.Name(id="list"), args=[], keywords=[]):
            return _empty_tuple_edits(value) if _is_unbound_builtin("list", context) else None
        case ast.Call(func=ast.Name(id="set") as factory, args=[], keywords=[]):
            return _immutable_factory_edits(factory, context)
        case ast.Call():
            if (factory := _keyword(value, "default_factory")) is not None:
                return _immutable_factory_edits(factory, context)
            default = value.args[0] if value.args else _keyword(value, "default")
            return None if default is None else _immutable_default_edits(default, context)
        case _:
            return None


def _empty_tuple_edits(value: ast.expr) -> tuple[TextEdit, ...] | None:
    return (_replace(value, "()"),) if value.lineno == value.end_lineno else None


def _immutable_factory_edits(factory: ast.expr, context: PythonFileContext) -> tuple[TextEdit, ...] | None:
    head = factory.value if isinstance(factory, ast.Subscript) else factory
    if (
        not isinstance(head, ast.Name)
        or (immutable := _IMMUTABLE.get(head.id)) is None
        or not _is_unbound_builtin(head.id, context)
        or not _is_unbound_builtin(immutable, context)
    ):
        return None
    rename = _replace(head, immutable)
    if not isinstance(factory, ast.Subscript) or immutable != "tuple":
        return (rename,)
    item = factory.slice
    if isinstance(item, ast.Tuple) or item.end_lineno is None or item.end_col_offset is None:
        return None
    end = item.end_col_offset + 1
    return (rename, TextEdit(item.end_lineno, end, item.end_lineno, end, ", ..."))


def _keyword(call: ast.Call, name: str) -> ast.expr | None:
    return next((keyword.value for keyword in call.keywords if keyword.arg == name), None)


def _is_unbound_builtin(name: str, context: PythonFileContext) -> bool:
    inventory = context.binding_inventory
    return (
        not inventory.wildcard
        and name not in inventory.external_bindings
        and all(name not in names for names in inventory.bindings.values())
        and all(parameter.name != name for parameter in context.nodes(ast.TypeVar, ast.TypeVarTuple, ast.ParamSpec))
        and context.imports.builtin_is_unshadowed(name)
    )


def _replace(node: ast.expr, replacement: str) -> TextEdit:
    return TextEdit(
        node.lineno,
        node.col_offset + 1,
        node.end_lineno or node.lineno,
        (node.end_col_offset or node.col_offset) + 1,
        replacement,
    )
