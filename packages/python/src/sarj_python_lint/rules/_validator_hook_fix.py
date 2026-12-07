from __future__ import annotations

import ast
from itertools import pairwise
from typing import TYPE_CHECKING, Final, Literal

from sarj_python_lint._fixes import python_source_hash
from sarj_python_lint.rule_base import AutofixPolicy, Fix, TextEdit
from sarj_python_lint.rules._ast_names import dotted_parts


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._validator_hook_shapes import Hook


type _Relation = Literal["ge", "gt", "le", "lt"]

_REQUIRED: Final[dict[type[ast.cmpop], _Relation]] = {ast.Lt: "lt", ast.LtE: "le", ast.Gt: "gt", ast.GtE: "ge"}
_FLIPPED: Final[dict[type[ast.cmpop], type[ast.cmpop]]] = {
    ast.Lt: ast.Gt,
    ast.LtE: ast.GtE,
    ast.Gt: ast.Lt,
    ast.GtE: ast.LtE,
}
_NEGATED: Final[dict[type[ast.cmpop], type[ast.cmpop]]] = {
    ast.Lt: ast.GtE,
    ast.LtE: ast.Gt,
    ast.Gt: ast.LtE,
    ast.GtE: ast.Lt,
}
_LENGTHS: Final[dict[_Relation, tuple[str, int]]] = {
    "ge": ("min_length", 0),
    "gt": ("min_length", 1),
    "le": ("max_length", 0),
    "lt": ("max_length", -1),
}
_SIZED = frozenset({"str", "list", "tuple", "set", "frozenset", "dict"})
_SAFE_LINE = 88
_HOOK_ARGUMENTS = 2


def bound_fixes(function: Hook, context: PythonFileContext) -> tuple[Fix, ...]:
    owner = context.parents.get(function)
    if not isinstance(owner, ast.ClassDef) or (target := _target(function, context)) is None:
        return ()
    field = next(
        (
            statement
            for statement in owner.body
            if isinstance(statement, ast.AnnAssign)
            and isinstance(statement.target, ast.Name)
            and statement.target.id == target
        ),
        None,
    )
    if field is None or _nullable(field.annotation) or _referenced(function, context):
        return ()
    constraints = _constraints(function, context, sized=_sized(field.annotation))
    if not constraints or _declared(field, constraints):
        return ()
    imported = _import_edits(function, context)
    edits = _field_edits(field, constraints, context, imported[0]) if imported is not None else None
    removal = _removal(function, owner, context)
    if imported is None or edits is None or removal is None:
        return ()
    edits = _folded(edits, removal)
    title = "Declare " + ", ".join(f"{key}={value}" for key, value in constraints.items()) + " on the field"
    return (Fix(title, AutofixPolicy.SAFE, python_source_hash(context.source), (*edits, *imported[1])),)


def _target(function: Hook, context: PythonFileContext) -> str | None:
    arguments = function.args
    if (
        len(arguments.args) != _HOOK_ARGUMENTS
        or arguments.posonlyargs
        or arguments.kwonlyargs
        or arguments.vararg
        or arguments.kwarg
    ):
        return None
    targets: list[str] = []
    for decorator in function.decorator_list:
        match decorator:
            case ast.Name(id="classmethod"):
                pass
            case ast.Call(func=func, args=[ast.Constant(value=str() as name)], keywords=keywords) if (
                context.imports.resolved_symbol(func, sources=frozenset({"pydantic", "pydantic.functional_validators"}))
                == "field_validator"
                and all(_after_mode(keyword) for keyword in keywords)
            ):
                targets.append(name)
            case _:
                return None
    return targets[0] if len(targets) == 1 else None


def _after_mode(keyword: ast.keyword) -> bool:
    return keyword.arg == "mode" and isinstance(keyword.value, ast.Constant) and keyword.value.value == "after"


def _constraints(function: Hook, context: PythonFileContext, *, sized: bool) -> dict[str, str] | None:
    value = function.args.args[1].arg
    *checks, last = function.body
    if not checks or not (isinstance(last, ast.Return) and isinstance(last.value, ast.Name) and last.value.id == value):
        return None
    found: dict[str, str] = {}
    for check in checks:
        if not (isinstance(check, ast.If) and not check.orelse and _only_raises(check.body)):
            return None
        for key, bound in _rejections(check.test, value, context, sized=sized):
            if key in found:
                return None
            found[key] = bound
    return found or None


def _only_raises(body: list[ast.stmt]) -> bool:
    *messages, last = body
    return isinstance(last, ast.Raise) and all(
        isinstance(message, ast.Assign) and all(isinstance(target, ast.Name) for target in message.targets)
        for message in messages
    )


def _rejections(test: ast.expr, value: str, context: PythonFileContext, *, sized: bool) -> list[tuple[str, str]]:
    match test:
        case ast.BoolOp(op=ast.Or(), values=values):
            parts = [_rejections(part, value, context, sized=sized) for part in values]
            return [pair for part in parts for pair in part] if all(parts) else []
        case ast.UnaryOp(op=ast.Not(), operand=ast.Name(id=name)) if name == value and sized:
            return [("min_length", "1")]
        case ast.UnaryOp(op=ast.Not(), operand=ast.Compare() as chain):
            return _required(chain, value, context, negate=False)
        case ast.Compare(ops=[_]):
            return _required(test, value, context, negate=True)
        case _:
            return []


def _required(chain: ast.Compare, value: str, context: PythonFileContext, *, negate: bool) -> list[tuple[str, str]]:
    operands = [chain.left, *chain.comparators]
    found: list[tuple[str, str]] = []
    for (left, right), op in zip(pairwise(operands), chain.ops, strict=True):
        kind = type(op)
        if kind not in _REQUIRED:
            return []
        measured, bound = (right, left) if _measures(right, value) else (left, right)
        if measured is right:
            kind = _FLIPPED[kind]
        if negate:
            kind = _NEGATED[kind]
        if (pair := _constraint(measured, bound, _REQUIRED[kind], value, context)) is None:
            return []
        found.append(pair)
    return found


def _constraint(
    measured: ast.expr, bound: ast.expr, relation: _Relation, value: str, context: PythonFileContext
) -> tuple[str, str] | None:
    match measured:
        case ast.Name(id=name) if name == value and (text := _bound(bound, context)) is not None:
            return relation, text
        case ast.Call(func=ast.Name(id="len"), args=[ast.Name(id=name)], keywords=[]) if (
            name == value and isinstance(bound, ast.Constant) and type(bound.value) is int
        ):
            key, shift = _LENGTHS[relation]
            return key, str(bound.value + shift)
        case _:
            return None


def _measures(node: ast.expr, value: str) -> bool:
    match node:
        case ast.Name(id=name) | ast.Call(func=ast.Name(id="len"), args=[ast.Name(id=name)]):
            return name == value
        case _:
            return False


def _bound(node: ast.expr, context: PythonFileContext) -> str | None:
    match node:
        case ast.Constant(value=int() | float() as number) if not isinstance(number, bool):
            return ast.unparse(node)
        case ast.Name(id=name) if name.lstrip("_").isupper():
            return name
        case ast.Call(func=ast.Name(), args=args, keywords=keywords) if all(
            isinstance(arg, ast.Constant) for arg in (*args, *(keyword.value for keyword in keywords))
        ):
            return ast.get_source_segment(context.source, node)
        case _:
            return None


def _sized(annotation: ast.expr) -> bool:
    head = annotation.value if isinstance(annotation, ast.Subscript) else annotation
    return isinstance(head, ast.Name) and head.id in _SIZED


def _nullable(annotation: ast.expr) -> bool:
    return any(isinstance(node, ast.Constant) and node.value is None for node in ast.walk(annotation)) or any(
        (parts := dotted_parts(node)) is not None and parts[-1] == "Optional"
        for node in ast.walk(annotation)
        if isinstance(node, ast.Name | ast.Attribute)
    )


def _referenced(function: Hook, context: PythonFileContext) -> bool:
    return any(
        (isinstance(node, ast.Name) and node.id == function.name)
        or (isinstance(node, ast.Attribute) and node.attr == function.name)
        for node in context.nodes(ast.Name, ast.Attribute)
    )


def _declared(field: ast.AnnAssign, constraints: dict[str, str]) -> bool:
    return any(
        isinstance(node, ast.keyword) and node.arg in constraints
        for part in (field.annotation, field.value)
        if part is not None
        for node in ast.walk(part)
    )


def _field_edits(
    field: ast.AnnAssign, constraints: dict[str, str], context: PythonFileContext, name: str
) -> tuple[TextEdit, ...] | None:
    keywords = ", ".join(f"{key}={value}" for key, value in constraints.items())
    calls = [
        node
        for part in (field.annotation, field.value)
        if part is not None
        for node in ast.walk(part)
        if isinstance(node, ast.Call)
        and context.imports.resolved_symbol(node.func, sources=frozenset({"pydantic", "pydantic.fields"})) == "Field"
    ]
    match calls, field.value:
        case [call], _ if arguments := [*call.args, *call.keywords]:
            last = max(arguments, key=lambda node: (node.end_lineno or 0, node.end_col_offset or 0))
            return _insert(last.end_lineno, last.end_col_offset, ", " + keywords)
        case [call], _:
            return _insert(call.end_lineno, (call.end_col_offset or 1) - 1, keywords)
        case [], None:
            return _insert(field.annotation.end_lineno, field.annotation.end_col_offset, f" = {name}({keywords})")
        case [], ast.expr() as default if (text := ast.get_source_segment(context.source, default)) is not None:
            return _replace(default, f"{name}(default={text}, {keywords})")
        case _:
            return None


def _import_edits(function: Hook, context: PythonFileContext) -> tuple[str, tuple[TextEdit, ...]] | None:
    for statement in context.tree.body if context.tree is not None else ():
        match statement:
            case ast.ImportFrom(module="pydantic", level=0):
                edits = _rebuilt_import(statement, function, context)
                return (_local_name(statement.names, "Field") or "Field", edits) if edits is not None else None
            case ast.Import(names=names) if (module := _local_name(names, "pydantic")) is not None:
                return f"{module}.Field", ()
            case _:
                pass
    return None


def _local_name(names: list[ast.alias], name: str) -> str | None:
    return next((alias.asname or alias.name for alias in names if alias.name == name), None)


def _rebuilt_import(
    statement: ast.ImportFrom, function: Hook, context: PythonFileContext
) -> tuple[TextEdit, ...] | None:
    hook = {id(node) for node in ast.walk(function)}
    used = {node.id for node in context.nodes(ast.Name) if id(node) not in hook} | {"Field"}
    names = [alias.asname or alias.name for alias in statement.names]
    kept = sorted({name for name in names if name in used} | {"Field"}, key=_isort_key)
    if set(kept) == set(names):
        return ()
    text = f"from pydantic import {', '.join(kept)}"
    if (
        statement.lineno != statement.end_lineno
        or any(alias.asname for alias in statement.names)
        or len(text) + statement.col_offset > _SAFE_LINE
    ):
        return None
    return _replace(statement, text)


def _isort_key(name: str) -> tuple[int, str]:
    if len(name) > 1 and name.isupper():
        return 0, name
    return (1 if name[0].isupper() else 2), name.lower()


def _replace(node: ast.expr | ast.stmt, text: str) -> tuple[TextEdit, ...] | None:
    if node.end_lineno is None or node.end_col_offset is None:
        return None
    return (TextEdit(node.lineno, node.col_offset + 1, node.end_lineno, node.end_col_offset + 1, text),)


def _insert(line: int | None, column: int | None, text: str) -> tuple[TextEdit, ...] | None:
    if line is None or column is None:
        return None
    return (TextEdit(line, column + 1, line, column + 1, text),)


def _removal(function: Hook, owner: ast.ClassDef, context: PythonFileContext) -> TextEdit | None:
    index = owner.body.index(function)
    if index == 0 or function.end_lineno is None or function.end_col_offset is None:
        return None
    previous = owner.body[index - 1].end_lineno
    if previous is None:
        return None
    end_of_line = len(context.source_lines[previous - 1].rstrip("\r\n").encode("utf-8"))
    return TextEdit(previous, end_of_line + 1, function.end_lineno, function.end_col_offset + 1, "")


def _folded(edits: tuple[TextEdit, ...], removal: TextEdit) -> tuple[TextEdit, ...]:
    start = (removal.start_line, removal.start_col)
    inserted = [edit for edit in edits if (edit.start_line, edit.start_col) == start == (edit.end_line, edit.end_col)]
    if not inserted:
        return (*edits, removal)
    merged = TextEdit(*start, removal.end_line, removal.end_col, inserted[0].replacement)
    return (*(edit for edit in edits if edit is not inserted[0]), merged)
