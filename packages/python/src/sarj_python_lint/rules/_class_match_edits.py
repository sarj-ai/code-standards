import ast
import builtins
from dataclasses import dataclass
from functools import lru_cache
import re
from typing import TYPE_CHECKING, Final

from sarj_python_lint._type_baseline import has_accepted_type_errors
from sarj_python_lint.rules._ast_index import children as child_nodes, walk
from sarj_python_lint.rules._comments import comment_line_numbers
from sarj_python_lint.rules.no_match_for_early_return import string_continuation_lines


if TYPE_CHECKING:
    from collections.abc import Sequence

    from sarj_python_lint._file_context import PythonFileContext


_MAX_LINE_LENGTH: Final = 120
_BUILTIN_NAMES: Final = frozenset(dir(builtins))
_FUNCTIONS: Final = (ast.FunctionDef, ast.AsyncFunctionDef)
_DEFINITIONS: Final = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)
_SIMPLE: Final = (ast.Expr, ast.Assign, ast.AnnAssign, ast.AugAssign)
_EXITS: Final = (ast.Return, ast.Raise, ast.Break, ast.Continue)
_REBINDS_ISINSTANCE: Final = re.compile(r"(?:def|class)\s+isinstance\b|\bisinstance\b(?!\s*\()")
_TWO_ARMS: Final = 2
_JOINABLE: Final = frozenset(
    {
        "bool",
        "bytearray",
        "bytes",
        "complex",
        "dict",
        "float",
        "frozenset",
        "int",
        "list",
        "set",
        "str",
        "tuple",
        "type",
    }
)
_MUTABLE: Final = frozenset({"dict", "list", "set"})
_CONTAINERS: Final = _MUTABLE | {"frozenset", "tuple"}


@dataclass(frozen=True, slots=True)
class ClassMatchEdit:
    statement: ast.Match
    header: str
    branch: Sequence[ast.stmt]
    rest: Sequence[ast.stmt] = ()

    @property
    def guard(self) -> ast.expr | None:
        return self.statement.cases[0].guard

    @property
    def subject(self) -> ast.expr:
        subject = self.statement.subject
        return ast.Name(subject.target.id, ast.Load()) if isinstance(subject, ast.NamedExpr) else subject


@lru_cache(maxsize=1)
def comment_lines(source: str) -> frozenset[int]:
    return frozenset(comment_line_numbers(source))


@lru_cache(maxsize=1)
def lines_inside_strings(source: str) -> frozenset[int]:
    return frozenset(string_continuation_lines(source))


def written(node: ast.expr, source: str) -> str:
    if node.lineno == node.end_lineno and (segment := ast.get_source_segment(source, node)) is not None:
        return segment
    return (
        ast.unparse(node).removeprefix("(").removesuffix(")") if isinstance(node, ast.NamedExpr) else ast.unparse(node)
    )


def edit_is_safe(edit: ClassMatchEdit, context: PythonFileContext) -> bool:
    statement = edit.statement
    subject_value = statement.subject.value if isinstance(statement.subject, ast.NamedExpr) else None
    parent = context.parents.get(statement)
    return (
        len(statement.cases) == _TWO_ARMS
        and edit.guard is None
        and context.imports.builtin_is_unshadowed("isinstance")
        and not context.has_wildcard_import
        and not _REBINDS_ISINSTANCE.search(context.source)
        and not _is_imported_name("isinstance", context)
        and _classes_can_be_joined(statement.cases[0].pattern, context)
        and (subject_value is None or subject_value.lineno == subject_value.end_lineno)
        and all(len(line) <= _MAX_LINE_LENGTH for line in edit.header.splitlines())
        and not _folds_into_its_place(edit, parent)
        and not _leaves_a_comment_behind(statement, context)
        and not _reads_worse(edit)
        and not _clashes_with_neighbours(edit, parent)
        and not _fallback_meets_what_follows(edit, parent, context)
        and not _changes_how_the_function_ends(edit, context)
        and not _follows_an_enum_check(statement, context)
        and not _may_show_a_mutated_input(statement, context)
        and not has_accepted_type_errors(context.path)
    )


def _is_imported_name(name: str, context: PythonFileContext) -> bool:
    return any(
        (alias.asname or alias.name) == name
        for statement in context.nodes(ast.Import, ast.ImportFrom)
        for alias in statement.names
    ) or any(parameter.name == name for parameter in context.nodes(ast.TypeVar, ast.ParamSpec, ast.TypeVarTuple))


def _classes_can_be_joined(pattern: ast.pattern, context: PythonFileContext) -> bool:
    match pattern:
        case ast.MatchOr(patterns=patterns):
            return all(
                isinstance(item, ast.MatchClass)
                and isinstance(item.cls, ast.Name)
                and item.cls.id in _JOINABLE
                and not _is_imported_name(item.cls.id, context)
                and context.imports.builtin_is_unshadowed(item.cls.id)
                for item in patterns
            )
        case _:
            return True


def _fallback_meets_what_follows(edit: ClassMatchEdit, parent: ast.AST | None, context: PythonFileContext) -> bool:
    if not edit.rest:
        return False
    if (
        _enclosing_function(edit.statement, context) is None
        or any(isinstance(item, (*_DEFINITIONS, ast.Import, ast.ImportFrom)) for item in edit.rest)
        or (isinstance(edit.rest[-1], _EXITS) and _ends_a_body_with_an_else(edit.statement, parent))
    ):
        return True
    following = _following(edit.statement, parent)
    if not following and isinstance(parent, ast.With | ast.AsyncWith):
        following = _following(parent, context.parents.get(parent))
    last = edit.rest[-1]
    if not following or isinstance(last, _EXITS):
        return False
    if not isinstance(last, _SIMPLE):
        return True
    if isinstance(last, ast.Expr):
        return isinstance(following[0], ast.Expr)
    bound = {node.id for node in walk(last) if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store)}
    return not bound or any(isinstance(node, ast.Name) and node.id in bound for node in walk(following[0]))


def _ends_a_body_with_an_else(statement: ast.stmt, parent: ast.AST | None) -> bool:
    return isinstance(parent, ast.If) and bool(parent.orelse) and parent.body[-1] is statement


def _following(statement: ast.stmt, parent: ast.AST | None) -> list[ast.stmt]:
    siblings = _siblings(statement, parent)
    return siblings[siblings.index(statement) + 1 :][:1]


def _siblings(statement: ast.stmt, parent: ast.AST | None) -> list[ast.stmt]:
    return [statement] if parent is None else [node for node in child_nodes(parent) if isinstance(node, ast.stmt)]


def _enclosing_function(
    statement: ast.Match, context: PythonFileContext
) -> ast.FunctionDef | ast.AsyncFunctionDef | None:
    node = context.parents.get(statement)
    while node is not None and not isinstance(node, _FUNCTIONS):
        node = context.parents.get(node)
    return node


def _folds_into_its_place(edit: ClassMatchEdit, parent: ast.AST | None) -> bool:
    match edit.branch:
        case [ast.If(orelse=[])] | [ast.Return(value=ast.Constant(value=bool()))]:
            return True
        case [ast.Raise(exc=ast.expr() as raised)] if ast.compare(raised, edit.subject):
            return True
        case [ast.Expr(value=ast.Call(func=ast.Attribute(attr="append" | "add" | "discard" | "write")))] | [
            ast.Return() | ast.AugAssign() | ast.Assign()
        ]:
            collects = True
        case _:
            collects = False
    if edit.rest:
        if isinstance(parent, ast.For | ast.AsyncFor) and len(parent.body) == 1 and len(edit.rest) == 1:
            return True
        return isinstance(parent, ast.Try) and parent.body[-1] is edit.statement
    match parent:
        case ast.If(body=[only], orelse=[]) | ast.If(orelse=[only]) if only is edit.statement:
            return True
        case ast.For(body=[only]) | ast.AsyncFor(body=[only]) if only is edit.statement:
            return collects
        case _:
            return False


def _leaves_a_comment_behind(statement: ast.Match, context: PythonFileContext) -> bool:
    for line in context.source_lines[statement.end_lineno or 0 :]:
        text = line.lstrip()
        if text and not text.startswith("#"):
            return False
        if text and len(line) - len(text) > statement.col_offset:
            return True
    return False


def _reads_worse(edit: ClassMatchEdit) -> bool:
    last = edit.branch[-1]
    return (
        (isinstance(last, ast.Raise) and _raises_builtin(last))
        or _does_nothing(last)
        or any(map(_does_nothing, edit.rest))
        or _is_bare_exit(edit.rest)
        or (isinstance(edit.statement.subject, ast.NamedExpr) and not _reads_target(edit, edit.statement.subject))
    )


def _clashes_with_neighbours(edit: ClassMatchEdit, parent: ast.AST | None) -> bool:
    siblings = _siblings(edit.statement, parent)
    place = siblings.index(edit.statement)
    neighbours = [*siblings[max(0, place - 1) : place], *(edit.rest or siblings[place + 1 :])[:1]]
    if _feeds_the_subject(siblings[max(0, place - 1) : place], edit.statement.subject):
        return True
    exits = isinstance(edit.branch[-1], _EXITS)
    return any(
        _checks_the_same_subject(node, edit.subject) or (exits and _same_body(_first_body(node), edit.branch))
        for node in neighbours
    )


def _feeds_the_subject(before: Sequence[ast.stmt], subject: ast.expr) -> bool:
    if not isinstance(subject, ast.NamedExpr) or not before or not isinstance(before[0], ast.Assign | ast.AnnAssign):
        return False
    bound = {node.id for node in walk(before[0]) if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store)}
    return any(isinstance(node, ast.Name) and node.id in bound for node in walk(subject.value))


def _checks_the_same_subject(statement: ast.stmt, subject: ast.expr) -> bool:
    match statement:
        case ast.Match(subject=ast.NamedExpr(target=other) | other):
            return ast.unparse(other) == ast.unparse(subject)
        case ast.If(test=test):
            return any(
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "isinstance"
                and any(ast.compare(argument, subject) for argument in node.args[:1])
                for node in walk(test)
            )
        case _:
            return False


def _changes_how_the_function_ends(edit: ClassMatchEdit, context: PythonFileContext) -> bool:
    last = edit.rest[-1] if edit.rest else None
    if isinstance(last, ast.Raise) or (last is not None and _returns_a_value(last)):
        return False
    node: ast.AST = edit.statement
    while (parent := context.parents.get(node)) is not None and _ends_a_block(node, parent):
        if isinstance(parent, _FUNCTIONS):
            return _returns_a_value_itself(parent) is not isinstance(last, ast.Return)
        node = parent
    return False


def _follows_an_enum_check(statement: ast.Match, context: PythonFileContext) -> bool:
    node: ast.AST = statement
    while (parent := context.parents.get(node)) is not None and not isinstance(node, _FUNCTIONS):
        match parent:
            case ast.Match(cases=cases) if any(
                isinstance(item, ast.MatchValue) for case in cases for item in walk(case.pattern)
            ):
                return True
            case ast.If(test=test, orelse=orelse) if node in orelse and _compares_a_member(test):
                return True
            case _:
                node = parent
    return False


def _compares_a_member(test: ast.expr) -> bool:
    return any(
        isinstance(node, ast.Compare)
        and any(isinstance(side, ast.Attribute) for side in (node.left, *node.comparators))
        for node in walk(test)
    )


def _may_show_a_mutated_input(statement: ast.Match, context: PythonFileContext) -> bool:
    node = _enclosing_function(statement, context)
    if node is None or _container_name(node.returns) is None:
        return False
    parameters = (*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs)
    return any(_container_name(parameter.annotation) in _MUTABLE for parameter in parameters)


def _container_name(annotation: ast.expr | None) -> str | None:
    match annotation:
        case ast.Constant(value=str() as text):
            return next((name for name in _CONTAINERS if text.strip().startswith(name)), None)
        case ast.Name(id=name) | ast.Subscript(value=ast.Name(id=name)) if name in _CONTAINERS:
            return name
        case _:
            return None


def _ends_a_block(node: ast.AST, parent: ast.AST) -> bool:
    match parent:
        case (
            ast.FunctionDef(body=body)
            | ast.AsyncFunctionDef(body=body)
            | ast.With(body=body)
            | ast.AsyncWith(body=body)
        ):
            blocks = [body]
        case ast.ExceptHandler(body=body) | ast.match_case(body=body):
            blocks = [body]
        case ast.If(body=body, orelse=orelse):
            blocks = [body, orelse]
        case ast.Try(body=body, orelse=orelse, finalbody=finalbody):
            blocks = [body, orelse, finalbody]
        case ast.Match():
            return True
        case _:
            return False
    return isinstance(node, ast.ExceptHandler) or any(block and block[-1] is node for block in blocks)


def _returns_a_value_itself(function: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    pending: list[ast.AST] = list(function.body)
    while pending:
        node = pending.pop()
        if isinstance(node, _DEFINITIONS):
            continue
        if _returns_a_value(node):
            return True
        pending.extend(child_nodes(node))
    return False


def _returns_a_value(node: ast.AST) -> bool:
    match node:
        case ast.Return(value=None | ast.Constant(value=None)):
            return False
        case ast.Return():
            return True
        case _:
            return False


def _first_body(statement: ast.stmt) -> Sequence[ast.stmt]:
    match statement:
        case ast.If(body=body) | ast.Match(cases=[ast.match_case(body=body), *_]):
            return body
        case _:
            return ()


def _does_nothing(statement: ast.stmt) -> bool:
    match statement:
        case ast.Pass() | ast.Expr(value=ast.Constant()):
            return True
        case _:
            return False


def _is_bare_exit(rest: Sequence[ast.stmt]) -> bool:
    match rest:
        case [*_, ast.Return(value=None) | ast.Continue()]:
            return True
        case _:
            return False


def _raises_builtin(statement: ast.Raise) -> bool:
    raised = statement.exc.func if isinstance(statement.exc, ast.Call) else statement.exc
    return isinstance(raised, ast.Name) and raised.id != "TypeError" and raised.id in _BUILTIN_NAMES


def _reads_target(edit: ClassMatchEdit, subject: ast.NamedExpr) -> bool:
    name = subject.target.id
    itself = any(
        isinstance(node, ast.Lambda) or (isinstance(node, ast.Name) and node.id == name) for node in walk(subject.value)
    )
    return not itself and any(
        isinstance(node, ast.Name) and node.id == name for item in (*edit.branch, *edit.rest) for node in walk(item)
    )


def _same_body(left: Sequence[ast.stmt], right: Sequence[ast.stmt]) -> bool:
    return len(left) == len(right) and all(map(ast.compare, left, right, strict=True))
