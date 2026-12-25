import ast
from collections.abc import Collection
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Final

from sarj_python_lint.rule_base import AutofixPolicy, Fix, TextEdit
from sarj_python_lint.rules._ast_index import children as child_nodes, walk as walk_ast
from sarj_python_lint.rules._ast_names import terminal_name
from sarj_python_lint.rules._imports import TYPING_SOURCES


if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from sarj_python_lint._file_context import PythonFileContext


_MAPPING_CONTAINERS: Final = frozenset(
    {"dict", "Mapping", "MutableMapping", "MappingProxyType", "defaultdict", "OrderedDict", "ChainMap"}
)
_BUILTIN_NON_NONE_TYPES: Final = frozenset(
    {
        "str",
        "int",
        "float",
        "bool",
        "bytes",
        "bytearray",
        "memoryview",
        "complex",
        "list",
        "dict",
        "set",
        "frozenset",
        "tuple",
        "range",
        "slice",
        "type",
        "BaseException",
        "Exception",
    }
)
_BUILTIN_GENERIC_CONTAINERS: Final = frozenset({"list", "dict", "set", "frozenset", "tuple", "type"})
_TYPING_GENERIC_CONTAINERS: Final = frozenset(
    {
        "List",
        "Dict",
        "Set",
        "FrozenSet",
        "Tuple",
        "Type",
        "Sequence",
        "MutableSequence",
        "Mapping",
        "MutableMapping",
        "AbstractSet",
        "MutableSet",
        "Iterable",
        "Iterator",
        "Collection",
        "Callable",
        "Pattern",
        "Match",
        "DefaultDict",
        "OrderedDict",
        "Counter",
        "Deque",
        "ChainMap",
        "Awaitable",
        "Coroutine",
        "AsyncIterator",
        "AsyncIterable",
        "Generator",
        "AsyncGenerator",
        "ContextManager",
        "AsyncContextManager",
    }
)
_COLLECTIONS_GENERIC_CONTAINERS: Final = frozenset(
    {
        "Sequence",
        "MutableSequence",
        "Mapping",
        "MutableMapping",
        "Set",
        "MutableSet",
        "Iterable",
        "Iterator",
        "Collection",
        "Callable",
        "Awaitable",
        "Coroutine",
        "AsyncIterator",
        "AsyncIterable",
        "Generator",
        "AsyncGenerator",
        "defaultdict",
        "OrderedDict",
        "Counter",
        "deque",
        "ChainMap",
    }
)
_STDLIB_NON_NONE_SYMBOLS: Final = frozenset(
    {
        ("pathlib", "Path"),
        ("pathlib", "PurePath"),
        ("pathlib", "PurePosixPath"),
        ("pathlib", "PosixPath"),
        ("uuid", "UUID"),
        ("decimal", "Decimal"),
        ("datetime", "datetime"),
        ("datetime", "date"),
        ("datetime", "time"),
        ("datetime", "timedelta"),
        ("re", "Pattern"),
        ("re", "Match"),
        ("wave", "Wave_write"),
        ("wave", "Wave_read"),
        ("types", "MappingProxyType"),
        ("typing", "BinaryIO"),
        ("typing", "TextIO"),
        ("typing", "IO"),
        ("typing_extensions", "BinaryIO"),
        ("typing_extensions", "TextIO"),
        ("typing_extensions", "IO"),
    }
)
_FALLBACK_BINDING_NAMES: Final = ("value", "found", "entry", "item")
_MAX_FIX_LINE_LENGTH: Final = 100
_PAIR_LEN: Final = 2
_MIN_ASSIGN_BODY_LEN: Final = 2
_SCOPES: Final = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)
_IMMUTABLE_KEY_BUILTINS: Final = frozenset({"bool"})
_EXACT_CONSTANT_KEY_TYPES: Final = (str, int, float, bool, bytes)
_EXACT_BUILTIN_KEY_NAMES: Final = frozenset({"str", "int", "float", "bool", "bytes"})
_STR_PURE_METHODS: Final = frozenset({"strip", "lstrip", "rstrip", "lower", "upper", "casefold", "title", "capitalize"})
_SUBSCRIPT_SEQUENCE_CONTAINERS: Final = frozenset({"list", "List", "Sequence", "MutableSequence"})
_SEQUENCE_CONTAINERS: Final = frozenset(
    {
        "list",
        "List",
        "Sequence",
        "MutableSequence",
        "set",
        "Set",
        "frozenset",
        "FrozenSet",
        "AbstractSet",
        "Iterable",
        "Collection",
    }
)
_SAFE_CLASS_BASE_BUILTINS: Final = frozenset({"object", "Exception", "BaseException"})
_SAFE_CLASS_DECORATOR_STDLIB: Final = frozenset({("dataclasses", "dataclass"), ("enum", "unique")})
_SAFE_CLASS_BASE_STDLIB: Final = frozenset(
    {
        ("enum", "Enum"),
        ("enum", "StrEnum"),
        ("enum", "IntEnum"),
        ("enum", "Flag"),
        ("enum", "IntFlag"),
        ("pydantic", "BaseModel"),
    }
)
_TYPING_WRAPPERS: Final = frozenset({"Final", "ClassVar"})


class _AliasScopeMode(StrEnum):
    MODULE = "module"
    LOCAL = "local"


@dataclass(frozen=True, slots=True)
class _ImportedSymbol:
    module: str
    symbol: str


@dataclass(frozen=True, slots=True)
class FunctionReturnInfo:
    annotation: ast.expr
    type_params: tuple[ast.type_param, ...]


@dataclass(frozen=True, slots=True)
class KeyType:
    kind: str
    name: str


@dataclass(frozen=True, slots=True)
class ModuleFixFacts:
    annotations: Mapping[str, ast.expr]
    unaliased_private_literals: Mapping[str, KeyType]
    unaliased_private_exact_key_literals: frozenset[str]
    constant_iterable_types: Mapping[str, KeyType]
    function_returns: Mapping[str, FunctionReturnInfo]
    classes: Mapping[str, ast.ClassDef]
    aliases: Mapping[str, ast.expr]
    typevar_bounds: Mapping[str, ast.expr]
    typevar_names: frozenset[str]
    direct_imports: Mapping[str, _ImportedSymbol]
    module_imports: Mapping[str, str]
    module_bound_names: frozenset[str]


@dataclass(frozen=True, slots=True)
class MappingFixability:
    provable: bool
    unaliased_or_immutable: bool
    key_type: KeyType | None = None


@dataclass(slots=True)
class _ModuleCollectors:
    annotations: dict[str, ast.expr]
    function_returns: dict[str, FunctionReturnInfo]
    classes: dict[str, ast.ClassDef]
    aliases: dict[str, ast.expr]
    typevar_bounds: dict[str, ast.expr]
    typevar_names: set[str]
    direct_imports: dict[str, _ImportedSymbol]
    module_imports: dict[str, str]
    private_literals: dict[str, ast.Dict]
    constant_iterable_exprs: dict[str, ast.expr]


@dataclass(frozen=True, slots=True)
class _ClassAttrInfo:
    annotation: ast.expr
    shadowed: frozenset[str]
    type_param_scopes: tuple[tuple[ast.type_param, ...], ...]


@dataclass(frozen=True, slots=True)
class _KeyBinding:
    annotation: ast.expr
    owner_fn: ast.FunctionDef | ast.AsyncFunctionDef | None
    shadowed: frozenset[str]
    type_param_scopes: tuple[tuple[ast.type_param, ...], ...]


@dataclass(frozen=True, slots=True)
class _ForItemsTarget:
    first_name: str
    second_name: str
    map_name: str


_NOT_FIXABLE: Final = MappingFixability(provable=False, unaliased_or_immutable=False)


def collect_module_fix_facts(context: PythonFileContext) -> ModuleFixFacts:
    tree = context.tree
    if tree is None:
        return ModuleFixFacts({}, {}, frozenset(), {}, {}, {}, {}, {}, frozenset(), {}, {}, frozenset())
    data = _ModuleCollectors({}, {}, {}, {}, {}, set(), {}, {}, {}, {})
    bound_counts: dict[str, int] = {}
    conditional_bounds: set[str] = set()
    for stmt in tree.body:
        _count_module_bindings(stmt, bound_counts, conditional_bounds)
        _record_module_stmt(stmt, data=data)
    for node in walk_ast(tree):
        if isinstance(node, ast.Global):
            conditional_bounds.update(node.names)
    rebound = {name for name, count in bound_counts.items() if count > 1} | conditional_bounds
    for name in rebound:
        data.annotations.pop(name, None)
        data.function_returns.pop(name, None)
        data.classes.pop(name, None)
        data.aliases.pop(name, None)
        data.typevar_bounds.pop(name, None)
        data.typevar_names.discard(name)
        data.direct_imports.pop(name, None)
        data.module_imports.pop(name, None)
        data.constant_iterable_exprs.pop(name, None)
    module_bound_names = frozenset(bound_counts) | frozenset(conditional_bounds)
    frozenset_shadowed = "frozenset" in module_bound_names
    constant_iterable_types = _collect_constant_iterable_types(data, frozenset_shadowed=frozenset_shadowed)
    safe_classes = _filter_non_protocol_classes(data.classes, data=data, module_bound_names=module_bound_names)
    unaliased_private: dict[str, KeyType] = {}
    unaliased_exact_keys: set[str] = set()
    for name, literal in data.private_literals.items():
        if (
            name not in rebound
            and _is_non_none_dict_literal(literal)
            and _is_unaliased_in_scope(tree, name, mode=_AliasScopeMode.MODULE)
        ):
            if _has_exact_constant_dict_keys(literal):
                unaliased_exact_keys.add(name)
            if (
                name not in data.annotations
                and (key_type := _dict_literal_key_type(literal, enclosing_shadowed=frozenset())) is not None
            ):
                unaliased_private[name] = key_type
    return ModuleFixFacts(
        annotations=data.annotations,
        unaliased_private_literals=unaliased_private,
        unaliased_private_exact_key_literals=frozenset(unaliased_exact_keys),
        constant_iterable_types=constant_iterable_types,
        function_returns=data.function_returns,
        classes=safe_classes,
        aliases=data.aliases,
        typevar_bounds=data.typevar_bounds,
        typevar_names=frozenset(data.typevar_names),
        direct_imports=data.direct_imports,
        module_imports=data.module_imports,
        module_bound_names=module_bound_names,
    )


def _collect_constant_iterable_types(data: _ModuleCollectors, *, frozenset_shadowed: bool) -> dict[str, KeyType]:
    found: dict[str, KeyType] = {}
    for name, expr in data.constant_iterable_exprs.items():
        if name in data.annotations:
            continue
        if (elem_type := _homogeneous_constant_iterable_type(expr, frozenset_shadowed=frozenset_shadowed)) is not None:
            found[name] = elem_type
    return found


def _count_module_bindings(stmt: ast.stmt, counts: dict[str, int], conditional: set[str]) -> None:
    match stmt:
        case ast.FunctionDef(name=name) | ast.AsyncFunctionDef(name=name):
            counts[name] = counts.get(name, 0) + 1
            _record_func_header_walrus_bindings(stmt, conditional)
        case ast.ClassDef(name=name):
            counts[name] = counts.get(name, 0) + 1
            _record_class_header_walrus_bindings(stmt, conditional)
        case ast.AnnAssign(target=ast.Name(id=name), annotation=ann, value=val):
            counts[name] = counts.get(name, 0) + 1
            _record_expr_walrus_bindings(ann, conditional)
            if val is not None:
                _record_expr_walrus_bindings(val, conditional)
        case ast.TypeAlias(name=ast.Name(id=name), type_params=tparams, value=val):
            counts[name] = counts.get(name, 0) + 1
            for tp in tparams:
                _record_expr_walrus_bindings(tp, conditional)
            _record_expr_walrus_bindings(val, conditional)
        case ast.Assign(targets=targets, value=val):
            _count_assign_targets(targets, counts)
            for target in targets:
                _record_expr_walrus_bindings(target, conditional)
            _record_expr_walrus_bindings(val, conditional)
        case ast.Import(names=aliases) | ast.ImportFrom(names=aliases):
            _count_import_bindings(aliases, counts)
        case ast.If(test=test, body=body, orelse=[]) if _is_type_checking_guard(test):
            _record_expr_walrus_bindings(test, conditional)
            _count_type_checking_bindings(body, counts, conditional)
        case _:
            for node in _walk_without_scopes(stmt):
                _record_conditional_binding(node, conditional)


def _record_func_header_walrus_bindings(fn: ast.FunctionDef | ast.AsyncFunctionDef, conditional: set[str]) -> None:
    nodes: list[ast.AST] = [*fn.decorator_list, *fn.args.defaults, *fn.type_params]
    nodes.extend(d for d in fn.args.kw_defaults if d is not None)
    if fn.returns is not None:
        nodes.append(fn.returns)
    nodes.extend(
        arg.annotation
        for arg in (*fn.args.posonlyargs, *fn.args.args, *fn.args.kwonlyargs, fn.args.vararg, fn.args.kwarg)
        if arg is not None and arg.annotation is not None
    )
    for node in nodes:
        _record_expr_walrus_bindings(node, conditional)


def _record_class_header_walrus_bindings(cls: ast.ClassDef, conditional: set[str]) -> None:
    nodes: list[ast.AST] = [*cls.decorator_list, *cls.bases, *cls.type_params, *(kw.value for kw in cls.keywords)]
    for node in nodes:
        _record_expr_walrus_bindings(node, conditional)


def _record_expr_walrus_bindings(expr: ast.AST, conditional: set[str]) -> None:
    for node in _walk_without_scopes(expr):
        if isinstance(node, ast.NamedExpr):
            conditional.add(node.target.id)


def _count_assign_targets(targets: Sequence[ast.expr], counts: dict[str, int]) -> None:
    for target in targets:
        for node in walk_ast(target):
            if isinstance(node, ast.Name):
                counts[node.id] = counts.get(node.id, 0) + 1


def _count_import_bindings(aliases: Sequence[ast.alias], counts: dict[str, int]) -> None:
    for alias in aliases:
        name = alias.asname or alias.name.split(".")[0]
        counts[name] = counts.get(name, 0) + 1


def _count_type_checking_bindings(body: Sequence[ast.stmt], counts: dict[str, int], conditional: set[str]) -> None:
    for inner in body:
        if isinstance(inner, (ast.Import, ast.ImportFrom)):
            _count_import_bindings(inner.names, counts)
        else:
            for node in _walk_without_scopes(inner):
                _record_conditional_binding(node, conditional)


def _is_type_checking_guard(test: ast.expr) -> bool:
    return (isinstance(test, ast.Name) and test.id == "TYPE_CHECKING") or (
        isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING"
    )


def _record_conditional_binding(node: ast.AST, conditional: set[str]) -> None:
    match node:
        case ast.FunctionDef(name=name) | ast.AsyncFunctionDef(name=name) | ast.ClassDef(name=name):
            conditional.add(name)
        case ast.Name(id=name, ctx=ast.Store() | ast.Del()):
            conditional.add(name)
        case ast.TypeAlias(name=ast.Name(id=name)):
            conditional.add(name)
        case ast.ExceptHandler(name=name) | ast.MatchAs(name=name) | ast.MatchStar(name=name) if name is not None:
            conditional.add(name)
        case ast.MatchMapping(rest=name) if name is not None:
            conditional.add(name)
        case ast.Import(names=aliases) | ast.ImportFrom(names=aliases):
            conditional.update(alias.asname or alias.name.split(".")[0] for alias in aliases)
        case _:
            pass


def eager_scope_header_nodes(node: ast.AST) -> list[ast.AST]:
    match node:
        case ast.Lambda(args=args):
            return [*args.defaults, *(d for d in args.kw_defaults if d is not None)]
        case ast.FunctionDef() | ast.AsyncFunctionDef():
            return _func_header_nodes(node)
        case ast.ClassDef():
            return [*node.decorator_list, *node.bases, *node.type_params, *(kw.value for kw in node.keywords)]
        case _:
            return []


def _func_header_nodes(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> list[ast.AST]:
    nodes: list[ast.AST] = [*fn.decorator_list, *fn.args.defaults, *fn.type_params]
    nodes.extend(d for d in fn.args.kw_defaults if d is not None)
    if fn.returns is not None:
        nodes.append(fn.returns)
    all_args = (*fn.args.posonlyargs, *fn.args.args, *fn.args.kwonlyargs, fn.args.vararg, fn.args.kwarg)
    nodes.extend(arg.annotation for arg in all_args if arg is not None and arg.annotation is not None)
    return nodes


def _walk_without_scopes(root: ast.AST) -> list[ast.AST]:
    found: list[ast.AST] = []
    stack: list[ast.AST] = [root]
    while stack:
        current = stack.pop()
        found.append(current)
        if isinstance(current, _SCOPES):
            stack.extend(eager_scope_header_nodes(current))
        else:
            stack.extend(child_nodes(current))
    return found


def _record_module_stmt(stmt: ast.stmt, *, data: _ModuleCollectors) -> None:
    match stmt:
        case ast.Import(names=aliases):
            _record_import(aliases, data=data)
        case ast.ImportFrom(module=module, level=0, names=aliases) if module is not None:
            _record_import_from(module, aliases, data=data)
        case ast.If(test=test, body=body, orelse=[]) if _is_type_checking_guard(test):
            _record_type_checking_imports(body, data=data)
        case ast.AnnAssign(target=ast.Name(id=name), annotation=ann, value=val):
            data.annotations[name] = ann
            if _is_typing_name(ann, "TypeAlias", data=data) and val is not None:
                data.aliases[name] = val
            if name.startswith("_") and isinstance(val, ast.Dict):
                data.private_literals[name] = val
        case ast.TypeAlias(name=ast.Name(id=name), type_params=[], value=val):
            data.aliases[name] = val
        case ast.Assign(targets=[ast.Name(id=name)], value=val):
            _record_module_assign(name, val, data=data)
        case ast.FunctionDef(name=name, returns=ret, decorator_list=[], type_params=tparams) if ret is not None:
            data.function_returns[name] = FunctionReturnInfo(annotation=ret, type_params=tuple(tparams))
        case ast.ClassDef(name=name):
            data.classes[name] = stmt
        case _:
            pass


def _filter_non_protocol_classes(
    raw_classes: Mapping[str, ast.ClassDef], *, data: _ModuleCollectors, module_bound_names: frozenset[str]
) -> dict[str, ast.ClassDef]:
    safe: dict[str, ast.ClassDef] = {}
    for name, cls in raw_classes.items():
        if _is_provably_non_protocol_class(cls, safe_classes=safe, data=data, module_bound_names=module_bound_names):
            safe[name] = cls
    return safe


def _is_provably_non_protocol_class(
    cls: ast.ClassDef,
    *,
    safe_classes: Mapping[str, ast.ClassDef],
    data: _ModuleCollectors,
    module_bound_names: frozenset[str],
) -> bool:
    if cls.keywords or any(not _is_safe_class_decorator(dec, data=data) for dec in cls.decorator_list):
        return False
    for base in cls.bases:
        target = base.value if isinstance(base, ast.Subscript) else base
        if not _is_known_non_protocol_base(
            target, safe_classes=safe_classes, data=data, module_bound_names=module_bound_names
        ):
            return False
    return True


def _is_safe_class_decorator(dec: ast.expr, *, data: _ModuleCollectors) -> bool:
    if _resolve_typing_symbol(dec, data.direct_imports, data.module_imports, frozenset()) == "final":
        return True
    target = dec.func if isinstance(dec, ast.Call) else dec
    is_call = isinstance(dec, ast.Call)
    match target:
        case ast.Name(id=name):
            imp = data.direct_imports.get(name)
            return (
                imp is not None
                and (imp.module, imp.symbol) in _SAFE_CLASS_DECORATOR_STDLIB
                and (not is_call or (imp.module, imp.symbol) == ("dataclasses", "dataclass"))
            )
        case ast.Attribute(value=ast.Name(id=mod_name), attr=attr):
            mod = data.module_imports.get(mod_name)
            return (
                mod is not None
                and (mod, attr) in _SAFE_CLASS_DECORATOR_STDLIB
                and (not is_call or (mod, attr) == ("dataclasses", "dataclass"))
            )
        case _:
            return False


def _is_known_non_protocol_base(
    target: ast.expr,
    *,
    safe_classes: Mapping[str, ast.ClassDef],
    data: _ModuleCollectors,
    module_bound_names: frozenset[str],
) -> bool:
    sym = _resolve_typing_symbol(target, data.direct_imports, data.module_imports, frozenset())
    if sym in {"NamedTuple", "Generic"}:
        return True
    match target:
        case ast.Name(id=name):
            if name in safe_classes:
                return True
            if (imp := data.direct_imports.get(name)) is not None:
                return (imp.module, imp.symbol) in _SAFE_CLASS_BASE_STDLIB
            return name in _SAFE_CLASS_BASE_BUILTINS and name not in module_bound_names
        case ast.Attribute(value=ast.Name(id=mod_name), attr=attr):
            mod = data.module_imports.get(mod_name)
            return mod is not None and (mod, attr) in _SAFE_CLASS_BASE_STDLIB
        case _:
            return False


def _record_type_checking_imports(body: Sequence[ast.stmt], *, data: _ModuleCollectors) -> None:
    for inner in body:
        match inner:
            case ast.Import(names=aliases):
                _record_import(aliases, data=data)
            case ast.ImportFrom(module=module, level=0, names=aliases) if module is not None:
                _record_import_from(module, aliases, data=data)
            case _:
                pass


def _record_import(aliases: Sequence[ast.alias], *, data: _ModuleCollectors) -> None:
    for alias in aliases:
        if alias.asname is not None:
            data.module_imports[alias.asname] = alias.name
        elif "." not in alias.name:
            data.module_imports[alias.name] = alias.name


def _record_import_from(module: str, aliases: Sequence[ast.alias], *, data: _ModuleCollectors) -> None:
    for alias in aliases:
        if alias.name != "*":
            local_name = alias.asname or alias.name
            data.direct_imports[local_name] = _ImportedSymbol(module=module, symbol=alias.name)


def _record_module_assign(name: str, val: ast.expr, *, data: _ModuleCollectors) -> None:
    if isinstance(val, ast.Call) and _is_typing_name(val.func, "TypeVar", data=data):
        data.typevar_names.add(name)
        if len(val.args) == 1:
            bound = next((kw.value for kw in val.keywords if kw.arg == "bound"), None)
            if bound is not None:
                data.typevar_bounds[name] = bound
        return
    if name.startswith("_") and isinstance(val, ast.Dict):
        data.private_literals[name] = val
    data.constant_iterable_exprs[name] = val


def _homogeneous_constant_iterable_type(val: ast.expr, *, frozenset_shadowed: bool) -> KeyType | None:
    match val:
        case ast.Tuple(elts=elts) | ast.List(elts=elts) | ast.Set(elts=elts) if elts:
            types = {
                type(elt.value)
                for elt in elts
                if isinstance(elt, ast.Constant) and type(elt.value) in _EXACT_CONSTANT_KEY_TYPES
            }
            if len(types) == 1 and all(
                isinstance(elt, ast.Constant) and type(elt.value) in _EXACT_CONSTANT_KEY_TYPES for elt in elts
            ):
                return KeyType("builtin", next(iter(types)).__name__)
            return None
        case ast.Call(func=ast.Name(id="frozenset"), args=[arg], keywords=[]) if not frozenset_shadowed:
            return _homogeneous_constant_iterable_type(arg, frozenset_shadowed=True)
        case _:
            return None


def _dict_literal_key_type(node: ast.Dict, *, enclosing_shadowed: frozenset[str]) -> KeyType | None:
    if not node.keys:
        return None
    const_types: set[type] = set()
    attr_owners: set[str] = set()
    for key in node.keys:
        match key:
            case ast.Constant(value=val) if type(val) in _EXACT_CONSTANT_KEY_TYPES:
                const_types.add(type(val))
            case ast.Attribute(value=ast.Name(id=owner)) if owner not in enclosing_shadowed:
                attr_owners.add(owner)
            case _:
                return None
    if len(const_types) == 1 and not attr_owners:
        return KeyType("builtin", next(iter(const_types)).__name__)
    if len(attr_owners) == 1 and not const_types:
        return KeyType("nominal", next(iter(attr_owners)))
    return None


def _is_typing_name(node: ast.expr, symbol: str, *, data: _ModuleCollectors) -> bool:
    return _resolve_typing_symbol(node, data.direct_imports, data.module_imports, frozenset()) == symbol


def _resolve_typing_symbol(
    node: ast.expr,
    direct_imports: Mapping[str, _ImportedSymbol],
    module_imports: Mapping[str, str],
    enclosing_shadowed: frozenset[str],
) -> str | None:
    match node:
        case ast.Name(id=name) if name not in enclosing_shadowed:
            imp = direct_imports.get(name)
            return imp.symbol if imp is not None and imp.module in TYPING_SOURCES else None
        case ast.Attribute(value=ast.Name(id=mod_name), attr=attr) if mod_name not in enclosing_shadowed:
            mod = module_imports.get(mod_name)
            return attr if mod is not None and mod in TYPING_SOURCES else None
        case _:
            return None


def _unwrap_mapping_wrappers(
    annotation: ast.expr, facts: ModuleFixFacts, enclosing_shadowed: frozenset[str]
) -> ast.expr:
    current = annotation
    while isinstance(current, ast.Subscript):
        wrapper = _resolve_typing_symbol(current.value, facts.direct_imports, facts.module_imports, enclosing_shadowed)
        if wrapper in _TYPING_WRAPPERS:
            current = current.slice
        elif wrapper == "Annotated":
            if not isinstance(current.slice, ast.Tuple) or not current.slice.elts:
                break
            current = current.slice.elts[0]
        else:
            break
    return current


def is_non_none_mapping_annotation(
    annotation: ast.expr,
    *,
    facts: ModuleFixFacts,
    enclosing_shadowed: frozenset[str],
    type_param_scopes: Sequence[tuple[ast.type_param, ...]] = (),
) -> bool:
    unwrapped = _unwrap_mapping_wrappers(annotation, facts, enclosing_shadowed)
    if (
        not isinstance(unwrapped, ast.Subscript)
        or not isinstance(unwrapped.slice, ast.Tuple)
        or len(unwrapped.slice.elts) != _PAIR_LEN
        or not _is_mapping_container(unwrapped.value, facts, enclosing_shadowed)
        or _annotation_contains_literal(
            unwrapped.slice.elts[0],
            facts=facts,
            enclosing_shadowed=enclosing_shadowed,
            type_param_scopes=type_param_scopes,
            seen=frozenset(),
        )
    ):
        return False
    return is_provably_non_none_type(
        unwrapped.slice.elts[1],
        facts=facts,
        enclosing_shadowed=enclosing_shadowed,
        type_param_scopes=type_param_scopes,
        seen=frozenset(),
    )


def _annotation_contains_literal(
    node: ast.expr,
    *,
    facts: ModuleFixFacts,
    enclosing_shadowed: frozenset[str],
    type_param_scopes: Sequence[tuple[ast.type_param, ...]],
    seen: frozenset[str],
) -> bool:
    match _unwrap_mapping_wrappers(node, facts, enclosing_shadowed):
        case ast.BinOp(left=left, op=ast.BitOr(), right=right):
            return _annotation_contains_literal(
                left,
                facts=facts,
                enclosing_shadowed=enclosing_shadowed,
                type_param_scopes=type_param_scopes,
                seen=seen,
            ) or _annotation_contains_literal(
                right,
                facts=facts,
                enclosing_shadowed=enclosing_shadowed,
                type_param_scopes=type_param_scopes,
                seen=seen,
            )
        case ast.Subscript(value=base, slice=sl):
            sym = _resolve_typing_symbol(base, facts.direct_imports, facts.module_imports, enclosing_shadowed)
            if sym == "Literal":
                return True
            if sym in {"Union", "Optional"}:
                members = list(sl.elts) if isinstance(sl, ast.Tuple) else [sl]
                return any(
                    _annotation_contains_literal(
                        m,
                        facts=facts,
                        enclosing_shadowed=enclosing_shadowed,
                        type_param_scopes=type_param_scopes,
                        seen=seen,
                    )
                    for m in members
                )
            return False
        case ast.Name(id=name) if name not in seen and name not in enclosing_shadowed:
            return _name_contains_literal(
                name,
                facts=facts,
                enclosing_shadowed=enclosing_shadowed,
                type_param_scopes=type_param_scopes,
                seen=seen,
            )
        case _:
            return False


def _name_contains_literal(
    name: str,
    *,
    facts: ModuleFixFacts,
    enclosing_shadowed: frozenset[str],
    type_param_scopes: Sequence[tuple[ast.type_param, ...]],
    seen: frozenset[str],
) -> bool:
    for scope_idx, scope_params in enumerate(type_param_scopes):
        for param in scope_params:
            if isinstance(param, ast.TypeVar) and param.name == name:
                return param.bound is not None and _annotation_contains_literal(
                    param.bound,
                    facts=facts,
                    enclosing_shadowed=enclosing_shadowed,
                    type_param_scopes=type_param_scopes[scope_idx:],
                    seen=seen | {name},
                )
    target = facts.aliases.get(name) or facts.typevar_bounds.get(name)
    if target is None:
        return False
    return _annotation_contains_literal(
        target,
        facts=facts,
        enclosing_shadowed=frozenset(),
        type_param_scopes=(),
        seen=seen | {name},
    )


def _is_mapping_container(base: ast.expr, facts: ModuleFixFacts, enclosing_shadowed: frozenset[str]) -> bool:
    match base:
        case ast.Name(id=name) if name not in enclosing_shadowed:
            if name in facts.module_bound_names:
                if (imp := facts.direct_imports.get(name)) is None:
                    return False
                return imp.symbol in _MAPPING_CONTAINERS and imp.module in {
                    *TYPING_SOURCES,
                    "collections",
                    "collections.abc",
                    "types",
                }
            return name == "dict"
        case ast.Attribute(value=ast.Name(id=mod_name), attr=attr) if mod_name not in enclosing_shadowed:
            return (
                facts.module_imports.get(mod_name) in {*TYPING_SOURCES, "collections", "collections.abc", "types"}
                and attr in _MAPPING_CONTAINERS
            )
        case _:
            return False


def is_provably_non_none_type(
    node: ast.expr,
    *,
    facts: ModuleFixFacts,
    enclosing_shadowed: frozenset[str],
    type_param_scopes: Sequence[tuple[ast.type_param, ...]],
    seen: frozenset[str],
) -> bool:
    match node:
        case ast.BinOp(left=left, op=ast.BitOr(), right=right):
            return is_provably_non_none_type(
                left,
                facts=facts,
                enclosing_shadowed=enclosing_shadowed,
                type_param_scopes=type_param_scopes,
                seen=seen,
            ) and is_provably_non_none_type(
                right,
                facts=facts,
                enclosing_shadowed=enclosing_shadowed,
                type_param_scopes=type_param_scopes,
                seen=seen,
            )
        case ast.Subscript(value=base, slice=sl):
            return _subscript_is_provably_non_none(
                base,
                sl,
                facts=facts,
                enclosing_shadowed=enclosing_shadowed,
                type_param_scopes=type_param_scopes,
                seen=seen,
            )
        case ast.Name(id=name):
            return _name_is_provably_non_none(
                name,
                facts=facts,
                enclosing_shadowed=enclosing_shadowed,
                type_param_scopes=type_param_scopes,
                seen=seen,
            )
        case ast.Attribute(value=ast.Name(id=mod_name), attr=attr):
            if mod_name in enclosing_shadowed:
                return False
            mod = facts.module_imports.get(mod_name)
            return mod is not None and (mod, attr) in _STDLIB_NON_NONE_SYMBOLS
        case _:
            return False


def _subscript_is_provably_non_none(
    base: ast.expr,
    sl: ast.expr,
    *,
    facts: ModuleFixFacts,
    enclosing_shadowed: frozenset[str],
    type_param_scopes: Sequence[tuple[ast.type_param, ...]],
    seen: frozenset[str],
) -> bool:
    typing_sym = _resolve_typing_symbol(base, facts.direct_imports, facts.module_imports, enclosing_shadowed)
    match typing_sym:
        case "Union":
            members = list(sl.elts) if isinstance(sl, ast.Tuple) else [sl]
            return bool(members) and all(
                is_provably_non_none_type(
                    m,
                    facts=facts,
                    enclosing_shadowed=enclosing_shadowed,
                    type_param_scopes=type_param_scopes,
                    seen=seen,
                )
                for m in members
            )
        case "Annotated":
            return (
                isinstance(sl, ast.Tuple)
                and bool(sl.elts)
                and is_provably_non_none_type(
                    sl.elts[0],
                    facts=facts,
                    enclosing_shadowed=enclosing_shadowed,
                    type_param_scopes=type_param_scopes,
                    seen=seen,
                )
            )
        case "Literal":
            members = list(sl.elts) if isinstance(sl, ast.Tuple) else [sl]
            return bool(members) and all(isinstance(m, ast.Constant) and m.value is not None for m in members)
        case sym if sym in _TYPING_GENERIC_CONTAINERS:
            return True
        case sym if sym is not None:
            return False
        case _:
            return _non_typing_generic_is_provably_non_none(base, facts=facts, enclosing_shadowed=enclosing_shadowed)


def _non_typing_generic_is_provably_non_none(
    base: ast.expr, *, facts: ModuleFixFacts, enclosing_shadowed: frozenset[str]
) -> bool:
    match base:
        case ast.Name(id=name) if name not in enclosing_shadowed:
            if name in facts.module_bound_names:
                if name in facts.classes:
                    return True
                if (imp := facts.direct_imports.get(name)) is None:
                    return False
                return (
                    imp.module in {"collections", "collections.abc"} and imp.symbol in _COLLECTIONS_GENERIC_CONTAINERS
                ) or (imp.module, imp.symbol) in _STDLIB_NON_NONE_SYMBOLS
            return name in _BUILTIN_GENERIC_CONTAINERS
        case ast.Attribute(value=ast.Name(id=mod_name), attr=attr) if mod_name not in enclosing_shadowed:
            mod = facts.module_imports.get(mod_name)
            return (mod in {"collections", "collections.abc"} and attr in _COLLECTIONS_GENERIC_CONTAINERS) or (
                mod is not None and (mod, attr) in _STDLIB_NON_NONE_SYMBOLS
            )
        case _:
            return False


def _name_is_provably_non_none(
    name: str,
    *,
    facts: ModuleFixFacts,
    enclosing_shadowed: frozenset[str],
    type_param_scopes: Sequence[tuple[ast.type_param, ...]],
    seen: frozenset[str],
) -> bool:
    if name in seen or name in enclosing_shadowed:
        return False
    for scope_idx, scope_params in enumerate(type_param_scopes):
        for param in scope_params:
            match param:
                case ast.TypeVar(name=tp_name, bound=bound) if tp_name == name:
                    return (
                        bound is not None
                        and not isinstance(bound, ast.Tuple)
                        and is_provably_non_none_type(
                            bound,
                            facts=facts,
                            enclosing_shadowed=enclosing_shadowed,
                            type_param_scopes=type_param_scopes[scope_idx:],
                            seen=seen | {name},
                        )
                    )
                case ast.ParamSpec(name=tp_name) | ast.TypeVarTuple(name=tp_name) if tp_name == name:
                    return False
                case _:
                    pass
    if name in facts.module_bound_names:
        return _module_bound_name_is_provably_non_none(
            name, facts=facts, enclosing_shadowed=enclosing_shadowed, seen=seen
        )
    return name in _BUILTIN_NON_NONE_TYPES


def _module_bound_name_is_provably_non_none(
    name: str,
    *,
    facts: ModuleFixFacts,
    enclosing_shadowed: frozenset[str],
    seen: frozenset[str],
) -> bool:
    if name in facts.classes:
        return True
    if (alias_expr := facts.aliases.get(name)) is not None:
        return is_provably_non_none_type(
            alias_expr, facts=facts, enclosing_shadowed=enclosing_shadowed, type_param_scopes=(), seen=seen | {name}
        )
    if (tv_bound := facts.typevar_bounds.get(name)) is not None:
        return is_provably_non_none_type(
            tv_bound, facts=facts, enclosing_shadowed=enclosing_shadowed, type_param_scopes=(), seen=seen | {name}
        )
    imp = facts.direct_imports.get(name)
    return imp is not None and (imp.module, imp.symbol) in _STDLIB_NON_NONE_SYMBOLS


def resolve_mapping_for_fix(
    if_node: ast.If,
    map_expr: ast.expr,
    *,
    context: PythonFileContext,
    enclosing_fn: ast.FunctionDef | ast.AsyncFunctionDef | None,
    enclosing_cls: ast.ClassDef | None,
    facts: ModuleFixFacts,
) -> MappingFixability:
    type_param_scopes = _enclosing_type_param_scopes(if_node, context)
    enclosing_shadowed = _enclosing_bound_names(if_node, context)
    enclosing_tp_names = _all_type_param_names(type_param_scopes)
    match map_expr:
        case ast.Name(id=name):
            return _resolve_name_mapping(
                if_node,
                name,
                context=context,
                enclosing_fn=enclosing_fn,
                enclosing_shadowed=enclosing_shadowed,
                enclosing_tp_names=enclosing_tp_names,
                type_param_scopes=type_param_scopes,
                facts=facts,
            )
        case ast.Attribute(value=ast.Name(id=obj_name), attr=attr):
            return _resolve_attr_mapping(
                if_node,
                obj_name,
                attr,
                context=context,
                enclosing_fn=enclosing_fn,
                enclosing_cls=enclosing_cls,
                enclosing_shadowed=enclosing_shadowed,
                enclosing_tp_names=enclosing_tp_names,
                facts=facts,
            )
        case _:
            return _NOT_FIXABLE


def _enclosing_type_param_scopes(node: ast.AST, context: PythonFileContext) -> tuple[tuple[ast.type_param, ...], ...]:
    return _type_param_scopes_from(context.parents.get(node), context)


def _type_param_scopes_from(
    start: ast.AST | None, context: PythonFileContext
) -> tuple[tuple[ast.type_param, ...], ...]:
    scopes: list[tuple[ast.type_param, ...]] = []
    current = start
    while current is not None:
        if isinstance(current, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and current.type_params:
            scopes.append(tuple(current.type_params))
        current = context.parents.get(current)
    return tuple(scopes)


def _all_type_param_names(scopes: Sequence[tuple[ast.type_param, ...]]) -> frozenset[str]:
    names: set[str] = set()
    for scope in scopes:
        for param in scope:
            match param:
                case ast.TypeVar(name=name) | ast.ParamSpec(name=name) | ast.TypeVarTuple(name=name):
                    names.add(name)
                case _:
                    pass
    return frozenset(names)


def _enclosing_bound_names(node: ast.AST, context: PythonFileContext) -> frozenset[str]:
    names: set[str] = set()
    current: ast.AST | None = context.parents.get(node)
    while current is not None:
        match current:
            case ast.FunctionDef() | ast.AsyncFunctionDef():
                names.update(_all_bound_names_in_function(current))
            case ast.ClassDef():
                names.update(_bound_names_in_nodes(_walk_class_body(current)))
            case _:
                pass
        current = context.parents.get(current)
    return frozenset(names)


def _walk_class_body(cls: ast.ClassDef) -> list[ast.AST]:
    found: list[ast.AST] = []
    stack: list[ast.AST] = list(cls.body)
    while stack:
        current = stack.pop()
        found.append(current)
        if isinstance(current, _SCOPES):
            stack.extend(eager_scope_header_nodes(current))
        else:
            stack.extend(child_nodes(current))
    return found


def _extract_mapping_key_type(
    annotation: ast.expr,
    *,
    facts: ModuleFixFacts,
    enclosing_shadowed: frozenset[str],
    type_param_scopes: Sequence[tuple[ast.type_param, ...]],
    reject_typevars: bool = False,
) -> KeyType | None:
    unwrapped = _unwrap_mapping_wrappers(annotation, facts, enclosing_shadowed)
    if (
        not isinstance(unwrapped, ast.Subscript)
        or not isinstance(unwrapped.slice, ast.Tuple)
        or len(unwrapped.slice.elts) != _PAIR_LEN
        or not _is_mapping_container(unwrapped.value, facts, enclosing_shadowed)
    ):
        return None
    return _extract_key_type_from_expr(
        unwrapped.slice.elts[0],
        facts=facts,
        enclosing_shadowed=enclosing_shadowed,
        type_param_scopes=type_param_scopes,
        reject_typevars=reject_typevars,
        seen=frozenset(),
    )


def _extract_key_type_from_expr(
    node: ast.expr,
    *,
    facts: ModuleFixFacts,
    enclosing_shadowed: frozenset[str],
    type_param_scopes: Sequence[tuple[ast.type_param, ...]],
    reject_typevars: bool,
    seen: frozenset[str],
) -> KeyType | None:
    unwrapped = _unwrap_mapping_wrappers(node, facts, enclosing_shadowed)
    if not isinstance(unwrapped, ast.Name):
        return None
    sym = unwrapped.id
    if sym in seen or sym in enclosing_shadowed:
        return None
    if sym in _all_type_param_names(type_param_scopes) or sym in facts.typevar_names:
        return None if reject_typevars else KeyType("typevar", sym)
    if sym in _EXACT_BUILTIN_KEY_NAMES and sym not in facts.module_bound_names:
        return KeyType("builtin", sym)
    if sym == "object" and sym not in facts.module_bound_names:
        return None
    if (alias := facts.aliases.get(sym)) is not None:
        return _extract_key_type_from_expr(
            alias,
            facts=facts,
            enclosing_shadowed=frozenset(),
            type_param_scopes=(),
            reject_typevars=reject_typevars,
            seen=seen | {sym},
        )
    if reject_typevars and sym not in facts.classes:
        return None
    return KeyType("nominal", sym)


def _resolve_name_mapping(
    if_node: ast.If,
    name: str,
    *,
    context: PythonFileContext,
    enclosing_fn: ast.FunctionDef | ast.AsyncFunctionDef | None,
    enclosing_shadowed: frozenset[str],
    enclosing_tp_names: frozenset[str],
    type_param_scopes: Sequence[tuple[ast.type_param, ...]],
    facts: ModuleFixFacts,
) -> MappingFixability:
    if enclosing_fn is not None:
        if (ann := _find_local_or_param_annotation(if_node, enclosing_fn, name)) is not None:
            ok = is_non_none_mapping_annotation(
                ann, facts=facts, enclosing_shadowed=enclosing_shadowed, type_param_scopes=type_param_scopes
            )
            key_type = (
                _extract_mapping_key_type(
                    ann, facts=facts, enclosing_shadowed=enclosing_shadowed, type_param_scopes=type_param_scopes
                )
                if ok
                else None
            )
            return MappingFixability(ok, ok and _is_unaliased_local_dict_init(enclosing_fn, name), key_type)
        if name in _all_bound_names_in_function(enclosing_fn):
            if (
                not _is_param_or_reassigned(enclosing_fn, name)
                and (rhs := _find_preceding_local_assign_rhs(if_node, enclosing_fn, name, context)) is not None
            ):
                return _classify_local_rhs(
                    rhs,
                    name,
                    enclosing_fn=enclosing_fn,
                    enclosing_shadowed=enclosing_shadowed | enclosing_tp_names,
                    facts=facts,
                )
            return _NOT_FIXABLE
    if name in enclosing_shadowed or name in enclosing_tp_names:
        return _NOT_FIXABLE
    if (mod_ann := facts.annotations.get(name)) is not None:
        ok = is_non_none_mapping_annotation(mod_ann, facts=facts, enclosing_shadowed=frozenset(), type_param_scopes=())
        key_type = (
            _extract_mapping_key_type(mod_ann, facts=facts, enclosing_shadowed=frozenset(), type_param_scopes=())
            if ok
            else None
        )
        return MappingFixability(
            ok, unaliased_or_immutable=ok and name in facts.unaliased_private_exact_key_literals, key_type=key_type
        )
    if (priv_key_type := facts.unaliased_private_literals.get(name)) is not None:
        return MappingFixability(
            provable=True,
            unaliased_or_immutable=name in facts.unaliased_private_exact_key_literals,
            key_type=priv_key_type,
        )
    return _NOT_FIXABLE


def _classify_local_rhs(
    rhs: ast.expr,
    name: str,
    *,
    enclosing_fn: ast.FunctionDef | ast.AsyncFunctionDef,
    enclosing_shadowed: frozenset[str],
    facts: ModuleFixFacts,
) -> MappingFixability:
    match rhs:
        case ast.Dict() if _is_non_none_dict_literal(rhs):
            unaliased = _is_unaliased_in_scope(enclosing_fn, name, mode=_AliasScopeMode.LOCAL)
            key_type = _dict_literal_key_type(rhs, enclosing_shadowed=enclosing_shadowed) if unaliased else None
            return MappingFixability(unaliased, unaliased and _has_exact_constant_dict_keys(rhs), key_type)
        case ast.Call(func=ast.Name(id=fn_name)) if (
            fn_name not in enclosing_shadowed and (ret_info := facts.function_returns.get(fn_name)) is not None
        ):
            tp_scopes = (ret_info.type_params,) if ret_info.type_params else ()
            ok = is_non_none_mapping_annotation(
                ret_info.annotation,
                facts=facts,
                enclosing_shadowed=frozenset(),
                type_param_scopes=tp_scopes,
            )
            key_type = (
                _extract_mapping_key_type(
                    ret_info.annotation,
                    facts=facts,
                    enclosing_shadowed=frozenset(),
                    type_param_scopes=tp_scopes,
                    reject_typevars=True,
                )
                if ok
                else None
            )
            return MappingFixability(ok, unaliased_or_immutable=False, key_type=key_type)
        case _:
            return _NOT_FIXABLE


def _resolve_attr_mapping(
    if_node: ast.If,
    obj_name: str,
    attr: str,
    *,
    context: PythonFileContext,
    enclosing_fn: ast.FunctionDef | ast.AsyncFunctionDef | None,
    enclosing_cls: ast.ClassDef | None,
    enclosing_shadowed: frozenset[str],
    enclosing_tp_names: frozenset[str],
    facts: ModuleFixFacts,
) -> MappingFixability:
    all_shadowed = enclosing_shadowed | enclosing_tp_names
    if obj_name == "self" and enclosing_cls is not None and enclosing_fn is not None:
        if (
            not _is_direct_instance_method(enclosing_fn, enclosing_cls, context, facts)
            or not _is_safe_field_owner_class(enclosing_cls, attr, facts=facts, context=context)
            or (info := _class_attr_info(enclosing_cls, attr, context=context, facts=facts)) is None
        ):
            return _NOT_FIXABLE
        ok = is_non_none_mapping_annotation(
            info.annotation,
            facts=facts,
            enclosing_shadowed=info.shadowed,
            type_param_scopes=info.type_param_scopes,
        )
        key_type = (
            _extract_mapping_key_type(
                info.annotation,
                facts=facts,
                enclosing_shadowed=info.shadowed,
                type_param_scopes=info.type_param_scopes,
            )
            if ok
            else None
        )
        return MappingFixability(ok, unaliased_or_immutable=False, key_type=key_type)
    if enclosing_fn is None:
        return _NOT_FIXABLE
    cls_name = _resolve_local_class_name(
        if_node,
        enclosing_fn,
        obj_name,
        enclosing_shadowed=all_shadowed,
        context=context,
        facts=facts,
    )
    if (
        cls_name is None
        or cls_name in all_shadowed
        or (cls := facts.classes.get(cls_name)) is None
        or not _is_safe_field_owner_class(cls, attr, facts=facts, context=context)
        or (ann := _safe_class_field_annotation(cls, attr)) is None
    ):
        return _NOT_FIXABLE
    cls_shadowed = frozenset(_bound_names_in_nodes(_walk_class_body(cls)))
    cls_tp_scopes = (tuple(cls.type_params),) if cls.type_params else ()
    ok = is_non_none_mapping_annotation(
        ann, facts=facts, enclosing_shadowed=cls_shadowed, type_param_scopes=cls_tp_scopes
    )
    key_type = (
        _extract_mapping_key_type(
            ann, facts=facts, enclosing_shadowed=cls_shadowed, type_param_scopes=cls_tp_scopes, reject_typevars=True
        )
        if ok
        else None
    )
    return MappingFixability(ok, unaliased_or_immutable=False, key_type=key_type)


def _is_direct_instance_method(
    enclosing_fn: ast.FunctionDef | ast.AsyncFunctionDef,
    enclosing_cls: ast.ClassDef,
    context: PythonFileContext,
    facts: ModuleFixFacts,
) -> bool:
    if context.parents.get(enclosing_fn) is not enclosing_cls:
        return False
    pos_args = (*enclosing_fn.args.posonlyargs, *enclosing_fn.args.args)
    if (
        not pos_args
        or pos_args[0].arg != "self"
        or pos_args[0].annotation is not None
        or _body_rebinds_any(enclosing_fn.body, {"self"})
    ):
        return False
    method_enclosing = _enclosing_bound_names(enclosing_fn, context)
    return all(
        _resolve_typing_symbol(dec, facts.direct_imports, facts.module_imports, method_enclosing) == "override"
        for dec in enclosing_fn.decorator_list
    )


def _resolve_local_class_name(
    if_node: ast.If,
    enclosing_fn: ast.FunctionDef | ast.AsyncFunctionDef,
    obj_name: str,
    *,
    enclosing_shadowed: frozenset[str],
    context: PythonFileContext,
    facts: ModuleFixFacts,
) -> str | None:
    if (ann := _find_local_or_param_annotation(if_node, enclosing_fn, obj_name)) is not None:
        inner = _unwrap_mapping_wrappers(ann, facts, enclosing_shadowed)
        return inner.id if isinstance(inner, ast.Name) else None
    if _is_param_or_reassigned(enclosing_fn, obj_name):
        return None
    rhs = _find_preceding_local_assign_rhs(if_node, enclosing_fn, obj_name, context)
    if (
        isinstance(rhs, ast.Call)
        and isinstance(rhs.func, ast.Name)
        and rhs.func.id not in enclosing_shadowed
        and (ret_info := facts.function_returns.get(rhs.func.id)) is not None
    ):
        callee_tp_names = _all_type_param_names((ret_info.type_params,))
        inner = _unwrap_mapping_wrappers(ret_info.annotation, facts, callee_tp_names)
        return inner.id if isinstance(inner, ast.Name) and inner.id not in callee_tp_names else None
    return None


def _is_safe_field_owner_class(
    cls: ast.ClassDef, attr: str, *, facts: ModuleFixFacts, context: PythonFileContext
) -> bool:
    cls_enclosing = _enclosing_bound_names(cls, context)
    if not all(
        _resolve_typing_symbol(dec, facts.direct_imports, facts.module_imports, cls_enclosing) == "final"
        for dec in cls.decorator_list
    ):
        return False
    is_final = bool(cls.decorator_list)
    is_closed = cls.name.startswith("_") or is_final
    if (
        not is_closed
        or not _has_only_safe_bases(cls, facts, enclosing_shadowed=cls_enclosing)
        or _class_has_descriptor_or_getattr(cls, attr)
    ):
        return False
    tree = context.tree
    if tree is None or any(
        isinstance(other, ast.ClassDef)
        and other is not cls
        and any(
            terminal_name(base.value if isinstance(base, ast.Subscript) else base) == cls.name for base in other.bases
        )
        for other in walk_ast(tree)
    ):
        return False
    return is_final or _class_has_no_alias_loads(cls, context)


def _class_has_no_alias_loads(cls: ast.ClassDef, context: PythonFileContext) -> bool:
    tree = context.tree
    if tree is None or context.parents.get(cls) is not tree:
        return False
    for node in walk_ast(tree):
        match node:
            case ast.Name(id=ref, ctx=ast.Load()) | ast.Attribute(attr=ref, ctx=ast.Load()) if ref == cls.name:
                parent = context.parents.get(node)
                is_direct_call = isinstance(parent, ast.Call) and parent.func is node
                if not is_direct_call and not _is_in_annotation_position(node, context.parents):
                    return False
            case _:
                pass
    return True


def _is_in_annotation_position(node: ast.AST, parents: Mapping[ast.AST, ast.AST]) -> bool:
    child: ast.AST = node
    parent = parents.get(child)
    while parent is not None:
        match parent:
            case ast.arg(annotation=ann) if ann is child:
                return True
            case ast.FunctionDef(returns=ret) | ast.AsyncFunctionDef(returns=ret) if ret is child:
                return True
            case ast.AnnAssign(annotation=ann) if ann is child:
                return True
            case ast.TypeAlias(value=val) if val is child:
                return True
            case ast.Subscript() | ast.BinOp(op=ast.BitOr()) | ast.Tuple() | ast.List():
                child = parent
                parent = parents.get(parent)
            case _:
                return False
    return False


def _has_only_safe_bases(cls: ast.ClassDef, facts: ModuleFixFacts, *, enclosing_shadowed: frozenset[str]) -> bool:
    if cls.keywords:
        return False
    for base in cls.bases:
        target = base.value if isinstance(base, ast.Subscript) else base
        sym = _resolve_typing_symbol(target, facts.direct_imports, facts.module_imports, enclosing_shadowed)
        is_builtin_obj = (
            isinstance(target, ast.Name)
            and target.id == "object"
            and target.id not in facts.module_bound_names
            and target.id not in enclosing_shadowed
        )
        if sym not in {"NamedTuple", "Generic"} and not is_builtin_obj:
            return False
    return True


def _class_has_descriptor_or_getattr(cls: ast.ClassDef, attr: str) -> bool:
    watched = {attr, "__getattr__", "__getattribute__"}
    allowed_ann_targets = {
        stmt.target
        for stmt in cls.body
        if isinstance(stmt, ast.AnnAssign)
        and isinstance(stmt.target, ast.Name)
        and stmt.target.id == attr
        and stmt.value is None
    }
    nodes = [node for node in _walk_class_body(cls) if node not in allowed_ann_targets]
    return not _bound_names_in_nodes(nodes).isdisjoint(watched)


def _safe_class_field_annotation(cls: ast.ClassDef, attr: str) -> ast.expr | None:
    matches = [
        stmt.annotation
        for stmt in cls.body
        if isinstance(stmt, ast.AnnAssign)
        and isinstance(stmt.target, ast.Name)
        and stmt.target.id == attr
        and stmt.value is None
    ]
    return matches[0] if len(matches) == 1 else None


def _class_attr_info(
    cls: ast.ClassDef, attr: str, *, context: PythonFileContext, facts: ModuleFixFacts
) -> _ClassAttrInfo | None:
    if _class_has_descriptor_or_getattr(cls, attr):
        return None
    cls_shadowed = frozenset(_bound_names_in_nodes(_walk_class_body(cls)) | _enclosing_bound_names(cls, context))
    if (body_ann := _safe_class_field_annotation(cls, attr)) is not None:
        return _ClassAttrInfo(
            annotation=body_ann,
            shadowed=cls_shadowed,
            type_param_scopes=_type_param_scopes_from(cls, context),
        )
    return _init_attr_info(cls, attr, cls_shadowed=cls_shadowed, context=context, facts=facts)


def _init_attr_info(
    cls: ast.ClassDef, attr: str, *, cls_shadowed: frozenset[str], context: PythonFileContext, facts: ModuleFixFacts
) -> _ClassAttrInfo | None:
    inits = [stmt for stmt in cls.body if isinstance(stmt, ast.FunctionDef) and stmt.name == "__init__"]
    if len(inits) != 1:
        return None
    init_fn = inits[0]
    if not _is_direct_instance_method(init_fn, cls, context, facts):
        return None
    direct_anns = [
        stmt.annotation for stmt in init_fn.body if isinstance(stmt, ast.AnnAssign) and _is_self_attr(stmt.target, attr)
    ]
    if len(direct_anns) != 1:
        return None
    all_writes = [
        node
        for node in _walk_function_body(init_fn)
        if _is_self_attr(node, attr) and isinstance(node, ast.Attribute) and isinstance(node.ctx, (ast.Store, ast.Del))
    ]
    if len(all_writes) != 1:
        return None
    return _ClassAttrInfo(
        annotation=direct_anns[0],
        shadowed=cls_shadowed | _all_bound_names_in_function(init_fn),
        type_param_scopes=_type_param_scopes_from(init_fn, context),
    )


def _is_self_attr(node: ast.AST, attr: str) -> bool:
    return (
        isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Name)
        and node.value.id == "self"
        and node.attr == attr
    )


def _find_local_or_param_annotation(
    if_node: ast.If, fn: ast.FunctionDef | ast.AsyncFunctionDef, name: str
) -> ast.expr | None:
    for arg in (*fn.args.posonlyargs, *fn.args.args, *fn.args.kwonlyargs):
        if arg.arg == name and arg.annotation is not None:
            return arg.annotation
    ann_assigns = [
        node
        for node in _walk_function_body(fn)
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id == name
    ]
    if len(ann_assigns) != 1 or ann_assigns[0].lineno >= if_node.lineno or _is_param_or_reassigned(fn, name):
        return None
    return ann_assigns[0].annotation


def _find_preceding_local_assign_rhs(
    if_node: ast.If,
    fn: ast.FunctionDef | ast.AsyncFunctionDef,
    name: str,
    context: PythonFileContext,
) -> ast.expr | None:
    assigns = [
        node
        for node in _walk_function_body(fn)
        if isinstance(node, ast.Assign)
        and len(node.targets) == 1
        and isinstance(node.targets[0], ast.Name)
        and node.targets[0].id == name
    ]
    if len(assigns) != 1:
        return None
    stmt = assigns[0]
    return stmt.value if _precedes_in_enclosing_blocks(stmt, if_node, fn, context) else None


def _precedes_in_enclosing_blocks(
    candidate: ast.stmt,
    target: ast.stmt,
    fn: ast.FunctionDef | ast.AsyncFunctionDef,
    context: PythonFileContext,
) -> bool:
    child: ast.AST = target
    parent: ast.AST | None = context.parents.get(child)
    while parent is not None:
        if isinstance(child, ast.stmt):
            for block_list in _stmt_lists_of(parent):
                if child in block_list:
                    if candidate in block_list[: block_list.index(child)]:
                        return True
                    break
        if parent is fn:
            break
        child = parent
        parent = context.parents.get(parent)
    return False


def _stmt_lists_of(node: ast.AST) -> list[list[ast.stmt]]:
    match node:
        case ast.FunctionDef(body=body) | ast.AsyncFunctionDef(body=body) | ast.ClassDef(body=body):
            return [body]
        case ast.With(body=body) | ast.AsyncWith(body=body):
            return [body]
        case (
            ast.For(body=body, orelse=orelse)
            | ast.AsyncFor(body=body, orelse=orelse)
            | ast.While(body=body, orelse=orelse)
            | ast.If(body=body, orelse=orelse)
        ):
            return [body, orelse]
        case (
            ast.Try(body=body, handlers=handlers, orelse=orelse, finalbody=finalbody)
            | ast.TryStar(body=body, handlers=handlers, orelse=orelse, finalbody=finalbody)
        ):
            return [body, *(handler.body for handler in handlers), orelse, finalbody]
        case ast.Match(cases=cases):
            return [case.body for case in cases]
        case _:
            return []


def _walk_function_body(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> list[ast.AST]:
    found: list[ast.AST] = []
    stack: list[ast.AST] = list(fn.body)
    while stack:
        current = stack.pop()
        found.append(current)
        if isinstance(current, _SCOPES):
            stack.extend(eager_scope_header_nodes(current))
        else:
            stack.extend(child_nodes(current))
    return found


def _param_names(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> set[str]:
    names = {arg.arg for arg in (*fn.args.posonlyargs, *fn.args.args, *fn.args.kwonlyargs)}
    if fn.args.vararg is not None:
        names.add(fn.args.vararg.arg)
    if fn.args.kwarg is not None:
        names.add(fn.args.kwarg.arg)
    return names


def _all_bound_names_in_function(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> set[str]:
    return _param_names(fn) | _bound_names_in_nodes(_walk_function_body(fn))


def _bound_names_in_nodes(nodes: Sequence[ast.AST]) -> set[str]:
    bound: set[str] = set()
    for node in nodes:
        match node:
            case ast.Name(id=name, ctx=ast.Store() | ast.Del()):
                bound.add(name)
            case ast.TypeAlias(name=ast.Name(id=name)):
                bound.add(name)
            case ast.ExceptHandler(name=name) | ast.MatchAs(name=name) | ast.MatchStar(name=name) if name is not None:
                bound.add(name)
            case ast.MatchMapping(rest=name) if name is not None:
                bound.add(name)
            case ast.FunctionDef(name=name) | ast.AsyncFunctionDef(name=name) | ast.ClassDef(name=name):
                bound.add(name)
            case ast.alias(name=raw, asname=asname):
                bound.add(asname or raw.split(".")[0])
            case _:
                pass
    return bound


def _is_param_or_reassigned(fn: ast.FunctionDef | ast.AsyncFunctionDef, name: str) -> bool:
    if name in _param_names(fn) or any(_is_global_or_nonlocal(node, name) for node in walk_ast(fn)):
        return True
    seen = False
    for node in _walk_function_body(fn):
        if _node_binds_local_name(node, name):
            if seen:
                return True
            seen = True
    return not seen


def _is_global_or_nonlocal(node: ast.AST, name: str) -> bool:
    return isinstance(node, (ast.Global, ast.Nonlocal)) and name in node.names


def _node_binds_local_name(node: ast.AST, name: str) -> bool:
    match node:
        case ast.Name(id=node_id, ctx=ast.Store() | ast.Del()):
            return node_id == name
        case ast.TypeAlias(name=ast.Name(id=bound)):
            return bound == name
        case ast.ExceptHandler(name=bound) | ast.MatchAs(name=bound) | ast.MatchStar(name=bound):
            return bound == name
        case ast.MatchMapping(rest=bound):
            return bound == name
        case ast.FunctionDef(name=bound) | ast.AsyncFunctionDef(name=bound) | ast.ClassDef(name=bound):
            return bound == name
        case ast.alias(name=raw, asname=asname):
            return (asname or raw.split(".")[0]) == name
        case _:
            return False


def _is_non_none_dict_literal(node: ast.Dict) -> bool:
    if not node.keys:
        return False
    return all(
        key is not None and _is_non_none_constant_expr(val) for key, val in zip(node.keys, node.values, strict=True)
    )


def _is_non_none_constant_expr(node: ast.expr) -> bool:
    match node:
        case ast.Constant(value=val):
            return val is not None
        case ast.Tuple(elts=elts) | ast.List(elts=elts) | ast.Set(elts=elts):
            return all(_is_non_none_constant_expr(elt) for elt in elts)
        case ast.Dict(keys=keys, values=values):
            return all(k is not None and _is_non_none_constant_expr(v) for k, v in zip(keys, values, strict=True))
        case _:
            return False


def _has_exact_constant_dict_keys(node: ast.Dict) -> bool:
    return bool(node.keys) and all(
        isinstance(k, ast.Constant) and type(k.value) in _EXACT_CONSTANT_KEY_TYPES for k in node.keys
    )


def _is_unaliased_local_dict_init(fn: ast.FunctionDef | ast.AsyncFunctionDef, name: str) -> bool:
    if _is_param_or_reassigned(fn, name):
        return False
    ann_assigns = [
        node
        for node in _walk_function_body(fn)
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id == name
    ]
    if (
        len(ann_assigns) != 1
        or not isinstance(ann_assigns[0].value, ast.Dict)
        or not _has_exact_constant_dict_keys(ann_assigns[0].value)
    ):
        return False
    return _is_unaliased_in_scope(fn, name, mode=_AliasScopeMode.LOCAL)


def _is_unaliased_in_scope(scope: ast.AST, name: str, *, mode: _AliasScopeMode) -> bool:
    allow_top_def = mode is _AliasScopeMode.MODULE
    parents: dict[ast.AST, ast.AST] = {}
    for parent in walk_ast(scope):
        for child in child_nodes(parent):
            parents[child] = parent
    stores = 0
    for node in walk_ast(scope):
        if _is_non_name_binding(node, name):
            return False
        if not isinstance(node, ast.Name) or node.id != name:
            continue
        match node.ctx:
            case ast.Store():
                stores += 1
                if stores > 1 or (not allow_top_def and _is_inside_nested_scope(node, parents, scope)):
                    return False
            case ast.Del():
                return False
            case ast.Load() if not _is_safe_unaliased_load(node, parents, scope, mode=mode):
                return False
            case _:
                pass
    return stores == 1


def _is_non_name_binding(node: ast.AST, name: str) -> bool:
    match node:
        case ast.Global(names=names) | ast.Nonlocal(names=names):
            return name in names
        case ast.arg(arg=bound) | ast.ExceptHandler(name=bound) | ast.MatchAs(name=bound) | ast.MatchStar(name=bound):
            return bound == name
        case ast.MatchMapping(rest=bound):
            return bound == name
        case ast.FunctionDef(name=bound) | ast.AsyncFunctionDef(name=bound) | ast.ClassDef(name=bound):
            return bound == name
        case ast.alias(name=raw, asname=asname):
            return (asname or raw.split(".")[0]) == name
        case _:
            return False


def _is_safe_unaliased_load(
    node: ast.Name, parents: Mapping[ast.AST, ast.AST], scope: ast.AST, *, mode: _AliasScopeMode
) -> bool:
    allow_top_def = mode is _AliasScopeMode.MODULE
    if not allow_top_def and _is_inside_nested_scope(node, parents, scope):
        return False
    parent = parents.get(node)
    match parent:
        case ast.Subscript(value=val, ctx=ast.Load()) if val is node:
            return True
        case ast.Compare(ops=[ast.In() | ast.NotIn()], comparators=[comp]) if comp is node:
            return True
        case ast.Attribute(value=val, attr=attr) if val is node and attr in {"get", "keys", "values", "items"}:
            grand = parents.get(parent)
            return isinstance(grand, ast.Call) and grand.func is parent
        case ast.Return(value=val) if val is node and not allow_top_def:
            return True
        case _:
            return False


def _is_inside_nested_scope(node: ast.AST, parents: Mapping[ast.AST, ast.AST], scope: ast.AST) -> bool:
    current = parents.get(node)
    while current is not None and current is not scope:
        if isinstance(current, _SCOPES):
            return True
        current = parents.get(current)
    return False


def build_safe_fix(
    if_node: ast.If,
    *,
    key_expr: ast.expr,
    key_text: str,
    map_text: str,
    uses: Sequence[ast.Subscript],
    context: PythonFileContext,
    enclosing_fn: ast.FunctionDef | ast.AsyncFunctionDef | None,
    facts: ModuleFixFacts,
    source_hash: str,
    is_unaliased_or_immutable: bool,
    map_key_type: KeyType | None,
    reserved_names: set[str],
) -> Fix | None:
    if (
        enclosing_fn is None
        or map_key_type is None
        or not _direct_scope_is_function(if_node, context)
        or not _is_key_safe_for_get(
            if_node, key_expr, map_key_type=map_key_type, enclosing_fn=enclosing_fn, context=context, facts=facts
        )
    ):
        return None
    test_end_lineno = if_node.test.end_lineno
    if test_end_lineno is None or if_node.test.lineno != test_end_lineno or if_node.test.end_col_offset is None:
        return None
    header_line = context.source_lines[if_node.lineno - 1]
    stripped_header = header_line.strip()
    if (
        not stripped_header.startswith(("if ", "elif "))
        or not stripped_header.endswith(":")
        or "#" in header_line
        or (if_node.body and if_node.body[0].lineno == if_node.lineno)
    ):
        return None
    protected = _expr_names(key_expr, if_node.test)
    if _body_rebinds_any(if_node.body, protected) or any(
        _in_debug_fstring_or_tstring(use, if_node, context) for use in uses
    ):
        return None
    keyword_len = 5 if stripped_header.startswith("elif ") else 3
    indent = len(header_line) - len(header_line.lstrip())
    both_immutable = is_unaliased_or_immutable and _key_is_local_immutable_name(
        if_node, key_expr, enclosing_fn=enclosing_fn, context=context, facts=facts
    )
    if (leading := _leading_assign_stmt(if_node, uses, context)) is not None:
        return _build_leading_assign_fix(
            if_node,
            leading_stmt=leading,
            uses=uses,
            key_text=key_text,
            map_text=map_text,
            indent=indent,
            keyword_len=keyword_len,
            test_end_lineno=test_end_lineno,
            test_end_col=if_node.test.end_col_offset,
            context=context,
            enclosing_fn=enclosing_fn,
            source_hash=source_hash,
            both_immutable=both_immutable,
            protected_names=protected,
            reserved_names=reserved_names,
        )
    return _build_general_read_fix(
        if_node,
        uses=uses,
        key_text=key_text,
        map_text=map_text,
        indent=indent,
        keyword_len=keyword_len,
        test_end_lineno=test_end_lineno,
        test_end_col=if_node.test.end_col_offset,
        context=context,
        enclosing_fn=enclosing_fn,
        source_hash=source_hash,
        both_immutable=both_immutable,
        reserved_names=reserved_names,
    )


def _is_key_safe_for_get(
    if_node: ast.If,
    key_expr: ast.expr,
    *,
    map_key_type: KeyType,
    enclosing_fn: ast.FunctionDef | ast.AsyncFunctionDef,
    context: PythonFileContext,
    facts: ModuleFixFacts,
) -> bool:
    key_type = _resolve_key_expr_type(if_node, key_expr, enclosing_fn=enclosing_fn, context=context, facts=facts)
    return key_type is not None and key_type == map_key_type


def _resolve_key_expr_type(
    if_node: ast.If,
    key_expr: ast.expr,
    *,
    enclosing_fn: ast.FunctionDef | ast.AsyncFunctionDef,
    context: PythonFileContext,
    facts: ModuleFixFacts,
) -> KeyType | None:
    match key_expr:
        case ast.Constant(value=val):
            return KeyType("builtin", type(val).__name__) if type(val) in _EXACT_CONSTANT_KEY_TYPES else None
        case ast.Name(id=name):
            return _resolve_name_key_type(if_node, name, enclosing_fn=enclosing_fn, context=context, facts=facts)
        case ast.Attribute(value=ast.Name(id=obj_name), attr=attr):
            return _resolve_attr_key_type(
                if_node, obj_name, attr, enclosing_fn=enclosing_fn, context=context, facts=facts
            )
        case _:
            return None


def _resolve_name_key_type(
    if_node: ast.If,
    name: str,
    *,
    enclosing_fn: ast.FunctionDef | ast.AsyncFunctionDef,
    context: PythonFileContext,
    facts: ModuleFixFacts,
) -> KeyType | None:
    if (binding := _find_key_binding_annotation(enclosing_fn, name, context=context, facts=facts)) is not None:
        return _resolve_key_type_from_annotation(
            binding.annotation,
            if_node=if_node,
            name=name,
            enclosing_fn=enclosing_fn,
            allow_narrowing=binding.owner_fn is enclosing_fn,
            context=context,
            facts=facts,
            enclosing_shadowed=binding.shadowed,
            type_param_scopes=binding.type_param_scopes,
            reject_typevars=False,
        )
    if name not in _all_bound_names_in_function(enclosing_fn):
        return None
    return _resolve_inferred_local_key_type(if_node, name, enclosing_fn=enclosing_fn, context=context, facts=facts)


def _find_key_binding_annotation(
    enclosing_fn: ast.FunctionDef | ast.AsyncFunctionDef,
    name: str,
    *,
    context: PythonFileContext,
    facts: ModuleFixFacts,
) -> _KeyBinding | None:
    current: ast.AST | None = enclosing_fn
    while current is not None:
        if isinstance(current, (ast.FunctionDef, ast.AsyncFunctionDef)) and name in _all_bound_names_in_function(
            current
        ):
            if (ann := _direct_fn_annotation(current, name)) is None:
                return None
            return _KeyBinding(
                annotation=ann,
                owner_fn=current,
                shadowed=_enclosing_bound_names(current, context),
                type_param_scopes=_type_param_scopes_from(current, context),
            )
        current = context.parents.get(current)
    if (mod_ann := facts.annotations.get(name)) is not None:
        return _KeyBinding(annotation=mod_ann, owner_fn=None, shadowed=frozenset(), type_param_scopes=())
    return None


def _direct_fn_annotation(fn: ast.FunctionDef | ast.AsyncFunctionDef, name: str) -> ast.expr | None:
    for arg in (*fn.args.posonlyargs, *fn.args.args, *fn.args.kwonlyargs):
        if arg.arg == name:
            return arg.annotation
    anns = [
        node.annotation
        for node in _walk_function_body(fn)
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id == name
    ]
    return anns[0] if len(anns) == 1 else None


def _resolve_inferred_local_key_type(
    if_node: ast.If,
    name: str,
    *,
    enclosing_fn: ast.FunctionDef | ast.AsyncFunctionDef,
    context: PythonFileContext,
    facts: ModuleFixFacts,
) -> KeyType | None:
    if not _is_param_or_reassigned(enclosing_fn, name):
        rhs = _find_preceding_local_assign_rhs(if_node, enclosing_fn, name, context)
        if (
            rhs is not None
            and (
                rhs_type := _resolve_key_rhs_type(
                    rhs, if_node=if_node, name=name, enclosing_fn=enclosing_fn, context=context, facts=facts
                )
            )
            is not None
        ):
            return rhs_type
    return _resolve_for_loop_key_type(if_node, name, enclosing_fn=enclosing_fn, context=context, facts=facts)


def _resolve_key_rhs_type(
    rhs: ast.expr,
    *,
    if_node: ast.If,
    name: str,
    enclosing_fn: ast.FunctionDef | ast.AsyncFunctionDef,
    context: PythonFileContext,
    facts: ModuleFixFacts,
) -> KeyType | None:
    enclosing_shadowed = _enclosing_bound_names(if_node, context) | _all_type_param_names(
        _enclosing_type_param_scopes(if_node, context)
    )
    match rhs:
        case ast.Constant(value=val):
            return KeyType("builtin", type(val).__name__) if type(val) in _EXACT_CONSTANT_KEY_TYPES else None
        case ast.Subscript(value=ast.Name()):
            return _resolve_subscript_key_type(if_node, rhs, enclosing_fn=enclosing_fn, context=context, facts=facts)
        case ast.Call(func=ast.Attribute(value=ast.Name(id=recv), attr=method)) if method in _STR_PURE_METHODS:
            if _body_rebinds_any(enclosing_fn.body, {recv}):
                return None
            recv_type = _resolve_name_key_type(if_node, recv, enclosing_fn=enclosing_fn, context=context, facts=facts)
            return KeyType("builtin", "str") if recv_type == KeyType("builtin", "str") else None
        case ast.Call(func=ast.Name(id=fn_name)) if (
            fn_name not in enclosing_shadowed and (ret_info := facts.function_returns.get(fn_name)) is not None
        ):
            tp_scopes = (ret_info.type_params,) if ret_info.type_params else ()
            return _resolve_key_type_from_annotation(
                ret_info.annotation,
                if_node=if_node,
                name=name,
                enclosing_fn=enclosing_fn,
                allow_narrowing=True,
                context=context,
                facts=facts,
                enclosing_shadowed=frozenset(),
                type_param_scopes=tp_scopes,
                reject_typevars=True,
            )
        case _:
            return None


def _resolve_for_loop_key_type(
    if_node: ast.If,
    name: str,
    *,
    enclosing_fn: ast.FunctionDef | ast.AsyncFunctionDef,
    context: PythonFileContext,
    facts: ModuleFixFacts,
) -> KeyType | None:
    enclosing_shadowed = _enclosing_bound_names(if_node, context) | _all_type_param_names(
        _enclosing_type_param_scopes(if_node, context)
    )
    child: ast.AST = if_node
    current = context.parents.get(child)
    while current is not None and current is not enclosing_fn:
        if (
            isinstance(current, ast.For)
            and child in current.body
            and (
                found := _for_target_key_type(
                    current,
                    name,
                    if_node=if_node,
                    enclosing_fn=enclosing_fn,
                    enclosing_shadowed=enclosing_shadowed,
                    context=context,
                    facts=facts,
                )
            )
            is not None
        ):
            return found
        child = current
        current = context.parents.get(current)
    return None


def _for_target_key_type(
    loop: ast.For,
    name: str,
    *,
    if_node: ast.If,
    enclosing_fn: ast.FunctionDef | ast.AsyncFunctionDef,
    enclosing_shadowed: frozenset[str],
    context: PythonFileContext,
    facts: ModuleFixFacts,
) -> KeyType | None:
    if isinstance(loop.target, ast.Name) and loop.target.id == name:
        if _body_rebinds_any(loop.body, {name}):
            return None
        match loop.iter:
            case ast.Name(id=iter_name):
                if (
                    iter_name not in enclosing_shadowed
                    and iter_name not in _all_bound_names_in_function(enclosing_fn)
                    and iter_name not in facts.annotations
                    and (const_type := facts.constant_iterable_types.get(iter_name)) is not None
                ):
                    return const_type
                return _resolve_iterable_element_key_type(
                    if_node, iter_name, enclosing_fn=enclosing_fn, context=context, facts=facts
                )
            case ast.Call(func=ast.Attribute(value=ast.Name(id=map_name), attr="keys"), args=[], keywords=[]):
                return _resolve_mapping_slot_key_type(
                    if_node, map_name, slot=0, enclosing_fn=enclosing_fn, context=context, facts=facts
                )
            case _:
                return None
    if (items_target := _for_items_target(loop)) is not None and not _body_rebinds_any(loop.body, {name}):
        if items_target.second_name == name:
            return _resolve_mapping_slot_key_type(
                if_node, items_target.map_name, slot=1, enclosing_fn=enclosing_fn, context=context, facts=facts
            )
        if items_target.first_name == name:
            return _resolve_mapping_slot_key_type(
                if_node, items_target.map_name, slot=0, enclosing_fn=enclosing_fn, context=context, facts=facts
            )
    return None


def _for_items_target(loop: ast.For) -> _ForItemsTarget | None:
    match loop:
        case ast.For(
            target=ast.Tuple(elts=[ast.Name(id=first), ast.Name(id=second)]),
            iter=ast.Call(
                func=ast.Attribute(value=ast.Name(id=map_name), attr="items"),
                args=[],
                keywords=[],
            ),
        ):
            return _ForItemsTarget(first_name=first, second_name=second, map_name=map_name)
        case _:
            return None


def _resolve_attr_key_type(
    if_node: ast.If,
    obj_name: str,
    attr: str,
    *,
    enclosing_fn: ast.FunctionDef | ast.AsyncFunctionDef,
    context: PythonFileContext,
    facts: ModuleFixFacts,
) -> KeyType | None:
    enclosing_shadowed = _enclosing_bound_names(if_node, context) | _all_type_param_names(
        _enclosing_type_param_scopes(if_node, context)
    )
    cls_name = _resolve_local_class_name(
        if_node, enclosing_fn, obj_name, enclosing_shadowed=enclosing_shadowed, context=context, facts=facts
    )
    if (
        cls_name is None
        or cls_name in enclosing_shadowed
        or (cls := facts.classes.get(cls_name)) is None
        or not _is_safe_field_owner_class(cls, attr, facts=facts, context=context)
    ):
        return None
    anns = [
        stmt.annotation
        for stmt in cls.body
        if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name) and stmt.target.id == attr
    ]
    if len(anns) != 1:
        return None
    cls_shadowed = frozenset(_bound_names_in_nodes(_walk_class_body(cls)) | _enclosing_bound_names(cls, context))
    return _resolve_key_type_from_annotation(
        anns[0],
        if_node=if_node,
        name="",
        enclosing_fn=enclosing_fn,
        allow_narrowing=False,
        context=context,
        facts=facts,
        enclosing_shadowed=cls_shadowed,
        type_param_scopes=_type_param_scopes_from(cls, context),
        reject_typevars=True,
    )


def _resolve_subscript_key_type(
    if_node: ast.If,
    sub_expr: ast.Subscript,
    *,
    enclosing_fn: ast.FunctionDef | ast.AsyncFunctionDef,
    context: PythonFileContext,
    facts: ModuleFixFacts,
) -> KeyType | None:
    if not isinstance(sub_expr.value, ast.Name):
        return None
    binding = _find_key_binding_annotation(enclosing_fn, sub_expr.value.id, context=context, facts=facts)
    if binding is None:
        return None
    unwrapped = _unwrap_mapping_wrappers(binding.annotation, facts, binding.shadowed)
    if not isinstance(unwrapped, ast.Subscript):
        return None
    if _is_mapping_container(unwrapped.value, facts, binding.shadowed):
        if not isinstance(unwrapped.slice, ast.Tuple) or len(unwrapped.slice.elts) != _PAIR_LEN:
            return None
        elem = unwrapped.slice.elts[1]
    else:
        idx_type = _resolve_key_expr_type(
            if_node, sub_expr.slice, enclosing_fn=enclosing_fn, context=context, facts=facts
        )
        if idx_type != KeyType("builtin", "int"):
            return None
        elem = _extract_sequence_elem_annotation(
            unwrapped, facts=facts, enclosing_shadowed=binding.shadowed, containers=_SUBSCRIPT_SEQUENCE_CONTAINERS
        )
    if elem is None:
        return None
    return _resolve_key_type_from_annotation(
        elem,
        if_node=if_node,
        name="",
        enclosing_fn=enclosing_fn,
        allow_narrowing=False,
        context=context,
        facts=facts,
        enclosing_shadowed=binding.shadowed,
        type_param_scopes=binding.type_param_scopes,
        reject_typevars=False,
    )


def _resolve_iterable_element_key_type(
    if_node: ast.If,
    seq_name: str,
    *,
    enclosing_fn: ast.FunctionDef | ast.AsyncFunctionDef,
    context: PythonFileContext,
    facts: ModuleFixFacts,
) -> KeyType | None:
    binding = _find_key_binding_annotation(enclosing_fn, seq_name, context=context, facts=facts)
    if binding is None:
        return None
    unwrapped = _unwrap_mapping_wrappers(binding.annotation, facts, binding.shadowed)
    if not isinstance(unwrapped, ast.Subscript):
        return None
    if _is_mapping_container(unwrapped.value, facts, binding.shadowed):
        elem = (
            unwrapped.slice.elts[0]
            if isinstance(unwrapped.slice, ast.Tuple) and len(unwrapped.slice.elts) == _PAIR_LEN
            else None
        )
    else:
        elem = _extract_sequence_elem_annotation(
            unwrapped, facts=facts, enclosing_shadowed=binding.shadowed, containers=_SEQUENCE_CONTAINERS
        )
    if elem is None:
        return None
    return _resolve_key_type_from_annotation(
        elem,
        if_node=if_node,
        name="",
        enclosing_fn=enclosing_fn,
        allow_narrowing=False,
        context=context,
        facts=facts,
        enclosing_shadowed=binding.shadowed,
        type_param_scopes=binding.type_param_scopes,
        reject_typevars=False,
    )


def _extract_sequence_elem_annotation(
    sub: ast.Subscript,
    *,
    facts: ModuleFixFacts,
    enclosing_shadowed: frozenset[str],
    containers: frozenset[str],
) -> ast.expr | None:
    base_name = _resolve_sequence_base_name(sub.value, facts, enclosing_shadowed)
    if base_name in containers:
        return sub.slice if not isinstance(sub.slice, ast.Tuple) else None
    if (
        base_name in {"tuple", "Tuple"}
        and isinstance(sub.slice, ast.Tuple)
        and len(sub.slice.elts) == _PAIR_LEN
        and isinstance(sub.slice.elts[1], ast.Constant)
        and sub.slice.elts[1].value is Ellipsis
    ):
        return sub.slice.elts[0]
    return None


def _resolve_sequence_base_name(
    base: ast.expr, facts: ModuleFixFacts, enclosing_shadowed: frozenset[str]
) -> str | None:
    match base:
        case ast.Name(id=name) if name not in enclosing_shadowed:
            if name in facts.module_bound_names:
                imp = facts.direct_imports.get(name)
                if imp is not None and imp.module in {*TYPING_SOURCES, "collections.abc"}:
                    return imp.symbol
                return None
            return name if name in {"list", "tuple", "set", "frozenset"} else None
        case ast.Attribute(value=ast.Name(id=mod_name), attr=attr) if mod_name not in enclosing_shadowed:
            return attr if facts.module_imports.get(mod_name) in {*TYPING_SOURCES, "collections.abc"} else None
        case _:
            return None


def _resolve_mapping_slot_key_type(
    if_node: ast.If,
    map_name: str,
    *,
    slot: int,
    enclosing_fn: ast.FunctionDef | ast.AsyncFunctionDef,
    context: PythonFileContext,
    facts: ModuleFixFacts,
) -> KeyType | None:
    binding = _find_key_binding_annotation(enclosing_fn, map_name, context=context, facts=facts)
    if binding is None:
        return None
    unwrapped = _unwrap_mapping_wrappers(binding.annotation, facts, binding.shadowed)
    if (
        not isinstance(unwrapped, ast.Subscript)
        or not isinstance(unwrapped.slice, ast.Tuple)
        or len(unwrapped.slice.elts) != _PAIR_LEN
        or not _is_mapping_container(unwrapped.value, facts, binding.shadowed)
    ):
        return None
    return _resolve_key_type_from_annotation(
        unwrapped.slice.elts[slot],
        if_node=if_node,
        name="",
        enclosing_fn=enclosing_fn,
        allow_narrowing=False,
        context=context,
        facts=facts,
        enclosing_shadowed=binding.shadowed,
        type_param_scopes=binding.type_param_scopes,
        reject_typevars=False,
    )


def _resolve_key_type_from_annotation(
    annotation: ast.expr,
    *,
    if_node: ast.If,
    name: str,
    enclosing_fn: ast.FunctionDef | ast.AsyncFunctionDef,
    allow_narrowing: bool,
    context: PythonFileContext,
    facts: ModuleFixFacts,
    enclosing_shadowed: frozenset[str],
    type_param_scopes: Sequence[tuple[ast.type_param, ...]],
    reject_typevars: bool,
) -> KeyType | None:
    unwrapped = _unwrap_mapping_wrappers(annotation, facts, enclosing_shadowed)
    if (arms := _union_arms(unwrapped, facts=facts, enclosing_shadowed=enclosing_shadowed)) is not None:
        non_none = [arm for arm in arms if not _is_none_expr(arm)]
        has_none = len(non_none) < len(arms)
        if (
            not allow_narrowing
            or not name
            or not has_none
            or len(non_none) != 1
            or not _narrowed_not_none_before(if_node, name, enclosing_fn, context)
        ):
            return None
        return _extract_key_type_from_expr(
            non_none[0],
            facts=facts,
            enclosing_shadowed=enclosing_shadowed,
            type_param_scopes=type_param_scopes,
            reject_typevars=reject_typevars,
            seen=frozenset(),
        )
    return _extract_key_type_from_expr(
        unwrapped,
        facts=facts,
        enclosing_shadowed=enclosing_shadowed,
        type_param_scopes=type_param_scopes,
        reject_typevars=reject_typevars,
        seen=frozenset(),
    )


def _union_arms(
    annotation: ast.expr, *, facts: ModuleFixFacts, enclosing_shadowed: frozenset[str]
) -> list[ast.expr] | None:
    unwrapped = _unwrap_mapping_wrappers(annotation, facts, enclosing_shadowed)
    match unwrapped:
        case ast.BinOp(op=ast.BitOr()):
            arms: list[ast.expr] = []
            _flatten_bitor(unwrapped, arms)
            return arms
        case ast.Subscript(value=base, slice=sl):
            sym = _resolve_typing_symbol(base, facts.direct_imports, facts.module_imports, enclosing_shadowed)
            if sym == "Optional":
                return [sl, ast.Constant(value=None)]
            if sym == "Union":
                return list(sl.elts) if isinstance(sl, ast.Tuple) else [sl]
        case _:
            pass
    return None


def _flatten_bitor(expr: ast.expr, out: list[ast.expr]) -> None:
    if isinstance(expr, ast.BinOp) and isinstance(expr.op, ast.BitOr):
        _flatten_bitor(expr.left, out)
        _flatten_bitor(expr.right, out)
    else:
        out.append(expr)


def _is_none_expr(expr: ast.expr) -> bool:
    return isinstance(expr, ast.Constant) and expr.value is None


def _narrowed_not_none_before(
    if_node: ast.If, name: str, enclosing_fn: ast.FunctionDef | ast.AsyncFunctionDef, context: PythonFileContext
) -> bool:
    child: ast.stmt = if_node
    parent: ast.AST | None = context.parents.get(child)
    while parent is not None:
        if _block_narrows_not_none(parent, child, name):
            return True
        if not isinstance(parent, ast.If) or parent is enclosing_fn or _expr_rebinds_any(parent.test, {name}):
            return False
        block_list = parent.body if child in parent.body else parent.orelse
        if child in block_list and _body_rebinds_any(block_list[: block_list.index(child)], {name}):
            return False
        child = parent
        parent = context.parents.get(parent)
    return False


def _expr_rebinds_any(expr: ast.expr, names: set[str]) -> bool:
    return not _bound_names_in_nodes(_walk_without_scopes(expr)).isdisjoint(names)


def _block_narrows_not_none(parent: ast.AST, child: ast.stmt, name: str) -> bool:
    for block_list in _stmt_lists_of(parent):
        if child not in block_list:
            continue
        prior = block_list[: block_list.index(child)]
        if _prior_stmts_narrow_not_none(prior, name) or (
            isinstance(parent, ast.If)
            and block_list is parent.body
            and _is_none_comparison(parent.test, name, ast.IsNot)
            and not _body_rebinds_any(prior, {name})
        ):
            return True
        break
    return False


def _prior_stmts_narrow_not_none(prior: Sequence[ast.stmt], name: str) -> bool:
    for stmt in reversed(prior):
        if _body_rebinds_any([stmt], {name}):
            return False
        if (
            isinstance(stmt, ast.If)
            and not stmt.orelse
            and _is_none_comparison(stmt.test, name, ast.Is)
            and _stmts_always_exit(stmt.body)
        ):
            return True
    return False


def _is_none_comparison(test: ast.expr, name: str, op_type: type[ast.Is | ast.IsNot]) -> bool:
    if (
        not isinstance(test, ast.Compare)
        or len(test.ops) != 1
        or len(test.comparators) != 1
        or not isinstance(test.ops[0], op_type)
    ):
        return False
    left, right = test.left, test.comparators[0]
    return (isinstance(left, ast.Name) and left.id == name and _is_none_expr(right)) or (
        isinstance(right, ast.Name) and right.id == name and _is_none_expr(left)
    )


def _stmts_always_exit(stmts: Sequence[ast.stmt]) -> bool:
    return bool(stmts) and isinstance(stmts[-1], (ast.Return, ast.Raise, ast.Continue, ast.Break))


def _expr_names(key_expr: ast.expr, test: ast.expr) -> set[str]:
    names = {node.id for node in walk_ast(key_expr) if isinstance(node, ast.Name)}
    if isinstance(test, ast.Compare) and test.comparators:
        names.update(node.id for node in walk_ast(test.comparators[0]) if isinstance(node, ast.Name))
    return names


def _direct_scope_is_function(if_node: ast.If, context: PythonFileContext) -> bool:
    current: ast.AST | None = context.parents.get(if_node)
    while current is not None:
        match current:
            case ast.FunctionDef() | ast.AsyncFunctionDef():
                return True
            case ast.ClassDef():
                return False
            case _:
                current = context.parents.get(current)
    return False


def _body_rebinds_any(stmts: Sequence[ast.stmt], names: set[str]) -> bool:
    if not names:
        return False
    nodes: list[ast.AST] = []
    for stmt in stmts:
        nodes.extend(_walk_without_scopes(stmt))
        if any(
            isinstance(node, (ast.Nonlocal, ast.Global)) and not names.isdisjoint(node.names) for node in walk_ast(stmt)
        ):
            return True
    return not _bound_names_in_nodes(nodes).isdisjoint(names)


def _in_debug_fstring_or_tstring(use: ast.Subscript, if_node: ast.If, context: PythonFileContext) -> bool:
    current: ast.AST | None = context.parents.get(use)
    while current is not None and current is not if_node:
        if type(current).__name__ in {"Interpolation", "TemplateStr"} or (
            isinstance(current, ast.FormattedValue) and _is_debug_formatted_value(current, context)
        ):
            return True
        current = context.parents.get(current)
    return False


def _is_debug_formatted_value(node: ast.FormattedValue, context: PythonFileContext) -> bool:
    parent = context.parents.get(node)
    if not isinstance(parent, ast.JoinedStr):
        return False
    for idx, item in enumerate(parent.values):
        if item is node and idx > 0:
            prev = parent.values[idx - 1]
            return isinstance(prev, ast.Constant) and isinstance(prev.value, str) and prev.value.rstrip().endswith("=")
    return False


def _key_is_local_immutable_name(
    if_node: ast.If,
    key_expr: ast.expr,
    *,
    enclosing_fn: ast.FunctionDef | ast.AsyncFunctionDef | None,
    context: PythonFileContext,
    facts: ModuleFixFacts,
) -> bool:
    if isinstance(key_expr, ast.Constant):
        return type(key_expr.value) in _EXACT_CONSTANT_KEY_TYPES
    if not isinstance(key_expr, ast.Name) or enclosing_fn is None:
        return False
    name = key_expr.id
    if name not in _all_bound_names_in_function(enclosing_fn) or any(
        isinstance(node, (ast.Global, ast.Nonlocal)) and name in node.names for node in walk_ast(enclosing_fn)
    ):
        return False
    enclosing_shadowed = _enclosing_bound_names(if_node, context) | _all_type_param_names(
        _enclosing_type_param_scopes(if_node, context)
    )
    if (ann := _find_local_or_param_annotation(if_node, enclosing_fn, name)) is None:
        return False
    inner = _unwrap_mapping_wrappers(ann, facts, enclosing_shadowed)
    return (
        isinstance(inner, ast.Name)
        and inner.id in _IMMUTABLE_KEY_BUILTINS
        and inner.id not in enclosing_shadowed
        and inner.id not in facts.module_bound_names
    )


def _leading_assign_stmt(
    if_node: ast.If, uses: Sequence[ast.Subscript], context: PythonFileContext
) -> ast.Assign | None:
    if len(if_node.body) < _MIN_ASSIGN_BODY_LEN:
        return None
    first_stmt = if_node.body[0]
    if (
        not isinstance(first_stmt, ast.Assign)
        or not _is_single_use_assign(first_stmt, uses)
        or not _is_standalone_body_line(if_node, first_stmt, context)
    ):
        return None
    return first_stmt


def _is_single_use_assign(stmt: ast.Assign, uses: Sequence[ast.Subscript]) -> bool:
    return len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name) and any(stmt.value is u for u in uses)


def _is_standalone_body_line(if_node: ast.If, first_stmt: ast.Assign, context: PythonFileContext) -> bool:
    line = context.source_lines[first_stmt.lineno - 1]
    return (
        first_stmt.lineno == first_stmt.end_lineno
        and first_stmt.lineno != if_node.lineno
        and all(other.lineno != first_stmt.lineno for other in if_node.body[1:])
        and ";" not in line
        and not line.rstrip().endswith("\\")
    )


def _build_leading_assign_fix(
    if_node: ast.If,
    *,
    leading_stmt: ast.Assign,
    uses: Sequence[ast.Subscript],
    key_text: str,
    map_text: str,
    indent: int,
    keyword_len: int,
    test_end_lineno: int,
    test_end_col: int,
    context: PythonFileContext,
    enclosing_fn: ast.FunctionDef | ast.AsyncFunctionDef,
    source_hash: str,
    both_immutable: bool,
    protected_names: Collection[str],
    reserved_names: set[str],
) -> Fix | None:
    target = leading_stmt.targets[0]
    if not isinstance(target, ast.Name) or not isinstance(if_node.test, ast.Compare):
        return None
    target_name = target.id
    if (
        target_name in reserved_names
        or target_name in protected_names
        or "#" in context.source_lines[leading_stmt.lineno - 1]
        or _leading_target_is_unsafe(if_node, target_name, enclosing_fn)
    ):
        return None
    other_uses = [u for u in uses if u is not leading_stmt.value]
    if other_uses and (
        _name_rebound_in_body(if_node.body[1:], target_name)
        or not _uses_safe_for_rewrite(if_node, other_uses, context=context, both_immutable=both_immutable)
    ):
        return None
    new_test = f"({target_name} := {map_text}.get({key_text})) is not None"
    if indent + keyword_len + len(new_test) + 1 > _MAX_FIX_LINE_LENGTH:
        return None
    edits = [
        TextEdit(if_node.test.lineno, if_node.test.col_offset + 1, test_end_lineno, test_end_col + 1, new_test),
        TextEdit(leading_stmt.lineno, 1, leading_stmt.lineno + 1, 1, ""),
    ]
    for use in other_uses:
        if use.end_lineno is None or use.end_col_offset is None:
            return None
        edits.append(TextEdit(use.lineno, use.col_offset + 1, use.end_lineno, use.end_col_offset + 1, target_name))
    edits.sort(key=lambda e: (e.start_line, e.start_col))
    reserved_names.add(target_name)
    return Fix("Bind lookup result with := and .get()", AutofixPolicy.SAFE, source_hash, tuple(edits))


def _build_general_read_fix(
    if_node: ast.If,
    *,
    uses: Sequence[ast.Subscript],
    key_text: str,
    map_text: str,
    indent: int,
    keyword_len: int,
    test_end_lineno: int,
    test_end_col: int,
    context: PythonFileContext,
    enclosing_fn: ast.FunctionDef | ast.AsyncFunctionDef,
    source_hash: str,
    both_immutable: bool,
    reserved_names: set[str],
) -> Fix | None:
    if (
        not _uses_safe_for_rewrite(if_node, uses, context=context, both_immutable=both_immutable)
        or (binding := _fresh_binding_name(enclosing_fn, reserved_names)) is None
    ):
        return None
    new_test = f"({binding} := {map_text}.get({key_text})) is not None"
    if indent + keyword_len + len(new_test) + 1 > _MAX_FIX_LINE_LENGTH:
        return None
    edits = [TextEdit(if_node.test.lineno, if_node.test.col_offset + 1, test_end_lineno, test_end_col + 1, new_test)]
    for use in uses:
        if use.end_lineno is None or use.end_col_offset is None:
            return None
        edits.append(TextEdit(use.lineno, use.col_offset + 1, use.end_lineno, use.end_col_offset + 1, binding))
    edits.sort(key=lambda e: (e.start_line, e.start_col))
    reserved_names.add(binding)
    return Fix("Bind lookup result with := and .get()", AutofixPolicy.SAFE, source_hash, tuple(edits))


def _uses_safe_for_rewrite(
    if_node: ast.If,
    uses: Sequence[ast.Subscript],
    *,
    context: PythonFileContext,
    both_immutable: bool,
) -> bool:
    for use in uses:
        if (
            use.end_lineno is None
            or use.end_col_offset is None
            or use.lineno != use.end_lineno
            or _has_adjacent_identifier_char(use, context)
            or _in_lazy_or_unevaluated_position(use, if_node, context)
        ):
            return False
    if both_immutable:
        return True
    checker = _EvalOrderChecker({id(use) for use in uses})
    checker.check_stmts(if_node.body)
    return not checker.unsafe


def _has_adjacent_identifier_char(use: ast.Subscript, context: PythonFileContext) -> bool:
    if use.end_lineno is None or use.end_col_offset is None:
        return True
    line_bytes = context.source_lines[use.end_lineno - 1].encode("utf-8")
    head = line_bytes[: use.col_offset].decode("utf-8", errors="ignore")
    if head and (head[-1].isalnum() or head[-1] == "_"):
        return True
    tail = line_bytes[use.end_col_offset :].decode("utf-8", errors="ignore")
    return bool(tail) and (tail[0].isalnum() or tail[0] == "_")


def _in_lazy_or_unevaluated_position(use: ast.Subscript, if_node: ast.If, context: PythonFileContext) -> bool:
    child: ast.AST = use
    parent = context.parents.get(child)
    while parent is not None and parent is not if_node:
        if isinstance(parent, ast.GeneratorExp):
            first_gen = parent.generators[0]
            if not (child is first_gen and _is_descendant_or_same(use, first_gen.iter)):
                return True
        elif _is_unevaluated_parent(parent, child):
            return True
        child = parent
        parent = context.parents.get(parent)
    return False


def _is_unevaluated_parent(parent: ast.AST, child: ast.AST) -> bool:
    match parent:
        case ast.AnnAssign(annotation=ann) | ast.arg(annotation=ann):
            return child is ann
        case ast.FunctionDef(returns=ret) | ast.AsyncFunctionDef(returns=ret):
            return child is ret
        case ast.TypeAlias() | ast.TypeVar() | ast.ParamSpec() | ast.TypeVarTuple():
            return True
        case _:
            return False


def _is_descendant_or_same(target: ast.AST, root: ast.AST) -> bool:
    return any(node is target for node in walk_ast(root))


class _EvalOrderChecker:
    def __init__(self, use_ids: set[int]) -> None:
        self.use_ids = use_ids
        self.has_side_effect = False
        self.unsafe = False

    def check_stmts(self, stmts: Sequence[ast.stmt]) -> None:
        for stmt in stmts:
            self._visit_stmt(stmt)
            if self.unsafe:
                return

    def _visit_stmt(self, stmt: ast.stmt) -> None:
        if self.unsafe:
            return
        match stmt:
            case ast.Expr(value=expr) | ast.Return(value=expr) if expr is not None:
                self._visit_expr(expr)
            case ast.Return(value=None) | ast.Pass() | ast.Break() | ast.Continue():
                pass
            case ast.Assign(targets=targets, value=value):
                self._visit_expr(value)
                for target in targets:
                    self._visit_target(target)
            case ast.AnnAssign(target=target, annotation=ann, value=value):
                if self._contains_use(ann):
                    self.unsafe = True
                    return
                if value is not None:
                    self._visit_expr(value)
                self._visit_target(target)
            case ast.AugAssign(target=target, value=value):
                self._visit_target_read(target)
                self._visit_expr(value)
                self._visit_target(target)
                self.has_side_effect = True
            case ast.If():
                self._visit_if(stmt)
            case ast.For(iter=it, target=target, body=body, orelse=orelse):
                self._visit_expr(it)
                self.has_side_effect = True
                self._visit_loop_body(target, body, orelse)
            case ast.While(test=test, body=body, orelse=orelse):
                self._visit_expr(test)
                self.has_side_effect = True
                self._visit_loop_body(None, body, orelse, test=test)
            case ast.Raise(exc=exc, cause=cause):
                if exc is not None:
                    self._visit_expr(exc)
                if cause is not None:
                    self._visit_expr(cause)
                self.has_side_effect = True
            case ast.Assert(test=test, msg=msg):
                self._visit_expr(test)
                self.has_side_effect = True
                if msg is not None:
                    self._visit_expr(msg)
            case ast.Match():
                self._visit_match(stmt)
            case _:
                if self._contains_use(stmt):
                    self.unsafe = True
                self.has_side_effect = True

    def _visit_if(self, stmt: ast.If) -> None:
        self._visit_expr(stmt.test)
        self.has_side_effect = True
        self.check_stmts(stmt.body)
        self.check_stmts(stmt.orelse)

    def _visit_match(self, stmt: ast.Match) -> None:
        self._visit_expr(stmt.subject)
        guard_se = self.has_side_effect
        merged = guard_se
        for case in stmt.cases:
            if _pattern_may_invoke_dunder(case.pattern):
                guard_se = True
            self.has_side_effect = guard_se
            if case.guard is not None:
                self._visit_expr(case.guard)
                self.has_side_effect = True
                guard_se = True
            self.check_stmts(case.body)
            merged = merged or self.has_side_effect
        self.has_side_effect = merged or guard_se

    def _visit_loop_body(
        self,
        target: ast.expr | None,
        body: Sequence[ast.stmt],
        orelse: Sequence[ast.stmt],
        *,
        test: ast.expr | None = None,
    ) -> None:
        if target is not None:
            self._visit_target(target)
        body_has_use = any(self._contains_use(s) for s in body)
        test_has_use = test is not None and self._contains_use(test)
        self.check_stmts(body)
        if (body_has_use or test_has_use) and self.has_side_effect:
            self.unsafe = True
        self.check_stmts(orelse)

    def _visit_target_read(self, target: ast.expr) -> None:
        match target:
            case ast.Subscript(value=val, slice=sl):
                self._visit_expr(val)
                self._visit_expr(sl)
                self.has_side_effect = True
            case ast.Attribute(value=val):
                self._visit_expr(val)
                self.has_side_effect = True
            case _:
                pass

    def _visit_target(self, target: ast.expr) -> None:
        match target:
            case ast.Name():
                self.has_side_effect = True
            case ast.Tuple(elts=elts) | ast.List(elts=elts):
                self.has_side_effect = True
                for elt in elts:
                    self._visit_target(elt)
            case ast.Starred(value=val):
                self.has_side_effect = True
                self._visit_target(val)
            case ast.Subscript(value=val, slice=sl):
                self._visit_expr(val)
                self._visit_expr(sl)
                self.has_side_effect = True
            case ast.Attribute(value=val):
                self._visit_expr(val)
                self.has_side_effect = True
            case _:
                self.has_side_effect = True

    def _visit_expr(self, expr: ast.expr) -> None:
        if self.unsafe:
            return
        if id(expr) in self.use_ids:
            if self.has_side_effect:
                self.unsafe = True
            return
        match expr:
            case ast.Name() | ast.Constant():
                pass
            case ast.Lambda():
                self._visit_lambda_defaults(expr)
            case ast.List(elts=elts) | ast.Tuple(elts=elts):
                for elt in elts:
                    self._visit_expr(elt)
            case ast.Set(elts=elts):
                for elt in elts:
                    self._visit_expr(elt)
                    if not isinstance(elt, ast.Constant):
                        self.has_side_effect = True
                self.has_side_effect = True
            case ast.BoolOp():
                self._visit_boolop(expr)
            case ast.JoinedStr(values=vals):
                for val in vals:
                    self._visit_expr(val)
            case ast.FormattedValue():
                self._visit_formatted_value(expr)
            case ast.Compare():
                self._visit_compare(expr)
            case ast.Call():
                self._visit_call(expr)
            case ast.IfExp():
                self._visit_ifexp(expr)
            case ast.Dict():
                self._visit_dict(expr)
            case ast.ListComp() | ast.SetComp() | ast.DictComp() | ast.GeneratorExp():
                self._visit_comp(expr)
            case _:
                self._visit_side_effecting_expr(expr)

    def _visit_boolop(self, expr: ast.BoolOp) -> None:
        if expr.values:
            self._visit_expr(expr.values[0])
            self.has_side_effect = True
            for val in expr.values[1:]:
                self._visit_expr(val)

    def _visit_formatted_value(self, expr: ast.FormattedValue) -> None:
        self._visit_expr(expr.value)
        self.has_side_effect = True
        if expr.format_spec is not None:
            self._visit_expr(expr.format_spec)

    def _visit_compare(self, expr: ast.Compare) -> None:
        self._visit_expr(expr.left)
        if expr.comparators:
            self._visit_expr(expr.comparators[0])
            self.has_side_effect = True
            for comp in expr.comparators[1:]:
                self._visit_expr(comp)

    def _visit_side_effecting_expr(self, expr: ast.expr) -> None:
        for child in child_nodes(expr):
            if isinstance(child, ast.expr):
                self._visit_expr(child)
        self.has_side_effect = True

    def _visit_lambda_defaults(self, expr: ast.Lambda) -> None:
        for default in expr.args.defaults:
            self._visit_expr(default)
        for default in expr.args.kw_defaults:
            if default is not None:
                self._visit_expr(default)

    def _visit_call(self, call: ast.Call) -> None:
        self._visit_expr(call.func)
        for arg in call.args:
            self._visit_expr(arg)
        for kw in call.keywords:
            self._visit_expr(kw.value)
            if kw.arg is None:
                self.has_side_effect = True
        self.has_side_effect = True

    def _visit_ifexp(self, expr: ast.IfExp) -> None:
        self._visit_expr(expr.test)
        self.has_side_effect = True
        self._visit_expr(expr.body)
        self._visit_expr(expr.orelse)

    def _visit_dict(self, expr: ast.Dict) -> None:
        for key, val in zip(expr.keys, expr.values, strict=True):
            if key is not None:
                self._visit_expr(key)
                self._visit_expr(val)
                if not isinstance(key, ast.Constant):
                    self.has_side_effect = True
            else:
                self._visit_expr(val)
                self.has_side_effect = True
        self.has_side_effect = True

    def _visit_comp(self, comp: ast.ListComp | ast.SetComp | ast.DictComp | ast.GeneratorExp) -> None:
        self._visit_expr(comp.generators[0].iter)
        self.has_side_effect = True
        for gen in comp.generators:
            self._visit_target(gen.target)
            if gen.is_async:
                self.has_side_effect = True
        rest_nodes: list[ast.expr] = [
            *comp.generators[0].ifs,
            *(e for g in comp.generators[1:] for e in (g.iter, *g.ifs)),
        ]
        if isinstance(comp, ast.DictComp):
            rest_nodes.extend((comp.key, comp.value))
        else:
            rest_nodes.append(comp.elt)
        for node in rest_nodes:
            self._visit_expr(node)

    def _contains_use(self, node: ast.AST) -> bool:
        return any(id(sub) in self.use_ids for sub in walk_ast(node))


def _pattern_may_invoke_dunder(pattern: ast.pattern) -> bool:
    match pattern:
        case ast.MatchAs(name=None, pattern=None):
            return False
        case ast.MatchOr(patterns=sub):
            return any(_pattern_may_invoke_dunder(p) for p in sub)
        case _:
            return True


def _leading_target_is_unsafe(
    if_node: ast.If, target_name: str, enclosing_fn: ast.FunctionDef | ast.AsyncFunctionDef
) -> bool:
    return (
        _fn_has_annotation_for(enclosing_fn, target_name)
        or _name_used_outside_body(if_node, target_name, enclosing_fn)
        or _name_captured_in_body(if_node.body[1:], target_name)
    )


def _name_used_outside_body(
    if_node: ast.If, name: str, enclosing_fn: ast.FunctionDef | ast.AsyncFunctionDef | None
) -> bool:
    if enclosing_fn is None:
        return True
    in_body = {node for stmt in if_node.body for node in walk_ast(stmt)}
    return any(
        node not in in_body and _node_mentions_name(node, name, owner=enclosing_fn) for node in walk_ast(enclosing_fn)
    )


def _node_mentions_name(node: ast.AST, name: str, *, owner: ast.AST) -> bool:
    match node:
        case ast.Name(id=bound) | ast.arg(arg=bound):
            return bound == name
        case ast.Global(names=names) | ast.Nonlocal(names=names):
            return name in names
        case ast.ExceptHandler(name=bound) | ast.MatchAs(name=bound) | ast.MatchStar(name=bound):
            return bound == name
        case ast.MatchMapping(rest=bound):
            return bound == name
        case ast.FunctionDef(name=bound) | ast.AsyncFunctionDef(name=bound) | ast.ClassDef(name=bound):
            return node is not owner and bound == name
        case ast.TypeAlias(name=ast.Name(id=bound)):
            return bound == name
        case ast.alias(name=raw, asname=asname):
            return (asname or raw.split(".")[0]) == name
        case ast.TypeVar(name=bound) | ast.ParamSpec(name=bound) | ast.TypeVarTuple(name=bound):
            return bound == name
        case _:
            return False


def _name_captured_in_body(stmts: Sequence[ast.stmt], name: str) -> bool:
    for stmt in stmts:
        for node in walk_ast(stmt):
            if isinstance(node, (*_SCOPES, ast.GeneratorExp)) and any(
                isinstance(sub, ast.Name) and sub.id == name for sub in walk_ast(node)
            ):
                return True
    return False


def _fn_has_annotation_for(fn: ast.FunctionDef | ast.AsyncFunctionDef, name: str) -> bool:
    args = (*fn.args.posonlyargs, *fn.args.args, *fn.args.kwonlyargs, fn.args.vararg, fn.args.kwarg)
    if any(arg is not None and arg.arg == name and arg.annotation is not None for arg in args):
        return True
    return any(_node_declares_typed_symbol(node, name) for node in _walk_function_body(fn))


def _node_declares_typed_symbol(node: ast.AST, name: str) -> bool:
    match node:
        case ast.AnnAssign(target=ast.Name(id=bound)) | ast.TypeAlias(name=ast.Name(id=bound)):
            return bound == name
        case ast.FunctionDef(name=bound) | ast.AsyncFunctionDef(name=bound) | ast.ClassDef(name=bound):
            return bound == name
        case ast.alias(name=raw, asname=asname):
            return (asname or raw.split(".")[0]) == name
        case _:
            return False


def _name_rebound_in_body(stmts: Sequence[ast.stmt], name: str) -> bool:
    return _body_rebinds_any(stmts, {name})


def _fresh_binding_name(scope: ast.AST, reserved_names: set[str]) -> str | None:
    used = _collect_scope_names(scope) | reserved_names
    return next((candidate for candidate in _FALLBACK_BINDING_NAMES if candidate not in used), None)


def _collect_scope_names(scope: ast.AST) -> set[str]:
    used: set[str] = set()
    for node in walk_ast(scope):
        match node:
            case ast.Name(id=name):
                used.add(name)
            case ast.arg(arg=name):
                used.add(name)
            case ast.ExceptHandler(name=name) if name is not None:
                used.add(name)
            case ast.MatchAs(name=name) | ast.MatchStar(name=name) if name is not None:
                used.add(name)
            case ast.MatchMapping(rest=name) if name is not None:
                used.add(name)
            case ast.FunctionDef(name=name) | ast.AsyncFunctionDef(name=name) | ast.ClassDef(name=name):
                used.add(name)
            case ast.TypeAlias(name=ast.Name(id=name)):
                used.add(name)
            case ast.TypeVar(name=name) | ast.ParamSpec(name=name) | ast.TypeVarTuple(name=name):
                used.add(name)
            case ast.Global(names=names) | ast.Nonlocal(names=names):
                used.update(names)
            case ast.alias(name=raw, asname=asname):
                used.add(asname or raw.split(".")[0])
            case _:
                pass
    return used
