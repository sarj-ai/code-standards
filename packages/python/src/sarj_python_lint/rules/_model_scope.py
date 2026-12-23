import ast
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from sarj_python_lint.rules._annotation_semantics import module_rebindings
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._ast_names import terminal_name


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping

    from sarj_python_lint._file_context import PythonFileContext


_MODEL_SOURCES: Final = frozenset({"pydantic", "pydantic.main"})
_SETTINGS_SOURCES: Final = frozenset({"pydantic_settings", "pydantic_settings.main"})


SPREAD: Final = "**"
_CONFIG_CALLS: Final = frozenset({"ConfigDict", "SettingsConfigDict", "dict"})
_FIELD_FUNCTIONS: Final = frozenset({"Field", "field"})


@dataclass(frozen=True, slots=True)
class ModelClass:
    node: ast.ClassDef
    settings: bool


def pydantic_models(context: PythonFileContext) -> dict[str, ModelClass]:
    tree = context.tree
    if tree is None:
        return {}
    models: dict[str, ModelClass] = {}
    for node in tree.body:
        if not isinstance(node, ast.ClassDef):
            continue
        settings = False
        found = False
        for written_base in node.bases:
            base = written_base.value if isinstance(written_base, ast.Subscript) else written_base
            if context.module_imports.resolves(base, sources=_SETTINGS_SOURCES, symbol="BaseSettings"):
                found = settings = True
            elif context.module_imports.resolves(
                base, sources=_MODEL_SOURCES, symbol="BaseModel"
            ) or context.module_imports.resolves(
                base, sources=_MODEL_SOURCES | {"pydantic.root_model"}, symbol="RootModel"
            ):
                found = True
            elif isinstance(base, ast.Name) and base.id in models:
                found = True
                settings = settings or models[base.id].settings
        if found:
            models[node.name] = ModelClass(node, settings)
    return models


def field_statements(model: ast.ClassDef) -> Iterator[ast.AnnAssign]:
    for statement in model.body:
        if (
            isinstance(statement, ast.AnnAssign)
            and isinstance(statement.target, ast.Name)
            and not statement.target.id.startswith("_")
            and not is_classvar(statement.annotation)
        ):
            yield statement


def is_classvar(annotation: ast.expr) -> bool:
    target = annotation.value if isinstance(annotation, ast.Subscript) else annotation
    if isinstance(target, ast.Constant) and isinstance(target.value, str):
        return target.value.lstrip().startswith(("ClassVar", "typing.ClassVar"))
    return terminal_name(target) == "ClassVar"


def parse_annotation(annotation: ast.expr) -> ast.expr | None:
    if isinstance(annotation, ast.Constant) and isinstance(annotation.value, str):
        try:
            return ast.parse(annotation.value.strip(), mode="eval").body
        except SyntaxError:
            return None
    return annotation


def union_members(node: ast.expr) -> Iterator[ast.expr]:
    pending = [node]
    while pending:
        current = pending.pop()
        match current:
            case ast.BinOp(op=ast.BitOr(), left=left, right=right):
                pending.extend((right, left))
            case ast.Subscript(value=value, slice=inner) if terminal_name(value) in {"Optional", "Union"}:
                if terminal_name(value) == "Optional":
                    pending.append(ast.Constant(value=None))
                pending.extend(reversed(inner.elts if isinstance(inner, ast.Tuple) else [inner]))
            case _:
                yield current


def is_none(node: ast.expr) -> bool:
    return isinstance(node, ast.Constant) and node.value is None


@dataclass(frozen=True, slots=True)
class UnwrappedAnnotation:
    core: ast.expr | None
    optional: bool


def unwrap_annotation(annotation: ast.expr) -> UnwrappedAnnotation:
    node = parse_annotation(annotation)
    optional = False
    while node is not None:
        match node:
            case ast.Subscript(value=value, slice=ast.Tuple(elts=[first, *_])) if terminal_name(value) == "Annotated":
                node = parse_annotation(first)
            case _:
                members = list(union_members(node))
                if len(members) == 1:
                    return UnwrappedAnnotation(node, optional)
                kept = [member for member in members if not is_none(member)]
                optional = optional or len(kept) != len(members)
                if len(kept) != 1:
                    return UnwrappedAnnotation(None, optional)
                node = parse_annotation(kept[0])
    return UnwrappedAnnotation(None, optional)


def field_call(value: ast.expr | None) -> ast.Call | None:
    if isinstance(value, ast.Call) and terminal_name(value.func) in _FIELD_FUNCTIONS:
        return value
    return None


def field_default(value: ast.expr | None) -> ast.expr | None:
    if (call := field_call(value)) is None:
        return value
    for keyword in call.keywords:
        if keyword.arg == "default":
            return keyword.value
    first = call.args[0] if call.args else None
    return None if first is None or _is_ellipsis(first) else first


def has_default_factory(value: ast.expr | None) -> bool:
    call = field_call(value)
    return call is not None and any(keyword.arg == "default_factory" for keyword in call.keywords)


def _is_ellipsis(node: ast.expr) -> bool:
    return isinstance(node, ast.Constant) and node.value is Ellipsis


def module_config_constants(tree: ast.Module) -> dict[str, ast.expr]:
    candidates: dict[str, ast.expr] = {}
    ambiguous: set[str] = set()
    for statement in tree.body:
        match statement:
            case ast.Assign(targets=[ast.Name(id=name)], value=value):
                pass
            case ast.AnnAssign(target=ast.Name(id=name), value=ast.expr() as value):
                pass
            case _:
                continue
        if not (
            isinstance(value, ast.Dict | ast.Name)
            or (isinstance(value, ast.BinOp) and isinstance(value.op, ast.BitOr))
            or (isinstance(value, ast.Call) and terminal_name(value.func) in _CONFIG_CALLS)
        ):
            continue
        if name in candidates:
            ambiguous.add(name)
        else:
            candidates[name] = value
    if not candidates:
        return {}
    rebound = module_rebindings(tree)
    return {name: expr for name, expr in candidates.items() if name not in ambiguous and name not in rebound}


def parent_model_nodes(model: ast.ClassDef, models: Mapping[str, ModelClass]) -> Iterator[ast.ClassDef]:
    for written_base in model.bases:
        base = written_base.value if isinstance(written_base, ast.Subscript) else written_base
        if isinstance(base, ast.Name) and base.id in models:
            yield models[base.id].node


def config_entries(
    model: ast.ClassDef,
    models: Mapping[str, ModelClass],
    *,
    module_configs: Mapping[str, ast.expr] | None = None,
) -> dict[str, ast.expr]:
    entries: dict[str, ast.expr] = {}
    seen: set[str] = set()
    pending = [model]
    configs = module_configs or {}
    while pending:
        current = pending.pop()
        if current.name in seen:
            continue
        seen.add(current.name)
        for key, value in _own_config(current, configs):
            entries.setdefault(key, value)
        pending.extend(reversed(tuple(parent_model_nodes(current, models))))
    return entries


def declared_config_keys(
    model: ast.ClassDef,
    *,
    module_configs: Mapping[str, ast.expr] | None = None,
) -> frozenset[str]:
    return frozenset(key for key, _ in _own_config(model, module_configs or {}))


def _own_config(model: ast.ClassDef, module_configs: Mapping[str, ast.expr]) -> Iterator[tuple[str, ast.expr]]:
    for keyword in model.keywords:
        if keyword.arg is not None:
            yield keyword.arg, keyword.value
    for statement in model.body:
        value = _config_value(statement)
        if value is not None:
            yield from _resolve_entries(value, module_configs, frozenset()).items()
        elif isinstance(statement, ast.ClassDef) and statement.name == "Config":
            yield from _inner_config(statement)


def _inner_config(config: ast.ClassDef) -> Iterator[tuple[str, ast.expr]]:
    for statement in config.body:
        match statement:
            case (
                ast.Assign(targets=[ast.Name(id=name)], value=value)
                | ast.AnnAssign(target=ast.Name(id=name), value=ast.expr() as value)
            ):
                yield name, value
            case _:
                continue


def _config_value(statement: ast.stmt) -> ast.expr | None:
    match statement:
        case (
            ast.Assign(targets=[ast.Name(id="model_config")], value=assigned)
            | ast.AnnAssign(target=ast.Name(id="model_config"), value=assigned)
        ):
            return assigned
        case _:
            return None


def _resolve_entries(
    value: ast.expr,
    module_configs: Mapping[str, ast.expr],
    seen: frozenset[str],
) -> dict[str, ast.expr]:
    match value:
        case ast.Name(id=name) if name in module_configs and name not in seen:
            return _resolve_entries(module_configs[name], module_configs, seen | {name})
        case ast.Call(func=function, keywords=keywords) if terminal_name(function) in _CONFIG_CALLS:
            resolved: dict[str, ast.expr] = {}
            for keyword in keywords:
                if keyword.arg is None:
                    resolved.update(_resolve_entries(keyword.value, module_configs, seen))
                else:
                    resolved[keyword.arg] = keyword.value
            return resolved
        case ast.Dict(keys=keys, values=values):
            resolved = {}
            for key, item in zip(keys, values, strict=True):
                match key:
                    case ast.Constant(value=str() as name):
                        resolved[name] = item
                    case None:
                        resolved.update(_resolve_entries(item, module_configs, seen))
                    case _:
                        continue
            return resolved
        case ast.BinOp(left=left, op=ast.BitOr(), right=right):
            merged = _resolve_entries(left, module_configs, seen)
            merged.update(_resolve_entries(right, module_configs, seen))
            return merged
        case _:
            return {SPREAD: value}


def enables_validate_assignment(entries: Mapping[str, ast.expr]) -> bool:
    match entries.get("validate_assignment"):
        case None | ast.Constant(value=False | None):
            return False
        case _:
            return True


def mutates_itself(model: ast.ClassDef) -> bool:
    return any(
        _assigns_to_receiver(node)
        for method in model.body
        if isinstance(method, ast.FunctionDef | ast.AsyncFunctionDef)
        for node in walk_ast(method)
    )


def _assigns_to_receiver(node: ast.AST) -> bool:
    match node:
        case ast.Assign(targets=targets):
            return any(_is_receiver_attribute(target) for target in targets)
        case ast.AugAssign(target=target) | ast.AnnAssign(target=target):
            return _is_receiver_attribute(target)
        case _:
            return False


def _is_receiver_attribute(target: ast.expr) -> bool:
    match target:
        case ast.Attribute(value=ast.Name(id="self" | "cls")):
            return True
        case _:
            return False
