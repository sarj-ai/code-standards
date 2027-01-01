import ast
from functools import cached_property
from io import StringIO
import re
import tokenize
from typing import TYPE_CHECKING, Final, Literal, NamedTuple, final
from unicodedata import normalize

from sarj_python_lint.rules._ast_index import children, walk
from sarj_python_lint.rules._runtime_names import RuntimeNames


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rule_base import Diagnostic


type _Comprehension = ast.ListComp | ast.SetComp | ast.DictComp | ast.GeneratorExp
type _Prefix = Literal[
    "capitalized",
    "casefolded",
    "expanded",
    "left_stripped",
    "lowered",
    "right_stripped",
    "stripped",
    "swapped_case",
    "trimmed",
    "uppered",
]
type _Function = ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda

_COMPREHENSIONS: Final = (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)
_DEFERRED: Final = (*_COMPREHENSIONS, ast.Lambda)
_FUNCTIONS: Final = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)
_STRING_METHODS: Final[Mapping[str, _Prefix]] = {
    "strip": "stripped",
    "lstrip": "left_stripped",
    "rstrip": "right_stripped",
    "lower": "lowered",
    "upper": "uppered",
    "casefold": "casefolded",
    "capitalize": "capitalized",
    "expandtabs": "expanded",
    "swapcase": "swapped_case",
    "removeprefix": "trimmed",
    "removesuffix": "trimmed",
}
_PATTERN_METHODS: Final = frozenset({"fullmatch", "match", "search"})
_SCOPE_READERS: Final = frozenset({"dir", "eval", "exec", "f_locals", "locals", "vars"})
_SHORT_NAME_LENGTH: Final = 2
_CONSUMING_BUILTINS: Final = frozenset(
    {"all", "any", "frozenset", "list", "max", "min", "next", "set", "sorted", "sum", "tuple"}
)
_CHECKER_DIRECTIVE: Final = re.compile(r":\s*ignore\b|noqa", re.IGNORECASE)


class CallBinding(NamedTuple):
    first: ast.Call
    repeats: tuple[ast.Call, ...]
    name: str


@final
class ComprehensionFixes:
    def __init__(self, context: PythonFileContext) -> None:
        self.context = context
        self.names = RuntimeNames(context)
        self._given_names: dict[_Function, set[str]] = {}

    def binding(self, diagnostic: Diagnostic) -> CallBinding | None:
        for node in self.context.nodes(*_COMPREHENSIONS):
            if len(node.generators) == 1 and any(
                (clause.lineno, clause.col_offset + 1) == (diagnostic.line, diagnostic.col)
                for clause in node.generators[0].ifs
            ):
                return self._binding(node)
        return None

    def _binding(self, node: _Comprehension) -> CallBinding | None:
        function = self._outermost_function(node)
        if (
            function is None
            or self._outlives_its_expression(node)
            or _reads_scope(function)
            or _binds_or_suspends(node)
        ):
            return None
        named = next(((call, stem) for call in _calls(_results(node)) if (stem := self._stem(call, node))), None)
        if named is None:
            return None
        call, stem = named
        filters = node.generators[0].ifs
        first, *repeats = [other for other in _calls([*filters, *_results(node)]) if ast.compare(call, other)]
        if (
            not any(self._always_runs(first, clause) for clause in filters)
            or any(map(self._text_depends_on, (first, *repeats)))
            or (isinstance(self.context.parents.get(first), ast.Compare) and self._is_joined_indirectly(node))
        ):
            return None
        return CallBinding(first, tuple(repeats), self._fresh_name(stem, function))

    def _is_joined_indirectly(self, node: _Comprehension) -> bool:
        child: ast.AST = node
        while isinstance(parent := self.context.parents.get(child), ast.expr | ast.keyword):
            match parent:
                case ast.Call(func=ast.Attribute(attr="join")) if child is not node and child in parent.args:
                    return True
                case _:
                    child = parent
        return False

    def _outlives_its_expression(self, node: _Comprehension) -> bool:
        child: ast.AST = node
        while not isinstance(child, ast.stmt | ast.Lambda) and (parent := self.context.parents.get(child)) is not None:
            if isinstance(child, ast.GeneratorExp) and not self._consumes(parent, child):
                return True
            child = parent
        return False

    def _consumes(self, parent: ast.AST, generator: ast.GeneratorExp) -> bool:
        match parent:
            case ast.For(iter=iterable):
                return iterable is generator
            case ast.Call(func=ast.Name(id=name) as callee, args=[first, *_]):
                return first is generator and name in _CONSUMING_BUILTINS and self.names.builtin(callee)
            case ast.Call(func=ast.Attribute(value=ast.Constant(value=str()), attr="join")):
                return True
            case _:
                return False

    def _outermost_function(self, node: ast.AST) -> _Function | None:
        outermost: _Function | None = None
        child: ast.AST = node
        while (parent := self.context.parents.get(child)) is not None:
            if (isinstance(parent, ast.comprehension) and parent.iter is child) or _in_generic_header(parent, child):
                return None
            if isinstance(parent, _FUNCTIONS):
                outermost = parent
            child = parent
        return outermost

    def _stem(self, call: ast.Call, node: _Comprehension) -> str | None:
        targets = _names(node.generators[0].target)
        read = next((name for name in _names(call) if name in targets), None)
        if read is None or call.keywords or not all(map(_is_plain_value, call.args)):
            return None
        subject = read.strip("_")
        descriptive = len(subject) > _SHORT_NAME_LENGTH
        match call.func:
            case ast.Attribute(value=ast.Name(id=receiver), attr=method) if (
                receiver in targets and (prefix := _STRING_METHODS.get(method)) is not None
            ):
                return f"{prefix}_{subject}" if descriptive else prefix
            case ast.Attribute(value=ast.Name() as pattern, attr=method) if (
                method in _PATTERN_METHODS and self._is_pattern(pattern) and not self._stores_or_compares(node, call)
            ):
                return "matched"
            case _:
                return None

    def _stores_or_compares(self, node: _Comprehension, call: ast.Call) -> bool:
        if _compares_with_itself(node, call):
            return True
        statement: ast.AST | None = node
        while isinstance(statement, ast.expr | ast.keyword | ast.comprehension):
            statement = self.context.parents.get(statement)
        return isinstance(statement, ast.Assign) and any(
            ast.compare(call, other) and not isinstance(self.context.parents.get(other), ast.Attribute | ast.Subscript)
            for other in _calls(_results(node))
        )

    def _is_pattern(self, receiver: ast.Name) -> bool:
        match self.names.assigned_value(receiver):
            case ast.Call(func=callee):
                return self.names.imported_qualified(callee) == "re.compile"
            case _:
                return False

    def _always_runs(self, call: ast.Call, clause: ast.expr) -> bool:
        child: ast.AST = call
        conditional = False
        while child is not clause:
            parent = self.context.parents.get(child)
            match parent:
                case None | ast.IfExp() | ast.Dict():
                    return False
                case ast.BoolOp(op=ast.And(), values=values):
                    conditional |= values[0] is not child
                case ast.BoolOp(values=values) if conditional or values[0] is not child:
                    return False
                case ast.Compare(left=left, comparators=[first, *_]) if child is not left and child is not first:
                    return False
                case ast.BoolOp():
                    pass
                case _ if conditional:
                    return False
                case _:
                    pass
            child = parent
        return True

    def _text_depends_on(self, call: ast.Call) -> bool:
        if (
            call.end_lineno is None
            or call.end_col_offset is None
            or self._has_blocking_comment(call.lineno, call.end_lineno)
            or self._line_after(call)[:1].isidentifier()
        ):
            return True
        child: ast.AST = call
        while (parent := self.context.parents.get(child)) is not None and not isinstance(parent, ast.stmt):
            if isinstance(parent, ast.Interpolation):
                return True
            if isinstance(parent, ast.FormattedValue):
                remainder = self._line_after(parent.value).lstrip(" \t)")
                if not remainder or remainder.startswith("="):
                    return True
            child = parent
        return False

    def _line_after(self, node: ast.expr) -> str:
        line = self._lines[(node.end_lineno or node.lineno) - 1].rstrip("\r\n")
        return line.encode("utf-8")[node.end_col_offset :].decode("utf-8")

    def _has_blocking_comment(self, start: int, end: int) -> bool:
        return any(
            token.type == tokenize.COMMENT
            and start <= token.start[0] <= end
            and (start != end or _CHECKER_DIRECTIVE.search(token.string) is not None)
            for token in self._tokens
        )

    def _fresh_name(self, stem: str, function: _Function) -> str:
        others = [
            range(node.lineno, (node.end_lineno or node.lineno) + 1)
            for node in self.context.nodes(ast.FunctionDef, ast.AsyncFunctionDef)
            if node is not function and self._outermost_function(node) is None
        ]
        given = self._given_names.setdefault(function, set())
        occupied = given | {
            normalize("NFKC", token.string)
            for token in self._tokens
            if token.type == tokenize.NAME and not any(token.start[0] in lines for lines in others)
        }
        name = stem
        suffix = 2
        while name in occupied:
            name = f"{stem}_{suffix}"
            suffix += 1
        given.add(name)
        return name

    @cached_property
    def _lines(self) -> Sequence[str]:
        return StringIO(self.context.source, newline="").readlines()

    @cached_property
    def _tokens(self) -> Sequence[tokenize.TokenInfo]:
        return list(tokenize.generate_tokens(StringIO(self.context.source, newline="").readline))


def _in_generic_header(owner: ast.AST, child: ast.AST) -> bool:
    return (
        isinstance(owner, ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef)
        and bool(owner.type_params)
        and child not in owner.body
    )


def _names(node: ast.expr) -> list[str]:
    return [name.id for name in walk(node) if isinstance(name, ast.Name)]


def _binds_or_suspends(node: _Comprehension) -> bool:
    expressions = (*node.generators[0].ifs, *_results(node))
    return any(isinstance(part, ast.NamedExpr) for part in _evaluated_here(expressions)) or any(
        isinstance(part, ast.Await) for expression in expressions for part in walk(expression)
    )


def _results(node: _Comprehension) -> tuple[ast.expr, ...]:
    match node:
        case ast.DictComp(key=key, value=value):
            return (key,) if value is None else (key, value)
        case _:
            return (node.elt,)


def _calls(expressions: Sequence[ast.expr]) -> Iterator[ast.Call]:
    return (node for node in _evaluated_here(expressions) if isinstance(node, ast.Call))


def _evaluated_here(expressions: Sequence[ast.expr]) -> Iterator[ast.AST]:
    stack: list[ast.AST] = list(reversed(expressions))
    while stack:
        node = stack.pop()
        if isinstance(node, _DEFERRED):
            continue
        yield node
        stack.extend(reversed(children(node)))


def _compares_with_itself(node: _Comprehension, call: ast.Call) -> bool:
    return any(
        isinstance(part, ast.Compare)
        and sum(isinstance(other, ast.Call) and ast.compare(call, other) for other in walk(part)) > 1
        for expression in (*node.generators[0].ifs, *_results(node))
        for part in walk(expression)
    )


def _reads_scope(function: _Function) -> bool:
    return any(
        (isinstance(node, ast.Name) and node.id in _SCOPE_READERS)
        or (isinstance(node, ast.Attribute) and node.attr in _SCOPE_READERS)
        for node in walk(function)
    )


def _is_plain_value(node: ast.expr) -> bool:
    match node:
        case ast.Constant() | ast.Name():
            return True
        case ast.Tuple(elts=elements):
            return all(map(_is_plain_value, elements))
        case _:
            return False
