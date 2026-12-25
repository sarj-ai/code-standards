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
_MAX_ORIGIN_DEPTH: Final = 4
_MIN_ASSIGN_BODY_LEN: Final = 2
_SCOPES: Final = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)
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
    is_declared_elsewhere: bool = False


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
_DECLARED_ELSEWHERE_MAPPING: Final = _MappingTypeInfo(
    is_non_mapping=False, allows_none_value=False, provably_non_none_mapping=False, is_declared_elsewhere=True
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
                "Follows an unannotated mapping to the parameter, function or class of the same module that types it. "
                "When its type is declared in another module, the check is reported only if the branch dereferences "
                "`d[k]` (an attribute, item or iteration), because the stored value may be `None`."
            ),
            (
                "Automatic fixes apply only when `d` is provably a standard mapping with a non-`None` value "
                "annotation and the branch is a clean single-line `if` statement with a single lookup read or "
                "leading `x = d[k]` binding. Tests, test-support modules, and generated files are excluded."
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
        or _may_store_none(_infer_mapping_type(map_expr, scopes, context, module_annotations), uses, context)
    ):
        return None
    fixes: tuple[Fix, ...] = ()
    if type_info.provably_non_none_mapping:
        fix = _build_safe_fix(
            if_node,
            key_text=key_text,
            map_text=map_text,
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


def _may_store_none(inferred: _MappingTypeInfo, uses: Sequence[_SubscriptUse], context: PythonFileContext) -> bool:
    return inferred.allows_none_value or (
        inferred.is_declared_elsewhere and not any(_is_dereferenced(use.node, context) for use in uses)
    )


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


def _infer_mapping_type(
    map_expr: ast.expr,
    scopes: _EnclosingScopes,
    context: PythonFileContext,
    module_annotations: Mapping[str, ast.expr],
    depth: int = 0,
) -> _MappingTypeInfo:
    if depth > _MAX_ORIGIN_DEPTH:
        return _UNKNOWN_MAPPING
    annotation = _find_annotation(map_expr, ast.unparse(map_expr), scopes.function, scopes.cls, module_annotations)
    if annotation is not None:
        return _classify_nullable_values(annotation, context)
    match map_expr:
        case ast.Name(id=name):
            origins = _assigned_values(scopes.function, name)
        case ast.Attribute(value=ast.Name(id="self")):
            origins = _assigned_values(scopes.cls, ast.unparse(map_expr))
        case ast.Attribute(value=ast.Name(id=owner), attr=attr):
            return _classify_attribute(owner, attr, scopes, context, module_annotations)
        case _:
            origins = []
    return _combine_origins(
        [_classify_origin(origin, scopes, context, module_annotations, depth + 1) for origin in origins]
    )


def _assigned_values(scope: ast.AST | None, target_text: str) -> list[ast.expr]:
    if scope is None:
        return []
    return [
        node.value
        for node in walk_ast(scope)
        if isinstance(node, ast.Assign) and any(ast.unparse(target) == target_text for target in node.targets)
    ]


def _classify_attribute(
    owner: str,
    attr: str,
    scopes: _EnclosingScopes,
    context: PythonFileContext,
    module_annotations: Mapping[str, ast.expr],
) -> _MappingTypeInfo:
    owner_annotation = _find_annotation(ast.Name(owner), owner, scopes.function, scopes.cls, module_annotations)
    if owner_annotation is not None:
        owner_types = {terminal_name(owner_annotation)}
    else:
        owner_types = {
            _constructed_type(origin.func.id, context)
            for origin in _assigned_values(scopes.function, owner)
            if isinstance(origin, ast.Call) and isinstance(origin.func, ast.Name)
        }
    for cls in context.nodes(ast.ClassDef):
        if cls.name in owner_types and (annotation := _class_attr_annotation(cls, attr)) is not None:
            return _classify_nullable_values(annotation, context)
    return _DECLARED_ELSEWHERE_MAPPING


def _constructed_type(callee: str, context: PythonFileContext) -> str | None:
    for node in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef):
        if node.name == callee:
            return None if node.returns is None else terminal_name(node.returns)
    return callee


def _classify_origin(
    origin: ast.expr,
    scopes: _EnclosingScopes,
    context: PythonFileContext,
    module_annotations: Mapping[str, ast.expr],
    depth: int,
) -> _MappingTypeInfo:
    match origin:
        case ast.BoolOp(values=branches):
            pass
        case ast.IfExp(body=body, orelse=orelse):
            branches = [body, orelse]
        case ast.Await(value=value) | ast.Call(func=ast.Name(id="dict"), args=[value], keywords=[]):
            branches = [value]
        case ast.Call(func=ast.Name(id=function_name)):
            return _classify_returned_mapping(function_name, context)
        case ast.Call():
            return _DECLARED_ELSEWHERE_MAPPING
        case ast.Name() | ast.Attribute():
            return _infer_mapping_type(origin, scopes, context, module_annotations, depth)
        case _:
            return _UNKNOWN_MAPPING
    return _combine_origins(
        [_classify_origin(branch, scopes, context, module_annotations, depth) for branch in branches]
    )


def _combine_origins(origins: Sequence[_MappingTypeInfo]) -> _MappingTypeInfo:
    if any(origin.allows_none_value for origin in origins):
        return _NULLABLE_MAPPING
    if any(origin.is_declared_elsewhere for origin in origins):
        return _DECLARED_ELSEWHERE_MAPPING
    return _UNKNOWN_MAPPING


def _classify_returned_mapping(function_name: str, context: PythonFileContext) -> _MappingTypeInfo:
    for node in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef):
        if node.name == function_name:
            return _UNKNOWN_MAPPING if node.returns is None else _classify_nullable_values(node.returns, context)
    return _DECLARED_ELSEWHERE_MAPPING


def _classify_nullable_values(annotation: ast.expr, context: PythonFileContext) -> _MappingTypeInfo:
    inner = _unwrap_transparent(annotation)
    match inner:
        case ast.BinOp(op=ast.BitOr(), left=left, right=right):
            return _combine_origins([_classify_nullable_values(side, context) for side in (left, right)])
        case ast.Subscript(value=container, slice=ast.Tuple(elts=[_, value])) if terminal_name(
            container
        ) in _MAPPING_CONTAINERS and _names_open_type_parameter(value, context):
            return _NULLABLE_MAPPING
        case _:
            return _NULLABLE_MAPPING if _classify_annotation(inner).allows_none_value else _UNKNOWN_MAPPING


def _names_open_type_parameter(value: ast.expr, context: PythonFileContext) -> bool:
    return isinstance(value, ast.Name) and any(
        parameter.name == value.id and parameter.bound is None for parameter in context.nodes(ast.TypeVar)
    )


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
    key_text: str,
    map_text: str,
    uses: Sequence[_SubscriptUse],
    context: PythonFileContext,
    enclosing_fn: ast.FunctionDef | ast.AsyncFunctionDef | None,
    source_hash: str,
) -> Fix | None:
    test_end_lineno = if_node.test.end_lineno
    if test_end_lineno is None or if_node.test.lineno != test_end_lineno or if_node.test.end_col_offset is None:
        return None
    header_line = context.source_lines[if_node.lineno - 1]
    stripped_header = header_line.lstrip()
    if not stripped_header.startswith("if ") or "#" in header_line:
        return None
    indent = len(header_line) - len(stripped_header)
    if (target_name := _leading_assign_target(if_node, uses)) is not None:
        return _build_leading_assign_fix(
            if_node,
            target_name=target_name,
            key_text=key_text,
            map_text=map_text,
            indent=indent,
            test_end_lineno=test_end_lineno,
            test_end_col=if_node.test.end_col_offset,
            context=context,
            enclosing_fn=enclosing_fn,
            source_hash=source_hash,
        )
    if len(if_node.body) == 1 and len(uses) == 1:
        return _build_single_read_fix(
            if_node,
            use_node=uses[0].node,
            key_text=key_text,
            map_text=map_text,
            indent=indent,
            test_end_lineno=test_end_lineno,
            test_end_col=if_node.test.end_col_offset,
            context=context,
            enclosing_fn=enclosing_fn,
            source_hash=source_hash,
        )
    return None


def _build_leading_assign_fix(
    if_node: ast.If,
    *,
    target_name: str,
    key_text: str,
    map_text: str,
    indent: int,
    test_end_lineno: int,
    test_end_col: int,
    context: PythonFileContext,
    enclosing_fn: ast.FunctionDef | ast.AsyncFunctionDef | None,
    source_hash: str,
) -> Fix | None:
    first_stmt = if_node.body[0]
    if not isinstance(if_node.test, ast.Compare):
        return None
    if target_name in {root_name(if_node.test.left), root_name(if_node.test.comparators[0])}:
        return None
    if "#" in context.source_lines[first_stmt.lineno - 1] or _name_used_outside_body(
        if_node, target_name, enclosing_fn
    ):
        return None
    new_test = f"({target_name} := {map_text}.get({key_text})) is not None"
    if indent + len("if ") + len(new_test) + 1 > _MAX_FIX_LINE_LENGTH:
        return None
    edits = (
        TextEdit(if_node.test.lineno, if_node.test.col_offset + 1, test_end_lineno, test_end_col + 1, new_test),
        TextEdit(first_stmt.lineno, 1, first_stmt.lineno + 1, 1, ""),
    )
    return Fix("Bind lookup result with := and .get()", AutofixPolicy.SAFE, source_hash, edits)


def _build_single_read_fix(
    if_node: ast.If,
    *,
    use_node: ast.Subscript,
    key_text: str,
    map_text: str,
    indent: int,
    test_end_lineno: int,
    test_end_col: int,
    context: PythonFileContext,
    enclosing_fn: ast.FunctionDef | ast.AsyncFunctionDef | None,
    source_hash: str,
) -> Fix | None:
    first_stmt = if_node.body[0]
    if first_stmt.lineno != first_stmt.end_lineno or "#" in context.source_lines[first_stmt.lineno - 1]:
        return None
    if use_node.end_lineno is None or use_node.end_col_offset is None:
        return None
    if (binding := _fresh_binding_name(enclosing_fn or if_node)) is None:
        return None
    new_test = f"({binding} := {map_text}.get({key_text})) is not None"
    if indent + len("if ") + len(new_test) + 1 > _MAX_FIX_LINE_LENGTH:
        return None
    edits = (
        TextEdit(if_node.test.lineno, if_node.test.col_offset + 1, test_end_lineno, test_end_col + 1, new_test),
        TextEdit(use_node.lineno, use_node.col_offset + 1, use_node.end_lineno, use_node.end_col_offset + 1, binding),
    )
    return Fix("Bind lookup result with := and .get()", AutofixPolicy.SAFE, source_hash, edits)


def _name_used_outside_body(
    if_node: ast.If, name: str, enclosing_fn: ast.FunctionDef | ast.AsyncFunctionDef | None
) -> bool:
    if enclosing_fn is None:
        return True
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


def _fresh_binding_name(scope: ast.AST) -> str | None:
    used = {node.id for node in walk_ast(scope) if isinstance(node, ast.Name)}
    if isinstance(scope, (ast.FunctionDef, ast.AsyncFunctionDef)):
        used.update(arg.arg for arg in (*scope.args.posonlyargs, *scope.args.args, *scope.args.kwonlyargs))
    return next((candidate for candidate in _FALLBACK_BINDING_NAMES if candidate not in used), None)
