from __future__ import annotations

import ast
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, NamedTuple, final, override

from sarj_python_lint._fixes import python_source_hash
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
_PAIR_LEN: Final = 2
_MIN_ASSIGN_BODY_LEN: Final = 2
_SCOPES: Final = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)
_LOOPS: Final = (ast.For, ast.AsyncFor, ast.While, ast.comprehension)
_HARMLESS_CALLS: Final = frozenset(
    {
        "KeyError",
        "RuntimeError",
        "TypeError",
        "ValueError",
        "bool",
        "dict",
        "enumerate",
        "float",
        "frozenset",
        "int",
        "isinstance",
        "len",
        "list",
        "max",
        "min",
        "range",
        "repr",
        "set",
        "sorted",
        "str",
        "sum",
        "tuple",
        "zip",
    }
)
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


@dataclass(frozen=True, slots=True)
class _EnclosingScopes:
    function: ast.FunctionDef | ast.AsyncFunctionDef | None
    cls: ast.ClassDef | None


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
                "its key type (`.get()` rejects other types, `in` doesn't), and when nothing that runs before a read "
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
    if _get_finds_the_same(
        key_expr,
        map_expr,
        context,
        is_annotated=type_info.provably_non_none_mapping
        and _key_has_the_key_type(key_expr, map_expr, scopes, module_annotations),
    ):
        fix = _build_safe_fix(
            if_node,
            uses=uses,
            context=context,
            enclosing_fn=scopes.function,
            source_hash=source_hash,
        )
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


def _get_finds_the_same(
    key_expr: ast.expr, map_expr: ast.expr, context: PythonFileContext, *, is_annotated: bool
) -> bool:
    types = DeclaredTypes(context)
    match types.of(map_expr):
        case KnownType(head=head, args=[key, value]) if head in MAPPINGS:
            fits = is_annotated or types.of(key_expr) == key
            return fits and (value.is_never_none or (is_annotated and value.is_unread))
        case _:
            return is_annotated


def _key_has_the_key_type(
    key_expr: ast.expr,
    map_expr: ast.expr,
    scopes: _EnclosingScopes,
    module_annotations: Mapping[str, ast.expr],
) -> bool:
    declared = _find_annotation(map_expr, ast.unparse(map_expr), scopes.function, scopes.cls, module_annotations)
    match None if declared is None else _unwrap_transparent(declared):
        case ast.Subscript(slice=ast.Tuple(elts=[key_type, _])):
            wanted = ast.unparse(key_type)
        case _:
            return False
    match key_expr:
        case ast.Constant(value=value):
            return wanted == type(value).__name__
        case ast.Name(id=name) if scopes.function is not None:
            found = _function_local_annotation(scopes.function, name)
        case _:
            found = _find_annotation(key_expr, ast.unparse(key_expr), scopes.function, scopes.cls, module_annotations)
    return found is not None and ast.unparse(_unwrap_transparent(found)) == wanted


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


def _build_safe_fix(
    if_node: ast.If,
    *,
    uses: Sequence[_SubscriptUse],
    context: PythonFileContext,
    enclosing_fn: ast.FunctionDef | ast.AsyncFunctionDef | None,
    source_hash: str,
) -> Fix | None:
    test_end = if_node.test.end_col_offset
    if enclosing_fn is None or if_node.test.lineno != if_node.test.end_lineno or test_end is None:
        return None
    header_line = context.source_lines[if_node.lineno - 1]
    stripped_header = header_line.lstrip()
    keyword = stripped_header.partition(" ")[0]
    if keyword not in {"if", "elif"} or "#" in header_line:
        return None
    match if_node.test:
        case ast.Compare(left=key, comparators=[mapping]):
            target_name = _leading_assign_target(if_node, uses)
        case _:
            return None
    if target_name is not None:
        edits = _leading_assign_edits(if_node, target_name, context, enclosing_fn)
    else:
        target_name = _fresh_binding_name(enclosing_fn, _enclosing_lookups(if_node, context))
        edits = _read_edits(if_node, target_name or "", uses, context)
    new_test = f"({target_name} := {_written(mapping, context)}.get({_written(key, context)})) is not None"
    indent = len(header_line) - len(stripped_header)
    if target_name is None or not edits or indent + len(f"{keyword} {new_test}:") > _MAX_FIX_LINE_LENGTH:
        return None
    test = if_node.test
    header = TextEdit(test.lineno, test.col_offset + 1, test.lineno, test_end + 1, new_test)
    return Fix("Bind lookup result with := and .get()", AutofixPolicy.SAFE, source_hash, (header, *edits))


def _written(node: ast.expr, context: PythonFileContext) -> str:
    return ast.get_source_segment(context.source, node) or ast.unparse(node)


def _leading_assign_edits(
    if_node: ast.If,
    target_name: str,
    context: PythonFileContext,
    enclosing_fn: ast.FunctionDef | ast.AsyncFunctionDef,
) -> tuple[TextEdit, ...]:
    first = if_node.body[0]
    match if_node.test:
        case ast.Compare(left=key, comparators=[mapping]) if target_name not in {root_name(key), root_name(mapping)}:
            pass
        case _:
            return ()
    if "#" in context.source_lines[first.lineno - 1] or _name_used_outside_body(if_node, target_name, enclosing_fn):
        return ()
    return (TextEdit(first.lineno, 1, first.lineno + 1, 1, ""),)


def _read_edits(
    if_node: ast.If, binding: str, uses: Sequence[_SubscriptUse], context: PythonFileContext
) -> tuple[TextEdit, ...]:
    edits: list[TextEdit] = []
    for node in sorted((use.node for use in uses), key=lambda node: (node.lineno, node.col_offset)):
        line = context.source_lines[node.lineno - 1]
        if (
            node.end_col_offset is None
            or node.lineno != node.end_lineno
            or "#" in line
            or _prints_its_own_text(node, line, context)
            or _is_read_later(node, if_node, context)
        ):
            return ()
        edits.append(TextEdit(node.lineno, node.col_offset + 1, node.lineno, node.end_col_offset + 1, binding))
    return () if _entry_may_change(if_node, uses, context) else tuple(edits)


def _prints_its_own_text(node: ast.Subscript, line: str, context: PythonFileContext) -> bool:
    current: ast.AST | None = node
    while isinstance(current := context.parents.get(current), ast.expr):
        if isinstance(current, ast.FormattedValue):
            return line.encode("utf-8")[current.value.end_col_offset :].decode("utf-8").lstrip(" )").startswith("=")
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


def _entry_may_change(if_node: ast.If, uses: Sequence[_SubscriptUse], context: PythonFileContext) -> bool:
    match if_node.test:
        case ast.Compare(comparators=[ast.Name(id=name)]) if name.isupper():
            return False
        case _:
            pass
    acts = [node for statement in if_node.body for node in walk_ast(statement) if _may_write(node, context)]
    return any(_runs_before(act, use.node, if_node, context) for act in acts for use in uses)


def _runs_before(act: ast.AST, use: ast.Subscript, if_node: ast.If, context: PythonFileContext) -> bool:
    around: list[ast.AST] = []
    child: ast.AST = use
    while (parent := context.parents.get(child)) is not None and child is not if_node:
        if (
            isinstance(parent, _LOOPS)
            and not (isinstance(parent, ast.For | ast.AsyncFor | ast.comprehension) and child is parent.iter)
            and any(node is act for node in walk_ast(parent))
        ):
            return True
        around.append(parent)
        child = parent
    if any(node is act for node in around):
        return isinstance(act, ast.With | ast.AsyncWith | ast.AsyncFor)
    return _position(act) < _position(use)


class _Position(NamedTuple):
    line: int
    column: int


def _position(node: ast.AST) -> _Position:
    return _Position(node.lineno, node.col_offset) if isinstance(node, ast.stmt | ast.expr) else _Position(0, 0)


def _may_write(node: ast.AST, context: PythonFileContext) -> bool:
    match node:
        case ast.Call(func=ast.Name(id=name)):
            return name not in _HARMLESS_CALLS or not context.imports.builtin_is_unshadowed(name)
        case ast.Call(func=ast.Attribute(value=ast.Name(id="logger" | "log" | "_logger"))):
            return False
        case (ast.Attribute(ctx=ast.Store() | ast.Del()) | ast.Subscript(ctx=ast.Store() | ast.Del())) | (
            ast.Call() | ast.Await() | ast.Yield() | ast.YieldFrom() | ast.With() | ast.AsyncWith() | ast.AsyncFor()
        ):
            return True
        case _:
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
