from __future__ import annotations

import ast
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from sarj_python_lint._fixes import python_source_hash
from sarj_python_lint.rule_base import AutofixPolicy, Fix, TextEdit
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._comments import comment_line_numbers
from sarj_python_lint.rules._declared_contracts import MODEL_BASES, SETTINGS_BASES


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rule_base import Diagnostic
    from sarj_python_lint.rules._annotation_origins import AnnotationOrigins


_BASE_AND_CONSTRAINT = 2
_INHERITED_ATTRIBUTES = frozenset(
    {
        "construct",
        "copy",
        "dict",
        "from_orm",
        "json",
        "mro",
        "parse_file",
        "parse_obj",
        "parse_raw",
        "register",
        "schema",
        "schema_json",
        "settings_customise_sources",
        "update_forward_refs",
        "validate",
    }
)
_PLAIN_CLASS_STATEMENTS = (ast.AnnAssign, ast.Assign, ast.AsyncFunctionDef, ast.Expr, ast.FunctionDef, ast.Pass)


@dataclass(frozen=True, slots=True)
class _FindingEdit:
    finding_position: int
    edit: TextEdit


@dataclass(frozen=True, slots=True)
class ConstraintRewrite:
    primitive: ast.Name | ast.Attribute
    keyword: ast.keyword
    call: ast.Call
    imports: tuple[TextEdit, ...] = ()


def constraint_fix(
    rewrite: ConstraintRewrite, name: str, owner: ast.stmt, context: PythonFileContext, title: str
) -> tuple[Fix, ...]:
    if (
        not _spans_source(rewrite.primitive, context.source_lines)
        or (edits := _edits(rewrite, name, owner, context)) is None
    ):
        return ()
    return (Fix(title, AutofixPolicy.SAFE, python_source_hash(context.source), (*rewrite.imports, *edits)),)


def annotation_fix(
    primitive: ast.Name | ast.Attribute, name: str, imports: Sequence[TextEdit], context: PythonFileContext, title: str
) -> tuple[Fix, ...]:
    edits = (*imports, _replace(primitive, name))
    return (Fix(title, AutofixPolicy.SUGGESTION, python_source_hash(context.source), edits),)


def following_name(names: Sequence[ast.alias], symbol: str) -> ast.alias | None:
    return next((alias for alias in names if _import_order(alias.name) > _import_order(symbol)), None)


def _import_order(name: str) -> str:
    if len(name) > 1 and name.isupper():
        return f"0{name}"
    return f"1{name}" if name[:1].isupper() else f"2{name}"


def import_edit(names: Sequence[ast.alias], symbol: str) -> TextEdit:
    if (following := following_name(names, symbol)) is not None:
        point = _Point(following.lineno, following.col_offset + 1)
        return _span(point, point, f"{symbol}, ")
    *_, last = names
    point = _Point(last.end_lineno or last.lineno, (last.end_col_offset or 0) + 1)
    return _span(point, point, f", {symbol}")


def _spans_source(node: ast.Name | ast.Attribute, lines: Sequence[str]) -> bool:
    if (
        not isinstance(node, ast.Name)
        or node.end_lineno != node.lineno
        or node.end_col_offset is None
        or not 0 < node.lineno <= len(lines)
    ):
        return False
    return lines[node.lineno - 1].encode("utf-8")[node.col_offset : node.end_col_offset] == node.id.encode("utf-8")


def _edits(
    rewrite: ConstraintRewrite, name: str, owner: ast.stmt, context: PythonFileContext
) -> tuple[TextEdit, ...] | None:
    call = rewrite.call
    others = sorted((*call.args, *(keyword for keyword in call.keywords if keyword is not rewrite.keyword)), key=_start)
    if others:
        return (_replace(rewrite.primitive, name), _keyword_removal(rewrite.keyword, others))
    if isinstance(owner, ast.AnnAssign) and call is owner.value:
        return (_replace(rewrite.primitive, name), _span(_end(owner.annotation), _end(call), ""))
    container = context.parents.get(call)
    subscript = context.parents.get(container) if isinstance(container, ast.Tuple) else None
    if not isinstance(subscript, ast.Subscript) or not isinstance(container, ast.Tuple):
        return None
    if len(container.elts) == _BASE_AND_CONSTRAINT:
        return (_replace(subscript, name),) if container.elts[0] is rewrite.primitive else None
    previous = container.elts[container.elts.index(call) - 1]
    return (_replace(rewrite.primitive, name), _span(_end(previous), _end(call), ""))


def _keyword_removal(keyword: ast.keyword, others: Sequence[ast.expr | ast.keyword]) -> TextEdit:
    following = [item for item in others if _start(item) > _start(keyword)]
    if following:
        return _span(_start(keyword), _start(following[0]), "")
    return _span(_end(others[-1]), _end(keyword), "")


@dataclass(frozen=True, slots=True, order=True)
class _Point:
    line: int
    col: int


def _start(node: ast.expr | ast.keyword) -> _Point:
    return _Point(node.lineno, node.col_offset + 1)


def _end(node: ast.expr | ast.keyword) -> _Point:
    return _Point(node.end_lineno or node.lineno, (node.end_col_offset or 0) + 1)


def _span(start: _Point, end: _Point, replacement: str) -> TextEdit:
    return TextEdit(start.line, start.col, end.line, end.col, replacement)


def _replace(node: ast.expr, replacement: str) -> TextEdit:
    return _span(_start(node), _end(node), replacement)


def pydantic_import(owner: ast.stmt, context: PythonFileContext) -> ast.ImportFrom | None:
    for statement in () if context.tree is None else context.tree.body:
        match statement:
            case ast.ImportFrom(module="pydantic", level=0) if statement.lineno < owner.lineno:
                return statement
            case _:
                pass
    return None


def touches_a_comment(fixes: Sequence[Fix], owner: ast.stmt, context: PythonFileContext) -> bool:
    comments = comment_line_numbers(context.source)
    statement = pydantic_import(owner, context)
    imported = (
        frozenset[int]()
        if statement is None
        else frozenset(range(statement.lineno, (statement.end_lineno or statement.lineno) + 1))
    )
    for fix in fixes:
        for edit in fix.edits:
            lines = frozenset(range(edit.start_line, edit.end_line + 1))
            if comments.intersection(lines | imported if lines & imported else lines):
                return True
    return False


def has_no_other_default(field: ast.AnnAssign, facts: AnnotationOrigins) -> bool:
    model = facts.context.parents.get(field)
    match field.target:
        case ast.Name(id=name) if isinstance(model, ast.ClassDef):
            return (
                name not in _INHERITED_ATTRIBUTES
                and not name.startswith("model_")
                and all(facts.qualified(base, base) in MODEL_BASES | SETTINGS_BASES for base in model.bases)
                and all(isinstance(statement, _PLAIN_CLASS_STATEMENTS) for statement in model.body)
                and [node for node in walk_ast(model) if _mentions(node, name)] == [field.target]
            )
        case _:
            return False


def _mentions(node: ast.AST, name: str) -> bool:
    match node:
        case ast.Name(id=found) | ast.FunctionDef(name=found) | ast.AsyncFunctionDef(name=found):
            return found == name
        case _:
            return False


def plain_field_default(annotation: ast.expr, call: ast.Call, lines: Sequence[str]) -> bool:
    if annotation.end_lineno != call.lineno or annotation.end_col_offset is None:
        return False
    return lines[call.lineno - 1].encode("utf-8")[annotation.end_col_offset : call.col_offset].strip() == b"="


def preserve_import_uses(findings: list[Diagnostic], facts: AnnotationOrigins) -> list[Diagnostic]:
    edits_by_line = _fix_edits_by_line(findings)
    if not edits_by_line:
        return findings

    retained_imports: set[ast.alias] = set()
    first_removed_use: dict[ast.alias, set[int]] = {}
    for node in facts.context.nodes(ast.Name):
        if not isinstance(node.ctx, ast.Load) or not isinstance(binding := facts.binding(node.id, node), ast.alias):
            continue
        removals = _fixes_removing_load(node, edits_by_line.get(node.lineno, ()))
        if removals:
            first_removed_use.setdefault(binding, removals)
        else:
            retained_imports.add(binding)
    blocked = {
        index for binding, indices in first_removed_use.items() if binding not in retained_imports for index in indices
    }
    return [replace(finding, fixes=()) if index in blocked else finding for index, finding in enumerate(findings)]


def _fix_edits_by_line(findings: Sequence[Diagnostic]) -> dict[int, list[_FindingEdit]]:
    edits_by_line: dict[int, list[_FindingEdit]] = defaultdict(list)
    for index, finding in enumerate(findings):
        for fix in finding.fixes:
            for edit in fix.edits:
                entry = _FindingEdit(index, edit)
                for line in range(edit.start_line, edit.end_line + 1):
                    edits_by_line[line].append(entry)
    return edits_by_line


def _fixes_removing_load(node: ast.Name, edits: Sequence[_FindingEdit]) -> set[int]:
    position = (node.lineno, node.col_offset + 1)
    return {
        entry.finding_position
        for entry in edits
        if (entry.edit.start_line, entry.edit.start_col) <= position < (entry.edit.end_line, entry.edit.end_col)
        and entry.edit.replacement.partition(".")[0] != node.id
    }
