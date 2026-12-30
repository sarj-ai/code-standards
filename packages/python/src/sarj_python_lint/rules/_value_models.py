from __future__ import annotations

import ast
from typing import TYPE_CHECKING

from sarj_python_lint.rules._ast_index import nodes
from sarj_python_lint.rules._ast_names import root_name
from sarj_python_lint.rules._declared_contracts import DeclaredClass, DeclaredContracts, written_attribute_roots


if TYPE_CHECKING:
    from collections.abc import Iterator

    from sarj_python_lint.rules._imports import ImportIndex


_DATACLASSES = frozenset({"dataclasses", "pydantic.dataclasses", "pydantic.v1.dataclasses"})
_MODELS = frozenset({"pydantic", "pydantic.main", "pydantic.v1", "pydantic.v1.main"})
_MODEL_CONFIG = frozenset({"pydantic", "pydantic.config"})
_SETTINGS = frozenset({"pydantic_settings", "pydantic_settings.main", "pydantic.v1", "pydantic.v1.env_settings"})
_TYPING = frozenset({"typing", "typing_extensions"})
_TYPING_RECORD_OPTIONS = frozenset({"total", "closed", "extra_items"})
_MAX_ANCESTORS = 32


def declared_value_models(
    contracts: DeclaredContracts, *, include_typing_records: bool = False, include_dataclasses: bool = False
) -> Iterator[DeclaredClass]:
    unit = contracts.unit
    if unit is None or unit.tree is None:
        return
    for owner in unit.tree.body:
        if not isinstance(owner, ast.ClassDef):
            continue
        model = DeclaredClass(unit, owner)
        if value_model(
            model,
            contracts,
            include_settings=True,
            include_dataclasses=include_dataclasses,
            include_typing_records=include_typing_records,
        ):
            yield model


def value_model(
    model: DeclaredClass,
    contracts: DeclaredContracts,
    *,
    include_settings: bool = False,
    include_dataclasses: bool = True,
    include_typing_records: bool = False,
    include_typed_dict: bool = False,
    include_named_tuples: bool = False,
) -> bool:
    records = frozenset(
        name
        for name, included in (("NamedTuple", include_named_tuples), ("TypedDict", include_typed_dict))
        if included or include_typing_records
    )
    pending = [model]
    seen: set[ast.ClassDef] = set()
    while pending and len(seen) < _MAX_ANCESTORS:
        current = pending.pop()
        owner = current.declaration
        if owner in seen:
            continue
        seen.add(owner)
        if records and _native_typing_record(current, contracts, records):
            return True
        if not _supported_declaration(
            current, contracts, allow_record_options=include_typed_dict, allow_model_config=include_typed_dict
        ):
            continue
        if _native_value_identity(
            current, contracts, include_settings=include_settings, include_dataclasses=include_dataclasses
        ):
            return True
        for base in owner.bases:
            parent = contracts.class_type(base, current.unit)
            if parent is not None:
                pending.append(parent)
    return False


def declared_generic_value_model(model: DeclaredClass, contracts: DeclaredContracts) -> bool:
    owner = model.declaration
    tree = model.unit.tree
    if not owner.type_params or owner.keywords or tree is None or _wildcard(tree):
        return False
    imports = contracts.imports_for(model.unit)
    if not _supported_decorators(model, imports):
        return False
    if _native_dataclass(model, imports):
        return True
    type_parameters = {
        parameter.name
        for parameter in owner.type_params
        if isinstance(parameter, ast.TypeVar | ast.ParamSpec | ast.TypeVarTuple)
    }
    return any(
        root_name(base) not in type_parameters and _native_model_base(base, model, imports, include_settings=False)
        for base in owner.bases
    )


def _supported_declaration(
    model: DeclaredClass,
    contracts: DeclaredContracts,
    *,
    allow_record_options: bool,
    allow_model_config: bool,
) -> bool:
    owner = model.declaration
    tree = model.unit.tree
    if owner.type_params or tree is None or _wildcard(tree):
        return False
    if owner.keywords:
        record_options = allow_record_options and all(
            keyword.arg in _TYPING_RECORD_OPTIONS for keyword in owner.keywords
        )
        if not record_options and not contracts.pydantic_config_keywords(model):
            return False
    return _supported_decorators(model, contracts.imports_for(model.unit), allow_model_config=allow_model_config)


def _supported_decorators(model: DeclaredClass, imports: ImportIndex, *, allow_model_config: bool = False) -> bool:
    return all(
        _identity_decorator(node, model, imports, allow_model_config=allow_model_config)
        for node in model.declaration.decorator_list
    )


def _identity_decorator(
    decorator: ast.expr, model: DeclaredClass, imports: ImportIndex, *, allow_model_config: bool
) -> bool:
    target = decorator.func if isinstance(decorator, ast.Call) else decorator
    return stable_native(target, model) and (
        imports.resolves(target, sources=_DATACLASSES, symbol="dataclass")
        or imports.resolves(target, sources=_TYPING, symbol="final")
        or (allow_model_config and imports.resolves(target, sources=_MODEL_CONFIG, symbol="with_config"))
    )


def _native_value_identity(
    model: DeclaredClass, contracts: DeclaredContracts, *, include_settings: bool, include_dataclasses: bool
) -> bool:
    imports = contracts.imports_for(model.unit)
    if include_dataclasses and _native_dataclass(model, imports):
        return True
    return any(
        _native_model_base(base, model, imports, include_settings=include_settings) for base in model.declaration.bases
    )


def _native_dataclass(model: DeclaredClass, imports: ImportIndex) -> bool:
    return any(
        imports.resolves(
            decorator.func if isinstance(decorator, ast.Call) else decorator, sources=_DATACLASSES, symbol="dataclass"
        )
        for decorator in model.declaration.decorator_list
    )


def _native_typing_record(model: DeclaredClass, contracts: DeclaredContracts, allowed: frozenset[str]) -> bool:
    if not _supported_declaration(
        model, contracts, allow_record_options=True, allow_model_config=allowed == {"TypedDict"}
    ):
        return False
    imports = contracts.imports_for(model.unit)
    return any(
        stable_native(base, model) and imports.resolved_symbol(base, sources=_TYPING) in allowed
        for base in model.declaration.bases
    )


def _native_model_base(base: ast.expr, model: DeclaredClass, imports: ImportIndex, *, include_settings: bool) -> bool:
    return stable_native(base, model) and (
        imports.resolves(base, sources=_MODELS, symbol="BaseModel")
        or (include_settings and imports.resolves(base, sources=_SETTINGS, symbol="BaseSettings"))
    )


def _wildcard(tree: ast.Module) -> bool:
    return any(alias.name == "*" for node in nodes(tree, ast.ImportFrom) for alias in node.names)


def stable_native(expression: ast.expr, model: DeclaredClass) -> bool:
    root = expression
    while isinstance(root, ast.Attribute):
        root = root.value
    return (
        isinstance(root, ast.Name)
        and model.unit.tree is not None
        and root.id not in written_attribute_roots(model.unit.tree)
    )
