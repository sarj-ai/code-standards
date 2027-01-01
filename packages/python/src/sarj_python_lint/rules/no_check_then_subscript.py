from __future__ import annotations

import ast
from collections.abc import Collection
from dataclasses import dataclass
import re
import sys
from typing import TYPE_CHECKING, Final, NamedTuple, final, override

from sarj_python_lint._fixes import python_source_hash
from sarj_python_lint._type_baseline import Columns, accepted_error_columns
from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    Fix,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
    TextEdit,
)
from sarj_python_lint.rules._ast_index import children as child_nodes, walk as walk_ast
from sarj_python_lint.rules._ast_names import root_name, terminal_name
from sarj_python_lint.rules._binding_inventory import binding_names
from sarj_python_lint.rules._declared_types import MAPPINGS, DeclaredTypes, KnownType
from sarj_python_lint.rules._evaluation_order import EvaluationOrder
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence

    from sarj_python_lint._file_context import PythonFileContext


_MAPPING_CONTAINERS: Final = frozenset(
    {"dict", "Mapping", "MutableMapping", "MappingProxyType", "defaultdict", "OrderedDict", "ChainMap"}
)
_NON_MAPPING_CONTAINERS: Final = frozenset(
    {"list", "set", "frozenset", "tuple", "Sequence", "MutableSequence", "Collection", "str", "bytes", "Iterable"}
)
_OPAQUE_VALUE_TYPES: Final = frozenset({"Any", "object", "JsonValue", "JSONValue"})
_MUTATING_METHODS: Final = frozenset({"pop", "popitem", "clear", "setdefault", "update"})
_MAX_FIX_LINE_LENGTH: Final = 100
_FAR: Final = sys.maxsize
_PAIR_LEN: Final = 2
_MIN_ASSIGN_BODY_LEN: Final = 2
_SCOPES: Final = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)
_NAMESPACE_READERS: Final = frozenset({"dir", "eval", "exec", "locals", "vars"})
_READ_ONLY: Final = frozenset({"Mapping", "MappingProxyType"})
_SELF_PRINTING: Final = re.compile(r"=\s*[}!:]")
_FALLBACK_BINDING_NAMES: Final = ("value", "found", "entry", "item")

_BAD_EXAMPLE: Final = """\
def lookup_header(headers: dict[str, str], key: str) -> str:
    if key in headers:
        return headers[key]
    return ""
"""

_GOOD_EXAMPLE: Final = """\
def lookup_header(headers: dict[str, str], key: str) -> str:
    if (value := headers.get(key)) is not None:
        return value
    return ""
"""


class _MappingTypeInfo(NamedTuple):
    is_non_mapping: bool
    allows_none_value: bool
    provably_non_none_mapping: bool


_UNKNOWN_MAPPING: Final = _MappingTypeInfo(
    is_non_mapping=False, allows_none_value=False, provably_non_none_mapping=False
)
_NON_MAPPING: Final = _MappingTypeInfo(is_non_mapping=True, allows_none_value=False, provably_non_none_mapping=False)
_NULLABLE_MAPPING: Final = _MappingTypeInfo(
    is_non_mapping=False, allows_none_value=True, provably_non_none_mapping=False
)
_NON_NULL_MAPPING: Final = _MappingTypeInfo(
    is_non_mapping=False, allows_none_value=False, provably_non_none_mapping=True
)


class _SubscriptUse(NamedTuple):
    node: ast.Subscript
    is_load: bool


_UNTYPED_READS: Final = frozenset({"fromkeys", "json", "literal_eval", "load", "loads", "safe_load"})


@dataclass(frozen=True, slots=True)
class _EnclosingScopes:
    function: ast.FunctionDef | ast.AsyncFunctionDef | None
    cls: ast.ClassDef | None


class _Lookup(NamedTuple):
    statement: ast.If
    key: ast.expr
    mapping: ast.expr
    uses: Sequence[_SubscriptUse]
    function: ast.FunctionDef | ast.AsyncFunctionDef


@final
class NoCheckThenSubscript(Rule):
    id = "no-check-then-subscript"
    code = "SARJ724"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Bind a mapping lookup with `.get()` and `:=` instead of checking `k in d` then subscripting `d[k]`.",
        rationale=(
            "Testing `if k in d:` and then re-indexing `d[k]` inside the branch discards the membership proof "
            "after producing a bare boolean, duplicates the lookup key, and forces readers to verify that the "
            "key and mapping match across statements."
        ),
        remediation=("Bind the value once with `if (val := d.get(k)) is not None:` and use `val` inside the branch."),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.SAFE,
        limitations=(
            (
                "Reports `if k in d:` statements whose body reads `d[k]` without mutating, reassigning, or deleting "
                "`d[k]` and without mutating `d` or rebinding `k`/`d`."
            ),
            (
                "Skips mappings annotated with `None`-allowing value types (such as `dict[K, V | None]`, `Optional`, "
                "`Any`, or `object`) and mappings that receive `d[...] = None` writes in the same scope, where "
                "`k in d` distinguishes a missing key from an explicit `None` value. A string-literal key is reported "
                "only when the annotation of `d` proves a non-`None` value type, because it may name a nullable field."
            ),
            (
                "Follows an unannotated name, or a `self` attribute set in `__init__`, when one plain `=` assignment in "
                "that function sets it. Stays silent when that leads to a parameter whose values may be `None`, or to "
                "a function imported by name or another object's attribute, unless the branch reads an attribute or "
                "item of `d[k]` or loops over it."
            ),
            (
                "Automatic fixes apply only inside a function, when the types that the file and the modules it imports "
                "declare prove that `d` is a standard mapping whose values are never `None` and that `k` has exactly "
                "its key type (`.get()` rejects other types, `in` doesn't), when `d` is not filled from a "
                "call without a declared result, such as `json.loads()` or `dict.fromkeys()`, and when nothing that runs before a read "
                "of `d[k]` could replace the entry. Tests, test-support modules, and generated files are excluded."
            ),
        ),
        examples={
            "check-then-subscript-read": RuleExample(
                title="Membership check followed by repeated dict subscript",
                outcome=ExampleOutcome.MATCH,
                files={"app/headers.py": _BAD_EXAMPLE},
                focus_path="app/headers.py",
                expected_count=1,
                public=True,
                fixed_files={"app/headers.py": _GOOD_EXAMPLE},
            ),
            "walrus-get-lookup": RuleExample(
                title="Single lookup binds the value witness via .get()",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/headers.py": _GOOD_EXAMPLE},
                focus_path="app/headers.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            context.tree is None
            or context.generated
            or is_test_path(context.path)
            or is_test_support_path(context.path)
        ):
            return []
        module_annotations = _collect_module_annotations(context.tree)
        source_hash = python_source_hash(context.source)
        diagnostics: list[Diagnostic] = []
        for if_node in context.nodes(ast.If):
            diag = _check_if_node(if_node, context, module_annotations, source_hash, self.code)
            if diag is not None:
                diagnostics.append(diag)
        return sorted(diagnostics, key=lambda item: (item.line, item.col))


def _check_if_node(
    if_node: ast.If,
    context: PythonFileContext,
    module_annotations: Mapping[str, ast.expr],
    source_hash: str,
    code: str,
) -> Diagnostic | None:
    if context.suppressions.is_suppressed(if_node.lineno, code):
        return None
    match if_node.test:
        case ast.Compare(left=key_expr, ops=[ast.In()], comparators=[map_expr]):
            pass
        case _:
            return None
    if not _is_pure_expr(key_expr) or not _is_pure_expr(map_expr):
        return None
    key_text = ast.unparse(key_expr)
    map_text = ast.unparse(map_expr)
    uses = list(_subscript_uses(if_node.body, map_text, key_text))
    if not uses or any(not use.is_load for use in uses):
        return None
    if _body_mutates_or_rebinds(if_node.body, key_expr, map_expr, map_text):
        return None
    scopes = _enclosing_scopes(if_node, context)
    if _receives_none_write(map_text, scopes.function, scopes.cls):
        return None
    type_info = _resolve_mapping_type(map_expr, map_text, scopes.function, scopes.cls, module_annotations)
    if (
        type_info.is_non_mapping
        or type_info.allows_none_value
        or (not type_info.provably_non_none_mapping and _is_field_key(key_expr))
        or _may_store_none(map_expr, scopes, uses, context, module_annotations)
    ):
        return None
    fixes: tuple[Fix, ...] = ()
    types = DeclaredTypes(context)
    if (
        scopes.function is not None
        and _get_finds_the_same(key_expr, map_expr, types)
        and not _trusts_annotation_alone(map_expr, scopes.function, context, types)
    ):
        fix = _build_safe_fix(_Lookup(if_node, key_expr, map_expr, uses, scopes.function), context, types, source_hash)
        if fix is not None:
            fixes = (fix,)
    message = (
        f"Avoid checking `{key_text} in {map_text}` and then subscripting `{map_text}[{key_text}]`; "
        f"bind it once with `if (val := {map_text}.get({key_text})) is not None:`."
    )
    return Diagnostic(
        context.path,
        if_node.lineno,
        if_node.col_offset + 1,
        code,
        message,
        Severity.ERROR,
        fixes=fixes,
    )


def _get_finds_the_same(key_expr: ast.expr, map_expr: ast.expr, types: DeclaredTypes) -> bool:
    match types.of(map_expr):
        case KnownType(head=head, args=[key, value]) if head in MAPPINGS:
            return value.is_never_none and types.of(key_expr) == key
        case _:
            return False


def _trusts_annotation_alone(
    mapping: ast.expr, function: ast.AST, context: PythonFileContext, types: DeclaredTypes
) -> bool:
    if isinstance(mapping, ast.Name) and _reads_untyped_data(function):
        return True
    pending = [ast.unparse(mapping)]
    seen: set[str] = set()
    while pending:
        name = pending.pop()
        nodes = [] if name in seen else [*_nodes_in_scope(name, function, context)]
        seen.add(name)
        if any(_stores_untyped_item(node, name) for node in nodes):
            return True
        values = _assigned_values(nodes, name)
        if not all(_has_proven_items(value, types) for value in values):
            return True
        pending.extend(_names_of(values))
    return False


def _names_of(values: Sequence[ast.expr]) -> list[str]:
    return [value.id for value in values if isinstance(value, ast.Name)]


def _assigned_values(nodes: Sequence[ast.AST], name: str) -> list[ast.expr]:
    return [value for node in nodes if (value := _assigned_value(node, name)) is not None]


def _assigned_value(node: ast.AST, name: str) -> ast.expr | None:
    match node:
        case ast.Assign(targets=targets, value=value) if any(ast.unparse(target) == name for target in targets):
            return value
        case ast.AnnAssign(target=target, value=value) if ast.unparse(target) == name:
            return value
        case _:
            return None


def _stores_untyped_item(node: ast.AST, name: str) -> bool:
    match node:
        case (
            ast.Assign(targets=[ast.Subscript(value=owner)])
            | ast.Call(func=ast.Attribute(value=owner, attr="setdefault" | "update"))
        ):
            return ast.unparse(owner) == name and _reads_untyped_data(node)
        case _:
            return False


def _nodes_in_scope(name: str, function: ast.AST, context: PythonFileContext) -> Iterator[ast.AST]:
    for node in context.nodes(ast.Assign, ast.AnnAssign, ast.Call):
        owner = context.parents.get(node)
        while owner is not None and not isinstance(owner, ast.FunctionDef | ast.AsyncFunctionDef):
            owner = context.parents.get(owner)
        if "." in name or owner is None or owner is function:
            yield node


def _has_proven_items(value: ast.expr, types: DeclaredTypes) -> bool:
    if _reads_untyped_data(value):
        return False
    match value:
        case ast.Dict() | ast.DictComp() | ast.Call(func=ast.Name(id="zip")):
            return True
        case ast.IfExp(body=left, orelse=right) | ast.BinOp(left=left, op=ast.BitOr(), right=right):
            return _has_proven_items(left, types) and _has_proven_items(right, types)
        case ast.Call(func=ast.Name() | ast.Attribute() as builder, args=items) if (kind := terminal_name(builder)) in {
            "OrderedDict",
            "defaultdict",
            "dict",
        }:
            return all(_has_proven_items(item, types) for item in items[kind == "defaultdict" :])
        case _:
            return types.of(value) is not None


def _reads_untyped_data(value: ast.AST) -> bool:
    for node in walk_ast(value):
        match node:
            case (
                ast.Call(func=ast.Attribute(attr=name)) | ast.Call(func=ast.Name(id="literal_eval" | "loads" as name))
            ) if name in _UNTYPED_READS:
                return True
            case _:
                pass
    return False


def _is_field_key(node: ast.expr) -> bool:
    return isinstance(node, ast.Constant) and isinstance(node.value, str)


def _is_pure_expr(node: ast.expr) -> bool:
    match node:
        case ast.Name() | ast.Constant():
            return True
        case ast.Attribute(value=value):
            return _is_pure_expr(value)
        case ast.Subscript(value=value, slice=sl):
            return _is_pure_expr(value) and _is_pure_expr(sl)
        case _:
            return False


def _subscript_uses(body: Sequence[ast.stmt], map_text: str, key_text: str) -> Iterator[_SubscriptUse]:
    stack: list[ast.AST] = list(body)
    while stack:
        current = stack.pop()
        if isinstance(current, _SCOPES):
            continue
        if (
            isinstance(current, ast.Subscript)
            and ast.unparse(current.value) == map_text
            and ast.unparse(current.slice) == key_text
        ):
            yield _SubscriptUse(current, isinstance(current.ctx, ast.Load))
        stack.extend(child_nodes(current))


def _body_mutates_or_rebinds(body: Sequence[ast.stmt], key_expr: ast.expr, map_expr: ast.expr, map_text: str) -> bool:
    watched_roots = {name for name in (root_name(key_expr), root_name(map_expr)) if name is not None}
    stack: list[ast.AST] = list(body)
    while stack:
        current = stack.pop()
        if isinstance(current, _SCOPES):
            continue
        match current:
            case ast.Name(id=name, ctx=ast.Store() | ast.Del()) if name in watched_roots:
                return True
            case ast.Call(func=ast.Attribute(value=receiver, attr=method)) if (
                method in _MUTATING_METHODS and ast.unparse(receiver) == map_text
            ):
                return True
            case _:
                pass
        stack.extend(child_nodes(current))
    return False


def _enclosing_scopes(node: ast.AST, context: PythonFileContext) -> _EnclosingScopes:
    enclosing_fn: ast.FunctionDef | ast.AsyncFunctionDef | None = None
    enclosing_cls: ast.ClassDef | None = None
    current: ast.AST | None = context.parents.get(node)
    while current is not None:
        if enclosing_fn is None and isinstance(current, (ast.FunctionDef, ast.AsyncFunctionDef)):
            enclosing_fn = current
        if enclosing_cls is None and isinstance(current, ast.ClassDef):
            enclosing_cls = current
        current = context.parents.get(current)
    return _EnclosingScopes(function=enclosing_fn, cls=enclosing_cls)


def _receives_none_write(
    map_text: str,
    enclosing_fn: ast.FunctionDef | ast.AsyncFunctionDef | None,
    enclosing_cls: ast.ClassDef | None,
) -> bool:
    scope: ast.AST | None = enclosing_cls if map_text.startswith("self.") else enclosing_fn
    if scope is None:
        return False
    for node in walk_ast(scope):
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant) and node.value.value is None:
            for target in node.targets:
                if isinstance(target, ast.Subscript) and ast.unparse(target.value) == map_text:
                    return True
    return False


def _collect_module_annotations(tree: ast.Module) -> dict[str, ast.expr]:
    annotations: dict[str, ast.expr] = {}
    for stmt in tree.body:
        if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
            annotations[stmt.target.id] = stmt.annotation
    return annotations


def _may_store_none(
    map_expr: ast.expr,
    scopes: _EnclosingScopes,
    uses: Sequence[_SubscriptUse],
    context: PythonFileContext,
    module_annotations: Mapping[str, ast.expr],
) -> bool:
    map_text = ast.unparse(map_expr)
    if (declared := _find_annotation(map_expr, map_text, scopes.function, scopes.cls, module_annotations)) is not None:
        return _has_nullable_values(declared, scopes)
    match map_expr:
        case ast.Name():
            function = scopes.function
        case ast.Attribute(value=ast.Name(id="self")) if scopes.cls is not None:
            function = next(
                (stmt for stmt in scopes.cls.body if isinstance(stmt, ast.FunctionDef) and stmt.name == "__init__"),
                None,
            )
        case _:
            return False
    if function is None:
        return False
    match _only_origin(function, map_text):
        case ast.Name(id=source):
            annotation = _function_local_annotation(function, source)
            return annotation is not None and _has_nullable_values(annotation, scopes)
        case ast.Attribute(value=ast.Name(id=owner)) if owner not in {"self", "cls"}:
            pass
        case ast.Call(func=ast.Name(id=callee)) if _is_imported_function(callee, context):
            pass
        case _:
            return False
    return not any(_is_dereferenced(use.node, context) for use in uses)


def _only_origin(function: ast.FunctionDef | ast.AsyncFunctionDef, target_text: str) -> ast.expr | None:
    origins: list[ast.expr] = []
    stack: list[ast.AST] = list(function.body)
    while stack:
        current = stack.pop()
        if isinstance(current, _SCOPES):
            continue
        if isinstance(current, ast.Assign) and any(ast.unparse(target) == target_text for target in current.targets):
            origins.append(current.value)
        stack.extend(child_nodes(current))
    if len(origins) != 1:
        return None
    origin = origins[0]
    while True:
        match origin:
            case (
                ast.BoolOp(op=ast.Or(), values=[inner, ast.Dict(keys=[])])
                | ast.IfExp(body=inner, orelse=ast.Dict(keys=[]))
                | ast.Call(func=ast.Name(id="dict"), args=[inner], keywords=[])
            ):
                origin = inner
            case _:
                return origin


def _is_imported_function(name: str, context: PythonFileContext) -> bool:
    return name.islower() and any(
        name == (alias.asname or alias.name)
        for node in context.nodes(ast.ImportFrom)
        if node.module not in {"collections", "typing"}
        for alias in node.names
    )


def _has_nullable_values(annotation: ast.expr, scopes: _EnclosingScopes) -> bool:
    match _unwrap_transparent(annotation):
        case ast.BinOp(op=ast.BitOr(), left=left, right=right):
            return _has_nullable_values(left, scopes) or _has_nullable_values(right, scopes)
        case ast.Subscript(value=wrapper, slice=inner) if terminal_name(wrapper) == "Optional":
            return _has_nullable_values(inner, scopes)
        case ast.Subscript(value=container, slice=ast.Tuple(elts=[_, value])) if (
            terminal_name(container) in _MAPPING_CONTAINERS
        ):
            return _value_allows_none_or_opaque(value) or _is_open_type_parameter(value, scopes)
        case _:
            return False


def _is_open_type_parameter(value: ast.expr, scopes: _EnclosingScopes) -> bool:
    if not isinstance(value, ast.Name):
        return False
    for scope in (scopes.function, scopes.cls):
        for parameter in () if scope is None else scope.type_params:
            if isinstance(parameter, ast.TypeVar) and parameter.name == value.id:
                return parameter.bound is None
    return False


def _is_dereferenced(node: ast.Subscript, context: PythonFileContext) -> bool:
    match context.parents.get(node):
        case ast.Attribute() | ast.Starred():
            return True
        case ast.Subscript(value=value):
            return value is node
        case ast.For(iter=iterable) | ast.AsyncFor(iter=iterable) | ast.comprehension(iter=iterable):
            return iterable is node
        case _:
            return False


def _resolve_mapping_type(
    map_expr: ast.expr,
    map_text: str,
    enclosing_fn: ast.FunctionDef | ast.AsyncFunctionDef | None,
    enclosing_cls: ast.ClassDef | None,
    module_annotations: Mapping[str, ast.expr],
) -> _MappingTypeInfo:
    annotation = _find_annotation(map_expr, map_text, enclosing_fn, enclosing_cls, module_annotations)
    if annotation is None:
        return _UNKNOWN_MAPPING
    return _classify_annotation(annotation)


def _find_annotation(
    map_expr: ast.expr,
    map_text: str,
    enclosing_fn: ast.FunctionDef | ast.AsyncFunctionDef | None,
    enclosing_cls: ast.ClassDef | None,
    module_annotations: Mapping[str, ast.expr],
) -> ast.expr | None:
    if isinstance(map_expr, ast.Name):
        if (
            enclosing_fn is not None
            and (local_ann := _function_local_annotation(enclosing_fn, map_expr.id)) is not None
        ):
            return local_ann
        return module_annotations.get(map_expr.id)
    if (
        isinstance(map_expr, ast.Attribute)
        and isinstance(map_expr.value, ast.Name)
        and map_expr.value.id == "self"
        and enclosing_cls is not None
    ):
        return _class_attr_annotation(enclosing_cls, map_expr.attr)
    return module_annotations.get(map_text)


def _function_local_annotation(fn: ast.FunctionDef | ast.AsyncFunctionDef, name: str) -> ast.expr | None:
    for arg in (*fn.args.posonlyargs, *fn.args.args, *fn.args.kwonlyargs):
        if arg.arg == name and arg.annotation is not None:
            return arg.annotation
    for stmt in fn.body:
        if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name) and stmt.target.id == name:
            return stmt.annotation
    return None


def _class_attr_annotation(cls: ast.ClassDef, attr: str) -> ast.expr | None:
    for stmt in cls.body:
        if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name) and stmt.target.id == attr:
            return stmt.annotation
    for stmt in cls.body:
        if (
            isinstance(stmt, ast.FunctionDef)
            and stmt.name == "__init__"
            and (found := _init_attr_annotation(stmt, attr)) is not None
        ):
            return found
    return None


def _init_attr_annotation(init_fn: ast.FunctionDef, attr: str) -> ast.expr | None:
    for node in walk_ast(init_fn):
        if (
            isinstance(node, ast.AnnAssign)
            and isinstance(node.target, ast.Attribute)
            and isinstance(node.target.value, ast.Name)
            and node.target.value.id == "self"
            and node.target.attr == attr
        ):
            return node.annotation
    return None


def _classify_annotation(annotation: ast.expr) -> _MappingTypeInfo:
    inner = _unwrap_transparent(annotation)
    if isinstance(inner, ast.Subscript):
        container = terminal_name(inner.value)
        if container in _NON_MAPPING_CONTAINERS:
            return _NON_MAPPING
        if (
            container in _MAPPING_CONTAINERS
            and isinstance(inner.slice, ast.Tuple)
            and len(inner.slice.elts) == _PAIR_LEN
        ):
            return _NULLABLE_MAPPING if _value_allows_none_or_opaque(inner.slice.elts[1]) else _NON_NULL_MAPPING
        return _UNKNOWN_MAPPING
    name = terminal_name(inner)
    if name in _NON_MAPPING_CONTAINERS:
        return _NON_MAPPING
    if name in _OPAQUE_VALUE_TYPES:
        return _NULLABLE_MAPPING
    return _UNKNOWN_MAPPING


def _unwrap_transparent(annotation: ast.expr) -> ast.expr:
    current = annotation
    while isinstance(current, ast.Subscript):
        wrapper = terminal_name(current.value)
        if wrapper in {"Final", "ClassVar"}:
            current = current.slice
        elif wrapper == "Annotated":
            current = (
                current.slice.elts[0] if isinstance(current.slice, ast.Tuple) and current.slice.elts else current.slice
            )
        else:
            break
    return current


def _value_allows_none_or_opaque(node: ast.expr) -> bool:
    match node:
        case ast.Constant(value=None):
            return True
        case ast.BinOp(op=ast.BitOr(), left=left, right=right):
            return _value_allows_none_or_opaque(left) or _value_allows_none_or_opaque(right)
        case ast.Subscript(value=value, slice=sl):
            wrapper = terminal_name(value)
            if wrapper == "Optional":
                return True
            if wrapper == "Union" and isinstance(sl, ast.Tuple):
                return any(_value_allows_none_or_opaque(elt) for elt in sl.elts)
            if wrapper == "Annotated":
                inner = sl.elts[0] if isinstance(sl, ast.Tuple) and sl.elts else sl
                return _value_allows_none_or_opaque(inner)
            return False
        case _:
            return terminal_name(node) in _OPAQUE_VALUE_TYPES


def _build_safe_fix(lookup: _Lookup, context: PythonFileContext, types: DeclaredTypes, source_hash: str) -> Fix | None:
    if_node = lookup.statement
    test = if_node.test
    header_line = context.source_lines[if_node.lineno - 1]
    stripped_header = header_line.lstrip()
    keyword = stripped_header.partition(" ")[0]
    if (
        test.end_col_offset is None
        or test.lineno != test.end_lineno
        or keyword not in {"if", "elif"}
        or "#" in header_line
        or _is_seen_elsewhere(lookup, context)
    ):
        return None
    target_name = _leading_assign_target(if_node, lookup.uses)
    if target_name is not None:
        edits = _leading_assign_edits(lookup, target_name, context)
    else:
        target_name = _fresh_binding_name(lookup.function, _enclosing_lookups(if_node, context))
        edits = _read_edits(lookup, target_name or "", context, types)
    new_test = (
        f"({target_name} := {_written(lookup.mapping, context)}.get({_written(lookup.key, context)})) is not None"
    )
    indent = len(header_line) - len(stripped_header)
    if target_name is None or not edits or indent + len(f"{keyword} {new_test}:") > _MAX_FIX_LINE_LENGTH:
        return None
    header = TextEdit(test.lineno, test.col_offset + 1, test.lineno, test.end_col_offset + 1, new_test)
    if _moves_an_accepted_error(lookup, (header, *edits), context):
        return None
    return Fix("Bind lookup result with := and .get()", AutofixPolicy.SAFE, source_hash, (header, *edits))


def _moves_an_accepted_error(lookup: _Lookup, edits: Sequence[TextEdit], context: PythonFileContext) -> bool:
    accepted = accepted_error_columns(context.path)
    if not accepted:
        return False
    starts: dict[int, int] = {}
    for edit in edits:
        starts[edit.start_line] = min(edit.start_col - 1, starts.get(edit.start_line, edit.start_col))
    reads = [use.node for use in lookup.uses]
    named = [parent for read in reads if isinstance(parent := context.parents.get(read), ast.Assign)]
    proven = {node for part in (lookup.statement.test, *reads, *named) for node in walk_ast(part)}
    return any(
        node not in proven
        and not isinstance(node, ast.Constant)
        and _is_moved(node, starts)
        and not accepted.isdisjoint(_error_columns(node, context))
        for node in walk_ast(lookup.function)
        if isinstance(node, ast.expr)
    )


def _is_moved(node: ast.expr, starts: Mapping[int, int]) -> bool:
    end_line, end = node.end_lineno or node.lineno, node.end_col_offset or 0
    return node.col_offset >= starts.get(node.lineno, _FAR) or end > starts.get(end_line, _FAR)


def _error_columns(node: ast.expr, context: PythonFileContext) -> tuple[Columns, ...]:
    start = _shown_column(context, node.lineno, node.col_offset)
    end = _shown_column(context, node.end_lineno or node.lineno, node.end_col_offset or 0)
    whole = Columns(start, end)
    return (whole, Columns(end - len(node.attr), end)) if isinstance(node, ast.Attribute) else (whole,)


def _shown_column(context: PythonFileContext, line: int, offset: int) -> int:
    return len(context.source_lines[line - 1].encode("utf-8")[:offset].decode("utf-8").encode("utf-16-le")) // 2


def _is_seen_elsewhere(lookup: _Lookup, context: PythonFileContext) -> bool:
    parent = context.parents.get(lookup.statement)
    while not isinstance(parent, _SCOPES):
        if parent is None:
            return True
        parent = context.parents.get(parent)
    names = {node.id for node in walk_ast(lookup.statement.test) if isinstance(node, ast.Name)}
    body = {node for statement in lookup.statement.body for node in walk_ast(statement)}
    return (
        parent is not lookup.function
        or any(name in names for node in body for name in binding_names(node))
        or any(isinstance(node, ast.Name) and node.id in _NAMESPACE_READERS for node in walk_ast(lookup.function))
        or (isinstance(lookup.key, ast.Constant) and _is_narrowed_elsewhere(lookup, body))
    )


def _is_narrowed_elsewhere(lookup: _Lookup, body: Collection[ast.AST]) -> bool:
    read = ast.unparse(lookup.uses[0].node)
    return any(
        isinstance(node, ast.Subscript) and node not in body and ast.unparse(node) == read
        for node in walk_ast(lookup.function)
    )


def _written(node: ast.expr | ast.stmt, context: PythonFileContext) -> str:
    return ast.get_source_segment(context.source, node) or ast.unparse(node)


def _leading_assign_edits(lookup: _Lookup, target_name: str, context: PythonFileContext) -> tuple[TextEdit, ...]:
    first = lookup.statement.body[0]
    if (
        context.source_lines[first.lineno - 1].strip() != _written(first, context)
        or any(isinstance(node, ast.Name) and node.id == target_name for node in walk_ast(lookup.statement.test))
        or _name_used_outside_body(lookup.statement, target_name, lookup.function)
        or _is_captured(target_name, lookup.statement)
    ):
        return ()
    return (TextEdit(first.lineno, 1, first.lineno + 1, 1, ""),)


def _is_captured(name: str, statement: ast.If) -> bool:
    return any(
        isinstance(node, ast.Name) and node.id == name
        for scope in walk_ast(statement)
        if isinstance(scope, (*_SCOPES, ast.GeneratorExp))
        for node in walk_ast(scope)
    )


def _read_edits(
    lookup: _Lookup, binding: str, context: PythonFileContext, types: DeclaredTypes
) -> tuple[TextEdit, ...]:
    order = EvaluationOrder(lookup.statement, lookup.statement.body, context, types)
    is_fixed = _is_fixed_constant(lookup, context, types)
    nodes = sorted((use.node for use in lookup.uses), key=lambda node: (node.lineno, node.col_offset))
    if sum(_is_tested(node, context) for node in nodes) > 1 or any(
        _shows_its_own_text(node, context)
        or _is_read_later(node, lookup.statement, context)
        or (not is_fixed and order.may_change_before(node))
        for node in nodes
    ):
        return ()
    edits: list[TextEdit] = []
    for node in nodes:
        line = context.source_lines[node.lineno - 1]
        if node.end_col_offset is None or node.lineno != node.end_lineno or "#" in line:
            return ()
        written = line.encode("utf-8")
        before = " " if written[: node.col_offset].decode("utf-8")[-1:].isalnum() else ""
        after = " " if written[node.end_col_offset :].decode("utf-8")[:1].isalnum() else ""
        text = f"{before}{binding}{after}"
        edits.append(TextEdit(node.lineno, node.col_offset + 1, node.lineno, node.end_col_offset + 1, text))
    return tuple(edits)


def _is_tested(node: ast.expr, context: PythonFileContext) -> bool:
    while isinstance(parent := context.parents.get(node), ast.Attribute):
        node = parent
    match parent:
        case ast.Compare() | ast.Call(func=ast.Name(id="isinstance" | "issubclass" | "callable")) | ast.Match():
            return True
        case _:
            return False


def _is_fixed_constant(lookup: _Lookup, context: PythonFileContext, types: DeclaredTypes) -> bool:
    match lookup.mapping, lookup.key:
        case ast.Name(id=name), ast.Constant():
            pass
        case ast.Name(id=name), ast.Name(id=key) if (
            key in context.binding_inventory.bindings.get(lookup.function, {})
            and key not in context.binding_inventory.external_bindings
        ):
            pass
        case _:
            return False
    known = types.of(lookup.mapping)
    return known is not None and known.head in _READ_ONLY and _is_written_out(name, lookup.function, context)


def _is_written_out(name: str, function: ast.FunctionDef | ast.AsyncFunctionDef, context: PythonFileContext) -> bool:
    inventory = context.binding_inventory
    if context.tree is None or name in inventory.bindings.get(function, {}):
        return False
    match inventory.bindings.get(context.tree, {}).get(name, ()):
        case [site]:
            pass
        case _:
            return False
    match context.parents.get(site):
        case ast.AnnAssign(value=value) | ast.Assign(targets=[_], value=value):
            return isinstance(value, ast.Dict) or (
                isinstance(value, ast.Call) and len(value.args) == 1 and isinstance(value.args[0], ast.Dict)
            )
        case _:
            return False


def _shows_its_own_text(node: ast.Subscript, context: PythonFileContext) -> bool:
    current: ast.AST | None = node
    while isinstance(current := context.parents.get(current), ast.expr):
        if isinstance(current, ast.Interpolation | ast.TemplateStr) or (
            isinstance(current, ast.JoinedStr) and _SELF_PRINTING.search(_written(current, context)) is not None
        ):
            return True
    return False


def _is_read_later(node: ast.Subscript, if_node: ast.If, context: PythonFileContext) -> bool:
    child: ast.AST = node
    while (parent := context.parents.get(child)) is not None and child is not if_node:
        match parent:
            case ast.GeneratorExp(generators=[first, *_]) if child is not first:
                return True
            case ast.comprehension(iter=iterable) if child is not iterable:
                return True
            case _:
                child = parent
    return False


def _name_used_outside_body(if_node: ast.If, name: str, enclosing_fn: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    in_body = {node for stmt in if_node.body for node in walk_ast(stmt)}
    return any(
        node not in in_body
        and (
            (isinstance(node, ast.Name) and node.id == name)
            or (isinstance(node, ast.arg) and node.arg == name)
            or (isinstance(node, (ast.Global, ast.Nonlocal)) and name in node.names)
        )
        for node in walk_ast(enclosing_fn)
    )


def _leading_assign_target(if_node: ast.If, uses: Sequence[_SubscriptUse]) -> str | None:
    if len(if_node.body) < _MIN_ASSIGN_BODY_LEN or len(uses) != 1:
        return None
    first_stmt = if_node.body[0]
    if (
        isinstance(first_stmt, ast.Assign)
        and len(first_stmt.targets) == 1
        and isinstance(first_stmt.targets[0], ast.Name)
        and first_stmt.value is uses[0].node
        and first_stmt.lineno == first_stmt.end_lineno
    ):
        return first_stmt.targets[0].id
    return None


def _enclosing_lookups(if_node: ast.If, context: PythonFileContext) -> int:
    count = 0
    child: ast.AST = if_node
    while (parent := context.parents.get(child)) is not None:
        match parent:
            case ast.If(test=ast.Compare(ops=[ast.In()]), body=body) if child in body:
                count += 1
            case _:
                pass
        child = parent
    return count


def _fresh_binding_name(function: ast.FunctionDef | ast.AsyncFunctionDef, taken: int) -> str | None:
    used = {name for node in walk_ast(function) for name in (*binding_names(node), *_read_names(node))}
    free = [candidate for candidate in _FALLBACK_BINDING_NAMES if candidate not in used]
    return free[taken] if taken < len(free) else None


def _read_names(node: ast.AST) -> tuple[str, ...]:
    return (node.id,) if isinstance(node, ast.Name) else ()
