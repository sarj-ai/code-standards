import ast
from collections import defaultdict
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._ast_names import terminal_name
from sarj_python_lint.rules._model_scope import MODEL_SOURCES, parent_model_nodes


if TYPE_CHECKING:
    from collections.abc import Mapping

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._model_scope import ModelClass


_CONFIG_CALLS: Final = frozenset({"ConfigDict", "SettingsConfigDict"})
_SHARED_CONFIG_MODELS: Final = 5


@dataclass(frozen=True, slots=True)
class RestatedConfig:
    statement: ast.stmt
    parent: str


@dataclass(frozen=True, slots=True)
class RepeatedConfig:
    statement: ast.stmt
    first_model: str


@dataclass(frozen=True, slots=True)
class DoubledSettings:
    statement: ast.stmt
    names: tuple[str, ...]
    differ: bool


@dataclass(frozen=True, slots=True)
class _WrittenConfig:
    statement: ast.stmt
    entries: Mapping[str, str]


def restated_config(
    model: ast.ClassDef, models: Mapping[str, ModelClass], module_configs: Mapping[str, ast.expr]
) -> RestatedConfig | None:
    parent = _only_parent(model, models)
    written = _written_config(model, module_configs)
    if parent is None or written is None or not written.entries:
        return None
    inherited = _effective_entries(parent, models, module_configs)
    if inherited is None or not written.entries.items() <= inherited.items():
        return None
    return RestatedConfig(written.statement, parent.name)


def repeated_configs(models: Mapping[str, ModelClass], context: PythonFileContext) -> list[RepeatedConfig]:
    groups: defaultdict[frozenset[str], list[RepeatedConfig]] = defaultdict(list)
    for model in models.values():
        if model.settings or not _extends_only_base_model(model.node, context):
            continue
        written = _written_config(model.node, {})
        if written is not None and written.entries:
            settings = frozenset(f"{name}={value}" for name, value in written.entries.items())
            groups[settings].append(RepeatedConfig(written.statement, model.node.name))
    return [group[0] for group in groups.values() if len(group) >= _SHARED_CONFIG_MODELS]


def doubled_settings(model: ast.ClassDef, module_configs: Mapping[str, ast.expr]) -> DoubledSettings | None:
    match _config_statements(model):
        case [
            ast.Assign(targets=[ast.Name()], value=value)
            | ast.AnnAssign(target=ast.Name(), value=ast.expr() as value) as statement
        ]:
            entries = _literal_entries(value, module_configs) or {}
        case _:
            return None
    keywords = {
        keyword.arg: ast.dump(keyword.value)
        for keyword in model.keywords
        if keyword.arg in entries and isinstance(keyword.value, ast.Constant)
    }
    overridden = tuple(name for name, written in keywords.items() if written != entries[name])
    overrides_shared_constant = bool(overridden) and not isinstance(value, ast.Call)
    if overrides_shared_constant:
        return None
    if overridden:
        return DoubledSettings(statement, overridden, differ=True)
    return DoubledSettings(statement, tuple(keywords), differ=False) if keywords else None


def _extends_only_base_model(model: ast.ClassDef, context: PythonFileContext) -> bool:
    match model.bases:
        case [base]:
            imports = context.module_imports
            return not imports.shares_model_config(base) and imports.resolves(
                base, sources=MODEL_SOURCES, symbol="BaseModel"
            )
        case _:
            return False


def _only_parent(model: ast.ClassDef, models: Mapping[str, ModelClass]) -> ast.ClassDef | None:
    if len(model.bases) != 1:
        return None
    parent = next(parent_model_nodes(model, models), None)
    return parent if parent is not None and parent.lineno < model.lineno else None


def _effective_entries(
    model: ast.ClassDef, models: Mapping[str, ModelClass], module_configs: Mapping[str, ast.expr]
) -> dict[str, str] | None:
    entries: dict[str, str] = {}
    current: ast.ClassDef | None = model
    while current is not None:
        if _configures_elsewhere(current):
            return None
        written = _written_config(current, module_configs)
        if written is not None:
            entries = {**written.entries, **entries}
        elif _config_statements(current):
            return None
        if any(True for _ in parent_model_nodes(current, models)):
            current = _only_parent(current, models)
            if current is None:
                return None
        else:
            current = None
    return entries


def _configures_elsewhere(model: ast.ClassDef) -> bool:
    return bool(model.keywords) or any(
        isinstance(statement, ast.ClassDef) and statement.name == "Config" for statement in model.body
    )


def _written_config(model: ast.ClassDef, module_configs: Mapping[str, ast.expr]) -> _WrittenConfig | None:
    match _config_statements(model):
        case [
            ast.Assign(targets=[ast.Name()], value=value)
            | ast.AnnAssign(target=ast.Name(), value=ast.expr() as value) as statement
        ] if not _configures_elsewhere(model):
            entries = _literal_entries(value, module_configs)
            return None if entries is None else _WrittenConfig(statement, entries)
        case _:
            return None


def _config_statements(model: ast.ClassDef) -> list[ast.stmt]:
    return [
        statement
        for statement in model.body
        if not isinstance(statement, ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef)
        and any(
            isinstance(name, ast.Name) and name.id == "model_config" and not isinstance(name.ctx, ast.Load)
            for name in walk_ast(statement)
        )
    ]


def _literal_entries(value: ast.expr, module_configs: Mapping[str, ast.expr]) -> dict[str, str] | None:
    match value:
        case ast.Name(id=name) if name in module_configs and not isinstance(module_configs[name], ast.Name):
            return _literal_entries(module_configs[name], module_configs)
        case ast.Call(func=function, args=[], keywords=keywords) if terminal_name(function) in _CONFIG_CALLS:
            entries: dict[str, str] = {}
            for keyword in keywords:
                if keyword.arg is None or not isinstance(keyword.value, ast.Constant):
                    return None
                entries[keyword.arg] = ast.dump(keyword.value)
            return entries
        case _:
            return None
