import ast
from enum import Enum, auto
from typing import TYPE_CHECKING

from sarj_python_lint.rule_base import Diagnostic, Severity
from sarj_python_lint.rules._declared_contracts import MODEL_BASES, SETTINGS_BASES
from sarj_python_lint.rules._model_scope import module_config_constants
from sarj_python_lint.rules._resource_provenance import import_name_for_binding


if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from sarj_python_lint._file_context import PythonFileContext


_CONFIG_FACTORIES = frozenset(
    {
        "pydantic.ConfigDict",
        "pydantic.config.ConfigDict",
        "pydantic_settings.SettingsConfigDict",
        "pydantic_settings.main.SettingsConfigDict",
    }
)
_NATIVE_MODEL_BASES = MODEL_BASES | SETTINGS_BASES
_GENERIC_BASES = frozenset({"typing.Generic", "typing_extensions.Generic"})
_FIELDS = frozenset({"pydantic.Field", "pydantic.fields.Field"})
_STRICT = frozenset({"pydantic.Strict", "pydantic.types.Strict"})
_VALIDATE_CALL = frozenset({"pydantic.validate_call", "pydantic.validate_call_decorator.validate_call"})
_ADAPTERS = frozenset({"pydantic.TypeAdapter", "pydantic.type_adapter.TypeAdapter"})
_JSON_VALUES = frozenset({"pydantic.JsonValue", "pydantic.types.JsonValue"})
_ANNOTATED = frozenset({"typing.Annotated", "typing_extensions.Annotated"})
_TYPING_UNIONS = frozenset(
    f"{module}.{name}" for module in ("typing", "typing_extensions") for name in ("Optional", "Union")
)
_NEW_TYPES = frozenset({"typing.NewType", "typing_extensions.NewType"})
_LIST_PARSED_CONTAINERS = frozenset({"frozenset", "set", "tuple"})
_COERCIVE_SCALARS = frozenset({"bool", "bytes", "float", "int", "str"})
_COERCIVE_CONTAINERS = frozenset({"dict", "frozenset", "list", "set", "tuple"})
_ADAPTER_VALIDATORS = frozenset({"validate_python", "validate_json", "validate_strings"})
_NON_VALIDATING_ADAPTER_METHODS = frozenset({"dump_json", "dump_python", "json_schema", "json_schemas"})
_MODEL_VALIDATORS = frozenset({"model_validate", "model_validate_json", "model_validate_strings"})
_COMPREHENSIONS = (ast.DictComp, ast.GeneratorExp, ast.ListComp, ast.SetComp)
MODEL_IDENTITY_DECORATORS = frozenset({"typing.final", "typing_extensions.final"})
MODEL_CLASS_HOOKS = frozenset({"__init_subclass__", "__pydantic_init_subclass__", "__pydantic_on_complete__"})
_MAX_MODEL_DEPTH = 8
_STRICT_ALIASES = frozenset({"StrictBool", "StrictBytes", "StrictFloat", "StrictInt", "StrictStr"})


class Strict(Enum):
    UNSET = auto()
    ENABLED = auto()
    DISABLED = auto()


def config_strictness(
    value: ast.expr, context: PythonFileContext, *, seen: frozenset[str] = frozenset()
) -> Strict | None:
    match value:
        case ast.Name(id=name) if (
            context.tree is not None
            and name not in seen
            and name not in context.binding_inventory.mutated
            and (resolved := module_config_constants(context.tree).get(name)) is not None
        ):
            return config_strictness(resolved, context, seen=seen | {name})
        case ast.BinOp(left=left, op=ast.BitOr(), right=right):
            right_strict = config_strictness(right, context, seen=seen)
            if right_strict is None or right_strict is not Strict.UNSET:
                return right_strict
            return config_strictness(left, context, seen=seen)
        case ast.Call(args=[], func=func, keywords=keywords) if all(keyword.arg is not None for keyword in keywords):
            factory = context.static_resource_provenance.runtime_import_name(func)
            return keyword_strictness(keywords) if factory in _CONFIG_FACTORIES else None
        case ast.Dict(keys=keys, values=values):
            return _dict_strictness(keys, values, context, seen=seen)
        case _:
            return None


def _dict_strictness(
    keys: Sequence[ast.expr | None], values: Sequence[ast.expr], context: PythonFileContext, *, seen: frozenset[str]
) -> Strict | None:
    setting: Strict | None = Strict.UNSET
    for key, item in zip(keys, values, strict=True):
        if key is None:
            spread = config_strictness(item, context, seen=seen)
            if spread is None:
                setting = None
            elif spread is not Strict.UNSET:
                setting = spread
            continue
        if not isinstance(key, ast.Constant) or not isinstance(key.value, str):
            return None
        if key.value == "strict":
            setting = _literal_strictness(item)
    return setting


def keyword_strictness(keywords: Sequence[ast.keyword]) -> Strict | None:
    return next((_literal_strictness(keyword.value) for keyword in keywords if keyword.arg == "strict"), Strict.UNSET)


def _literal_strictness(value: ast.expr) -> Strict | None:
    match value:
        case ast.Constant(value=True):
            return Strict.ENABLED
        case ast.Constant(value=False | None):
            return Strict.DISABLED
        case _:
            return None


def _keyword(call: ast.Call, name: str) -> ast.expr | None:
    return next((keyword.value for keyword in call.keywords if keyword.arg == name), None)


def _import_name(expression: ast.expr, context: PythonFileContext) -> str | None:
    root = expression
    while isinstance(root, ast.Attribute):
        root = root.value
    if not isinstance(root, ast.Name) or root.id in context.binding_inventory.mutated:
        return None
    provenance = context.static_resource_provenance
    binding = provenance.runtime_binding(root.id, expression)
    if binding is None and _in_annotation(expression, context):
        binding = provenance.binding(root.id, expression)
    match binding:
        case ast.alias():
            match context.parents.get(binding):
                case ast.Import(lineno=line) | ast.ImportFrom(lineno=line) as statement if line <= expression.lineno:
                    return import_name_for_binding(expression, binding, statement)
                case _:
                    return None
        case _:
            return None


def _in_annotation(node: ast.AST, context: PythonFileContext) -> bool:
    while (parent := context.parents.get(node)) is not None:
        match parent:
            case ast.AnnAssign(annotation=annotation) | ast.arg(annotation=annotation):
                return annotation is node
            case ast.FunctionDef(returns=returns) | ast.AsyncFunctionDef(returns=returns):
                return returns is node
            case ast.TypeAlias(value=value):
                return value is node
            case ast.stmt():
                return False
            case _:
                pass
        node = parent
    return False


def validation_opt_outs(context: PythonFileContext, code: str) -> Iterator[Diagnostic]:
    if context.has_wildcard_import or context.dynamic_namespace:
        return
    symbols = context.symbol_source
    pydantic_source = "pydantic" in symbols
    if pydantic_source or "model_validate" in symbols:
        yield from _call_opt_outs(context, code, pydantic_source=pydantic_source)
    if "validate_call" in symbols:
        yield from _bare_decorator_opt_outs(context, code)
    if "strict" in symbols and "False" in symbols:
        yield from _model_config_opt_outs(context, code)


def _call_opt_outs(context: PythonFileContext, code: str, *, pydantic_source: bool) -> Iterator[Diagnostic]:
    for call in context.nodes(ast.Call):
        match call.func:
            case ast.Attribute() as target if _lax_validation_call(call, target, context):
                yield _diagnostic(context, call, code, "Remove strict=False from this Pydantic validation call.")
                continue
            case _:
                pass
        if pydantic_source and (message := _factory_opt_out(call, context)) is not None:
            yield _diagnostic(context, call, code, message)


def _bare_decorator_opt_outs(context: PythonFileContext, code: str) -> Iterator[Diagnostic]:
    for function in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef):
        for decorator in function.decorator_list:
            if not isinstance(decorator, ast.Call) and _import_name(decorator, context) in _VALIDATE_CALL:
                yield _diagnostic(
                    context, decorator, code, "Set strict=True in the configuration for this Pydantic validate_call."
                )


def _model_config_opt_outs(context: PythonFileContext, code: str) -> Iterator[Diagnostic]:
    for model in context.nodes(ast.ClassDef):
        if (override := _explicit_model_opt_out(model, context)) is not None and _inherits_native_validator(
            model, None, context, remaining=_MAX_MODEL_DEPTH
        ):
            yield _diagnostic(context, override, code, "Remove strict=False from this Pydantic model configuration.")


def _diagnostic(context: PythonFileContext, node: ast.expr, code: str, message: str) -> Diagnostic:
    return Diagnostic(context.path, node.lineno, node.col_offset + 1, code, message, severity=Severity.ERROR)


def _factory_opt_out(call: ast.Call, context: PythonFileContext) -> str | None:
    qualified = _import_name(_generic_origin(call.func), context)
    explicit_lax = _is_false(_keyword(call, "strict"))
    if (
        qualified in _FIELDS
        and explicit_lax
        and not _overridden_field(call, context)
        and not _wire_form_field(call, context)
    ):
        return "Remove strict=False from this Pydantic Field."
    if (
        qualified in _STRICT
        and _metadata_strictness(call, qualified) is Strict.DISABLED
        and (metadata := _annotated_metadata(call, context)) is not None
        and _last_metadata_setting(metadata, context) is not Strict.ENABLED
    ):
        return "Remove Strict(False) from this Pydantic Annotated type."
    if qualified in _CONFIG_FACTORIES and explicit_lax and not _config_superseded(call, context):
        return "Set strict=True in this Pydantic ConfigDict."
    if qualified in _VALIDATE_CALL and _lax_config(call, context):
        return "Set strict=True in the configuration for this Pydantic validate_call."
    if (
        qualified in _ADAPTERS
        and _lax_config(call, context)
        and _lax_adapter_schema(call, context)
        and not _strict_adapter_uses(call, context)
    ):
        return "Set strict=True in this Pydantic TypeAdapter configuration or at its validation calls."
    return None


def _generic_origin(callee: ast.expr) -> ast.expr:
    return callee.value if isinstance(callee, ast.Subscript) else callee


def _is_false(node: ast.expr | None) -> bool:
    match node:
        case ast.Constant(value=False):
            return True
        case _:
            return False


def _config_superseded(call: ast.Call, context: PythonFileContext) -> bool:
    match context.parents.get(call):
        case (
            ast.Assign(targets=[ast.Name(id="model_config")], value=value)
            | ast.AnnAssign(target=ast.Name(id="model_config"), value=value)
        ) as statement if value is call:
            match context.parents.get(statement):
                case ast.ClassDef() as model:
                    return _class_strict_keyword(model) is not None and _inherits_native_validator(
                        model, None, context, remaining=_MAX_MODEL_DEPTH
                    )
                case _:
                    return False
        case ast.keyword(arg="config") as keyword:
            match context.parents.get(keyword):
                case ast.Call(func=func) as owner:
                    qualified = _import_name(_generic_origin(func), context)
                    return qualified in _VALIDATE_CALL or (
                        qualified in _ADAPTERS and _lax_adapter_schema(owner, context)
                    )
                case _:
                    return False
        case _:
            return False


def _class_strict_keyword(model: ast.ClassDef) -> ast.expr | None:
    return next((keyword.value for keyword in model.keywords if keyword.arg == "strict"), None)


def _explicit_model_opt_out(model: ast.ClassDef, context: PythonFileContext) -> ast.expr | None:
    if (option := _class_strict_keyword(model)) is not None:
        return option if _is_false(option) else None
    if (inner_config := _inner_config_opt_out(model)) is not None:
        return inner_config
    if "model_config" not in context.symbol_source:
        return None
    match context.binding_inventory.bindings.get(model, {}).get("model_config", ()):
        case (ast.Name() as target,):
            match context.parents.get(target):
                case (
                    ast.Assign(targets=[name], value=ast.Dict() as config)
                    | ast.AnnAssign(target=name, value=ast.Dict() as config)
                ) as assignment if name is target and context.parents.get(assignment) is model:
                    return _lax_dict_option(config, context, frozenset())
                case (
                    ast.Assign(targets=[name], value=ast.Name() | ast.BinOp(op=ast.BitOr()) as ref)
                    | ast.AnnAssign(target=name, value=ast.Name() | ast.BinOp(op=ast.BitOr()) as ref)
                ) as assignment if (
                    name is target
                    and context.parents.get(assignment) is model
                    and _has_dict_lax_opt_out(ref, context, frozenset())
                ):
                    return ref
                case _:
                    pass
        case _:
            pass
    return None


def _has_dict_lax_opt_out(value: ast.expr, context: PythonFileContext, seen: frozenset[str]) -> bool:
    match value:
        case ast.Dict():
            return _lax_dict_option(value, context, seen) is not None
        case ast.Name(id=name) if (
            context.tree is not None
            and name not in seen
            and name not in context.binding_inventory.mutated
            and (resolved := module_config_constants(context.tree).get(name)) is not None
        ):
            return _has_dict_lax_opt_out(resolved, context, seen | {name})
        case ast.BinOp(left=left, op=ast.BitOr(), right=right):
            right_strict = config_strictness(right, context, seen=seen)
            if right_strict is None or right_strict is Strict.ENABLED:
                return False
            if right_strict is Strict.DISABLED:
                return _has_dict_lax_opt_out(right, context, seen)
            return _has_dict_lax_opt_out(left, context, seen)
        case _:
            return False


def _inner_config_opt_out(model: ast.ClassDef) -> ast.expr | None:
    for statement in model.body:
        if not isinstance(statement, ast.ClassDef) or statement.name != "Config":
            continue
        for member in statement.body:
            match member:
                case (
                    ast.Assign(targets=[ast.Name(id="strict")], value=value)
                    | ast.AnnAssign(target=ast.Name(id="strict"), value=value)
                ) if _is_false(value):
                    return value
                case _:
                    pass
    return None


def _lax_dict_option(config: ast.Dict, context: PythonFileContext, seen: frozenset[str]) -> ast.expr | None:
    for key, item in zip(reversed(config.keys), reversed(config.values), strict=True):
        match key:
            case ast.Constant(value="strict"):
                return item if _is_false(item) else None
            case ast.Constant(value=str()):
                continue
            case None:
                spread = config_strictness(item, context, seen=seen)
                if spread is Strict.UNSET:
                    continue
                if spread is Strict.DISABLED and _has_dict_lax_opt_out(item, context, seen):
                    return item
                return None
            case _:
                return None
    return None


def _annotated_metadata(node: ast.expr, context: PythonFileContext) -> list[ast.expr] | None:
    match context.parents.get(node):
        case ast.Tuple(elts=[_, *metadata]) as parts if node in metadata:
            match context.parents.get(parts):
                case ast.Subscript(slice=index, value=wrapper) if (
                    index is parts and _import_name(wrapper, context) in _ANNOTATED
                ):
                    return metadata
                case _:
                    pass
        case _:
            pass
    return None


def _metadata_strictness(call: ast.Call, qualified: str | None) -> Strict | None:
    if qualified in _FIELDS:
        return keyword_strictness(call.keywords)
    if qualified in _STRICT:
        if len(call.args) == 1 and not call.keywords:
            return _literal_strictness(call.args[0])
        if not call.args:
            setting = keyword_strictness(call.keywords)
            return Strict.ENABLED if setting is Strict.UNSET else setting
    return None


def _last_metadata_setting(items: Sequence[ast.expr], context: PythonFileContext) -> Strict:
    for item in reversed(items):
        match item:
            case ast.Call(func=func):
                match _metadata_strictness(item, _import_name(func, context)):
                    case Strict.ENABLED | Strict.DISABLED as setting:
                        return setting
                    case _:
                        pass
            case _:
                pass
    return Strict.UNSET


def _overridden_field(call: ast.Call, context: PythonFileContext) -> bool:
    if (metadata := _annotated_metadata(call, context)) is not None:
        return _last_metadata_setting(metadata, context) is Strict.ENABLED
    parent = context.parents.get(call)
    if not isinstance(parent, ast.AnnAssign) or parent.value is not call:
        return False
    annotation = parent.annotation
    match annotation:
        case ast.Subscript(slice=ast.Tuple(elts=parts), value=wrapper) if _import_name(wrapper, context) in _ANNOTATED:
            return _last_metadata_setting(parts[1:], context) is Strict.ENABLED
        case _:
            pass
    qualified = _import_name(annotation, context)
    if qualified is None:
        return False
    module, _, name = qualified.rpartition(".")
    return module in {"pydantic", "pydantic.types"} and name in _STRICT_ALIASES


def _wire_form_field(call: ast.Call, context: PythonFileContext) -> bool:
    match context.parents.get(call):
        case ast.Tuple(elts=[annotation, *_]) if _annotated_metadata(call, context) is not None:
            pass
        case ast.AnnAssign(annotation=annotation, value=value) if value is call:
            pass
        case _:
            return False
    return reads_lax_text(annotation, context)


def reads_lax_text(annotation: ast.expr, context: PythonFileContext) -> bool:
    return _wire_form(annotation, context, remaining=_MAX_MODEL_DEPTH) is True


def _wire_form(annotation: ast.expr, context: PythonFileContext, *, remaining: int) -> bool | None:
    match annotation:
        case _ if remaining <= 0:
            return None
        case ast.Constant(value=None):
            return False
        case ast.BinOp(left=left, op=ast.BitOr(), right=right):
            return _wire_forms([left, right], context, remaining=remaining - 1)
        case ast.Subscript(value=wrapper, slice=ast.Tuple(elts=items)):
            return _wire_subscript(wrapper, items, context, remaining=remaining - 1)
        case ast.Subscript(value=wrapper, slice=item):
            return _wire_subscript(wrapper, [item], context, remaining=remaining - 1)
        case ast.Name(id="str") if context.imports.builtin_is_unshadowed("str"):
            return False
        case ast.Name() | ast.Attribute() if _import_name(annotation, context) == "uuid.UUID":
            return True
        case ast.Name(id=name) if name not in context.static_resource_provenance.mutated:
            return _wire_binding(
                context.static_resource_provenance.binding(name, annotation), context, remaining=remaining - 1
            )
        case _:
            return None


def _wire_subscript(
    wrapper: ast.expr, items: Sequence[ast.expr], context: PythonFileContext, *, remaining: int
) -> bool | None:
    qualified = _import_name(wrapper, context)
    if qualified in _ANNOTATED:
        return _wire_forms(items[:1], context, remaining=remaining)
    if qualified in _TYPING_UNIONS:
        return _wire_forms(items, context, remaining=remaining)
    match wrapper:
        case ast.Name(id="dict" | "list" | "frozenset" | "set" | "tuple" as name) if (
            context.imports.builtin_is_unshadowed(name)
        ):
            elements = [item for item in items if not (isinstance(item, ast.Constant) and item.value is Ellipsis)]
            form = _wire_forms(elements, context, remaining=remaining)
            return None if form is None else form or name in _LIST_PARSED_CONTAINERS
        case _:
            return None


def _wire_forms(items: Sequence[ast.expr], context: PythonFileContext, *, remaining: int) -> bool | None:
    forms = [_wire_form(item, context, remaining=remaining) for item in items]
    return None if not forms or None in forms else any(forms)


def _wire_binding(binding: ast.AST | None, context: PythonFileContext, *, remaining: int) -> bool | None:
    match binding:
        case ast.ClassDef():
            return True if _string_enum(binding, context) else None
        case ast.alias():
            owner = _imported_owner(binding, context, workspace=True)
            match () if owner is None else owner.binding_inventory.bindings.get(owner.tree, {}).get(binding.name, ()):
                case (definition,) if owner is not None:
                    return _wire_binding(definition, owner, remaining=remaining - 1)
                case _:
                    return None
        case ast.Name():
            match context.parents.get(binding):
                case ast.Assign(targets=[_], value=ast.Call(func=func, args=[_, base])) if (
                    _import_name(func, context) in _NEW_TYPES
                ):
                    return _wire_form(base, context, remaining=remaining)
                case ast.Assign(targets=[_], value=value) | ast.TypeAlias(value=value):
                    return _wire_form(value, context, remaining=remaining)
                case _:
                    return None
        case _:
            return None


def _string_enum(model: ast.ClassDef, context: PythonFileContext) -> bool:
    qualified = {_import_name(base, context) for base in model.bases}
    string_mixin = any(isinstance(base, ast.Name) and base.id == "str" for base in model.bases)
    return "enum.StrEnum" in qualified or (
        string_mixin and "enum.Enum" in qualified and context.imports.builtin_is_unshadowed("str")
    )


def _lax_config(call: ast.Call, context: PythonFileContext) -> bool:
    if any(keyword.arg is None for keyword in call.keywords) or any(isinstance(arg, ast.Starred) for arg in call.args):
        return False
    config = _keyword(call, "config")
    if config is None or (isinstance(config, ast.Constant) and config.value is None):
        return True
    return config_strictness(config, context) in {Strict.UNSET, Strict.DISABLED}


def _adapter_schema(call: ast.Call, context: PythonFileContext) -> ast.expr | None:
    schema = call.args[0] if len(call.args) == 1 else _keyword(call, "type")
    for _ in range(_MAX_MODEL_DEPTH):
        unwrapped = _unwrap_adapter_schema(schema, context)
        if unwrapped is schema:
            return schema
        schema = unwrapped
    return schema


def _unwrap_adapter_schema(schema: ast.expr | None, context: PythonFileContext) -> ast.expr | None:
    match schema:
        case (
            ast.BinOp(left=other, op=ast.BitOr(), right=ast.Constant(value=None))
            | ast.BinOp(left=ast.Constant(value=None), op=ast.BitOr(), right=other)
        ):
            return other
        case ast.Subscript(value=wrapper, slice=inner) if _import_name(wrapper, context) in _TYPING_UNIONS:
            return single_non_none(inner) or schema
        case ast.Subscript(value=wrapper, slice=ast.Tuple(elts=[inner, *metadata])) if (
            _import_name(wrapper, context) in _ANNOTATED
        ):
            return None if _last_metadata_setting(metadata, context) is Strict.ENABLED else inner
        case _:
            return schema


def single_non_none(inner: ast.expr) -> ast.expr | None:
    items = inner.elts if isinstance(inner, ast.Tuple) else [inner]
    non_none = [item for item in items if not (isinstance(item, ast.Constant) and item.value is None)]
    return non_none[0] if len(non_none) == 1 else None


def _lax_adapter_schema(call: ast.Call, context: PythonFileContext) -> bool:
    match _adapter_schema(call, context):
        case ast.Name(id=name) if name in _COERCIVE_SCALARS | _COERCIVE_CONTAINERS:
            return context.imports.builtin_is_unshadowed(name)
        case ast.Subscript(value=ast.Name(id=name)) if name in _COERCIVE_CONTAINERS:
            return context.imports.builtin_is_unshadowed(name)
        case ast.Name() | ast.Attribute() as schema:
            return _import_name(schema, context) in {"datetime.date", "datetime.datetime", "datetime.time", "uuid.UUID"}
        case _:
            return False


def _strict_adapter_uses(call: ast.Call, context: PythonFileContext) -> bool:
    json_validation_is_strict = _same_json_validation(call, context)
    if _safe_adapter_use(call, context, json_validation_is_strict=json_validation_is_strict):
        return True
    match context.parents.get(call):
        case ast.Assign(targets=[ast.Name() as name]) | ast.AnnAssign(target=ast.Name() as name):
            provenance = context.static_resource_provenance
            if provenance.runtime_binding(name.id, name) is not name or name.id in provenance.mutated:
                return False
            reads = [
                read for read in provenance.reads.get(name.id, ()) if provenance.runtime_binding(read.id, read) is name
            ]
            return bool(reads) and all(
                _safe_adapter_use(read, context, json_validation_is_strict=json_validation_is_strict) for read in reads
            )
        case _:
            return False


def _same_json_validation(adapter: ast.Call, context: PythonFileContext) -> bool:
    if not _keeps_json_strings(_keyword(adapter, "config"), context):
        return False
    builtins = context.imports.builtin_is_unshadowed
    pending = [_adapter_schema(adapter, context)]
    while pending:
        match pending.pop():
            case ast.Constant(value=None):
                continue
            case ast.Name(id=name) if name in {"object", "str"} and builtins(name):
                continue
            case ast.Subscript(value=ast.Name(id="list"), slice=item) if builtins("list"):
                pending.append(item)
            case ast.Subscript(value=ast.Name(id="dict"), slice=ast.Tuple(elts=[ast.Name(id="str"), value])) if (
                builtins("dict") and builtins("str")
            ):
                pending.append(value)
            case ast.Name() | ast.Attribute() as leaf if _import_name(leaf, context) in _JSON_VALUES:
                continue
            case _:
                return False
    return True


def _keeps_json_strings(config: ast.expr | None, context: PythonFileContext) -> bool:
    match config:
        case None | ast.Constant(value=None):
            return True
        case ast.Call(keywords=keywords):
            return config_strictness(config, context) is Strict.UNSET and all(
                keyword.arg != "coerce_numbers_to_str" for keyword in keywords
            )
        case _:
            return False


def _safe_adapter_use(receiver: ast.expr, context: PythonFileContext, *, json_validation_is_strict: bool) -> bool:
    attribute = context.parents.get(receiver)
    if (
        not isinstance(attribute, ast.Attribute)
        or not isinstance(call := context.parents.get(attribute), ast.Call)
        or call.func is not attribute
    ):
        return False
    strict = _keyword(call, "strict")
    return (
        attribute.attr in _NON_VALIDATING_ADAPTER_METHODS
        or (attribute.attr == "validate_json" and json_validation_is_strict)
        or (attribute.attr in _ADAPTER_VALIDATORS and isinstance(strict, ast.Constant) and strict.value is True)
    )


def _lax_validation_call(call: ast.Call, target: ast.Attribute, context: PythonFileContext) -> bool:
    if target.attr not in _MODEL_VALIDATORS | _ADAPTER_VALIDATORS or not _is_false(_keyword(call, "strict")):
        return False
    receiver = target.value
    provenance = context.static_resource_provenance
    match receiver:
        case ast.Name(id=name) if name in provenance.mutated:
            return False
        case ast.Name():
            match _receiver_binding(receiver, context):
                case ast.Name() as binding:
                    receiver = provenance.assignment_value(binding, receiver) or receiver
                case _:
                    pass
        case _:
            pass
    match receiver:
        case ast.Call(func=func) as adapter if target.attr in _ADAPTER_VALIDATORS:
            return _import_name(_generic_origin(func), context) in _ADAPTERS and (
                target.attr != "validate_json" or not _same_json_validation(adapter, context)
            )
        case ast.Call(func=func):
            receiver = func
        case ast.Subscript(value=base):
            receiver = base
        case _:
            pass
    return target.attr in _MODEL_VALIDATORS and _native_model_validator(
        receiver, target.attr, context, remaining=_MAX_MODEL_DEPTH
    )


def _receiver_binding(receiver: ast.Name, context: PythonFileContext) -> ast.AST | None:
    provenance = context.static_resource_provenance
    scope = provenance.scope(receiver)
    if not isinstance(scope, _COMPREHENSIONS):
        return provenance.runtime_binding(receiver.id, receiver)
    while isinstance(scope, _COMPREHENSIONS):
        if receiver.id in provenance.bindings.get(scope, {}):
            return None
        scope = provenance.scope(scope)
    if isinstance(scope, ast.ClassDef):
        return None
    match context.runtime_bindings.lookup(scope, receiver.id):
        case (binding,):
            return binding
        case _:
            return None


def _native_model_validator(
    receiver: ast.expr, method: str | None, context: PythonFileContext, *, remaining: int
) -> bool:
    provenance = context.static_resource_provenance
    if remaining <= 0 or not isinstance(receiver, ast.Name) or receiver.id in provenance.mutated:
        return False
    match _receiver_binding(receiver, context):
        case ast.ClassDef() as model:
            return _inherits_native_validator(model, method, context, remaining=remaining)
        case ast.alias() as binding:
            return _imported_model_validator(binding, method, context, remaining=remaining)
        case _:
            return False


def _inherits_native_validator(
    model: ast.ClassDef, method: str | None, context: PythonFileContext, *, remaining: int
) -> bool:
    members = context.binding_inventory.bindings.get(model, {})
    if (
        (method is not None and method in members)
        or not MODEL_CLASS_HOOKS.isdisjoint(members)
        or not _has_plain_model_header(model, context)
    ):
        return False
    has_native_base = False
    for base in model.bases:
        if _import_name(base, context) in _NATIVE_MODEL_BASES or _native_model_validator(
            base, method, context, remaining=remaining - 1
        ):
            has_native_base = True
        elif not _is_generic_base(base, context):
            return False
    return has_native_base


def _is_generic_base(base: ast.expr, context: PythonFileContext) -> bool:
    target = base.value if isinstance(base, ast.Subscript) else base
    return _import_name(target, context) in _GENERIC_BASES


def _has_plain_model_header(model: ast.ClassDef, context: PythonFileContext) -> bool:
    return (
        bool(model.bases)
        and all(_import_name(decorator, context) in MODEL_IDENTITY_DECORATORS for decorator in model.decorator_list)
        and all(keyword.arg not in {None, "metaclass"} for keyword in model.keywords)
    )


def _imported_model_validator(
    binding: ast.alias, method: str | None, context: PythonFileContext, *, remaining: int
) -> bool:
    owner = _imported_owner(binding, context, workspace=False)
    match () if owner is None else owner.binding_inventory.bindings.get(owner.tree, {}).get(binding.name, ()):
        case (ast.ClassDef() as model,) if owner is not None:
            return _inherits_native_validator(model, method, owner, remaining=remaining)
        case _:
            return False


def _imported_owner(binding: ast.alias, context: PythonFileContext, *, workspace: bool) -> PythonFileContext | None:
    match context.parents.get(binding):
        case ast.ImportFrom(module=module_name, level=level) if (
            owner := _module_context(module_name, level, context, workspace=workspace)
        ) is not None:
            pass
        case _:
            return None
    if owner.has_wildcard_import or owner.dynamic_namespace or binding.name in owner.binding_inventory.mutated:
        return None
    return owner


def _module_context(
    module_name: str | None, level: int, context: PythonFileContext, *, workspace: bool
) -> PythonFileContext | None:
    from sarj_python_lint._file_context import PythonFileContext  # ruff: ignore[import-outside-top-level] -- source resolution uses the engine's existing file context after registry initialization.

    session = context.session
    if (
        path := session.local_source.resolve_module(context.path, module_name, level, facts=session.first_party)
    ) is not None:
        module = session.local_source.read_module(path)
        return None if module is None else PythonFileContext(module.path, module.source, session)
    if not workspace or level or module_name is None or not context.path.is_file():
        return None
    scope = session.nominal_project.scope(context.path, session.first_party, project=session.project)
    source = scope.get(module_name)
    return None if source is None else PythonFileContext(source.path, source.text, session)
