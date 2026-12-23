import ast
from dataclasses import dataclass
from itertools import count
import re
from typing import TYPE_CHECKING, Final
import warnings

from sarj_python_lint._fixes import python_source_hash
from sarj_python_lint.rule_base import AutofixPolicy, Fix, TextEdit
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._suppression_comments import scan_comments_or_none


if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from sarj_python_lint._file_context import PythonFileContext


_TITLE: Final = "Name the SQL parameters once you have confirmed each shared value has one PostgreSQL type"
_PLACEHOLDER = re.compile(r"%%|%s")
_PARAMETER_NAME = re.compile(r"[a-z][a-z0-9_]*")
_CAMEL_WORD = re.compile(r"[A-Z][a-z0-9]*")
_TYPE = (
    r"(?P<type>(?:uuid|text|varchar|int|int2|int4|int8|integer|smallint|bigint|bool|boolean|numeric|real|float4|float8"
    r"|date|timestamptz|json|jsonb|bytea)\b(?:\s*\[\s*\])?+)"
)
_CAST_END = (
    r"(?=\s*(?:$|[),;=<>+*|]|-(?!-)|::"
    r"|(?:AS|IS|AND|OR|NOT|IN|THEN|ELSE|END|WHEN|FROM|WHERE|ORDER|GROUP|LIMIT|RETURNING|ON|UNION)\b))"
)
_OPERATOR = r"(?:=|<>|!=|<=?|>=?|\bIS\s+(?:NOT\s+)?DISTINCT\s+FROM\b|\bI?LIKE\b)\s*(?P<any>\bANY\s*\(\s*)?$"
_CAST_AFTER = re.compile(rf"\s*::\s*{_TYPE}{_CAST_END}", re.IGNORECASE)
_CAST_CALL_AFTER = re.compile(rf"\s+AS\s+{_TYPE}\s*\)", re.IGNORECASE)
_CAST_CALL_BEFORE = re.compile(r"\bCAST\s*\(\s*$", re.IGNORECASE)
_UNREAD_BEFORE = re.compile(r"(?:\bCAST\s*\([\s(]*|(?:\*/|\})[\s(]*|--[^\r\n]*[\r\n][\s(]*)$", re.IGNORECASE)
_UNREAD_AFTER = re.compile(r"[\s)]*+(?:--[^\r\n]*+[\s)]*+)*+(?:::|/\*|\{)")
_CAST_BEFORE = re.compile(rf"::\s*{_TYPE}\s*{_OPERATOR}", re.IGNORECASE)
_JSON_TEXT_BEFORE = re.compile(rf"->>\s*(?:'[^']*'|\d+)\s*\)?\s*{_OPERATOR}", re.IGNORECASE)
_COLUMN_BEFORE = re.compile(rf"(?<![:\w])(?P<column>\w+)\s*{_OPERATOR}", re.IGNORECASE)
_COALESCED_COLUMN_BEFORE = re.compile(r"(?P<column>\w+)\s*=\s*COALESCE\s*\(\s*$", re.IGNORECASE)
_LIMIT_BEFORE = re.compile(r"\b(?P<column>LIMIT|OFFSET)\s+$", re.IGNORECASE)
_INSERT = re.compile(r"\bINSERT\s+INTO\s+[^()]*\((?P<columns>[^()]*)\)\s*VALUES\s*\(", re.IGNORECASE)
_TYPE_ALIASES: Final[Mapping[str, str]] = {"bool": "boolean", "int": "integer", "int4": "integer", "int8": "bigint"}
_CONVERTERS = frozenset({"str", "int", "float", "bool", "list", "tuple", "sorted", "fromkeys", "Json", "Jsonb"})
_DUMPS = frozenset({"model_dump", "model_dump_json", "isoformat", "total_seconds"})


@dataclass(frozen=True, slots=True)
class _Slot:
    before: str
    after: str

    def own_cast(self) -> str | None:
        cast = _CAST_AFTER.match(self.after)
        if cast is None and _CAST_CALL_BEFORE.search(self.before):
            cast = _CAST_CALL_AFTER.match(self.after)
        return None if cast is None else _canonical_type(cast["type"])

    def parameter_type(self) -> str | None:
        if (declared := self.own_cast()) is not None:
            return declared
        if cast := _CAST_BEFORE.search(self.before):
            return _canonical_type(cast["type"]) + ("[]" if cast["any"] else "")
        if text := _JSON_TEXT_BEFORE.search(self.before):
            return "text[]" if text["any"] else "text"
        return None

    def has_unread_cast(self) -> bool:
        return self.own_cast() is None and (
            _UNREAD_BEFORE.search(self.before) is not None or _UNREAD_AFTER.match(self.after) is not None
        )

    def is_array(self) -> bool | None:
        if (declared := self.parameter_type()) is not None:
            return declared.endswith("[]")
        comparison = _COLUMN_BEFORE.search(self.before)
        return None if comparison is None else comparison["any"] is not None

    def column(self) -> str | None:
        for pattern in (_COLUMN_BEFORE, _COALESCED_COLUMN_BEFORE, _LIMIT_BEFORE):
            if match := pattern.search(self.before):
                return match["column"].lower()
        return self._inserted_column()

    def _inserted_column(self) -> str | None:
        *_, insert = (None, *_INSERT.finditer(self.before))
        if insert is None:
            return None
        depth = position = 0
        for character in self.before[insert.end() :]:
            depth += (character == "(") - (character == ")")
            position += character == "," and depth == 0
            if depth < 0:
                return None
        columns = [column.strip(' \t\r\n"').lower() for column in insert["columns"].split(",")]
        return columns[position] if depth == 0 and position < len(columns) else None


@dataclass(frozen=True, slots=True)
class _Value:
    expression: ast.expr
    slots: tuple[_Slot, ...]
    positions: tuple[int, ...]

    def has_one_type(self) -> bool:
        if len(self.slots) == 1:
            return True
        if any(slot.has_unread_cast() for slot in self.slots):
            return False
        types = {declared for slot in self.slots if (declared := slot.parameter_type()) is not None}
        shapes = {array for slot in self.slots if (array := slot.is_array()) is not None}
        return len(types) <= 1 and len(shapes) <= 1

    def names(self) -> list[str]:
        candidates = (_expression_name(self.expression), _qualified_name(self.expression), self.slots[0].column())
        return [name for name in candidates if name is not None and _PARAMETER_NAME.fullmatch(name)]


def named_parameters_fix(
    template: ast.Constant, parameters: ast.Tuple | ast.List, context: PythonFileContext
) -> tuple[Fix, ...]:
    comments = scan_comments_or_none(context.source)
    if (
        comments is None
        or any(parameters.lineno <= comment.line <= _end_line(parameters) for comment in comments)
        or any(template.lineno <= comment.line <= _end_line(template) and "%" in comment.body for comment in comments)
        or any(isinstance(node, ast.NamedExpr | ast.Yield | ast.YieldFrom) for node in walk_ast(parameters))
    ):
        return ()
    values = _values(str(template.value), parameters)
    if (
        not all(value.has_one_type() for value in values)
        or (names := _names(values)) is None
        or (literal := _renamed_literal(template, names, context)) is None
        or (mapping := _mapping(values, names, parameters, context)) is None
    ):
        return ()
    edits = (_replace(template, literal), _replace(parameters, mapping))
    return (Fix(_TITLE, AutofixPolicy.SUGGESTION, python_source_hash(context.source), edits),)


def can_share(expression: ast.expr) -> bool:
    return not isinstance(expression, ast.Constant) and not any(
        isinstance(node, ast.Call | ast.Await | ast.Yield | ast.YieldFrom | ast.NamedExpr)
        for node in walk_ast(expression)
    )


def _values(text: str, parameters: ast.Tuple | ast.List) -> list[_Value]:
    tokens = [token for token in _PLACEHOLDER.finditer(text) if token.group() == "%s"]
    grouped: dict[str, _Value] = {}
    for position, (expression, token) in enumerate(zip(parameters.elts, tokens, strict=True)):
        key = ast.dump(expression) if can_share(expression) else str(position)
        slot = _Slot(text[: token.start()], text[token.end() :])
        earlier = grouped.get(key, _Value(expression, (), ()))
        grouped[key] = _Value(earlier.expression, (*earlier.slots, slot), (*earlier.positions, position))
    return list(grouped.values())


def _names(values: Sequence[_Value]) -> Mapping[int, str] | None:
    chosen: dict[int, str] = {}
    for candidates, value in sorted(((value.names(), value) for value in values), key=lambda item: len(item[0])):
        name = next((candidate for candidate in candidates if candidate not in chosen.values()), None)
        if name is None:
            return None
        chosen.update(dict.fromkeys(value.positions, name))
    return chosen


def _renamed_literal(template: ast.Constant, names: Mapping[int, str], context: PythonFileContext) -> str | None:
    if (segment := ast.get_source_segment(context.source, template)) is None:
        return None
    literal = _named(segment, names)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", SyntaxWarning)
        try:
            renamed = ast.parse(f"({literal})", mode="eval").body
        except SyntaxError, ValueError:
            return None
    expected = _named(str(template.value), names)
    return literal if isinstance(renamed, ast.Constant) and renamed.value == expected else None


def _named(text: str, names: Mapping[int, str]) -> str:
    positions = count()
    return _PLACEHOLDER.sub(
        lambda token: token.group() if token.group() == "%%" else f"%({names.get(next(positions), '')})s", text
    )


def _mapping(
    values: Sequence[_Value], names: Mapping[int, str], parameters: ast.Tuple | ast.List, context: PythonFileContext
) -> str | None:
    entries: list[str] = []
    for value in values:
        if (segment := ast.get_source_segment(context.source, value.expression)) is None:
            return None
        entries.append(f'"{names[value.positions[0]]}": {segment}')
    if parameters.lineno == _end_line(parameters):
        return "{" + ", ".join(entries) + "}"
    line = context.source_lines[parameters.lineno - 1]
    indent = line[: len(line) - len(line.lstrip())]
    return "{\n" + "".join(f"{indent}    {entry},\n" for entry in entries) + indent + "}"


def _expression_name(expression: ast.expr) -> str | None:
    match expression:
        case ast.Name(id=name):
            return name.strip("_").lower()
        case ast.Attribute(value=owner, attr="value"):
            return _expression_name(owner)
        case ast.Attribute(attr="id"):
            return _qualified_name(expression)
        case ast.Attribute(value=ast.Name(id=owner), attr=member) if member.isupper() and not owner.isupper():
            words = _CAMEL_WORD.findall(owner)
            return f"{member}_{words[-1]}".lower() if words else member.lower()
        case ast.Attribute(attr=name):
            return name.strip("_").lower()
        case ast.Call(func=ast.Name(id=name) | ast.Attribute(attr=name), args=[argument]) if name in _CONVERTERS:
            return _expression_name(argument)
        case ast.Call(func=ast.Attribute(value=owner, attr=method)) if method in _DUMPS:
            name = _expression_name(owner)
            return f"{name}_seconds" if name and method == "total_seconds" else name
        case ast.ListComp(elt=element, generators=[ast.comprehension(target=target, iter=items)]):
            name = _expression_name(element)
            return _expression_name(items) if name == _expression_name(target) else name and _plural(name)
        case ast.IfExp(body=body, orelse=ast.Constant(value=None)):
            return _expression_name(body)
        case ast.Compare(left=left, ops=[ast.IsNot()], comparators=[ast.Constant(value=None)]):
            return (name := _expression_name(left)) and f"has_{name}"
        case _:
            return None


def _qualified_name(expression: ast.expr) -> str | None:
    match expression:
        case ast.Attribute(value=owner, attr="value"):
            return _qualified_name(owner)
        case ast.Attribute(value=ast.Name(id="self" | "cls"), attr=name):
            return name.strip("_").lower()
        case ast.Attribute(value=owner, attr=name) if (prefix := _expression_name(owner)) is not None:
            return f"{prefix}_{name.strip('_')}".lower()
        case ast.IfExp(body=body, orelse=ast.Constant(value=None)):
            return _qualified_name(body)
        case ast.Call(func=ast.Name(id=name) | ast.Attribute(attr=name), args=[argument]) if name in _CONVERTERS:
            return _qualified_name(argument)
        case _:
            return None


def _plural(name: str) -> str:
    if name.endswith("s"):
        return f"{name}es"
    return f"{name[:-1]}ies" if re.search(r"[^aeiou]y$", name) else f"{name}s"


def _canonical_type(name: str) -> str:
    base, bracket, _ = name.lower().partition("[")
    base = base.strip()
    return _TYPE_ALIASES.get(base, base) + ("[]" if bracket else "")


def _end_line(node: ast.expr) -> int:
    return node.end_lineno or node.lineno


def _replace(node: ast.expr, replacement: str) -> TextEdit:
    return TextEdit(
        node.lineno, node.col_offset + 1, _end_line(node), (node.end_col_offset or node.col_offset) + 1, replacement
    )
