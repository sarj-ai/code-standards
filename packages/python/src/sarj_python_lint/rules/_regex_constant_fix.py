import ast
from functools import cached_property
import re
from typing import TYPE_CHECKING, Final, final
from unicodedata import normalize
import warnings

from sarj_python_lint._fixes import python_source_hash
from sarj_python_lint.rule_base import AutofixPolicy, Fix, TextEdit
from sarj_python_lint.rules._suppression_comments import comment_lines


if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from sarj_python_lint._file_context import PythonFileContext


_FLAGS_INDEX: Final[Mapping[str, int]] = {"sub": 4, "subn": 4, "split": 3}
_DEFAULT_FLAGS_INDEX = 2
_ARGUMENT_NAMES = frozenset({"repl", "string", "count", "maxsplit", "flags"})
_GENERIC_SUBJECTS = frozenset(
    {
        "arg",
        "content",
        "data",
        "element",
        "entry",
        "item",
        "line",
        "obj",
        "part",
        "raw",
        "result",
        "string",
        "text",
        "value",
    }
)
_PATTERN_NAMES: Final[Mapping[str, str]] = {
    r"\s+": "WHITESPACE",
    r"\d": "DIGIT",
    r"\d+": "DIGITS",
    "[0-9]+": "DIGITS",
    "[1-9][0-9]*": "POSITIVE_INTEGER",
    "[0-9a-f]{40}": "SHA1",
    "[0-9a-f]{64}": "SHA256",
    "[a-f0-9]{64}": "SHA256",
    "sha256:[0-9a-f]{64}": "SHA256_DIGEST",
}
_MINIMUM_SUBJECT_LENGTH = 2
_MAX_CONSTANTS = 64
_WORD_BOUNDARY = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|[^A-Za-z0-9]+")
_OPENING = re.compile(rb"\s*\(\s*")
_SEPARATOR = re.compile(rb"\s*,\s*")
_CLOSING = re.compile(rb"\s*,?\s*\)")


@final
class RegexConstantFixer:
    def __init__(self, context: PythonFileContext) -> None:
        self._context = context

    def fixes(self, call: ast.Call, function: ast.FunctionDef | ast.AsyncFunctionDef) -> tuple[Fix, ...]:
        match call:
            case ast.Call(
                func=ast.Attribute(value=ast.Name() as module, attr=method), args=[ast.Constant() as pattern, *_]
            ) if method != "compile":
                pass
            case _:
                return ()
        if (
            not self._available
            or module.id not in self._available_modules
            or not self._has_room_after_header(call)
            or self._has_comment(call)
            or self._is_in_formatted_string(call)
        ):
            return ()
        flags = _trailing_flags(call, method)
        if flags is None or not _compiles(pattern, flags, module.id) or not (removals := self._removals(call, flags)):
            return ()
        arguments = b", ".join(self._segment(node) for node in (pattern, *flags)).decode("utf-8")
        name = self._existing_constant(call, module.id, (pattern, *flags))
        insertion: tuple[TextEdit, ...] = ()
        if name is None:
            if (
                sum(map(_is_constant, self._header)) >= _MAX_CONSTANTS
                or (name := self._fresh_name(call, function, method, pattern)) is None
            ):
                return ()
            opening, closing = ("(\n    ", "\n)") if "\n" in arguments else ("(", ")")
            insertion = (self._insertion(f"{name} = {module.id}.compile{opening}{arguments}{closing}\n"),)
        edits = (*insertion, self._edit(self._start(module), self._end(module), name), *removals)
        return (
            Fix(
                "Move the pattern to a module constant",
                AutofixPolicy.SAFE,
                python_source_hash(self._context.source),
                edits,
            ),
        )

    @cached_property
    def _available(self) -> bool:
        return (
            "\r" not in self._context.source
            and not self._context.dynamic_namespace
            and not any(name.id == "dir" for name in self._context.nodes(ast.Name))
        )

    @cached_property
    def _normalized_source(self) -> str:
        return normalize("NFKC", self._context.source)

    @cached_property
    def _source(self) -> bytes:
        return self._context.source.encode("utf-8")

    @cached_property
    def _line_starts(self) -> tuple[int, ...]:
        starts = [0]
        for line in self._source.split(b"\n"):
            starts.append(starts[-1] + len(line) + 1)
        return tuple(starts)

    @cached_property
    def _comments(self) -> Mapping[int, str]:
        return comment_lines(tuple(self._context.source_lines))

    @cached_property
    def _body(self) -> Sequence[ast.stmt]:
        return () if self._context.tree is None else self._context.tree.body

    @cached_property
    def _header(self) -> Sequence[ast.stmt]:
        modules = _regex_modules(self._body)
        length = next(
            (index for index, statement in enumerate(self._body) if not _is_header(statement, modules)),
            len(self._body),
        )
        return self._body[:length]

    @cached_property
    def _available_modules(self) -> frozenset[str]:
        return _regex_modules(self._header) - self._context.type_parameter_names

    @cached_property
    def _binding_counts(self) -> Mapping[str, int]:
        counts: dict[str, int] = {}
        for names in self._context.binding_inventory.bindings.values():
            for name, owners in names.items():
                counts[name] = counts.get(name, 0) + len(owners)
        return counts

    @cached_property
    def _comments_below_header(self) -> Sequence[int]:
        following = self._body[len(self._header)].lineno
        return [line for line in self._comments if (self._header[-1].end_lineno or 0) < line < following]

    def _has_room_after_header(self, call: ast.Call) -> bool:
        following = self._body[len(self._header) :]
        end = self._header[-1].end_lineno or 0
        lines = self._context.source_lines
        return (
            bool(following)
            and end < following[0].lineno <= call.lineno
            and not lines[end - 1].rstrip().endswith("\\")
            and end + 1 not in self._comments_below_header
            and not any(lines[line - 1][0].isspace() for line in self._comments_below_header)
        )

    def _has_comment(self, call: ast.Call) -> bool:
        statement: ast.AST | None = call
        while statement is not None and not isinstance(statement, ast.stmt):
            statement = self._context.parents.get(statement)
        first = call.lineno if statement is None else statement.lineno
        return any(line in self._comments for line in range(first - 1, (call.end_lineno or call.lineno) + 1))

    def _is_in_formatted_string(self, call: ast.Call) -> bool:
        node: ast.AST | None = call
        while node is not None and not isinstance(node, ast.stmt):
            if isinstance(node, ast.JoinedStr | ast.TemplateStr):
                return True
            node = self._context.parents.get(node)
        return False

    def _start(self, node: ast.expr | ast.keyword) -> int:
        return self._line_starts[node.lineno - 1] + node.col_offset

    def _end(self, node: ast.expr | ast.keyword) -> int:
        return self._line_starts[(node.end_lineno or node.lineno) - 1] + (node.end_col_offset or 0)

    def _segment(self, node: ast.expr) -> bytes:
        return self._source[self._start(node) : self._end(node)]

    def _edit(self, start: int, end: int, replacement: str) -> TextEdit:
        first = self._source.count(b"\n", 0, start)
        last = self._source.count(b"\n", 0, end)
        return TextEdit(
            first + 1, start - self._line_starts[first] + 1, last + 1, end - self._line_starts[last] + 1, replacement
        )

    def _removals(self, call: ast.Call, flags: tuple[ast.expr, ...]) -> tuple[TextEdit, ...]:
        pattern = call.args[0]
        if _OPENING.fullmatch(self._source, self._end(call.func), self._start(pattern)) is None:
            return ()
        separator = _SEPARATOR.match(self._source, self._end(pattern), self._end(call))
        if separator is None:
            return ()
        removed = self._edit(self._start(pattern), separator.end(), "")
        if not flags:
            return (removed,)
        *_, previous, last = (*call.args, *call.keywords)
        if (
            previous is pattern
            or _SEPARATOR.fullmatch(self._source, self._end(previous), self._start(last)) is None
            or _CLOSING.fullmatch(self._source, self._end(last), self._end(call)) is None
        ):
            return ()
        return (removed, self._edit(self._end(previous), self._end(last), ""))

    def _existing_constant(self, call: ast.Call, module: str, arguments: Sequence[ast.expr]) -> str | None:
        wanted = [ast.dump(argument) for argument in arguments]
        for statement in self._body:
            if (statement.end_lineno or statement.lineno) >= call.lineno or isinstance(
                statement, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef
            ):
                return None
            match statement:
                case (
                    ast.Assign(targets=[ast.Name(id=name)], value=ast.Call() as value)
                    | ast.AnnAssign(target=ast.Name(id=name), value=ast.Call() as value)
                ) if (
                    _is_compile_call(value, frozenset({module}))
                    and [ast.dump(argument) for argument in value.args] == wanted
                    and self._binding_counts.get(name) == 1
                    and not name.startswith("__")
                    and name not in self._context.type_parameter_names
                ):
                    return name
                case _:
                    continue
        return None

    def _fresh_name(
        self, call: ast.Call, function: ast.FunctionDef | ast.AsyncFunctionDef, method: str, pattern: ast.Constant
    ) -> str | None:
        known = _PATTERN_NAMES.get(pattern.value, "") if isinstance(pattern.value, str) else ""
        owner = _constant_words(function.name)
        subject = _constant_words(_subject_name(call, method) or "")
        qualified = "_".join(word for word in (owner, subject) if word)
        if len(subject) < _MINIMUM_SUBJECT_LENGTH:
            stems = (owner, qualified)
        elif subject.lower() in _GENERIC_SUBJECTS:
            stems = (qualified, owner)
        else:
            stems = (subject, qualified, owner)
        for stem in (known, *stems):
            name = f"_{stem}_PATTERN"
            if stem and name.isidentifier() and name.isascii() and name not in self._normalized_source:
                return name
        return None

    def _insertion(self, statement: str) -> TextEdit:
        last = self._header[-1]
        following = self._body[len(self._header)]
        line = (last.end_lineno or last.lineno) + 1
        if not _is_constant(last):
            if (
                _is_constant(following)
                and not self._comments_below_header
                and not self._context.source_lines[following.lineno - 2].strip()
            ):
                line = following.lineno
            else:
                statement = f"\n\n{statement}"
        return TextEdit(line, 1, line, 1, statement)


def _regex_modules(statements: Sequence[ast.stmt]) -> frozenset[str]:
    return frozenset(
        alias.asname or alias.name
        for statement in statements
        if isinstance(statement, ast.Import)
        for alias in statement.names
        if alias.name == "re"
    )


def _is_header(statement: ast.stmt, modules: frozenset[str]) -> bool:
    match statement:
        case (ast.Import() | ast.ImportFrom() | ast.Expr(value=ast.Constant(value=str()))) | ast.If(
            test=ast.Name(id="TYPE_CHECKING") | ast.Attribute(attr="TYPE_CHECKING"), orelse=[]
        ):
            return True
        case ast.Assign(targets=[ast.Name()], value=ast.Call() as value):
            return _is_compile_call(value, modules)
        case _:
            return False


def _is_compile_call(call: ast.Call, modules: frozenset[str]) -> bool:
    match call:
        case ast.Call(
            func=ast.Attribute(value=ast.Name(id=name), attr="compile"), args=[ast.Constant(), *_], keywords=[]
        ):
            return name in modules
        case _:
            return False


def _is_constant(statement: ast.stmt) -> bool:
    match statement:
        case ast.Assign(targets=[ast.Name()]) | ast.AnnAssign(target=ast.Name()):
            return True
        case _:
            return False


def _trailing_flags(call: ast.Call, method: str) -> tuple[ast.expr, ...] | None:
    index = _FLAGS_INDEX.get(method, _DEFAULT_FLAGS_INDEX)
    if len(call.args) > index + 1 or any(keyword.arg not in _ARGUMENT_NAMES for keyword in call.keywords):
        return None
    if len(call.args) == index + 1:
        return (call.args[index],) if not call.keywords else None
    match [position for position, keyword in enumerate(call.keywords) if keyword.arg == "flags"]:
        case []:
            return ()
        case [position] if position == len(call.keywords) - 1:
            return (call.keywords[position].value,)
        case _:
            return None


def _compiles(pattern: ast.Constant, flags: tuple[ast.expr, ...], module: str) -> bool:
    if not isinstance(pattern.value, str | bytes):
        return False
    value = re.NOFLAG
    for node in flags:
        if (flag := _flag_value(node, module)) is None:
            return False
        value |= flag
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error")
            compiled = re.compile(pattern.value, value)
    except re.PatternError, OverflowError, RecursionError, ValueError, Warning:
        return False
    return not compiled.flags & re.LOCALE


def _flag_value(node: ast.expr, module: str) -> re.RegexFlag | None:
    match node:
        case ast.Attribute(value=ast.Name(id=name), attr=attribute) if name == module:
            return re.RegexFlag.__members__.get(attribute)
        case ast.BinOp(op=ast.BitOr(), left=left, right=right):
            values = (_flag_value(left, module), _flag_value(right, module))
            return None if values[0] is None or values[1] is None else values[0] | values[1]
        case _:
            return None


def _subject_name(call: ast.Call, method: str) -> str | None:
    index = 2 if method in {"sub", "subn"} else 1
    keyword = next((keyword.value for keyword in call.keywords if keyword.arg == "string"), None)
    node = call.args[index] if len(call.args) > index else keyword
    while node is not None:
        match node:
            case ast.Name(id=name) | ast.Attribute(attr=name) | ast.Subscript(slice=ast.Constant(value=str() as name)):
                return name
            case (
                ast.Subscript(value=value)
                | ast.Call(func=ast.Name(), args=[value], keywords=[])
                | ast.Call(func=ast.Attribute(value=value), args=[], keywords=[])
            ):
                node = value
            case _:
                return None
    return None


def _constant_words(name: str) -> str:
    return "_".join(word for word in _WORD_BOUNDARY.split(name) if word).upper()
