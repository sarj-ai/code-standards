import ast
import builtins
from dataclasses import dataclass, replace
from itertools import takewhile
import re
from typing import TYPE_CHECKING, Final, final, override
import unicodedata

from sarj_python_lint._fixes import apply_fixes, python_source_hash
from sarj_python_lint.rule_base import AutofixPolicy, Fix, TextEdit
from sarj_python_lint.rules._ast_names import root_name
from sarj_python_lint.rules._imports import TYPING_SOURCES


if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._literal_domains import InlineLiteral


_MIN_REPEATS: Final = 2
_BLANK_LINES_AFTER_ALIAS: Final = 2
_CAMEL_WORD: Final = re.compile(r"[A-Z]+(?![a-z])|[A-Z][a-z0-9]*|[0-9]+")
_VAGUE_NAMES: Final = frozenset(
    {
        "action", "category", "code", "collection", "event", "field", "item", "key", "kind", "level", "literal",
        "mode", "name", "operation", "option", "outcome", "phase", "reason", "resource", "result", "role", "source",
        "stage", "state", "status", "target", "type", "value",
    }
)  # fmt: skip


@dataclass(frozen=True, slots=True)
class LiteralAliasSuggestion:
    name: str
    anchor: ast.Subscript
    fix: Fix


@dataclass(frozen=True, slots=True)
class _Use:
    literal: ast.Subscript
    name: str
    scopes: tuple[str, ...]
    statement: ast.stmt


def suggest_literal_aliases(
    context: PythonFileContext,
    tree: ast.Module,
    groups: Iterable[Sequence[InlineLiteral]],
    *,
    fixable: frozenset[int],
) -> Mapping[int, LiteralAliasSuggestion]:
    suggestions: dict[int, LiteralAliasSuggestion] = {}
    taken_names: set[str] = set()
    taken_lines: set[int] = set()
    for group in groups:
        if len(group) < _MIN_REPEATS or any(
            item.location is not item.node or id(item.node) not in fixable for item in group
        ):
            continue
        suggestion = _suggestion(context, tree, [item.node for item in group])
        if suggestion is None:
            continue
        line = suggestion.fix.edits[0].start_line
        if suggestion.name in taken_names or line in taken_lines:
            continue
        taken_names.add(suggestion.name)
        taken_lines.add(line)
        suggestions[id(suggestion.anchor)] = suggestion
    return suggestions


def _suggestion(
    context: PythonFileContext, tree: ast.Module, literals: Sequence[ast.Subscript]
) -> LiteralAliasSuggestion | None:
    if len({ast.unparse(literal) for literal in literals}) != 1:
        return None
    uses = [use for literal in literals if (use := _use(context, tree, literal)) is not None]
    if (
        len(uses) != len(literals)
        or (name := _alias_name(uses)) is None
        or name in vars(builtins)
        or re.search(rf"\b{name}\b", unicodedata.normalize("NFKC", context.source))
    ):
        return None
    uses.sort(key=lambda use: (use.literal.lineno, use.literal.col_offset))
    anchor = uses[0].literal
    line = _declaration_line(context, tree, uses[0].statement)
    if (
        line is None
        or not context.imports.resolves(anchor.value, sources=TYPING_SOURCES, symbol="Literal")
        or not _imported_before(context, tree, anchor.value, line)
    ):
        return None
    newline = "\r\n" if "\r\n" in context.source else "\n"
    value = ast.get_source_segment(context.source, anchor)
    edits = [TextEdit(line, 1, line, 1, f"{name} = {value}{newline}{newline * _BLANK_LINES_AFTER_ALIAS}")]
    for use in uses:
        literal = use.literal
        if literal.end_lineno is None or literal.end_col_offset is None:
            return None
        edits.append(
            TextEdit(literal.lineno, literal.col_offset + 1, literal.end_lineno, literal.end_col_offset + 1, name)
        )
    fix = Fix(
        f"Declare `{name}` and use it for every repeat",
        AutofixPolicy.SUGGESTION,
        python_source_hash(context.source),
        tuple(edits),
    )
    return (
        LiteralAliasSuggestion(name, anchor, fix)
        if _only_names_literal(context.source, tree, fix, name, anchor)
        else None
    )


@final
class _AliasInliner(ast.NodeTransformer):
    def __init__(self, name: str, literal: ast.Subscript) -> None:
        self._name = name
        self._literal = literal

    @override
    def visit_Name(self, node: ast.Name) -> ast.expr:
        return self._literal if node.id == self._name else node


def _only_names_literal(source: str, tree: ast.Module, fix: Fix, name: str, literal: ast.Subscript) -> bool:
    try:
        fixed = ast.parse(apply_fixes(source, [replace(fix, safety=AutofixPolicy.SAFE)]))
        return _dump_without_alias(fixed, name, literal) == ast.dump(tree)
    except SyntaxError, ValueError, RecursionError:
        return False


def _dump_without_alias(fixed: ast.Module, name: str, literal: ast.Subscript) -> str | None:
    declaration = ast.dump(ast.Assign(targets=[ast.Name(id=name, ctx=ast.Store())], value=literal))
    body = [statement for statement in fixed.body if ast.dump(statement) != declaration]
    if len(body) != len(fixed.body) - 1:
        return None
    fixed.body = body
    _AliasInliner(name, literal).visit(fixed)
    return ast.dump(fixed)


def _use(context: PythonFileContext, tree: ast.Module, literal: ast.Subscript) -> _Use | None:
    named: str | None = None
    scopes: list[str] = []
    child: ast.AST = literal
    while (parent := context.parents.get(child)) is not None:
        if named is None:
            named = _annotated_name(parent, child)
        match parent:
            case ast.ClassDef(name=name) | ast.FunctionDef(name=name) | ast.AsyncFunctionDef(name=name):
                if _rebinds(context, parent, root_name(literal.value)):
                    return None
                scopes.append(name)
            case _ if parent is tree:
                if named is None or not isinstance(child, ast.stmt):
                    return None
                return _Use(literal, named, tuple(reversed(scopes)), child)
            case _:
                pass
        child = parent
    return None


def _rebinds(
    context: PythonFileContext, scope: ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef, name: str | None
) -> bool:
    return name in context.binding_inventory.bindings.get(scope, {}) or any(
        isinstance(parameter, ast.TypeVar | ast.ParamSpec | ast.TypeVarTuple) and parameter.name == name
        for parameter in scope.type_params
    )


def _annotated_name(owner: ast.AST, annotation: ast.AST) -> str | None:
    match owner:
        case ast.arg(arg=name, annotation=expected) if annotation is expected:
            return name
        case ast.AnnAssign(target=ast.Name(id=name) | ast.Attribute(attr=name), annotation=expected) if (
            annotation is expected
        ):
            return name
        case ast.FunctionDef(name=name, returns=expected) | ast.AsyncFunctionDef(name=name, returns=expected) if (
            annotation is expected
        ):
            return name
        case _:
            return None


def _alias_name(uses: Sequence[_Use]) -> str | None:
    names = {use.name.strip("_") for use in uses}
    if len(names) != 1 or not (name := names.pop()).isascii():
        return None
    words = _capitalized_words(name)
    if name in _VAGUE_NAMES:
        shared = _shared_owner_words(uses)
        if not shared:
            return None
        words = [*shared, *(word for word in words if word != shared[-1])]
    if not words or not words[0][0].isalpha():
        return None
    is_private = all(any(_is_private(scope) for scope in use.scopes) for use in uses)
    return f"{'_' if is_private else ''}{''.join(words)}"


def _capitalized_words(name: str) -> list[str]:
    return [word[:1].upper() + word[1:] for word in name.split("_") if word]


def _shared_owner_words(uses: Sequence[_Use]) -> list[str]:
    if not all(use.scopes for use in uses):
        return []
    owners = [_CAMEL_WORD.findall("".join(_capitalized_words(use.scopes[0]))) for use in uses]
    return [column[0] for column in takewhile(lambda column: len(set(column)) == 1, zip(*owners, strict=False))]


def _is_private(name: str) -> bool:
    return name.startswith("_") and not name.endswith("__")


def _declaration_line(context: PythonFileContext, tree: ast.Module, statement: ast.stmt) -> int | None:
    decorators = (
        statement.decorator_list if isinstance(statement, ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef) else []
    )
    line = min([statement.lineno, *(decorator.lineno for decorator in decorators)])
    lines = context.source.split("\n")
    has_lone_return = "\r" in context.source.replace("\r\n", "\n")
    if (
        statement.col_offset
        or has_lone_return
        or lines[0].startswith("\ufeff")
        or (decorators and not lines[line - 1].startswith("@"))
    ):
        return None
    previous = max((other for other in tree.body if other.lineno < statement.lineno), key=_end_line, default=None)
    if previous is None or _splits_overloads(previous, statement):
        return None
    previous_end = _end_line(previous)
    while line - 1 > previous_end and lines[line - 2].startswith("#"):
        line -= 1
    return line if line - 1 >= previous_end > 0 else None


def _end_line(statement: ast.stmt) -> int:
    return statement.end_lineno or 0


def _splits_overloads(previous: ast.stmt, statement: ast.stmt) -> bool:
    functions = (ast.FunctionDef, ast.AsyncFunctionDef)
    return isinstance(previous, functions) and isinstance(statement, functions) and previous.name == statement.name


def _imported_before(context: PythonFileContext, tree: ast.Module, head: ast.expr, line: int) -> bool:
    root = root_name(head)
    binding = None if root is None else context.resource_provenance.binding(root, head)
    if not isinstance(binding, ast.alias):
        return False
    node: ast.AST = binding
    while (parent := context.parents.get(node)) is not None and parent is not tree:
        node = parent
    return isinstance(node, ast.stmt) and node.end_lineno is not None and node.end_lineno < line
