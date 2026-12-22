import ast
from dataclasses import dataclass
from functools import cached_property
from typing import TYPE_CHECKING, final

from sarj_python_lint._fixes import python_source_hash
from sarj_python_lint.rule_base import AutofixPolicy, Fix, TextEdit
from sarj_python_lint.rules._annotation_semantics import module_rebindings, scope_bound_names
from sarj_python_lint.rules._ast_names import terminal_name
from sarj_python_lint.rules._attribute_writes import attribute_writes
from sarj_python_lint.rules._model_scope import parent_model_nodes
from sarj_python_lint.rules.no_mutable_field_on_frozen_model import mutable_frozen_model_fields


if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._model_scope import ModelClass


_PYDANTIC_BASES = frozenset(
    {
        "pydantic.BaseModel",
        "pydantic.RootModel",
        "pydantic.main.BaseModel",
        "pydantic.root_model.RootModel",
        "pydantic_settings.BaseSettings",
        "pydantic_settings.main.BaseSettings",
        "typing.Generic",
        "typing_extensions.Generic",
    }
)
_CONFIG = ("pydantic", "ConfigDict")
_SETTINGS_CONFIG = ("pydantic_settings", "SettingsConfigDict")
_CLASS_BUILDERS = frozenset({"create_model", "eval", "exec", "getattr", "new_class"})
_TYPE_ARGUMENTS = 3
_WRITE_HOOKS = frozenset({"__setattr__", "__delattr__"})


@dataclass(frozen=True, slots=True)
class _ConfigName:
    name: str
    edits: tuple[TextEdit, ...] = ()


@final
class FrozenConfigFixer:
    def __init__(self, models: Mapping[str, ModelClass], context: PythonFileContext) -> None:
        self._models = models
        self._context = context

    def fixes(self, model: ModelClass) -> tuple[Fix, ...]:
        context = self._context
        if (
            not self._file_is_closed
            or not self._is_never_written(model.node)
            or mutable_frozen_model_fields(model.node, context)
            or not (edits := _config_edits(model, context))
        ):
            return ()
        return (Fix("Freeze the private model", AutofixPolicy.SAFE, python_source_hash(context.source), edits),)

    @cached_property
    def _file_is_closed(self) -> bool:
        context = self._context
        return (
            context.tree is not None
            and not context.has_wildcard_import
            and "__hash__" not in context.symbol_source
            and not context.nodes(ast.Global, ast.Nonlocal)
            and not any(name.id == "self" and not isinstance(name.ctx, ast.Load) for name in context.nodes(ast.Name))
            and not _reads_config(context)
            and not any(_builds_class(call) for call in context.nodes(ast.Call))
            and _writes_only_other_classes(self._models, context.tree, context)
        )

    @cached_property
    def _rebound(self) -> frozenset[str]:
        return frozenset() if self._context.tree is None else frozenset(module_rebindings(self._context.tree))

    @cached_property
    def _classes(self) -> frozenset[str]:
        return frozenset(owner.name for owner in self._context.nodes(ast.ClassDef))

    @cached_property
    def _reads(self) -> Mapping[str, Sequence[ast.Name]]:
        reads: dict[str, list[ast.Name]] = {}
        for name in self._context.nodes(ast.Name):
            if isinstance(name.ctx, ast.Load):
                reads.setdefault(name.id, []).append(name)
        return reads

    @cached_property
    def _member_names(self) -> frozenset[str]:
        attributes = {attribute.attr for attribute in self._context.nodes(ast.Attribute)}
        imported = {alias.name for statement in self._context.nodes(ast.ImportFrom) for alias in statement.names}
        return frozenset(attributes | imported)

    def _is_never_written(self, node: ast.ClassDef) -> bool:
        if not self._is_module_private(node):
            return False
        lineage = _lineage(node, self._models)
        return (
            all(_is_plain_declaration(statement) for owner in lineage for statement in owner.body)
            and self._rebound.isdisjoint(owner.name for owner in lineage)
            and all(len(tuple(parent_model_nodes(owner, self._models))) <= 1 for owner in lineage)
            and all(
                _is_pydantic_base(base, self._context) or (isinstance(base, ast.Name) and base.id in self._models)
                for owner in lineage
                for base in (
                    written.value if isinstance(written, ast.Subscript) else written for written in owner.bases
                )
            )
        )

    def _is_module_private(self, node: ast.ClassDef) -> bool:
        return (
            node.name.startswith("_")
            and not node.decorator_list
            and node.name not in self._member_names
            and all(
                _is_unrelated_base(base, node.name, self._classes, self._context)
                for owner in self._context.nodes(ast.ClassDef)
                for base in owner.bases
            )
            and all(_is_closed_reference(name, self._context.parents) for name in self._reads.get(node.name, ()))
        )


def _is_pydantic_base(base: ast.expr, context: PythonFileContext) -> bool:
    return context.module_imports.resolved_qualified_name(base) in _PYDANTIC_BASES


def _is_plain_declaration(statement: ast.stmt) -> bool:
    match statement:
        case ast.AnnAssign(target=ast.Name(id=name)):
            return not name.startswith("_")
        case ast.Assign(targets=[ast.Name(id="model_config")]) | ast.Pass() | ast.Expr(value=ast.Constant()):
            return True
        case ast.FunctionDef(name=name) | ast.AsyncFunctionDef(name=name):
            return name not in _WRITE_HOOKS
        case _:
            return False


def _writes_only_other_classes(models: Mapping[str, ModelClass], tree: ast.Module, context: PythonFileContext) -> bool:
    return attribute_writes(tree) is not None and all(
        _is_own_attribute(attribute, models, context.parents)
        for attribute in context.nodes(ast.Attribute)
        if not isinstance(attribute.ctx, ast.Load)
    )


def _is_own_attribute(
    attribute: ast.Attribute, models: Mapping[str, ModelClass], parents: Mapping[ast.AST, ast.AST]
) -> bool:
    method = parents.get(attribute)
    while method is not None and not isinstance(
        method, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda | ast.ClassDef
    ):
        method = parents.get(method)
    match attribute.value, method:
        case (
            ast.Name(id="self"),
            (
                ast.FunctionDef(args=ast.arguments(args=[ast.arg(arg="self"), *_]), decorator_list=[])
                | ast.AsyncFunctionDef(args=ast.arguments(args=[ast.arg(arg="self"), *_]), decorator_list=[])
            ),
        ):
            owner = parents.get(method)
        case _:
            return False
    return isinstance(owner, ast.ClassDef) and owner.name not in models and "self" not in scope_bound_names(method.body)


def _reads_config(context: PythonFileContext) -> bool:
    return (
        any(attribute.attr == "model_config" for attribute in context.nodes(ast.Attribute))
        or any(name.id == "model_config" and isinstance(name.ctx, ast.Load) for name in context.nodes(ast.Name))
        or any("model_config" in pattern.kwd_attrs for pattern in context.nodes(ast.MatchClass))
    )


def _builds_class(call: ast.Call) -> bool:
    name = terminal_name(call.func)
    return name in _CLASS_BUILDERS or (name == "type" and len(call.args) >= _TYPE_ARGUMENTS)


def _is_unrelated_base(base: ast.expr, model: str, classes: frozenset[str], context: PythonFileContext) -> bool:
    root = base
    if isinstance(base, ast.Subscript):
        root = base.value
        names = {name.id for name in ast.walk(base.slice) if isinstance(name, ast.Name)}
        if model in names and not (terminal_name(root) in classes or _is_pydantic_base(root, context)):
            return False
    while isinstance(root, ast.Attribute):
        root = root.value
    return isinstance(root, ast.Name) and (
        root.id in classes or root.id in context.imports.bindings or context.imports.builtin_is_unshadowed(root.id)
    )


def _is_closed_reference(name: ast.Name, parents: Mapping[ast.AST, ast.AST]) -> bool:
    node: ast.expr = name
    parent = parents.get(node)
    while isinstance(parent, ast.Subscript) and parent.value is node:
        node, parent = parent, parents.get(parent)
    match parent:
        case ast.Call(func=function) if function is node:
            return _is_inside_function(parent, parents)
        case ast.Attribute():
            return _is_inside_function(parent, parents)
        case ast.Tuple():
            return isinstance(parents.get(parent), ast.Subscript)
        case ast.AnnAssign(annotation=annotation):
            return annotation is node
        case ast.FunctionDef(returns=returns) | ast.AsyncFunctionDef(returns=returns):
            return returns is node
        case ast.Call() | ast.keyword() | ast.Subscript() | ast.arg() | ast.TypeAlias() | ast.BinOp(op=ast.BitOr()):
            return True
        case _:
            return False


def _is_inside_function(node: ast.AST, parents: Mapping[ast.AST, ast.AST]) -> bool:
    child = node
    while (owner := parents.get(child)) is not None:
        match owner:
            case ast.FunctionDef(body=body) | ast.AsyncFunctionDef(body=body) if child in body:
                return True
            case ast.Lambda(body=body) if child is body:
                return True
            case _:
                child = owner
    return False


def _lineage(node: ast.ClassDef, models: Mapping[str, ModelClass]) -> tuple[ast.ClassDef, ...]:
    lineage: dict[str, ast.ClassDef] = {}
    pending = [node]
    while pending:
        owner = pending.pop()
        if owner.name not in lineage:
            lineage[owner.name] = owner
            pending.extend(parent_model_nodes(owner, models))
    return tuple(lineage.values())


def _config_edits(model: ModelClass, context: PythonFileContext) -> tuple[TextEdit, ...]:
    node = model.node
    if node.keywords or "\r" in context.source:
        return ()
    if "model_config" not in scope_bound_names(node.body) and "Config" not in scope_bound_names(node.body):
        return _new_config(model, context)
    configs = [statement for statement in node.body if "model_config" in scope_bound_names([statement])]
    match configs:
        case [
            ast.Assign(
                targets=[ast.Name(id="model_config")],
                value=ast.Call(func=function, args=[], keywords=[first, *_] as keywords),
            )
        ] if _is_config_factory(function, context) and all(keyword.arg for keyword in keywords):
            return (_insertion(first.lineno, first.col_offset, "frozen=True, "),)
        case _:
            return ()


def _is_config_factory(function: ast.expr, context: PythonFileContext) -> bool:
    return any(
        context.module_imports.resolves(function, sources=frozenset({module}), symbol=symbol)
        for module, symbol in (_CONFIG, _SETTINGS_CONFIG)
    )


def _new_config(model: ModelClass, context: PythonFileContext) -> tuple[TextEdit, ...]:
    body = model.node.body
    if ast.get_docstring(model.node, clean=False) is not None:
        body = body[1:]
    if not body or not isinstance(body[0], ast.AnnAssign | ast.Pass):
        return ()
    first = body[0]
    line = first.lineno
    indent = context.source_lines[line - 1][: first.col_offset]
    above = context.source_lines[line - 2].strip()
    if (
        indent.strip()
        or above.startswith("#")
        or above.endswith("\\")
        or (config := _config_name(model, context)) is None
    ):
        return ()
    statement = f"model_config = {config.name}(frozen=True)"
    if isinstance(first, ast.Pass):
        placed = TextEdit(line, first.col_offset + 1, line, first.col_offset + len("pass") + 1, statement)
    else:
        placed = _insertion(line, 0, f"{indent}{statement}\n")
    return (*config.edits, placed)


def _config_name(model: ModelClass, context: PythonFileContext) -> _ConfigName | None:
    module, symbol = _SETTINGS_CONFIG if model.settings else _CONFIG
    imports = [
        statement
        for statement in ([] if context.tree is None else context.tree.body)
        if isinstance(statement, ast.ImportFrom)
        and (statement.module, statement.level) == (module, 0)
        and statement.lineno < model.node.lineno
    ]
    aliases = [alias for statement in imports for alias in statement.names if alias.name == symbol]
    if aliases:
        name = aliases[0].asname or symbol
        reference = ast.Name(id=name, ctx=ast.Load())
        resolved = context.module_imports.resolves(reference, sources=frozenset({module}), symbol=symbol)
        return _ConfigName(name) if resolved else None
    if not imports or symbol in context.symbol_source.replace(f"Settings{symbol}", ""):
        return None
    return _ConfigName(symbol, (_import_edit(imports[0].names, symbol),))


def _import_edit(names: Sequence[ast.alias], symbol: str) -> TextEdit:
    if (following := next((alias for alias in names if alias.name > symbol), None)) is not None:
        return _insertion(following.lineno, following.col_offset, f"{symbol}, ")
    last = names[-1]
    return _insertion(last.end_lineno or last.lineno, last.end_col_offset or 0, f", {symbol}")


def _insertion(line: int, offset: int, text: str) -> TextEdit:
    return TextEdit(line, offset + 1, line, offset + 1, text)
